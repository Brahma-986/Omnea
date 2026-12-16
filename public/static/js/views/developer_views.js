/**
 * Developer Platform & API Workspace View (developer_views.js)
 * Manages scoped API keys (generation, expiry, scope presets, revocation),
 * outbound webhook endpoints & delivery inspection/filtering/redelivery,
 * and live cURL / Python SDK / TypeScript SDK quickstart docs.
 */

import { escapeHtml } from '../state.js';
import { toast } from '../components/toast.js';
import { developerApi } from '../api.js';
import { APP_CONFIG } from '../config.js';
import { createTabs } from '../layout.js';

const ALL_API_SCOPES = [
  { scope: 'requests:read', group: 'Requests', desc: 'List & inspect procurement requests' },
  { scope: 'requests:create', group: 'Requests', desc: 'Submit new intake requests' },
  { scope: 'requests:write', group: 'Requests', desc: 'Update requests & post comments' },
  { scope: 'approvals:read', group: 'Approvals', desc: 'View pending approval queues' },
  { scope: 'approvals:decide', group: 'Approvals', desc: 'Approve or reject steps' },
  { scope: 'vendors:read', group: 'Vendors & Docs', desc: 'Query vendors & relationships' },
  { scope: 'vendors:manage', group: 'Vendors & Docs', desc: 'Create/flag vendor records' },
  { scope: 'documents:read', group: 'Vendors & Docs', desc: 'Read TPRM document assessments' },
  { scope: 'documents:review', group: 'Vendors & Docs', desc: 'Submit compliance document reviews' },
  { scope: 'erp:read', group: 'ERP & Finance', desc: 'Read purchase orders & ERP status' },
  { scope: 'erp:manage', group: 'ERP & Finance', desc: 'Trigger ERP sync actions' },
  { scope: 'reconciliation:read', group: 'ERP & Finance', desc: 'Inspect reconciliation findings' },
  { scope: 'reconciliation:manage', group: 'ERP & Finance', desc: 'Execute 3-way reconciliation' },
  { scope: 'webhooks:read', group: 'Platform & Admin', desc: 'Inspect webhook endpoints & logs' },
  { scope: 'webhooks:manage', group: 'Platform & Admin', desc: 'Create/delete & redeliver webhooks' },
  { scope: 'agents:read', group: 'Platform & Admin', desc: 'Read AI orchestration telemetry' },
  { scope: 'audit:export', group: 'Platform & Admin', desc: 'Export immutable Merkle audit logs' },
  { scope: 'admin:read', group: 'Platform & Admin', desc: 'Read organization settings & keys' },
  { scope: 'admin:write', group: 'Platform & Admin', desc: 'Manage organization settings & keys' },
  { scope: '*', group: 'Full Access', desc: 'Wildcard access across all scopes' }
];

const SUPPORTED_WEBHOOK_EVENTS = [
  'request.created',
  'request.approved',
  'request.rejected',
  'vendor.flagged',
  'document.assessed',
  'erp.synced'
];

async function copyToClipboard(text, successMsg, triggerBtn = null) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    toast.success(successMsg);
    if (triggerBtn) {
      const originalText = triggerBtn.dataset.origText || triggerBtn.textContent;
      triggerBtn.dataset.origText = originalText;
      triggerBtn.textContent = 'Copied ✓';
      setTimeout(() => {
        if (triggerBtn.isConnected) {
          triggerBtn.textContent = originalText;
        }
      }, 1500);
    }
  } catch {
    toast.error('Clipboard permission unavailable. Please copy manually.');
  }
}

function openDeveloperModal({ title, maxWidth = '600px', bodyHtml, onMount }) {
  const backdrop = document.createElement('div');
  backdrop.className = 'modal-backdrop is-open';
  backdrop.innerHTML = `
    <div class="modal-dialog" role="dialog" aria-modal="true" style="max-width: ${maxWidth};">
      <div class="modal-header">
        <h3 class="modal-title">${escapeHtml(title)}</h3>
        <button type="button" class="modal-close-btn" id="btn-close-modal" aria-label="Close modal">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="18" y1="6" x2="6" y2="18"></line>
            <line x1="6" y1="6" x2="18" y2="18"></line>
          </svg>
        </button>
      </div>
      <div class="modal-body" id="modal-key-content">
        ${bodyHtml}
      </div>
    </div>
  `;

  document.body.appendChild(backdrop);

  let lockBackdropClose = false;
  const close = () => {
    document.removeEventListener('keydown', onKeyDown);
    backdrop.remove();
  };
  const onKeyDown = (e) => {
    if (e.key === 'Escape' && !lockBackdropClose) {
      close();
    }
  };
  document.addEventListener('keydown', onKeyDown);

  backdrop.querySelector('#btn-close-modal')?.addEventListener('click', close);
  backdrop.addEventListener('click', (e) => {
    if (e.target === backdrop && !lockBackdropClose) {
      close();
    }
  });

  if (typeof onMount === 'function') {
    onMount({
      modal: backdrop,
      content: backdrop.querySelector('#modal-key-content'),
      close,
      setCloseLocked: (locked) => {
        lockBackdropClose = Boolean(locked);
      }
    });
  }
}

function openConfirmModal({ title, message, confirmText = 'Confirm', confirmVariant = 'danger', onConfirm }) {
  openDeveloperModal({
    title,
    maxWidth: '460px',
    bodyHtml: `
      <p style="margin: 0 0 var(--space-5); color: var(--text-secondary); line-height: var(--leading-normal);">
        ${escapeHtml(message)}
      </p>
      <div style="display: flex; justify-content: flex-end; gap: var(--space-2); flex-wrap: wrap;">
        <button type="button" class="btn btn-secondary" id="btn-confirm-cancel">Cancel</button>
        <button type="button" class="btn btn-${escapeHtml(confirmVariant)}" id="btn-confirm-proceed">${escapeHtml(confirmText)}</button>
      </div>
    `,
    onMount: ({ modal, close }) => {
      modal.querySelector('#btn-confirm-cancel')?.addEventListener('click', close);
      const proceedBtn = modal.querySelector('#btn-confirm-proceed');
      proceedBtn?.addEventListener('click', async () => {
        proceedBtn.disabled = true;
        proceedBtn.textContent = 'Processing...';
        try {
          await onConfirm();
          close();
        } catch {
          proceedBtn.disabled = false;
          proceedBtn.textContent = confirmText;
        }
      });
    }
  });
}

function formatDateTime(isoStr, fallback = 'Never') {
  if (!isoStr) return fallback;
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return fallback;
  return d.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit'
  });
}

function getKeyStatusInfo(k) {
  if (k.revoked_at) {
    return { key: 'revoked', badge: '<span class="badge badge-danger">Revoked</span>' };
  }
  if (!k.is_active) {
    return { key: 'expired', badge: '<span class="badge badge-warning">Expired</span>' };
  }
  return { key: 'active', badge: '<span class="badge badge-success">Active</span>' };
}

