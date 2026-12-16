"""Structured entity extractor enforcing verbatim quote verification and spend parsing."""

import re
from pathlib import Path

from procure_agents.llm.client import LLMClientProtocol, ResilientLLMClient
from procure_agents.models import ExtractedIntentFields, SpendParseResult
from procure_agents.spend import parse_and_annualize_spend


def load_intent_prompt() -> str:
    """Load the versioned extraction system prompt."""
    prompt_path = Path(__file__).parent.parent / "prompts" / "intent_v1.txt"
    return prompt_path.read_text(encoding="utf-8")


def verify_evidence_quotes(
    fields: ExtractedIntentFields,
    source_text: str,
) -> tuple[ExtractedIntentFields, dict[str, str]]:
    """Verify that every extracted field has a verbatim substring quote in source_text.

    If a field has no supporting quote, null it out (hallucination defense).
    """
    normalized_source = source_text.lower()
    verified_evidence: dict[str, str] = {}
    verified_fields = fields.model_copy()

    # Field-to-attribute mappings to check
    checkable_fields = [
        "vendor_name",
        "replaces_vendor",
        "raw_amount_str",
        "raw_currency_str",
        "raw_billing_period_str",
        "justification",
        "department",
    ]

    for field_name in checkable_fields:
        val = getattr(verified_fields, field_name)
        if val is None:
            continue

        quote = fields.evidence.get(field_name, "").strip()
        if not quote and str(val).strip().lower() in normalized_source:
            quote = str(val).strip()

        # Verify quote exists as a verbatim substring in source_text
        if quote and quote.lower() in normalized_source:
            verified_evidence[field_name] = quote
        else:
            # No valid supporting quote: null out the field (treat as missing)
            setattr(verified_fields, field_name, None)

    return verified_fields, verified_evidence


def compute_missing_fields(
    fields: ExtractedIntentFields,
    spend: SpendParseResult,
) -> list[str]:
    """Deterministically compute missing mandatory fields required for a valid purchase request."""
    missing: list[str] = []

    if not fields.vendor_name:
        missing.append("vendor_name")
    if spend.amount is None:
        missing.append("estimated_spend")
    if not spend.currency:
        missing.append("currency")

    return missing


def _backfill_verbatim_fields(fields: ExtractedIntentFields, text: str) -> ExtractedIntentFields:
    """Deterministically backfill obvious verbatim fields missed by stochastic LLM tool calls."""
    updated = fields.model_copy()
    evidence = dict(updated.evidence)

    if not updated.vendor_name and updated.candidate_vendors:
        cand = updated.candidate_vendors[0].strip()
        if cand and cand.lower() in text.lower():
            updated.vendor_name = cand
            evidence.setdefault("vendor_name", cand)

    if not updated.raw_amount_str:
        amt_match = re.search(
            r"[$€£¥₹]\s*\d[\d,]*(?:\.\d+)?(?:\s*[kKmM])?|\d[\d,]*(?:\.\d+)?(?:\s*[kKmM])?(?=\s*(?:USD|EUR|GBP|CAD|AUD|SGD|CHF|INR|JPY|KRW|per\s+(?:year|annum|month)|/\s*(?:yr|year|mo|month)|annually|monthly)\b)",
            text,
            flags=re.IGNORECASE,
        )
        if amt_match:
            matched_amt = amt_match.group(0).strip()
            updated.raw_amount_str = matched_amt
            evidence.setdefault("raw_amount_str", matched_amt)

    if not updated.raw_currency_str:
        curr_match = re.search(
            r"\b(USD|EUR|GBP|CAD|AUD|SGD|CHF|INR|JPY|KRW)\b|([$€£¥₹])",
            text,
            flags=re.IGNORECASE,
        )
        if curr_match:
            matched_curr = (curr_match.group(1) or curr_match.group(2) or "").strip()
            if matched_curr:
                updated.raw_currency_str = matched_curr
                evidence.setdefault("raw_currency_str", matched_curr)

    if not updated.raw_billing_period_str:
        period_match = re.search(
            r"\b(per\s+year|per\s+annum|annually|annual|yearly|per\s+month|monthly)\b|/\s*(yr|year|mo|month)\b",
            text,
            flags=re.IGNORECASE,
        )
        if period_match:
            matched_per = period_match.group(0).strip()
            updated.raw_billing_period_str = matched_per
            evidence.setdefault("raw_billing_period_str", matched_per)

    updated.evidence = evidence
    return updated


class IntakeExtractor:
    """Extracts procurement intent fields, validates verbatim evidence, and computes spend."""

    def __init__(self, llm_client: LLMClientProtocol | None = None) -> None:
        self.llm = llm_client or ResilientLLMClient()
        self.system_prompt = load_intent_prompt()

    @property
    def last_response_id(self) -> str | None:
        """Expose the LLM provider response ID from the underlying client."""
        return getattr(self.llm, "last_response_id", None)

    async def extract(
        self,
        text: str,
    ) -> tuple[ExtractedIntentFields, SpendParseResult, list[str], dict[str, str]]:
        """Extract structured fields, verify evidence quotes, and parse spend."""
        raw_fields: ExtractedIntentFields = await self.llm.call_structured(
            system_prompt=self.system_prompt,
            user_content=text,
            response_model=ExtractedIntentFields,
            temperature=0.0,
        )

        raw_fields = _backfill_verbatim_fields(raw_fields, text)

        # 1. Deterministic evidence quote verification
        verified_fields, verified_evidence = verify_evidence_quotes(raw_fields, text)

        # 2. Deterministic spend and period parsing
        spend = parse_and_annualize_spend(
            raw_amount_str=verified_fields.raw_amount_str,
            raw_currency_str=verified_fields.raw_currency_str,
            raw_billing_period_str=verified_fields.raw_billing_period_str,
            context_text=text,
        )

        # 3. Deterministic missing fields evaluation
        missing = compute_missing_fields(verified_fields, spend)

        return verified_fields, spend, missing, verified_evidence
