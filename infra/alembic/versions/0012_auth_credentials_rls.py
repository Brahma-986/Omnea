"""Ensure RLS policies on credentials/totp_secrets and pre-create audit_hash_chain.

Revision ID: 0012_auth_credentials_rls
Revises: 0011_sse_stream_tickets
Create Date: 2026-12-11 17:50:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0012_auth_credentials_rls"
down_revision: str | None = "0011_sse_stream_tickets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        -- 1. Add missing RLS policies on credentials and totp_secrets (0007 enabled FORCE RLS with 0 policies)
        DROP POLICY IF EXISTS credentials_tenant_isolation ON credentials;
        CREATE POLICY credentials_tenant_isolation ON credentials
            AS PERMISSIVE FOR ALL
            USING (
                CURRENT_USER = 'procure_admin'
                OR EXISTS (
                    SELECT 1 FROM users u
                    WHERE u.id = user_id
                      AND u.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                )
            )
            WITH CHECK (
                CURRENT_USER = 'procure_admin'
                OR EXISTS (
                    SELECT 1 FROM users u
                    WHERE u.id = user_id
                      AND u.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                )
            );

        DROP POLICY IF EXISTS totp_secrets_tenant_isolation ON totp_secrets;
        CREATE POLICY totp_secrets_tenant_isolation ON totp_secrets
            AS PERMISSIVE FOR ALL
            USING (
                CURRENT_USER = 'procure_admin'
                OR EXISTS (
                    SELECT 1 FROM users u
                    WHERE u.id = user_id
                      AND u.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                )
            )
            WITH CHECK (
                CURRENT_USER = 'procure_admin'
                OR EXISTS (
                    SELECT 1 FROM users u
                    WHERE u.id = user_id
                      AND u.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                )
            );

        -- 2. Ensure audit_hash_chain exists with migration-managed DDL and RLS policy
        CREATE TABLE IF NOT EXISTS audit_hash_chain (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL,
            sequence_number BIGSERIAL,
            record_type VARCHAR(64) NOT NULL,
            record_id VARCHAR(128) NOT NULL,
            actor_id VARCHAR(128) NOT NULL,
            action VARCHAR(64) NOT NULL,
            payload JSONB NOT NULL DEFAULT '{}',
            prev_hash VARCHAR(64) NOT NULL,
            entry_hash VARCHAR(64) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_audit_hash_chain_tenant_seq
            ON audit_hash_chain (tenant_id, sequence_number);

        ALTER TABLE audit_hash_chain ENABLE ROW LEVEL SECURITY;
        ALTER TABLE audit_hash_chain FORCE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS audit_hash_chain_tenant_isolation ON audit_hash_chain;
        CREATE POLICY audit_hash_chain_tenant_isolation ON audit_hash_chain
            AS PERMISSIVE FOR ALL
            USING (
                CURRENT_USER = 'procure_admin'
                OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            )
            WITH CHECK (
                CURRENT_USER = 'procure_admin'
                OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            );

        DO $$
        BEGIN
            GRANT SELECT, INSERT ON audit_hash_chain TO procure_admin, procure_workflow;
            GRANT SELECT ON audit_hash_chain TO procure_reviewer;
        EXCEPTION WHEN undefined_object OR insufficient_privilege OR undefined_table THEN
            NULL;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS credentials_tenant_isolation ON credentials;
        DROP POLICY IF EXISTS totp_secrets_tenant_isolation ON totp_secrets;
        """
    )