export async function renderDeveloperPlatformView(container) {
  container.innerHTML = '';

  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Developer Platform & API</h1>
      <p class="page-description">Generate scoped API keys, configure HMAC-SHA256 outbound webhooks, and integrate Python/TypeScript SDKs.</p>
    </div>
    <div style="display: flex; gap: var(--space-2); flex-wrap: wrap;">
      <a href="/docs" target="_blank" rel="noopener noreferrer" class="btn btn-primary" id="btn-open-swagger">Open Swagger UI (/docs)</a>
      <a href="#/app/admin/org" class="btn btn-secondary">Organization Settings</a>
    </div>
  `;
  container.appendChild(header);

  const tabsWrapper = document.createElement('div');
  tabsWrapper.style.marginBottom = 'var(--space-6)';
  const tabsBar = document.createElement('div');
  const tabContent = document.createElement('div');
  tabContent.id = 'dev-tab-content';
  tabContent.style.marginTop = 'var(--space-6)';
  tabsWrapper.appendChild(tabsBar);
  tabsWrapper.appendChild(tabContent);
  container.appendChild(tabsWrapper);

  function switchTab(tabKey) {
    if (tabKey === 'api-keys') {
      _renderApiKeysTab(tabContent);
    } else if (tabKey === 'webhooks') {
      _renderWebhooksTab(tabContent);
    } else if (tabKey === 'curl-docs') {
      _renderCurlDocsTab(tabContent);
    }
  }

  createTabs({
    container: tabsBar,
    tabs: [
      { id: 'api-keys', label: 'API Keys' },
      { id: 'webhooks', label: 'Outbound Webhooks' },
      { id: 'curl-docs', label: 'cURL & SDK Docs' }
    ],
    activeTabId: 'api-keys',
    onTabChange: (tabKey) => switchTab(tabKey)
  });

  switchTab('api-keys');
}

/* ==========================================================================
   1. API Keys Management Tab
   ========================================================================== */
async function _renderApiKeysTab(container) {
  container.innerHTML = `
    <div class="dev-section-header">
      <div>
        <h3 class="dev-section-title">API Keys & Rate Limits</h3>
        <p class="dev-section-subtitle">
          Scoped programmatic tokens stored as SHA-256 hashes and isolated by PostgreSQL RLS.
        </p>
      </div>
      <div class="dev-action-group">
        <button type="button" class="btn btn-secondary btn-sm" id="btn-refresh-api-keys">Refresh</button>
        <button type="button" class="btn btn-primary" id="btn-create-api-key">+ Generate API Key</button>
      </div>
    </div>
    <div id="api-keys-summary"></div>
    <div class="dev-toolbar" id="api-keys-toolbar" style="display: none;">
      <div class="dev-filter-group">
        <input type="search" id="api-keys-search" class="form-input" placeholder="Search by key name, prefix, or scope...">
        <select id="api-keys-status-filter" class="form-select" aria-label="Filter API keys by status">
          <option value="all">All Statuses</option>
          <option value="active">Active Only</option>
          <option value="inactive">Revoked & Expired</option>
        </select>
      </div>
    </div>
    <div id="api-keys-table-container">
      <div style="padding: var(--space-6); text-align: center; color: var(--text-muted);">Loading API keys...</div>
    </div>
  `;

  const summaryEl = container.querySelector('#api-keys-summary');
  const toolbarEl = container.querySelector('#api-keys-toolbar');
  const searchInput = container.querySelector('#api-keys-search');
  const statusSelect = container.querySelector('#api-keys-status-filter');
  const tableContainer = container.querySelector('#api-keys-table-container');

  container.querySelector('#btn-create-api-key').addEventListener('click', () => {
    _showCreateApiKeyModal(() => _renderApiKeysTab(container));
  });
  container.querySelector('#btn-refresh-api-keys').addEventListener('click', () => {
    _renderApiKeysTab(container);
  });

  try {
    const keys = (await developerApi.listApiKeys()) || [];
    const activeKeys = keys.filter((k) => k.is_active);
    const inactiveCount = keys.length - activeKeys.length;
    const peakRate = activeKeys.reduce((max, k) => Math.max(max, Number(k.rate_limit_per_minute) || 0), 0);

    summaryEl.innerHTML = `
      <div class="dev-summary-strip">
        <div class="dev-stat-card">
          <div class="dev-stat-label">Total Keys</div>
          <div class="dev-stat-value">${keys.length}</div>
        </div>
        <div class="dev-stat-card">
          <div class="dev-stat-label">Active Keys</div>
          <div class="dev-stat-value" style="color: var(--success);">${activeKeys.length}</div>
        </div>
        <div class="dev-stat-card">
          <div class="dev-stat-label">Revoked / Expired</div>
          <div class="dev-stat-value" style="color: var(--text-secondary);">${inactiveCount}</div>
        </div>
        <div class="dev-stat-card">
          <div class="dev-stat-label">Peak Rate Ceiling</div>
          <div class="dev-stat-value">${peakRate ? `${peakRate}/min` : '—'}</div>
        </div>
      </div>
    `;

    if (keys.length === 0) {
      tableContainer.innerHTML = `
        <div class="dev-empty-state">
          <p style="margin: 0 0 var(--space-4);">No API keys generated yet for this organization.</p>
          <button type="button" class="btn btn-primary btn-sm" id="btn-create-first-key">Generate First API Key</button>
        </div>
      `;
      tableContainer.querySelector('#btn-create-first-key')?.addEventListener('click', () => {
        _showCreateApiKeyModal(() => _renderApiKeysTab(container));
      });
      return;
    }

    toolbarEl.style.display = 'flex';

    const renderFilteredKeys = () => {
      const q = (searchInput.value || '').trim().toLowerCase();
      const statusFilter = statusSelect.value;

      const filtered = keys.filter((k) => {
        const statusInfo = getKeyStatusInfo(k);
        if (statusFilter === 'active' && statusInfo.key !== 'active') return false;
        if (statusFilter === 'inactive' && statusInfo.key === 'active') return false;
        if (q) {
          const hay = `${k.name} ${k.key_prefix} ${(k.scopes || []).join(' ')}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      if (filtered.length === 0) {
        tableContainer.innerHTML = `
          <div class="dev-empty-state">
            <p style="margin: 0;">No API keys match your current filter.</p>
          </div>
        `;
        return;
      }

      const rowsHtml = filtered.map((k) => {
        const statusInfo = getKeyStatusInfo(k);
        const scopes = k.scopes || [];
        const visibleScopes = scopes.slice(0, 4);
        const hiddenCount = Math.max(0, scopes.length - visibleScopes.length);
        const scopesHtml = `
          <div class="dev-scope-chips" title="${escapeHtml(scopes.join(', '))}">
            ${visibleScopes
              .map((s) => `<span class="badge ${s === '*' ? 'badge-warning' : 'badge-neutral'}">${escapeHtml(s)}</span>`)
              .join('')}
            ${hiddenCount > 0 ? `<span class="badge badge-info">+${hiddenCount} more</span>` : ''}
          </div>
        `;

        const revokeAction = k.is_active
          ? `<button type="button" class="btn btn-danger btn-sm btn-revoke-key" data-id="${escapeHtml(k.id)}" data-name="${escapeHtml(k.name)}">Revoke</button>`
          : `<span style="color: var(--text-muted); font-size: var(--text-xs);">${k.revoked_at ? 'Revoked' : 'Expired'}</span>`;

        return `
          <tr>
            <td>
              <div style="font-weight: var(--font-semibold); color: var(--text-primary);">${escapeHtml(k.name)}</div>
              <div style="font-size: var(--text-xs); color: var(--text-muted);">Created ${escapeHtml(formatDateTime(k.created_at, '—'))}</div>
            </td>
            <td>
              <div class="dev-secret-cell">
                <code class="dev-secret-code" style="max-width: 150px;">${escapeHtml(k.key_prefix)}…</code>
                <button type="button" class="btn btn-secondary btn-sm btn-copy-prefix" data-prefix="${escapeHtml(k.key_prefix)}">Copy</button>
              </div>
            </td>
            <td>${scopesHtml}</td>
            <td style="white-space: nowrap;">${escapeHtml(String(k.rate_limit_per_minute))}/min</td>
            <td>${statusInfo.badge}</td>
            <td style="font-size: var(--text-xs); color: var(--text-secondary);">
              <div>Last: ${escapeHtml(formatDateTime(k.last_used_at, 'Never'))}</div>
              <div style="color: var(--text-muted);">Exp: ${escapeHtml(formatDateTime(k.expires_at, 'Never'))}</div>
            </td>
            <td>${revokeAction}</td>
          </tr>
        `;
      }).join('');

      tableContainer.innerHTML = `
        <div class="table-card">
          <div class="table-responsive">
            <table class="data-table dev-compact-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Prefix</th>
                  <th>Scopes</th>
                  <th>Limit</th>
                  <th>Status</th>
                  <th>Usage &amp; Expiry</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>${rowsHtml}</tbody>
            </table>
          </div>
        </div>
      `;

      tableContainer.querySelectorAll('.btn-copy-prefix').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          const prefix = e.currentTarget.getAttribute('data-prefix');
          copyToClipboard(prefix, 'Key prefix copied.', e.currentTarget);
        });
      });

      tableContainer.querySelectorAll('.btn-revoke-key').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          const id = e.currentTarget.getAttribute('data-id');
          const keyName = e.currentTarget.getAttribute('data-name') || 'this key';
          openConfirmModal({
            title: 'Revoke API Key',
            message: `Revoke "${keyName}" immediately? Any integrations using this key will start receiving 401 Unauthorized responses.`,
            confirmText: 'Revoke Key',
            confirmVariant: 'danger',
            onConfirm: async () => {
              try {
                await developerApi.revokeApiKey(id);
                toast.success('API key revoked.');
                _renderApiKeysTab(container);
              } catch (err) {
                toast.error(`Failed to revoke API key: ${err.message}`);
                throw err;
              }
            }
          });
        });
      });
    };

    searchInput.addEventListener('input', renderFilteredKeys);
    statusSelect.addEventListener('change', renderFilteredKeys);
    renderFilteredKeys();
  } catch (err) {
    tableContainer.innerHTML = `<div class="dev-alert-error">Failed to load API keys: ${escapeHtml(err.message)}</div>`;
  }
}

function _showCreateApiKeyModal(onSuccess) {
  const defaultChecked = new Set(['requests:read', 'requests:create', 'approvals:read', 'vendors:read']);

  const scopesMarkup = ALL_API_SCOPES.map((item) => `
    <label class="dev-check-card" title="${escapeHtml(item.desc)}">
      <input type="checkbox" name="scope" value="${escapeHtml(item.scope)}" ${defaultChecked.has(item.scope) ? 'checked' : ''}>
      <span>
        <strong style="display: block; font-family: var(--font-mono);">${escapeHtml(item.scope)}</strong>
        <span style="color: var(--text-muted); font-size: 11px;">${escapeHtml(item.desc)}</span>
      </span>
    </label>
  `).join('');

  openDeveloperModal({
    title: 'Generate Scoped API Key',
    maxWidth: '640px',
    bodyHtml: `
      <form id="create-key-form">
        <div class="form-group">
          <label class="form-label" for="new-key-name">Key Name</label>
          <input type="text" id="new-key-name" class="form-input" placeholder="e.g. Production CI/CD Key" required minlength="2" maxlength="100">
        </div>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: var(--space-3);">
          <div class="form-group">
            <label class="form-label" for="new-key-ratelimit">Rate Limit Ceiling (req/min)</label>
            <input type="number" id="new-key-ratelimit" class="form-input" value="60" min="1" max="1000" required>
          </div>
          <div class="form-group">
            <label class="form-label" for="new-key-expiry">Key Expiration</label>
            <select id="new-key-expiry" class="form-select">
              <option value="">Never expires</option>
              <option value="30">30 days</option>
              <option value="90" selected>90 days (Recommended)</option>
              <option value="180">180 days</option>
              <option value="365">365 days</option>
            </select>
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">Granted Permissions & Scopes</label>
          <div class="dev-preset-bar">
            <button type="button" class="btn btn-secondary btn-sm" data-preset="standard">Standard Intake</button>
            <button type="button" class="btn btn-secondary btn-sm" data-preset="readonly">Read-Only</button>
            <button type="button" class="btn btn-secondary btn-sm" data-preset="all">All Scopes</button>
            <button type="button" class="btn btn-secondary btn-sm" data-preset="clear">Clear</button>
          </div>
          <div class="dev-scope-grid">${scopesMarkup}</div>
        </div>
        <div style="display: flex; justify-content: flex-end; gap: var(--space-2); margin-top: var(--space-6); flex-wrap: wrap;">
          <button type="button" class="btn btn-secondary" id="btn-cancel-modal">Cancel</button>
          <button type="submit" class="btn btn-primary" id="btn-submit-key">Generate Key</button>
        </div>
      </form>
    `,
    onMount: ({ modal, content, close, setCloseLocked }) => {
      modal.querySelector('#btn-cancel-modal')?.addEventListener('click', close);

      const scopeBoxes = () => Array.from(modal.querySelectorAll('input[name="scope"]'));
      modal.querySelectorAll('[data-preset]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const preset = btn.getAttribute('data-preset');
          scopeBoxes().forEach((cb) => {
            if (preset === 'clear') {
              cb.checked = false;
            } else if (preset === 'all') {
              cb.checked = cb.value !== '*';
            } else if (preset === 'readonly') {
              cb.checked = cb.value.endsWith(':read') || cb.value === 'audit:export';
            } else if (preset === 'standard') {
              cb.checked = defaultChecked.has(cb.value);
            }
          });
        });
      });

      const form = modal.querySelector('#create-key-form');
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const name = modal.querySelector('#new-key-name').value.trim();
        const rateLimit = parseInt(modal.querySelector('#new-key-ratelimit').value, 10);
        const expiryRaw = modal.querySelector('#new-key-expiry').value;
        const checkedScopes = scopeBoxes().filter((cb) => cb.checked).map((cb) => cb.value);

        if (name.length < 2) {
          toast.error('Key name must be at least 2 characters.');
          return;
        }
        if (!Number.isFinite(rateLimit) || rateLimit < 1 || rateLimit > 1000) {
          toast.error('Rate limit must be between 1 and 1000 requests/min.');
          return;
        }
        if (checkedScopes.length === 0) {
          toast.error('Select at least one permission scope.');
          return;
        }

        const submitBtn = modal.querySelector('#btn-submit-key');
        submitBtn.disabled = true;
        submitBtn.textContent = 'Generating...';

        try {
          const payload = {
            name,
            scopes: checkedScopes,
            rate_limit_per_minute: rateLimit
          };
          if (expiryRaw) {
            payload.expires_in_days = parseInt(expiryRaw, 10);
          }
          const res = await developerApi.createApiKey(payload);
          setCloseLocked(true);

          content.innerHTML = `
            <div style="background: var(--success-bg); color: var(--success-text); padding: var(--space-4); border-radius: var(--radius-md); border: 1px solid var(--success-border);">
              <strong style="font-size: var(--text-sm);">API Key Successfully Generated!</strong>
              <p style="font-size: var(--text-xs); margin: var(--space-2) 0;">
                Copy this secret now. Omnea only stores a SHA-256 hash and cannot display the full secret again.
              </p>
              <div style="display: flex; gap: var(--space-2); align-items: center; margin-top: var(--space-3); flex-wrap: wrap;">
                <input type="text" id="raw-key-input" class="form-input" value="${escapeHtml(res.raw_key)}" readonly style="font-family: var(--font-mono); font-size: 13px; flex: 1; min-width: 220px;">
                <button type="button" class="btn btn-primary btn-sm" id="btn-copy-raw-key">Copy Secret</button>
              </div>
              ${res.expires_at ? `<div style="margin-top: var(--space-2); font-size: var(--text-xs);">Expires on ${escapeHtml(formatDateTime(res.expires_at))}</div>` : ''}
            </div>
            <div style="display: flex; justify-content: flex-end; margin-top: var(--space-6);">
              <button type="button" class="btn btn-primary" id="btn-done-modal">I Have Saved This Key</button>
            </div>
          `;

          const copyBtn = content.querySelector('#btn-copy-raw-key');
          copyBtn?.addEventListener('click', () => {
            copyToClipboard(res.raw_key, 'API key copied to clipboard.', copyBtn);
          });

          content.querySelector('#btn-done-modal')?.addEventListener('click', () => {
            setCloseLocked(false);
            close();
            if (typeof onSuccess === 'function') onSuccess();
          });
        } catch (err) {
          toast.error(`Error: ${err.message}`);
          submitBtn.disabled = false;
          submitBtn.textContent = 'Generate Key';
        }
      });
    }
  });
}

/* ==========================================================================
   2. Outbound Webhooks & Delivery Logs Tab
   ========================================================================== */
async function _renderWebhooksTab(container) {
  container.innerHTML = `
    <div class="dev-section-header">
      <div>
        <h3 class="dev-section-title">Outbound Webhooks</h3>
        <p class="dev-section-subtitle">
          Cryptographically signed HTTP POST notifications using <code>X-Omnea-Signature</code> (HMAC-SHA256) with retry support.
        </p>
      </div>
      <div class="dev-action-group">
        <button type="button" class="btn btn-secondary btn-sm" id="btn-refresh-webhooks">Refresh</button>
        <button type="button" class="btn btn-primary" id="btn-add-webhook-endpoint">+ Add Webhook Endpoint</button>
      </div>
    </div>

    <div id="webhooks-summary"></div>
    <div id="endpoints-container" style="margin-bottom: var(--space-6);"></div>

    <div class="dev-section-header" style="margin-top: var(--space-6);">
      <div>
        <h3 class="dev-section-title">Delivery Logs</h3>
        <p class="dev-section-subtitle">Inspect payloads, response codes, latency, and trigger manual redelivery.</p>
      </div>
      <div class="dev-filter-group" style="justify-content: flex-end;">
        <select id="filter-delivery-endpoint" class="form-select" aria-label="Filter deliveries by endpoint">
          <option value="">All Endpoints</option>
        </select>
        <select id="filter-delivery-event" class="form-select" aria-label="Filter deliveries by event">
          <option value="">All Events</option>
          ${SUPPORTED_WEBHOOK_EVENTS.map((ev) => `<option value="${escapeHtml(ev)}">${escapeHtml(ev)}</option>`).join('')}
        </select>
      </div>
    </div>
    <div id="deliveries-container"></div>
  `;

  const summaryEl = container.querySelector('#webhooks-summary');
  const endpointsContainer = container.querySelector('#endpoints-container');
  const deliveriesContainer = container.querySelector('#deliveries-container');
  const epFilterSelect = container.querySelector('#filter-delivery-endpoint');
  const eventFilterSelect = container.querySelector('#filter-delivery-event');

  container.querySelector('#btn-add-webhook-endpoint').addEventListener('click', () => {
    _showAddWebhookModal(() => _renderWebhooksTab(container));
  });
  container.querySelector('#btn-refresh-webhooks').addEventListener('click', () => {
    _renderWebhooksTab(container);
  });

  let endpoints = [];
  try {
    endpoints = (await developerApi.listWebhookEndpoints()) || [];
    endpoints.forEach((ep) => {
      const opt = document.createElement('option');
      opt.value = ep.id;
      opt.textContent = ep.description ? `${ep.description} (${ep.url})` : ep.url;
      epFilterSelect.appendChild(opt);
    });

    if (endpoints.length === 0) {
      endpointsContainer.innerHTML = `
        <div class="dev-empty-state">
          <p style="margin: 0 0 var(--space-3);">No webhook endpoints registered yet.</p>
          <button type="button" class="btn btn-primary btn-sm" id="btn-empty-add-webhook">Register First Endpoint</button>
        </div>
      `;
      endpointsContainer.querySelector('#btn-empty-add-webhook')?.addEventListener('click', () => {
        _showAddWebhookModal(() => _renderWebhooksTab(container));
      });
    } else {
      const rowsHtml = endpoints.map((ep) => {
        const eventsBadges = (ep.events || [])
          .map((ev) => `<span class="badge badge-info">${escapeHtml(ev)}</span>`)
          .join(' ');
        const maskedSecret = `${ep.secret.slice(0, 10)}••••••••••••`;

        return `
          <tr>
            <td style="min-width: 220px;">
              <code style="word-break: break-all;">${escapeHtml(ep.url)}</code>
              ${ep.description ? `<div style="font-size: var(--text-xs); color: var(--text-muted); margin-top: 2px;">${escapeHtml(ep.description)}</div>` : ''}
            </td>
            <td><div class="dev-scope-chips">${eventsBadges}</div></td>
            <td>
              <div class="dev-secret-cell">
                <code class="dev-secret-code" data-masked="${escapeHtml(maskedSecret)}" data-full="${escapeHtml(ep.secret)}" data-revealed="false">${escapeHtml(maskedSecret)}</code>
                <button type="button" class="btn btn-secondary btn-sm btn-toggle-secret">Show</button>
                <button type="button" class="btn btn-secondary btn-sm btn-copy-secret" data-secret="${escapeHtml(ep.secret)}">Copy</button>
              </div>
            </td>
            <td>
              ${ep.is_active ? '<span class="badge badge-success">Active</span>' : '<span class="badge badge-neutral">Paused</span>'}
            </td>
            <td>
              <button type="button" class="btn btn-danger btn-sm btn-del-endpoint" data-id="${escapeHtml(ep.id)}" data-url="${escapeHtml(ep.url)}">Delete</button>
            </td>
          </tr>
        `;
      }).join('');

      endpointsContainer.innerHTML = `
        <div class="table-card">
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Destination URL</th>
                  <th>Subscribed Events</th>
                  <th>Signing Secret</th>
                  <th>Status</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>${rowsHtml}</tbody>
            </table>
          </div>
        </div>
      `;

      endpointsContainer.querySelectorAll('.btn-toggle-secret').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          const cell = e.currentTarget.closest('.dev-secret-cell');
          const codeEl = cell?.querySelector('.dev-secret-code');
          if (!codeEl) return;
          const isRevealed = codeEl.getAttribute('data-revealed') === 'true';
          codeEl.textContent = isRevealed ? codeEl.getAttribute('data-masked') : codeEl.getAttribute('data-full');
          codeEl.setAttribute('data-revealed', isRevealed ? 'false' : 'true');
          e.currentTarget.textContent = isRevealed ? 'Show' : 'Hide';
        });
      });

      endpointsContainer.querySelectorAll('.btn-copy-secret').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          const sec = e.currentTarget.getAttribute('data-secret');
          copyToClipboard(sec, 'Signing secret copied.', e.currentTarget);
        });
      });

      endpointsContainer.querySelectorAll('.btn-del-endpoint').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          const id = e.currentTarget.getAttribute('data-id');
          const url = e.currentTarget.getAttribute('data-url');
          openConfirmModal({
            title: 'Delete Webhook Endpoint',
            message: `Remove "${url}"? Omnea will stop dispatching outbound events to this destination.`,
            confirmText: 'Delete Endpoint',
            confirmVariant: 'danger',
            onConfirm: async () => {
              try {
                await developerApi.deleteWebhookEndpoint(id);
                toast.success('Webhook endpoint removed.');
                _renderWebhooksTab(container);
              } catch (err) {
                toast.error(`Failed to delete endpoint: ${err.message}`);
                throw err;
              }
            }
          });
        });
      });
    }
  } catch (err) {
    endpointsContainer.innerHTML = `<div class="dev-alert-error">Failed to load endpoints: ${escapeHtml(err.message)}</div>`;
  }

  async function loadDeliveries() {
    deliveriesContainer.innerHTML = `<div style="padding: var(--space-4); color: var(--text-muted); font-size: var(--text-sm);">Loading delivery logs...</div>`;
    try {
      const deliveries =
        (await developerApi.listWebhookDeliveries(25, epFilterSelect.value, eventFilterSelect.value)) || [];

      const okCount = deliveries.filter((d) => d.success).length;
      const failCount = deliveries.length - okCount;
      summaryEl.innerHTML = `
        <div class="dev-summary-strip">
          <div class="dev-stat-card">
            <div class="dev-stat-label">Endpoints</div>
            <div class="dev-stat-value">${endpoints.length}</div>
          </div>
          <div class="dev-stat-card">
            <div class="dev-stat-label">Recent Deliveries</div>
            <div class="dev-stat-value">${deliveries.length}</div>
          </div>
          <div class="dev-stat-card">
            <div class="dev-stat-label">Succeeded</div>
            <div class="dev-stat-value" style="color: var(--success);">${okCount}</div>
          </div>
          <div class="dev-stat-card">
            <div class="dev-stat-label">Failed</div>
            <div class="dev-stat-value" style="color: ${failCount > 0 ? 'var(--danger)' : 'var(--text-secondary)'};">${failCount}</div>
          </div>
        </div>
      `;

      if (deliveries.length === 0) {
        deliveriesContainer.innerHTML = `
          <div class="dev-empty-state">
            <p style="margin: 0;">No delivery attempts match the current filter.</p>
          </div>
        `;
        return;
      }

      const delRows = deliveries.map((d, idx) => {
        const statusBadge = d.success
          ? `<span class="badge badge-success">${escapeHtml(String(d.response_status || 200))} OK</span>`
          : `<span class="badge badge-danger">Failed (${escapeHtml(String(d.response_status || 'Err'))})</span>`;

        return `
          <tr>
            <td><code>${escapeHtml(d.id.slice(0, 8))}…</code></td>
            <td><strong>${escapeHtml(d.event_type)}</strong></td>
            <td>${statusBadge}</td>
            <td>Attempt ${escapeHtml(String(d.attempt))}</td>
            <td>${escapeHtml(String(d.duration_ms))} ms</td>
            <td style="font-size: var(--text-xs); color: var(--text-secondary); white-space: nowrap;">${escapeHtml(formatDateTime(d.created_at, '—'))}</td>
            <td>
              <div class="dev-action-group">
                <button type="button" class="btn btn-secondary btn-sm btn-inspect-delivery" data-idx="${idx}">Inspect</button>
                <button type="button" class="btn btn-secondary btn-sm btn-redeliver" data-id="${escapeHtml(d.id)}">Redeliver</button>
              </div>
            </td>
          </tr>
        `;
      }).join('');

      deliveriesContainer.innerHTML = `
        <div class="table-card">
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Delivery ID</th>
                  <th>Event</th>
                  <th>Status</th>
                  <th>Attempt</th>
                  <th>Latency</th>
                  <th>Timestamp</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>${delRows}</tbody>
            </table>
          </div>
        </div>
      `;

      deliveriesContainer.querySelectorAll('.btn-inspect-delivery').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          const d = deliveries[parseInt(e.currentTarget.getAttribute('data-idx'), 10)];
          if (d) _showDeliveryInspectorModal(d);
        });
      });

      deliveriesContainer.querySelectorAll('.btn-redeliver').forEach((btn) => {
        btn.addEventListener('click', async (e) => {
          const targetBtn = e.currentTarget;
          const id = targetBtn.getAttribute('data-id');
          targetBtn.disabled = true;
          targetBtn.textContent = 'Sending...';
          try {
            const res = await developerApi.redeliverWebhook(id);
            if (res?.success) {
              toast.success(`Webhook redelivered (${res.response_status || 200} OK).`);
            } else {
              toast.warning(`Redelivery attempted (status ${res?.response_status || 'error'}).`);
            }
            await loadDeliveries();
          } catch (err) {
            toast.error(`Redelivery failed: ${err.message}`);
            targetBtn.disabled = false;
            targetBtn.textContent = 'Redeliver';
          }
        });
      });
    } catch (err) {
      deliveriesContainer.innerHTML = `<div class="dev-alert-error">Failed to load delivery logs: ${escapeHtml(err.message)}</div>`;
    }
  }

  epFilterSelect.addEventListener('change', loadDeliveries);
  eventFilterSelect.addEventListener('change', loadDeliveries);
  await loadDeliveries();
}

function _showDeliveryInspectorModal(delivery) {
  const formattedPayload = JSON.stringify(delivery.payload || {}, null, 2);
  openDeveloperModal({
    title: `Delivery ${delivery.id.slice(0, 8)}… (${delivery.event_type})`,
    maxWidth: '680px',
    bodyHtml: `
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: var(--space-3); margin-bottom: var(--space-4); font-size: var(--text-xs);">
        <div><strong style="color: var(--text-muted);">Status:</strong> ${escapeHtml(delivery.status)} (${escapeHtml(String(delivery.response_status || 'N/A'))})</div>
        <div><strong style="color: var(--text-muted);">Attempt:</strong> ${escapeHtml(String(delivery.attempt))}</div>
        <div><strong style="color: var(--text-muted);">Duration:</strong> ${escapeHtml(String(delivery.duration_ms))} ms</div>
        <div><strong style="color: var(--text-muted);">Delivered:</strong> ${escapeHtml(formatDateTime(delivery.delivered_at || delivery.created_at))}</div>
      </div>

      <div class="dev-code-card">
        <div class="dev-code-card-header">
          <strong style="font-size: var(--text-xs);">JSON Event Payload</strong>
          <button type="button" class="btn btn-secondary btn-sm" id="btn-copy-delivery-payload">Copy Payload</button>
        </div>
        <pre class="dev-code-pre"><code>${escapeHtml(formattedPayload)}</code></pre>
      </div>

      ${delivery.response_body ? `
        <div class="dev-code-card" style="margin-bottom: 0;">
          <div class="dev-code-card-header">
            <strong style="font-size: var(--text-xs);">Endpoint Response Body</strong>
          </div>
          <pre class="dev-code-pre"><code>${escapeHtml(String(delivery.response_body))}</code></pre>
        </div>
      ` : '<p style="font-size: var(--text-xs); color: var(--text-muted); margin: 0;">No response body recorded from endpoint.</p>'}
    `,
    onMount: ({ modal }) => {
      const copyBtn = modal.querySelector('#btn-copy-delivery-payload');
      copyBtn?.addEventListener('click', () => {
        copyToClipboard(formattedPayload, 'Webhook payload copied.', copyBtn);
      });
    }
  });
}

function _showAddWebhookModal(onSuccess) {
  const eventsMarkup = [
    { value: '*', label: '* (All Supported Events)' },
    ...SUPPORTED_WEBHOOK_EVENTS.map((ev) => ({ value: ev, label: ev }))
  ].map((item) => `
    <label class="dev-check-card">
      <input type="checkbox" name="whevent" value="${escapeHtml(item.value)}" ${item.value === '*' ? 'checked' : ''}>
      <span style="font-family: var(--font-mono);">${escapeHtml(item.label)}</span>
    </label>
  `).join('');

  openDeveloperModal({
    title: 'Register Webhook Endpoint',
    maxWidth: '580px',
    bodyHtml: `
      <form id="create-webhook-form">
        <div class="form-group">
          <label class="form-label" for="webhook-url-input">Destination URL</label>
          <input type="url" id="webhook-url-input" class="form-input" placeholder="https://api.yourdomain.com/webhooks/omnea" required>
          <div class="form-help">HTTPS endpoint accepting POST requests signed with <code>X-Omnea-Signature</code>.</div>
        </div>
        <div class="form-group">
          <label class="form-label" for="webhook-desc-input">Description / Label</label>
          <input type="text" id="webhook-desc-input" class="form-input" placeholder="e.g. ERP Ingestion Gateway" maxlength="255">
        </div>
        <div class="form-group">
          <label class="form-label" for="webhook-secret-input">Signing Secret (Optional)</label>
          <input type="text" id="webhook-secret-input" class="form-input" placeholder="Leave blank to auto-generate whsec_..." style="font-family: var(--font-mono);">
        </div>
        <div class="form-group">
          <label class="form-label">Subscribed Events</label>
          <div class="dev-scope-grid">${eventsMarkup}</div>
        </div>
        <div style="display: flex; justify-content: flex-end; gap: var(--space-2); margin-top: var(--space-6); flex-wrap: wrap;">
          <button type="button" class="btn btn-secondary" id="btn-cancel-webhook-modal">Cancel</button>
          <button type="submit" class="btn btn-primary" id="btn-submit-webhook">Create Endpoint</button>
        </div>
      </form>
    `,
    onMount: ({ modal, close }) => {
      modal.querySelector('#btn-cancel-webhook-modal')?.addEventListener('click', close);

      const wildcardCb = modal.querySelector('input[name="whevent"][value="*"]');
      const eventCbs = Array.from(modal.querySelectorAll('input[name="whevent"]:not([value="*"])'));

      wildcardCb?.addEventListener('change', () => {
        if (wildcardCb.checked) {
          eventCbs.forEach((cb) => {
            cb.checked = false;
          });
        }
      });
      eventCbs.forEach((cb) => {
        cb.addEventListener('change', () => {
          if (cb.checked && wildcardCb) {
            wildcardCb.checked = false;
          }
        });
      });

      modal.querySelector('#create-webhook-form').addEventListener('submit', async (e) => {
        e.preventDefault();
        const url = modal.querySelector('#webhook-url-input').value.trim();
        const description = modal.querySelector('#webhook-desc-input').value.trim();
        const secret = modal.querySelector('#webhook-secret-input').value.trim();
        const events = Array.from(modal.querySelectorAll('input[name="whevent"]:checked')).map((cb) => cb.value);

        if (events.length === 0) {
          toast.error('Select at least one webhook event or "*".');
          return;
        }

        const submitBtn = modal.querySelector('#btn-submit-webhook');
        submitBtn.disabled = true;
        submitBtn.textContent = 'Creating...';

        try {
          const payload = { url, description, events };
          if (secret) payload.secret = secret;
          await developerApi.createWebhookEndpoint(payload);
          toast.success('Webhook endpoint registered.');
          close();
          if (typeof onSuccess === 'function') onSuccess();
        } catch (err) {
          toast.error(`Failed to create endpoint: ${err.message}`);
          submitBtn.disabled = false;
          submitBtn.textContent = 'Create Endpoint';
        }
      });
    }
  });
}

/* ==========================================================================
   3. cURL, Python SDK & TypeScript SDK Docs Tab
   ========================================================================== */
function _buildSnippetSpecs(baseUrl, apiKey) {
  return [
    {
      title: '1. Submit Procurement Request (Text + Attachments)',
      method: 'POST',
      path: '/api/v1/requests',
      scope: 'requests:create',
      curl: `curl -X POST "${baseUrl}/api/v1/requests" \\
  -H "Authorization: Bearer ${apiKey}" \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: req_idem_$(date +%s)" \\
  -d '{
    "vendor_name": "Datadog, Inc.",
    "estimated_spend": "48000.00",
    "currency": "USD",
    "department": "Engineering",
    "description": "Annual APM & telemetry renewal",
    "attachments": []
  }'`,
      python: `from omnea import OmneaClient

client = OmneaClient(api_key="${apiKey}", base_url="${baseUrl}")
req = client.requests.create(
    vendor_name="Datadog, Inc.",
    estimated_spend=48000.00,
    currency="USD",
    department="Engineering",
    description="Annual APM & telemetry renewal",
)`,
      typescript: `import { OmneaClient } from "@omnea/sdk";

const client = new OmneaClient({ apiKey: "${apiKey}", baseUrl: "${baseUrl}" });
const req = await client.requests.create({
  vendor_name: "Datadog, Inc.",
  estimated_spend: 48000.00,
  currency: "USD",
  department: "Engineering",
  description: "Annual APM & telemetry renewal",
}, \`req_idem_\${Date.now()}\`);`
    },
    {
      title: '2. Get Request Details & Approver Timeline',
      method: 'GET',
      path: '/api/v1/requests/{id}',
      scope: 'requests:read',
      curl: `curl -X GET "${baseUrl}/api/v1/requests/REQ_UUID_HERE" \\
  -H "Authorization: Bearer ${apiKey}"`,
      python: `details = client.requests.get("REQ_UUID_HERE")`,
      typescript: `const details = await client.requests.get("REQ_UUID_HERE");`
    },
    {
      title: '3. List Pending Approvals Awaiting Decision',
      method: 'GET',
      path: '/api/v1/approvals/pending',
      scope: 'approvals:read',
      curl: `curl -X GET "${baseUrl}/api/v1/approvals/pending" \\
  -H "Authorization: Bearer ${apiKey}"`,
      python: `pending = client.approvals.list_pending()`,
      typescript: `const pending = await client.approvals.listPending();`
    },
    {
      title: '4. Submit Approver Decision (Idempotent)',
      method: 'POST',
      path: '/api/v1/approvals/{step_id}/decide',
      scope: 'approvals:decide',
      curl: `curl -X POST "${baseUrl}/api/v1/approvals/STEP_UUID_HERE/decide" \\
  -H "Authorization: Bearer ${apiKey}" \\
  -H "Content-Type: application/json" \\
  -d '{
    "action": "approve",
    "reason": "Budget validated and quotes verified",
    "idempotency_key": "decide_$(date +%s)"
  }'`,
      python: `decision = client.approvals.decide(
    step_id="STEP_UUID_HERE",
    action="approve",
    reason="Budget validated and quotes verified",
    idempotency_key="decide_001",
)`,
      typescript: `const decision = await client.approvals.decide(
  "STEP_UUID_HERE",
  "approve",
  "Budget validated and quotes verified",
  \`decide_\${Date.now()}\`
);`
    },
    {
      title: '5. Query Vendor Corporate Relationships & Spend',
      method: 'GET',
      path: '/api/v1/vendors/{id}/relationships',
      scope: 'vendors:read',
      curl: `curl -X GET "${baseUrl}/api/v1/vendors/VENDOR_UUID_HERE/relationships" \\
  -H "Authorization: Bearer ${apiKey}"`,
      python: `relationships = client.vendors.get_relationships("VENDOR_UUID_HERE")`,
      typescript: `const relationships = await client.vendors.getRelationships("VENDOR_UUID_HERE");`
    },
    {
      title: '6. Inspect Document Verified TPRM Findings',
      method: 'GET',
      path: '/api/v1/documents/{id}/assessment',
      scope: 'documents:read',
      curl: `curl -X GET "${baseUrl}/api/v1/documents/DOC_UUID_HERE/assessment" \\
  -H "Authorization: Bearer ${apiKey}"`,
      python: `assessment = client.documents.get_assessment("DOC_UUID_HERE")`,
      typescript: `// Fetch verified TPRM assessment via REST API
const res = await fetch("${baseUrl}/api/v1/documents/DOC_UUID_HERE/assessment", {
  headers: { Authorization: "Bearer ${apiKey}" }
});
const assessment = await res.json();`
    },
    {
      title: '7. Export Immutable Merkle Audit Log (JSON or CSV)',
      method: 'GET',
      path: '/api/v1/audit/export?format=json',
      scope: 'audit:export',
      curl: `curl -X GET "${baseUrl}/api/v1/audit/export?format=json&limit=500" \\
  -H "Authorization: Bearer ${apiKey}"`,
      python: `audit_log = client.audit.export(format="json", limit=500)`,
      typescript: `// Export immutable Merkle audit log
const res = await fetch("${baseUrl}/api/v1/audit/export?format=json&limit=500", {
  headers: { Authorization: "Bearer ${apiKey}" }
});
const auditLog = await res.json();`
    }
  ];
}

function _renderCurlDocsTab(container) {
  const defaultOrigin =
    (APP_CONFIG && APP_CONFIG.API_BASE_URL) ||
    (typeof window !== 'undefined' && window.location?.origin) ||
    'https://api.omnea.ai';
  let baseUrl = String(defaultOrigin).replace(/\/$/, '');
  let apiKeyPlaceholder = 'omnea_live_YOUR_KEY';
  let activeLang = 'curl';

  container.innerHTML = `
    <div style="margin-bottom: var(--space-6);">
      <div class="dev-section-header">
        <div>
          <h3 class="dev-section-title">cURL Code Examples & SDK Reference</h3>
          <p class="dev-section-subtitle">
            All mutating endpoints support the <code>Idempotency-Key</code> header. Authenticate with <code>Authorization: Bearer &lt;key&gt;</code>.
          </p>
        </div>
        <div class="dev-lang-tabs" role="tablist" aria-label="Code example language">
          <button type="button" class="dev-lang-btn is-active" data-lang="curl">cURL</button>
          <button type="button" class="dev-lang-btn" data-lang="python">Python SDK</button>
          <button type="button" class="dev-lang-btn" data-lang="typescript">TypeScript SDK</button>
        </div>
      </div>

      <div class="dev-quickstart-panel">
        <strong style="font-size: var(--text-sm); color: var(--text-primary);">Interactive Snippet Configuration</strong>
        <p class="dev-section-subtitle">Customize your target environment URL or paste a key prefix in-memory to update all examples below (not saved to disk).</p>
        <div class="dev-quickstart-grid">
          <div class="form-group" style="margin-bottom: 0;">
            <label class="form-label" for="docs-base-url">Base API URL</label>
            <input type="url" id="docs-base-url" class="form-input" value="${escapeHtml(baseUrl)}">
          </div>
          <div class="form-group" style="margin-bottom: 0;">
            <label class="form-label" for="docs-api-key">API Key Placeholder</label>
            <input type="text" id="docs-api-key" class="form-input" value="${escapeHtml(apiKeyPlaceholder)}" style="font-family: var(--font-mono);">
          </div>
        </div>
      </div>

      <div id="docs-examples-list"></div>

      <div class="dev-sdk-grid">
        <div class="dev-sdk-card">
          <h4 style="margin: 0 0 var(--space-2); font-size: var(--text-sm); color: var(--text-primary);">Official Python SDK</h4>
          <p class="dev-section-subtitle" style="margin-bottom: var(--space-3);">
            Located in <code>sdk/python</code> (<code>omnea.OmneaClient</code>, <code>WebhookReceiver</code>, typed auth/rate-limit exceptions).
          </p>
          <pre class="dev-code-pre" style="border-radius: var(--radius-md);"><code>pip install -e ./sdk/python</code></pre>
        </div>
        <div class="dev-sdk-card">
          <h4 style="margin: 0 0 var(--space-2); font-size: var(--text-sm); color: var(--text-primary);">Official TypeScript SDK</h4>
          <p class="dev-section-subtitle" style="margin-bottom: var(--space-3);">
            Located in <code>sdk/typescript</code> (<code>@omnea/sdk</code> with <code>OmneaClient</code> & <code>verifyWebhookSignature</code>).
          </p>
          <pre class="dev-code-pre" style="border-radius: var(--radius-md);"><code>npm install ./sdk/typescript</code></pre>
        </div>
        <div class="dev-sdk-card">
          <h4 style="margin: 0 0 var(--space-2); font-size: var(--text-sm); color: var(--text-primary);">OpenAPI & Postman</h4>
          <p class="dev-section-subtitle" style="margin-bottom: var(--space-3);">
            Interactive schema explorer at <a href="/docs" target="_blank" rel="noopener noreferrer"><code>/docs</code></a> and collection in <code>sdk/postman/Omnea_API.postman_collection.json</code>.
          </p>
          <div style="font-size: var(--text-xs); color: var(--text-secondary);">
            Header format: <code>Authorization: Bearer omnea_live_...</code>
          </div>
        </div>
      </div>

      <div class="dev-code-card" style="margin-bottom: 0;">
        <div class="dev-code-card-header">
          <div class="dev-code-card-meta">
            <strong style="font-size: var(--text-sm);">Webhook Signature Verification (HMAC-SHA256)</strong>
            <span class="badge badge-info">X-Omnea-Signature: t=&lt;unix&gt;,v1=&lt;hmac&gt;</span>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" id="btn-copy-webhook-verify">Copy Verifier</button>
        </div>
        <pre class="dev-code-pre"><code id="webhook-verify-code"></code></pre>
      </div>
    </div>
  `;

  const examplesListEl = container.querySelector('#docs-examples-list');
  const baseUrlInput = container.querySelector('#docs-base-url');
  const apiKeyInput = container.querySelector('#docs-api-key');
  const webhookVerifyEl = container.querySelector('#webhook-verify-code');
  const copyWebhookBtn = container.querySelector('#btn-copy-webhook-verify');

  function getWebhookVerifierSnippet(lang) {
    if (lang === 'python') {
      return `from omnea import WebhookReceiver

receiver = WebhookReceiver(secret="whsec_your_signing_secret")
is_valid = receiver.verify_signature(
    payload_bytes=request_body_bytes,
    signature_header=headers["X-Omnea-Signature"],
    tolerance=300,  # Rejects timestamps older than 5 minutes
)`;
    }
    if (lang === 'typescript') {
      return `import { verifyWebhookSignature } from "@omnea/sdk";

const isValid = verifyWebhookSignature({
  payload: rawRequestBody,
  signatureHeader: req.headers["x-omnea-signature"],
  secret: process.env.OMNEA_WEBHOOK_SECRET!,
});`;
    }
    return `# Verify signature string t=<timestamp>,v1=<hex_hmac> against "{timestamp}.{raw_body}"
# Clock skew tolerance is 300s (5 minutes). Example check with OpenSSL:
SIG_PAYLOAD="\${TIMESTAMP}.\${RAW_JSON_BODY}"
printf "%s" "$SIG_PAYLOAD" | openssl dgst -sha256 -hmac "whsec_your_signing_secret"`;
  }

  function renderSnippets() {
    const cleanUrl = (baseUrlInput.value.trim() || baseUrl).replace(/\/$/, '');
    const cleanKey = apiKeyInput.value.trim() || 'omnea_live_YOUR_KEY';
    const specs = _buildSnippetSpecs(cleanUrl, cleanKey);

    examplesListEl.innerHTML = specs.map((ex, idx) => {
      const code = ex[activeLang] || ex.curl;
      const copyLabel = activeLang === 'curl' ? 'Copy cURL' : activeLang === 'python' ? 'Copy Python' : 'Copy TypeScript';
      return `
        <div class="dev-code-card">
          <div class="dev-code-card-header">
            <div class="dev-code-card-meta">
              <strong style="font-size: var(--text-sm); color: var(--text-primary);">${escapeHtml(ex.title)}</strong>
              <span class="badge badge-primary">${escapeHtml(ex.method)} ${escapeHtml(ex.path)}</span>
              <span class="badge badge-neutral">Scope: ${escapeHtml(ex.scope)}</span>
            </div>
            <button type="button" class="btn btn-secondary btn-sm btn-copy-curl" data-index="${idx}">${copyLabel}</button>
          </div>
          <pre class="dev-code-pre"><code>${escapeHtml(code)}</code></pre>
        </div>
      `;
    }).join('');

    examplesListEl.querySelectorAll('.btn-copy-curl').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        const idx = parseInt(e.currentTarget.getAttribute('data-index'), 10);
        const text = specs[idx]?.[activeLang] || '';
        copyToClipboard(text, 'Code snippet copied to clipboard.', e.currentTarget);
      });
    });

    webhookVerifyEl.textContent = getWebhookVerifierSnippet(activeLang);
  }

  container.querySelectorAll('.dev-lang-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeLang = btn.getAttribute('data-lang') || 'curl';
      container.querySelectorAll('.dev-lang-btn').forEach((b) => {
        b.classList.toggle('is-active', b === btn);
      });
      renderSnippets();
    });
  });

  baseUrlInput.addEventListener('input', renderSnippets);
  apiKeyInput.addEventListener('input', renderSnippets);
  copyWebhookBtn?.addEventListener('click', () => {
    copyToClipboard(getWebhookVerifierSnippet(activeLang), 'Webhook verifier snippet copied.', copyWebhookBtn);
  });

  renderSnippets();
}
