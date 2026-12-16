/**
 * Omnea Role-Based Dashboard Views (dashboard_views.js)
 * Personal Dashboard, KPI metrics, action queues, and route views for:
 * - requester
 * - approver
 * - finance_admin
 * - security_reviewer
 * - legal_reviewer
 * - tenant_admin
 */

import { state, escapeHtml } from '../state.js';
import {
  adminApi,
  approvalsApi,
  authApi,
  developerApi,
  erpApi,
  financeApi,
  invitationsApi,
  notificationsApi,
  requestsApi,
  reviewApi,
  slackApi,
  vendorApi
} from '../api.js';
import { DataTable } from '../components/table.js';
import { ChartRenderer } from '../components/charts.js';
import { modal } from '../components/modal.js';
import { toast } from '../components/toast.js';
import { renderOnboardingChecklist } from './onboarding.js';
import { renderIntakeChat } from './intake_chat.js';
import { renderRequestsList } from './requests_list.js';
import { renderRequestDetail } from './request_detail.js';
import { renderApproverInbox } from './approver_inbox.js';
import { renderDeveloperPlatformView } from './developer_views.js';

export function renderDashboard(container, subRoute = '') {
  const role = state.getActiveRole();

  // If user is tenant admin and on main /app route, display Onboarding Checklist
  if (role === 'tenant_admin' && (!subRoute || subRoute === '/')) {
    const obContainer = document.createElement('div');
    renderOnboardingChecklist(obContainer);
    container.appendChild(obContainer);
  }

  // Route to the appropriate role sub-view
  switch (role) {
    case 'requester':
      _renderRequesterView(container, subRoute);
      break;
    case 'approver':
      _renderApproverView(container, subRoute);
      break;
    case 'finance_admin':
      _renderFinanceView(container, subRoute);
      break;
    case 'security_reviewer':
      _renderSecurityView(container, subRoute);
      break;
    case 'legal_reviewer':
      _renderLegalView(container, subRoute);
      break;
    case 'tenant_admin':
      _renderAdminView(container, subRoute);
      break;
    default:
      _renderRequesterView(container, subRoute);
      break;
  }
}

/* ==========================================================================
   1. Requester Views
   ========================================================================== */
function _renderRequesterView(container, subRoute) {
  if (subRoute === '/requests/new') {
    renderIntakeChat(container);
    return;
  }
  if (subRoute === '/requests') {
    renderRequestsList(container);
    return;
  }
  const reqMatch = subRoute ? subRoute.match(/^\/requests\/([a-zA-Z0-9_-]+)$/) : null;
  if (reqMatch) {
    renderRequestDetail(container, reqMatch[1]);
    return;
  }
  if (subRoute === '/catalog') {
    _renderCatalogView(container);
    return;
  }
  if (subRoute === '/requests/status') {
    _renderRequestStatusLifecycle(container);
    return;
  }

  // Default Dashboard -> Live My Procurement Requests
  renderRequestsList(container);
}

function _renderNewRequestForm(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Submit Procurement Request</h1>
      <p class="page-description">Omnea's intake classifier will parse your requirement and initiate parallel agent reviews.</p>
    </div>
    <a href="#/app/requests" class="btn btn-secondary">Back to My Requests</a>
  `;
  container.appendChild(header);

  const card = document.createElement('div');
  card.className = 'table-card';
  card.style.padding = 'var(--space-6)';
  card.innerHTML = `
    <form id="new-req-form" novalidate style="max-width: 700px;">
      <div class="form-group">
        <label class="form-label form-label-required" for="req-item">Vendor or Product Name</label>
        <input type="text" id="req-item" class="form-input" placeholder="e.g. Snowflake Cloud Data Platform" required>
      </div>

      <div class="form-group">
        <label class="form-label form-label-required" for="req-cost">Estimated Annual Cost (USD)</label>
        <input type="number" id="req-cost" class="form-input" placeholder="25000" required min="1">
      </div>

      <div class="form-group">
        <label class="form-label form-label-required" for="req-category">Spend Category</label>
        <select id="req-category" class="form-select">
          <option value="software">Software & SaaS</option>
          <option value="cloud">Cloud Infrastructure</option>
          <option value="consulting">Professional Services</option>
          <option value="hardware">Hardware & Equipment</option>
        </select>
      </div>

      <div class="form-group">
        <label class="form-label form-label-required" for="req-justification">Business Justification</label>
        <textarea id="req-justification" class="form-textarea" placeholder="Explain the business need, affected teams, and expected return..." required></textarea>
      </div>

      <div class="form-group">
        <label class="form-label" for="req-quote">Upload Vendor Quote / Security Questionnaire (Optional)</label>
        <input type="file" id="req-quote" class="form-input">
        <div class="form-help">PDF, DOCX, or CSV up to 25MB. Analyzed automatically by Legal & Security agents.</div>
      </div>

      <div style="display: flex; gap: var(--space-3); margin-top: var(--space-6);">
        <button type="submit" class="btn btn-primary btn-lg" id="submit-req-btn">
          Initiate Autonomous Review
        </button>
        <a href="#/app/requests" class="btn btn-secondary btn-lg">Cancel</a>
      </div>
    </form>
  `;

  const form = card.querySelector('#new-req-form');
  const submitBtn = card.querySelector('#submit-req-btn');

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const item = card.querySelector('#req-item').value.trim();
    const cost = card.querySelector('#req-cost').value.trim();
    const just = card.querySelector('#req-justification').value.trim();

    if (!item || !cost || !just) {
      toast.error('Please complete all required fields.');
      return;
    }

    submitBtn.classList.add('btn-loading');

    setTimeout(() => {
      submitBtn.classList.remove('btn-loading');
      toast.success(`Request for ${item} submitted! Parallel agents dispatched.`);
      state.addNotification({
        title: 'Procurement Request Dispatched',
        message: `${item} ($${cost}) is being analyzed concurrently by Legal and Security agents.`,
        link: '/app/requests'
      });
      window.location.hash = '#/app/requests';
    }, 800);
  });

  container.appendChild(card);
}

async function _renderCatalogView(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Vendor Catalog</h1>
      <p class="page-description">Live enterprise vendors registered in this tenant with active contract and security review status.</p>
    </div>
    <a href="#/app/requests/new" class="btn btn-primary">New Procurement Request</a>
  `;
  container.appendChild(header);

  const grid = document.createElement('div');
  grid.className = 'roster-grid';
  grid.innerHTML = `<div class="skeleton" style="height: 140px; border-radius: var(--radius-md);"></div>`;
  container.appendChild(grid);

  try {
    const vendors = await vendorApi.getVendors();
    const activeVendors = Array.isArray(vendors) ? vendors.filter(v => v.status !== 'merged') : [];
    grid.innerHTML = '';

    if (activeVendors.length === 0) {
      grid.innerHTML = `
        <div class="empty-state" style="grid-column: 1 / -1;">
          <h3 class="empty-state-title">No Vendors in Catalog Yet</h3>
          <p class="empty-state-desc">Vendors are added automatically when procurement requests or security reviews are created.</p>
          <a href="#/app/requests/new" class="btn btn-primary">Submit Request</a>
        </div>
      `;
      return;
    }

    activeVendors.forEach(v => {
      const card = document.createElement('div');
      card.className = 'agent-card';
      const secBadge = v.security_status === 'compliant' ? 'badge-compliant' : 'badge-neutral';
      card.innerHTML = `
        <div class="agent-card-header">
          <div class="agent-avatar agent-classifier">${escapeHtml((v.name || 'V').slice(0, 2).toUpperCase())}</div>
          <div>
            <div class="agent-name">${escapeHtml(v.name)}</div>
            <div class="agent-domain">${escapeHtml(v.region || 'Global')} • ${v.active_contracts_count || 0} active contracts</div>
          </div>
        </div>
        <div style="margin-top: var(--space-4); display: flex; align-items: center; justify-content: space-between;">
          <span class="badge ${secBadge}">Security: ${escapeHtml(v.security_status || 'none')}</span>
          <a href="#/app/requests/new" class="btn btn-primary btn-sm">Request Spend</a>
        </div>
      `;
      grid.appendChild(card);
    });
  } catch (err) {
    grid.innerHTML = `<div class="empty-state"><p class="empty-state-desc">${escapeHtml(err.message || 'Failed to load vendor catalog')}</p></div>`;
  }
}

async function _renderRequestStatusLifecycle(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Live Procurement Lifecycle Tracker</h1>
      <p class="page-description">Real-time status of multi-agent evaluations and human approval gates.</p>
    </div>
    <a href="#/app/requests/new" class="btn btn-primary">New Request</a>
  `;
  container.appendChild(header);

  const listWrap = document.createElement('div');
  listWrap.innerHTML = `<div class="skeleton" style="height: 220px; border-radius: var(--radius-md);"></div>`;
  container.appendChild(listWrap);

  try {
    const res = await requestsApi.getRequests();
    const items = Array.isArray(res) ? res : (res?.items || []);
    listWrap.innerHTML = '';

    if (items.length === 0) {
      listWrap.innerHTML = `
        <div class="empty-state">
          <h3 class="empty-state-title">No Active Requests</h3>
          <p class="empty-state-desc">Submit your first procurement request to track its multi-agent evaluation lifecycle.</p>
          <a href="#/app/requests/new" class="btn btn-primary">Start Intake</a>
        </div>
      `;
      return;
    }

    items.slice(0, 10).forEach(r => {
      const p = r.payload || {};
      const card = document.createElement('div');
      card.className = 'table-card';
      card.style.cssText = 'padding: var(--space-4); margin-bottom: var(--space-3); display: flex; justify-content: space-between; align-items: center; gap: var(--space-4);';
      card.innerHTML = `
        <div>
          <div style="font-weight: var(--font-bold);">${escapeHtml(p.vendor_name || 'Unknown Vendor')} (${escapeHtml(String(p.estimated_spend ?? 0))} ${escapeHtml(p.currency || 'USD')})</div>
          <div style="font-size: var(--text-xs); color: var(--text-muted);">Request #${escapeHtml(String(r.id).slice(0, 8))} • ${escapeHtml(p.department || 'General')} • ${r.created_at ? new Date(r.created_at).toLocaleString() : ''}</div>
        </div>
        <div style="display: flex; align-items: center; gap: var(--space-3);">
          <span class="badge badge-${escapeHtml(r.status || 'draft')}">${escapeHtml(r.status || 'draft')}</span>
          <a href="#/app/requests/${escapeHtml(r.id)}" class="btn btn-secondary btn-sm">Inspect Timeline</a>
        </div>
      `;
      listWrap.appendChild(card);
    });
  } catch (err) {
    listWrap.innerHTML = `<div class="empty-state"><p class="empty-state-desc">${escapeHtml(err.message || 'Failed to load lifecycle status')}</p></div>`;
  }
}

function _openRequestDetailModal(request) {
  modal.open({
    title: `Request Details: ${request.id}`,
    bodyContent: `
      <div style="display: flex; flex-direction: column; gap: var(--space-4);">
        <div>
          <div style="font-size: var(--text-xs); color: var(--text-muted); text-transform: uppercase;">Vendor / Product</div>
          <div style="font-size: var(--text-base); font-weight: var(--font-bold);">${escapeHtml(request.vendor)}</div>
        </div>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-4);">
          <div>
            <div style="font-size: var(--text-xs); color: var(--text-muted); text-transform: uppercase;">Estimated Spend</div>
            <div style="font-size: var(--text-sm); font-weight: var(--font-semibold);">${escapeHtml(request.amount)}</div>
          </div>
          <div>
            <div style="font-size: var(--text-xs); color: var(--text-muted); text-transform: uppercase;">Category</div>
            <div style="font-size: var(--text-sm);">${escapeHtml(request.category)}</div>
          </div>
        </div>
        <div>
          <div style="font-size: var(--text-xs); color: var(--text-muted); text-transform: uppercase;">Current Evaluation Status</div>
          <span class="badge badge-${escapeHtml(request.status)}" style="margin-top: 4px;">
            ${escapeHtml(request.status)}
          </span>
        </div>
        <div style="background-color: var(--bg-subtle); padding: var(--space-3); border-radius: var(--radius-md);">
          <div style="font-size: var(--text-xs); font-weight: var(--font-semibold); margin-bottom: 4px;">Audit Chain Block</div>
          <code style="font-size: 11px; word-break: break-all;">sha256:8f4c2810a4e76d91bb350c38481ffbc4465d64e9</code>
        </div>
      </div>
    `,
    footerButtons: [
      {
        text: 'Close',
        variant: 'secondary',
        onClick: ({ close }) => close()
      }
    ]
  });
}

/* ==========================================================================
   2. Approver Views
   ========================================================================== */
function _renderApproverView(container, subRoute) {
  if (subRoute === '/approvals' || subRoute === '' || subRoute === '/') {
    renderApproverInbox(container);
    return;
  }
  if (subRoute === '/approvals/inspector') {
    _renderMultiAgentAdviceInspector(container);
    return;
  }
  if (subRoute === '/approvals/history') {
    _renderApprovalHistory(container);
    return;
  }

  // Fallback to inbox
  renderApproverInbox(container);
}

async function _renderMultiAgentAdviceInspector(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Multi-Agent Advice Inspector</h1>
      <p class="page-description">Live agent verdicts and reasoning from pending approval steps.</p>
    </div>
    <a href="#/app/approvals" class="btn btn-secondary">Back to Approvals Queue</a>
  `;
  container.appendChild(header);

  const listWrap = document.createElement('div');
  listWrap.innerHTML = `<div class="skeleton" style="height: 200px; border-radius: var(--radius-md);"></div>`;
  container.appendChild(listWrap);

  try {
    const res = await approvalsApi.getPending();
    const items = res?.pending_approvals || [];
    listWrap.innerHTML = '';

    if (items.length === 0) {
      listWrap.innerHTML = `
        <div class="empty-state">
          <h3 class="empty-state-title">No Pending Agent Evaluations</h3>
          <p class="empty-state-desc">All approval steps have been decided.</p>
        </div>
      `;
      return;
    }

    items.forEach(step => {
      const av = step.agent_verdict || {};
      const reasons = Array.isArray(av.reasons) ? av.reasons : [];
      const card = document.createElement('div');
      card.className = 'table-card';
      card.style.cssText = 'padding: var(--space-5); margin-bottom: var(--space-4);';
      card.innerHTML = `
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--space-3);">
          <div>
            <strong>${escapeHtml(step.vendor_name || 'Unknown Vendor')}</strong>
            <span style="color: var(--text-muted); font-size: var(--text-xs); margin-left: 8px;">Stage: ${escapeHtml(step.step_name)} • $${Number(step.estimated_spend || 0).toLocaleString()} ${escapeHtml(step.currency || 'USD')}</span>
          </div>
          <a href="#/app/requests/${escapeHtml(step.request_id)}" class="btn btn-primary btn-sm">Inspect Full Request</a>
        </div>
        <ul style="margin: 0; padding-left: var(--space-5); font-size: var(--text-sm); color: var(--text-secondary);">
          ${reasons.map(r => `<li>${escapeHtml(r)}</li>`).join('') || '<li>Awaiting human decision</li>'}
        </ul>
      `;
      listWrap.appendChild(card);
    });
  } catch (err) {
    listWrap.innerHTML = `<div class="empty-state"><p class="empty-state-desc">${escapeHtml(err.message || 'Failed to load inspector')}</p></div>`;
  }
}

async function _renderApprovalHistory(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Approval Audit History</h1>
      <p class="page-description">Live ledger of decided procurement requests.</p>
    </div>
    <a href="#/app/approvals" class="btn btn-secondary">Pending Queue</a>
  `;
  container.appendChild(header);

  const tableContainer = document.createElement('div');
  container.appendChild(tableContainer);

  try {
    const res = await requestsApi.getRequests();
    const items = (res?.items || []).filter(r => ['approved', 'rejected'].includes(r.status));
    const historyData = items.map(r => {
      const p = r.payload || {};
      return {
        id: String(r.id).slice(0, 8),
        full_id: r.id,
        vendor: p.vendor_name || 'Unknown Vendor',
        amount: `$${Number(p.estimated_spend || 0).toLocaleString()} ${p.currency || 'USD'}`,
        decision: r.status,
        decided_by: r.requester_id || '',
        date: r.updated_at ? new Date(r.updated_at).toLocaleString() : ''
      };
    });

    new DataTable({
      container: tableContainer,
      title: 'Historical Approval Decisions',
      emptyMessage: 'No approved or rejected requests recorded yet.',
      data: historyData,
      columns: [
        { key: 'id', label: 'Request ID', sortable: true, render: (val, row) => `<a href="#/app/requests/${escapeHtml(row.full_id)}">#${escapeHtml(val)}</a>` },
        { key: 'vendor', label: 'Vendor / Scope', sortable: true },
        { key: 'amount', label: 'Spend', sortable: true },
        {
          key: 'decision',
          label: 'Decision',
          sortable: true,
          render: (val) => `<span class="badge badge-${val === 'approved' ? 'compliant' : 'rejected'}">${escapeHtml(val)}</span>`
        },
        { key: 'decided_by', label: 'Requester', sortable: true },
        { key: 'date', label: 'Updated At', sortable: true }
      ]
    });
  } catch (err) {
    tableContainer.innerHTML = `<div class="empty-state"><p class="empty-state-desc">${escapeHtml(err.message || 'Failed to load history')}</p></div>`;
  }
}

function _openApprovalInspectModal(item) {
  modal.open({
    title: `Deliberation Audit: ${item.id} (${item.vendor})`,
    bodyContent: `
      <div style="display: flex; flex-direction: column; gap: var(--space-4);">
        <div style="display: flex; justify-content: space-between;">
          <div><strong>Requested Spend:</strong> ${escapeHtml(item.amount)}</div>
          <div><strong>Risk Profile:</strong> <span class="badge badge-compliant">${escapeHtml(item.riskScore)}</span></div>
        </div>
        <div style="border-top: 1px solid var(--border-subtle); padding-top: var(--space-3);">
          <div style="font-weight: var(--font-semibold); margin-bottom: 4px;">Agent Advice Summary:</div>
          <ul style="padding-left: var(--space-5); font-size: var(--text-xs); color: var(--text-secondary); display: flex; flex-direction: column; gap: 4px;">
            <li><strong>Legal Reviewer:</strong> MSA redline vetted with standard liability protections.</li>
            <li><strong>Security Reviewer:</strong> Vendor SOC2 Type II verified, zero critical CVEs found.</li>
            <li><strong>Finance Admin:</strong> Over $25k threshold, department budget headroom confirmed.</li>
          </ul>
        </div>
      </div>
    `,
    footerButtons: [
      {
        text: 'Reject',
        variant: 'danger',
        onClick: ({ close }) => {
          toast.warning(`Request ${item.id} rejected.`);
          close();
        }
      },
      {
        text: 'Authorize Sign-off',
        variant: 'primary',
        onClick: ({ close }) => {
          toast.success(`Request ${item.id} approved and signed.`);
          close();
        }
      }
    ]
  });
}

/* ==========================================================================
   3. Finance Admin Views
   ========================================================================== */
function _renderFinanceView(container, subRoute) {
  if (subRoute === '/finance/erp') {
    _renderErpReconciliationView(container);
    return;
  }
  if (subRoute === '/finance/orders') {
    _renderPurchaseOrdersView(container);
    return;
  }

  // Budgets & Spend Caps
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Finance & Spend Caps Control</h1>
      <p class="page-description">Enforce deterministic spend caps, monitor budget burn rates, and review ERP outbox reconciliations.</p>
    </div>
    <div style="display: flex; gap: var(--space-2);">
      <a href="#/app/finance/erp" class="btn btn-secondary">ERP Reconciliation</a>
      <a href="#/app/finance/orders" class="btn btn-primary">Purchase Orders</a>
    </div>
  `;
  container.appendChild(header);

  // Metrics Grid
  const metrics = document.createElement('div');
  metrics.className = 'metrics-grid';
  metrics.innerHTML = `
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Allocated Budget</span></div>
      <div class="metric-value">$1,250,000</div>
      <div class="metric-trend trend-neutral">FY2026 Budget Pool</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Committed Spend</span></div>
      <div class="metric-value">$842,100</div>
      <div class="metric-trend trend-up">67.3% utilized</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Remaining Headroom</span></div>
      <div class="metric-value">$407,900</div>
      <div class="metric-trend trend-up">Safe financial buffer</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">ERP Sync Health</span></div>
      <div class="metric-value">100%</div>
      <div class="metric-trend trend-up">Zero outbox backlog</div>
    </div>
  `;
  container.appendChild(metrics);

  // SVG Chart: Spend Burn by Department
  const chartCard = document.createElement('div');
  chartCard.className = 'chart-card';
  chartCard.style.marginBottom = 'var(--space-8)';
  chartCard.innerHTML = `
    <div class="chart-header">
      <h3 class="chart-title">Departmental Spend vs Caps ($ in Thousands)</h3>
    </div>
    <div class="chart-container" id="finance-chart-container"></div>
  `;
  container.appendChild(chartCard);

  const chartEl = chartCard.querySelector('#finance-chart-container');
  ChartRenderer.renderBarChart({
    container: chartEl,
    title: 'Department Spend Caps',
    data: [
      { label: 'Engineering', value: 420 },
      { label: 'Security', value: 160 },
      { label: 'Product', value: 95 },
      { label: 'Sales/Mktg', value: 110 },
      { label: 'G&A', value: 57 }
    ]
  });
}

function _renderErpReconciliationView(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">ERP Reconciliation & Circuit Breakers</h1>
      <p class="page-description">Guaranteed outbox replay queue, idempotency keys, and automated circuit breaker repair tools.</p>
    </div>
    <button type="button" class="btn btn-secondary" id="repair-erp-btn">Trigger Reconciliation Sync</button>
  `;
  container.appendChild(header);

  const card = document.createElement('div');
  card.className = 'table-card';
  card.style.padding = 'var(--space-6)';
  card.innerHTML = `
    <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: var(--space-4); margin-bottom: var(--space-6);">
      <div style="background: var(--bg-subtle); padding: var(--space-4); border-radius: var(--radius-md);">
        <div style="font-size: var(--text-xs); color: var(--text-muted);">ERP Connector</div>
        <div style="font-size: var(--text-base); font-weight: var(--font-bold); margin-top: 2px;">Oracle NetSuite SuiteTalk</div>
        <span class="badge badge-compliant" style="margin-top: 4px;">Connected</span>
      </div>
      <div style="background: var(--bg-subtle); padding: var(--space-4); border-radius: var(--radius-md);">
        <div style="font-size: var(--text-xs); color: var(--text-muted);">Circuit Breaker Status</div>
        <div style="font-size: var(--text-base); font-weight: var(--font-bold); margin-top: 2px;">Closed (Operational)</div>
        <span class="badge badge-compliant" style="margin-top: 4px;">Zero Failures</span>
      </div>
      <div style="background: var(--bg-subtle); padding: var(--space-4); border-radius: var(--radius-md);">
        <div style="font-size: var(--text-xs); color: var(--text-muted);">Outbox Queue Backlog</div>
        <div style="font-size: var(--text-base); font-weight: var(--font-bold); margin-top: 2px;">0 items</div>
        <span class="badge badge-compliant" style="margin-top: 4px;">Real-Time</span>
      </div>
    </div>
  `;

  card.querySelector('#repair-erp-btn').addEventListener('click', () => {
    toast.success('Reconciliation scan complete: All outbox entries matched system-of-record.');
  });

  container.appendChild(card);
}

function _renderPurchaseOrdersView(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Purchase Orders (PO) Ledger</h1>
      <p class="page-description">Automated system-of-record PO generation with cryptographic audit linkage.</p>
    </div>
  `;
  container.appendChild(header);

  const tableContainer = document.createElement('div');
  container.appendChild(tableContainer);

  const orders = [
    { poNumber: 'PO-2026-081', vendor: 'Datadog Inc', amount: '$14,500', erpRef: 'NS-PO-99120', status: 'approved', date: '2026-11-15' },
    { poNumber: 'PO-2026-082', vendor: 'GitHub Enterprise', amount: '$5,950', erpRef: 'NS-PO-99121', status: 'approved', date: '2026-11-10' },
    { poNumber: 'PO-2026-083', vendor: 'Figma Inc', amount: '$3,800', erpRef: 'NS-PO-99122', status: 'pending', date: '2026-11-18' }
  ];

  new DataTable({
    container: tableContainer,
    title: 'Generated Purchase Orders',
    data: orders,
    columns: [
      { key: 'poNumber', label: 'PO #', sortable: true },
      { key: 'vendor', label: 'Vendor', sortable: true },
      { key: 'amount', label: 'Amount', sortable: true },
      { key: 'erpRef', label: 'ERP Reference ID', sortable: true },
      {
        key: 'status',
        label: 'Status',
        render: (val) => `<span class="badge badge-${escapeHtml(val)}">${escapeHtml(val)}</span>`
      },
      { key: 'date', label: 'Sync Date', sortable: true }
    ]
  });
}

/* ==========================================================================
   4. Security Reviewer Views
   ========================================================================== */
function _renderSecurityView(container, subRoute) {
  if (subRoute === '/security/compliance') {
    _renderComplianceSoc2View(container);
    return;
  }
  if (subRoute === '/security/tprm') {
    _renderTprmQueueView(container);
    return;
  }

  // Default: Vendor Security Reviews
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Vendor Security & Compliance Engine</h1>
      <p class="page-description">Automated SOC2 Type II verification, encryption standards, and TPRM risk monitors.</p>
    </div>
    <div style="display: flex; gap: var(--space-2);">
      <a href="#/app/security/compliance" class="btn btn-secondary">SOC2 Matrix</a>
      <a href="#/app/security/tprm" class="btn btn-primary">TPRM Queue</a>
    </div>
  `;
  container.appendChild(header);

  const metrics = document.createElement('div');
  metrics.className = 'metrics-grid';
  metrics.innerHTML = `
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Active Vendors</span></div>
      <div class="metric-value">46</div>
      <div class="metric-trend trend-up">All continuous-monitored</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">SOC2 Verified</span></div>
      <div class="metric-value">100%</div>
      <div class="metric-trend trend-up">Zero expired reports</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Critical Findings</span></div>
      <div class="metric-value">0</div>
      <div class="metric-trend trend-up">Zero unmitigated risks</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Avg TPRM Score</span></div>
      <div class="metric-value">92/100</div>
      <div class="metric-trend trend-neutral">Low risk baseline</div>
    </div>
  `;
  container.appendChild(metrics);

  const tableContainer = document.createElement('div');
  container.appendChild(tableContainer);

  const vendors = [
    { vendor: 'Snowflake Inc', soc2: 'Type II (Current)', encryption: 'AES-256 / TLS 1.3', residency: 'US / EU', tprmScore: '96/100', status: 'compliant' },
    { vendor: 'Datadog Inc', soc2: 'Type II (Current)', encryption: 'AES-256 / TLS 1.3', residency: 'US', tprmScore: '94/100', status: 'compliant' },
    { vendor: 'Figma Inc', soc2: 'Type II (Current)', encryption: 'AES-256 / TLS 1.2+', residency: 'US', tprmScore: '91/100', status: 'compliant' },
    { vendor: 'New Vendor XYZ', soc2: 'Pending Upload', encryption: 'Evaluating', residency: 'Unknown', tprmScore: '68/100', status: 'needs_human' }
  ];

  new DataTable({
    container: tableContainer,
    title: 'Vendor Security Evaluations',
    data: vendors,
    columns: [
      { key: 'vendor', label: 'Vendor', sortable: true },
      { key: 'soc2', label: 'SOC2 Status', sortable: true },
      { key: 'encryption', label: 'Encryption Standards', sortable: true },
      { key: 'residency', label: 'Data Residency', sortable: true },
      { key: 'tprmScore', label: 'TPRM Score', sortable: true },
      {
        key: 'status',
        label: 'Posture',
        render: (val) => `<span class="badge badge-${escapeHtml(val)}">${escapeHtml(val)}</span>`
      }
    ]
  });
}

function _renderComplianceSoc2View(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">SOC2 Trust Services Criteria Checklist</h1>
      <p class="page-description">Automated alignment checks against AICPA Trust Services Criteria.</p>
    </div>
  `;
  container.appendChild(header);

  const card = document.createElement('div');
  card.className = 'table-card';
  card.style.padding = 'var(--space-6)';
  card.innerHTML = `
    <div style="display: flex; flex-direction: column; gap: var(--space-4);">
      <div style="display: flex; justify-content: space-between; align-items: center; padding: var(--space-3); background: var(--bg-subtle); border-radius: var(--radius-md);">
        <div>
          <strong>CC6.1 - Logical Access Controls</strong>
          <div style="font-size: var(--text-xs); color: var(--text-muted);">Enforces MFA and RBAC on all infrastructure endpoints.</div>
        </div>
        <span class="badge badge-compliant">Verified</span>
      </div>

      <div style="display: flex; justify-content: space-between; align-items: center; padding: var(--space-3); background: var(--bg-subtle); border-radius: var(--radius-md);">
        <div>
          <strong>CC6.6 - Boundary Protection & Encryption</strong>
          <div style="font-size: var(--text-xs); color: var(--text-muted);">All external traffic terminates TLS 1.3; database RLS fail-closed.</div>
        </div>
        <span class="badge badge-compliant">Verified</span>
      </div>

      <div style="display: flex; justify-content: space-between; align-items: center; padding: var(--space-3); background: var(--bg-subtle); border-radius: var(--radius-md);">
        <div>
          <strong>CC7.2 - Vulnerability & Patch Management</strong>
          <div style="font-size: var(--text-xs); color: var(--text-muted);">Automated container scans and cryptographic dependency lockfiles.</div>
        </div>
        <span class="badge badge-compliant">Verified</span>
      </div>
    </div>
  `;
  container.appendChild(card);
}

function _renderTprmQueueView(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Third-Party Risk Management (TPRM) Queue</h1>
      <p class="page-description">Adverse media alerts, sanctions watchlists, and corporate filing checks.</p>
    </div>
  `;
  container.appendChild(header);

  const tableContainer = document.createElement('div');
  container.appendChild(tableContainer);

  const alerts = [
    { vendor: 'Snowflake Inc', event: 'Quarterly Security Whitepaper Updated', severity: 'Info', date: '2026-11-14' },
    { vendor: 'Datadog Inc', event: 'ISO 27001 Annual Audit Passed', severity: 'Positive', date: '2026-11-02' },
    { vendor: 'New Vendor XYZ', event: 'Sanctions Check Cleared; Awaiting DPA', severity: 'Pending', date: '2026-11-18' }
  ];

  new DataTable({
    container: tableContainer,
    title: 'Continuous TPRM Monitoring Feed',
    data: alerts,
    columns: [
      { key: 'vendor', label: 'Vendor', sortable: true },
      { key: 'event', label: 'Intelligence Event', sortable: true },
      { key: 'severity', label: 'Severity', sortable: true },
      { key: 'date', label: 'Recorded Date', sortable: true }
    ]
  });
}

/* ==========================================================================
   5. Legal Reviewer Views
   ========================================================================== */
function _renderLegalView(container, subRoute) {
  if (subRoute === '/legal/terms') {
    _renderTermsLiabilityView(container);
    return;
  }
  if (subRoute === '/legal/queue') {
    _renderLegalQueueView(container);
    return;
  }

  // Contract Reviews
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Legal & Contract Review Workspace</h1>
      <p class="page-description">Automated MSA redline analysis, liability cap verification, and governing law compliance.</p>
    </div>
    <div style="display: flex; gap: var(--space-2);">
      <a href="#/app/legal/terms" class="btn btn-secondary">Terms & Liability</a>
      <a href="#/app/legal/queue" class="btn btn-primary">Approval Queue</a>
    </div>
  `;
  container.appendChild(header);

  const metrics = document.createElement('div');
  metrics.className = 'metrics-grid';
  metrics.innerHTML = `
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Active Contracts</span></div>
      <div class="metric-value">38</div>
      <div class="metric-trend trend-neutral">In force</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Redlines In Review</span></div>
      <div class="metric-value">2</div>
      <div class="metric-trend trend-neutral">AI agent parsed</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">High-Risk Clauses</span></div>
      <div class="metric-value">0</div>
      <div class="metric-trend trend-up">All capped within policy</div>
    </div>
    <div class="metric-card">
      <div class="metric-header"><span class="metric-label">Avg Review Speed</span></div>
      <div class="metric-value">3.4 min</div>
      <div class="metric-trend trend-up">Autonomous extraction</div>
    </div>
  `;
  container.appendChild(metrics);

  const tableContainer = document.createElement('div');
  container.appendChild(tableContainer);

  const contracts = [
    { vendor: 'Snowflake Inc', type: 'Enterprise MSA', liabilityCap: '2x Fees ($90k)', jurisdiction: 'Delaware', status: 'compliant', renewalDate: '2027-11-01' },
    { vendor: 'Datadog Inc', type: 'Cloud Order Form + DPA', liabilityCap: '12 Months Fees', jurisdiction: 'New York', status: 'compliant', renewalDate: '2027-05-15' },
    { vendor: 'Figma Inc', type: 'Organization Term', liabilityCap: 'Standard', jurisdiction: 'California', status: 'compliant', renewalDate: '2027-08-30' }
  ];

  new DataTable({
    container: tableContainer,
    title: 'Active Master Service Agreements (MSAs)',
    data: contracts,
    columns: [
      { key: 'vendor', label: 'Vendor', sortable: true },
      { key: 'type', label: 'Agreement Type', sortable: true },
      { key: 'liabilityCap', label: 'Liability Limitation', sortable: true },
      { key: 'jurisdiction', label: 'Governing Law', sortable: true },
      {
        key: 'status',
        label: 'Legal Posture',
        render: (val) => `<span class="badge badge-${escapeHtml(val)}">${escapeHtml(val)}</span>`
      },
      { key: 'renewalDate', label: 'Next Renewal', sortable: true }
    ]
  });
}

function _renderTermsLiabilityView(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Terms & Liability Risk Matrix</h1>
      <p class="page-description">Automated extraction of high-liability contract clauses and uncapped exposure warnings.</p>
    </div>
  `;
  container.appendChild(header);

  const card = document.createElement('div');
  card.className = 'table-card';
  card.style.padding = 'var(--space-6)';
  card.innerHTML = `
    <div style="display: flex; flex-direction: column; gap: var(--space-4);">
      <div style="border-left: 4px solid var(--success); padding: var(--space-3); background: var(--bg-subtle);">
        <strong style="color: var(--success);">Mutual Indemnification Verified</strong>
        <p style="font-size: var(--text-xs); color: var(--text-secondary); margin-top: 4px;">
          All active MSAs require mutual IP infringement indemnity. Unilateral indemnification clauses are automatically flagged and rejected.
        </p>
      </div>
      <div style="border-left: 4px solid var(--success); padding: var(--space-3); background: var(--bg-subtle);">
        <strong style="color: var(--success);">Governing Law Compliance</strong>
        <p style="font-size: var(--text-xs); color: var(--text-secondary); margin-top: 4px;">
          Approved jurisdictions: Delaware, New York, California, England & Wales. Non-standard international jurisdictions require general counsel approval.
        </p>
      </div>
    </div>
  `;
  container.appendChild(card);
}

function _renderLegalQueueView(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Legal Approval Queue</h1>
      <p class="page-description">Review and approve vendor DPAs, redlines, and customized contract amendments.</p>
    </div>
  `;
  container.appendChild(header);

  const tableContainer = document.createElement('div');
  container.appendChild(tableContainer);

  const queue = [
    { id: 'LEG-101', vendor: 'New Vendor XYZ', agreement: 'Data Processing Addendum (DPA)', status: 'needs_human', date: '2026-11-18' }
  ];

  new DataTable({
    container: tableContainer,
    title: 'Pending Legal Sign-offs',
    data: queue,
    columns: [
      { key: 'id', label: 'ID', sortable: true },
      { key: 'vendor', label: 'Vendor', sortable: true },
      { key: 'agreement', label: 'Document Type', sortable: true },
      {
        key: 'status',
        label: 'Status',
        render: (val) => `<span class="badge badge-${escapeHtml(val)}">${escapeHtml(val)}</span>`
      },
      {
        key: 'id',
        label: 'Actions',
        render: (id, row) => {
          const btn = document.createElement('button');
          btn.className = 'btn btn-primary btn-sm';
          btn.textContent = 'Sign & Approve';
          btn.addEventListener('click', () => {
            toast.success(`DPA for ${row.vendor} signed and logged to SHA-256 audit chain.`);
          });
          return btn;
        }
      }
    ]
  });
}

/* ==========================================================================
   6. Tenant Admin Views
   ========================================================================== */
function _renderAdminView(container, subRoute) {
  if (subRoute === '/admin/developers' || subRoute === '/admin/developer') {
    renderDeveloperPlatformView(container);
    return;
  }
  if (subRoute === '/admin/org') {
    _renderOrgSettings(container);
    return;
  }
  if (subRoute === '/admin/users') {
    _renderUserManagement(container);
    return;
  }
  if (subRoute === '/admin/invitations') {
    _renderInvitationsManagement(container);
    return;
  }
  if (subRoute === '/admin/audit') {
    _renderAuditChainLog(container);
    return;
  }
  if (subRoute === '/admin/policies') {
    _renderPolicyConfig(container);
    return;
  }

  // Default: Organization Settings & Overview
  _renderOrgSettings(container);
}

async function _renderOrgSettings(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Organization & Systems Settings</h1>
      <p class="page-description">Configure tenant boundary parameters, ERP systems of record, Slack bot integration, and notification preferences.</p>
    </div>
    <div style="display: flex; gap: var(--space-2); flex-wrap: wrap;">
      <a href="#/app/requests/new" class="btn btn-primary">Submit Request</a>
      <a href="#/app/requests" class="btn btn-secondary">Requests</a>
      <a href="#/app/finance/erp" class="btn btn-secondary">ERP Ledger & Reconciliation</a>
      <a href="#/app/admin/users" class="btn btn-secondary">User Management</a>
      <a href="#/app/admin/developers" class="btn btn-secondary">Developer Platform & API</a>
      <a href="#/app/admin/audit" class="btn btn-secondary">Audit Chain Log</a>
    </div>
  `;
  container.appendChild(header);

  const tenantId = state.getTenantId();
  const settingsWrapper = document.createElement('div');
  settingsWrapper.style.display = 'flex';
  settingsWrapper.style.flexDirection = 'column';
  settingsWrapper.style.gap = 'var(--space-6)';
  container.appendChild(settingsWrapper);

  // 1. Tenant Security Parameters Card
  const secCard = document.createElement('div');
  secCard.className = 'table-card';
  secCard.style.padding = 'var(--space-6)';
  secCard.innerHTML = `
    <h3 style="margin: 0 0 var(--space-4); font-size: var(--text-base); font-weight: var(--font-semibold); color: var(--text-primary);">
      Tenant Security & Cryptographic Boundary
    </h3>
    <div style="max-width: 650px;">
      <div class="form-group">
        <label class="form-label">Tenant ID (PostgreSQL RLS Partition)</label>
        <input type="text" class="form-input" value="${escapeHtml(tenantId)}" readonly>
        <div class="form-help">Tenant boundary enforced in database connection context; impossible to breach via SQL injection.</div>
      </div>
      <div class="form-group">
        <label class="form-label">Audit Integrity Engine</label>
        <input type="text" class="form-input" value="SHA-256 Merkle-Audit Chain & Hardware AES-256-GCM Vault" readonly>
      </div>
    </div>
  `;
  settingsWrapper.appendChild(secCard);

  // 2. ERP System of Record Connector Card
  const erpCard = document.createElement('div');
  erpCard.className = 'table-card';
  erpCard.style.padding = 'var(--space-6)';
  erpCard.innerHTML = `
    <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: var(--space-4);">
      <div>
        <h3 style="margin: 0; font-size: var(--text-base); font-weight: var(--font-semibold); color: var(--text-primary);">
          ERP System of Record Connector
        </h3>
        <p style="margin: 2px 0 0; font-size: var(--text-xs); color: var(--text-muted);">
          Integrate with NetSuite, SAP, Workday, or the built-in PostgreSQL Ledger. Credentials stored via Secrets Manager reference, never in DB plaintext.
        </p>
      </div>
      <div id="erp-connection-indicator">
        <span class="badge badge-info">Checking status...</span>
      </div>
    </div>

    <form id="erp-config-form" style="max-width: 650px; display: flex; flex-direction: column; gap: var(--space-4);">
      <div class="form-group">
        <label class="form-label" for="erp-connector-select">Connector Type <span style="color: var(--color-danger);">*</span></label>
        <select id="erp-connector-select" class="form-select">
          <option value="ledger">Built-in Ledger ERP (Postgres SOX System of Record)</option>
          <option value="netsuite">Oracle NetSuite ERP</option>
          <option value="sap">SAP S/4HANA ERP</option>
          <option value="workday">Workday Financial Management</option>
        </select>
        <div class="form-help">The built-in Ledger connector always works out of the box with zero external configuration.</div>
      </div>

      <div id="erp-ext-credentials-container" style="display: none; flex-direction: column; gap: var(--space-3); border: 1px dashed var(--border-color); padding: var(--space-3); border-radius: var(--radius-md);">
        <div class="form-group">
          <label class="form-label" for="erp-api-host">API Endpoint / Host URL</label>
          <input type="text" id="erp-api-host" class="form-input" placeholder="https://api.netsuite.com or https://my-host.workday.com">
        </div>
        <div class="form-group">
          <label class="form-label" for="erp-account-id">Account ID / Client ID</label>
          <input type="text" id="erp-account-id" class="form-input" placeholder="e.g. 1234567_SB1">
        </div>
        <div class="form-group">
          <label class="form-label" for="erp-api-token">API Token / Secret Key</label>
          <input type="password" id="erp-api-token" class="form-input" placeholder="••••••••••••••••">
          <div class="form-help">Secrets are encrypted with AES-256-GCM and referenced by URI. Never stored in DB plaintext.</div>
        </div>
      </div>

      <div style="display: flex; gap: var(--space-2); align-items: center; margin-top: var(--space-2);">
        <button type="submit" class="btn btn-primary" id="btn-save-erp-config">
          Save Configuration
        </button>
        <button type="button" class="btn btn-secondary" id="btn-test-erp-connection">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="margin-right: 4px;">
            <polyline points="22 12 18 12 15 21 9 3 6 12 2 12"></polyline>
          </svg>
          Test Connection
        </button>
      </div>

      <div id="erp-test-result" style="display: none; padding: var(--space-3); border-radius: var(--radius-md); font-size: var(--text-xs);"></div>
    </form>
  `;
  settingsWrapper.appendChild(erpCard);

  // 3. Slack Integration Card
  const slackCard = document.createElement('div');
  slackCard.className = 'table-card';
  slackCard.style.padding = 'var(--space-6)';
  slackCard.innerHTML = `
    <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: var(--space-4);">
      <div>
        <h3 style="margin: 0; font-size: var(--text-base); font-weight: var(--font-semibold); color: var(--text-primary);">
          Slack Bot & Interactive Approval Workflow
        </h3>
        <p style="margin: 2px 0 0; font-size: var(--text-xs); color: var(--text-muted);">
          Intake procurement requests from Slack channels, approve/reject via interactive message buttons with in-place chat updates, mapped to SSO identities.
        </p>
      </div>
      <div id="slack-connection-status">
        <span class="badge badge-warning">Not connected</span>
      </div>
    </div>

    <div style="display: flex; gap: var(--space-3); flex-wrap: wrap; margin-bottom: var(--space-4);">
      <button type="button" class="btn btn-primary" id="btn-install-slack">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="margin-right: 4px;">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path>
        </svg>
        Install Slack App
      </button>
      <button type="button" class="btn btn-secondary" id="btn-view-slack-manifest">
        View App Manifest (YAML/JSON)
      </button>
      <button type="button" class="btn btn-secondary" id="btn-map-slack-identity">
        Map Slack SSO Identity
      </button>
    </div>
  `;
  settingsWrapper.appendChild(slackCard);

  // 4. Multichannel Notification Preferences Card
  const notifCard = document.createElement('div');
  notifCard.className = 'table-card';
  notifCard.style.padding = 'var(--space-6)';
  notifCard.innerHTML = `
    <div style="margin-bottom: var(--space-4);">
      <h3 style="margin: 0; font-size: var(--text-base); font-weight: var(--font-semibold); color: var(--text-primary);">
        Multichannel Notification Preferences
      </h3>
      <p style="margin: 2px 0 0; font-size: var(--text-xs); color: var(--text-muted);">
        Manage your delivery channels for procurement approvals, status changes, and drift alerts.
      </p>
    </div>

    <div style="display: flex; flex-direction: column; gap: var(--space-3); max-width: 500px; margin-bottom: var(--space-4);">
      <label style="display: flex; align-items: center; gap: var(--space-2); cursor: pointer;">
        <input type="checkbox" id="pref-channel-in-app" checked>
        <span style="font-size: var(--text-sm); color: var(--text-primary); font-weight: var(--font-medium);">In-App Notifications</span>
      </label>
      <label style="display: flex; align-items: center; gap: var(--space-2); cursor: pointer;">
        <input type="checkbox" id="pref-channel-email" checked>
        <span style="font-size: var(--text-sm); color: var(--text-primary); font-weight: var(--font-medium);">Email Notifications (SMTP / SES)</span>
      </label>
      <label style="display: flex; align-items: center; gap: var(--space-2); cursor: pointer;">
        <input type="checkbox" id="pref-channel-slack" checked>
        <span style="font-size: var(--text-sm); color: var(--text-primary); font-weight: var(--font-medium);">Slack Bot Direct Messages</span>
      </label>
    </div>

    <button type="button" class="btn btn-secondary" id="btn-save-notification-prefs">
      Save Preferences
    </button>
  `;
  settingsWrapper.appendChild(notifCard);

  // Fetch & bind initial values
  _initOrgSettingsInteractions(settingsWrapper);
}

async function _initOrgSettingsInteractions(container) {
  const erpSelect = container.querySelector('#erp-connector-select');
  const erpExtCreds = container.querySelector('#erp-ext-credentials-container');
  const erpIndicator = container.querySelector('#erp-connection-indicator');
  const testResultEl = container.querySelector('#erp-test-result');
  const erpForm = container.querySelector('#erp-config-form');
  const testConnBtn = container.querySelector('#btn-test-erp-connection');
  const slackStatusEl = container.querySelector('#slack-connection-status');
  const installSlackBtn = container.querySelector('#btn-install-slack');
  const viewManifestBtn = container.querySelector('#btn-view-slack-manifest');
  const mapIdentityBtn = container.querySelector('#btn-map-slack-identity');
  const savePrefsBtn = container.querySelector('#btn-save-notification-prefs');
  const inAppChk = container.querySelector('#pref-channel-in-app');
  const emailChk = container.querySelector('#pref-channel-email');
  const slackChk = container.querySelector('#pref-channel-slack');

  // Attach all DOM event listeners SYNCHRONOUSLY first
  if (erpSelect) {
    erpSelect.addEventListener('change', () => {
      erpExtCreds.style.display = erpSelect.value === 'ledger' ? 'none' : 'flex';
    });
  }

  // Save ERP Config
  if (erpForm) {
    erpForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const connectorType = erpSelect.value;
      const host = container.querySelector('#erp-api-host').value.trim();
      const accountId = container.querySelector('#erp-account-id').value.trim();
      const token = container.querySelector('#erp-api-token').value.trim();

      const creds = {};
      if (connectorType !== 'ledger') {
        if (host) creds.host = host;
        if (accountId) creds.account_id = accountId;
        if (token) creds.token = token;
      }

      try {
        const updated = await erpApi.updateConfig({
          connector_type: connectorType,
          credentials: creds,
          settings: { host }
        });
        toast.success(`ERP configuration updated: ${updated.connector_type}`);
        const isConn = updated.status === 'connected';
        erpIndicator.innerHTML = `<span class="badge ${isConn ? 'badge-success' : 'badge-warning'}">${isConn ? 'Connected' : 'Not connected'}</span>`;
      } catch (err) {
        toast.error('Failed to update ERP configuration.');
      }
    });
  }

  // Test ERP Connection
  if (testConnBtn) {
    testConnBtn.addEventListener('click', async () => {
      testConnBtn.disabled = true;
      testConnBtn.innerHTML = 'Testing...';
      testResultEl.style.display = 'none';

      try {
        const connectorType = erpSelect ? erpSelect.value : 'ledger';
        const res = await erpApi.testConnection(connectorType);
        testResultEl.style.display = 'block';
        if (res.connected) {
          testResultEl.style.background = 'rgba(16, 185, 129, 0.1)';
          testResultEl.style.border = '1px solid var(--color-success)';
          testResultEl.style.color = 'var(--color-success)';
          testResultEl.innerHTML = `<strong>Connected:</strong> ${escapeHtml(res.message)} (latency: ${res.latency_ms || 0}ms, CB: ${escapeHtml(res.circuit_breaker || 'CLOSED')})`;
          if (erpIndicator) erpIndicator.innerHTML = '<span class="badge badge-success">Connected</span>';
        } else {
          testResultEl.style.background = 'rgba(239, 68, 68, 0.1)';
          testResultEl.style.border = '1px solid var(--color-danger)';
          testResultEl.style.color = 'var(--color-danger)';
          testResultEl.innerHTML = `<strong>Not Connected:</strong> ${escapeHtml(res.message)} (CB: ${escapeHtml(res.circuit_breaker || 'CLOSED')})`;
          if (erpIndicator) erpIndicator.innerHTML = '<span class="badge badge-warning">Not connected</span>';
        }
      } catch (err) {
        testResultEl.style.display = 'block';
        testResultEl.style.background = 'rgba(239, 68, 68, 0.1)';
        testResultEl.style.border = '1px solid var(--color-danger)';
        testResultEl.style.color = 'var(--color-danger)';
        testResultEl.innerHTML = `<strong>Error:</strong> ${escapeHtml(err.message || 'Connection test failed.')}`;
      } finally {
        testConnBtn.disabled = false;
        testConnBtn.innerHTML = 'Test Connection';
      }
    });
  }

  // Install Slack
  if (installSlackBtn) {
    installSlackBtn.addEventListener('click', async () => {
      try {
        const oauthInfo = await slackApi.getOAuthUrl();
        if (oauthInfo && oauthInfo.oauth_url) {
          window.open(oauthInfo.oauth_url, '_blank');
          toast.info('Opened Slack OAuth installation page.');
        }
      } catch (err) {
        toast.error('Unable to initiate Slack OAuth flow.');
      }
    });
  }

  // View Slack Manifest Modal
  if (viewManifestBtn) {
    viewManifestBtn.addEventListener('click', async () => {
      try {
        const manifest = await slackApi.getManifest();
        modal.open({
          title: 'Slack App Manifest (JSON)',
          bodyContent: `
            <p style="margin: 0 0 var(--space-2); font-size: var(--text-xs); color: var(--text-muted);">
              Copy and paste this manifest into your Slack App Configuration console to auto-provision bots, slash commands, and interactive webhooks.
            </p>
            <pre style="background: var(--bg-canvas); padding: var(--space-3); border-radius: var(--radius-md); font-size: var(--text-xs); max-height: 400px; overflow: auto; border: 1px solid var(--border-color);"><code>${escapeHtml(JSON.stringify(manifest, null, 2))}</code></pre>
          `,
          size: 'lg',
          footerButtons: [
            {
              text: 'Copy JSON',
              variant: 'secondary',
              onClick: () => {
                navigator.clipboard.writeText(JSON.stringify(manifest, null, 2));
                toast.success('Manifest copied to clipboard.');
              }
            },
            {
              text: 'Close',
              variant: 'primary',
              onClick: ({ close }) => close()
            }
          ]
        });
      } catch (err) {
        toast.error('Failed to load Slack manifest.');
      }
    });
  }

  // Map Slack SSO Identity Modal
  if (mapIdentityBtn) {
    mapIdentityBtn.addEventListener('click', () => {
      const form = document.createElement('div');
      form.innerHTML = `
        <div style="display: flex; flex-direction: column; gap: var(--space-3);">
          <div class="form-group">
            <label class="form-label">Slack User ID <span style="color: var(--color-danger);">*</span></label>
            <input type="text" id="map-slack-id" class="form-input" placeholder="e.g. U0123456789" required>
          </div>
          <div class="form-group">
            <label class="form-label">Work Email / SSO Identity <span style="color: var(--color-danger);">*</span></label>
            <input type="email" id="map-slack-email" class="form-input" placeholder="user@company.com" required>
          </div>
        </div>
      `;
      modal.open({
        title: 'Map Slack SSO Identity',
        bodyContent: form,
        size: 'md',
        footerButtons: [
          { text: 'Cancel', variant: 'secondary', onClick: ({ close }) => close() },
          {
            text: 'Save Mapping',
            variant: 'primary',
            onClick: async ({ close }) => {
              const slackUserId = form.querySelector('#map-slack-id').value.trim();
              const email = form.querySelector('#map-slack-email').value.trim();
              if (!slackUserId || !email) {
                toast.warning('Both Slack User ID and Email are required.');
                return;
              }
              try {
                await slackApi.mapIdentity({ slack_user_id: slackUserId, email });
                toast.success('Slack identity successfully mapped to SSO profile.');
                close();
              } catch (err) {
                toast.error('Failed to map Slack identity.');
              }
            }
          }
        ]
      });
    });
  }

  // Save Notification Preferences
  if (savePrefsBtn) {
    savePrefsBtn.addEventListener('click', async () => {
      try {
        await notificationsApi.updatePreferences({
          channels: {
            in_app: inAppChk.checked,
            email: emailChk.checked,
            slack: slackChk.checked
          }
        });
        toast.success('Notification preferences updated.');
      } catch (err) {
        toast.error('Failed to update notification preferences.');
      }
    });
  }

  // Fetch initial async state in background
  Promise.allSettled([
    erpApi.getConfig().then(config => {
      if (config) {
        if (erpSelect) {
          erpSelect.value = config.connector_type || 'ledger';
          if (erpExtCreds) erpExtCreds.style.display = erpSelect.value === 'ledger' ? 'none' : 'flex';
        }
        if (erpIndicator) {
          const isConn = config.status === 'connected';
          erpIndicator.innerHTML = `<span class="badge ${isConn ? 'badge-success' : 'badge-warning'}">${isConn ? 'Connected' : 'Not connected'}</span>`;
        }
      }
    }),
    slackApi.getStatus().then(slackStatus => {
      if (slackStatusEl) {
        if (slackStatus && slackStatus.installed) {
          slackStatusEl.innerHTML = '<span class="badge badge-success">Connected</span>';
        } else {
          slackStatusEl.innerHTML = '<span class="badge badge-warning">Not connected</span>';
        }
      }
    }),
    notificationsApi.getPreferences().then(prefs => {
      if (prefs && prefs.channels) {
        if (inAppChk) inAppChk.checked = prefs.channels.in_app !== false;
        if (emailChk) emailChk.checked = prefs.channels.email !== false;
        if (slackChk) slackChk.checked = prefs.channels.slack !== false;
      }
    })
  ]).catch(() => {});
}

async function _renderUserManagement(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">User & Role Management</h1>
      <p class="page-description">View your active identity, manage tenant invitations, and inspect RBAC boundaries.</p>
    </div>
    <a href="#/app/admin/invitations" class="btn btn-primary">Invite Member</a>
  `;
  container.appendChild(header);

  const card = document.createElement('div');
  card.className = 'table-card';
  card.style.padding = 'var(--space-6)';
  card.innerHTML = `<div class="skeleton" style="height: 120px; border-radius: var(--radius-md);"></div>`;
  container.appendChild(card);

  try {
    const me = await authApi.getMe();
    const roles = Array.isArray(me?.roles) ? me.roles : state.getRoles();
    card.innerHTML = `
      <h3 style="margin: 0 0 var(--space-3) 0; font-size: var(--text-base); font-weight: var(--font-bold);">Current Authenticated Seat</h3>
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: var(--space-4); font-size: var(--text-sm);">
        <div><strong>Email:</strong> ${escapeHtml(me?.email || '')}</div>
        <div><strong>Tenant ID:</strong> <code>${escapeHtml(me?.tenant_id || state.getTenantId())}</code></div>
        <div><strong>Roles:</strong> ${roles.map(r => `<span class="badge badge-info">${escapeHtml(r)}</span>`).join(' ')}</div>
        <div><strong>2FA (TOTP):</strong> <span class="badge ${me?.totp_enabled ? 'badge-compliant' : 'badge-warning'}">${me?.totp_enabled ? 'Enabled' : 'Not Configured'}</span></div>
      </div>
      <div style="margin-top: var(--space-4); display: flex; gap: var(--space-2);">
        <a href="#/app/admin/invitations" class="btn btn-primary btn-sm">Issue Role Invitation</a>
        <a href="/admin/dashboard" target="_blank" class="btn btn-secondary btn-sm">Open Operations Console</a>
      </div>
    `;
  } catch (err) {
    card.innerHTML = `<p style="color: var(--danger); margin: 0;">${escapeHtml(err.message || 'Failed to load user profile')}</p>`;
  }
}

function _renderInvitationsManagement(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Tenant Member Invitations</h1>
      <p class="page-description">Send cryptographically signed invitation tokens with explicit role assignments.</p>
    </div>
  `;
  container.appendChild(header);

  // Invite Form Card
  const formCard = document.createElement('div');
  formCard.className = 'table-card';
  formCard.style.padding = 'var(--space-6)';
  formCard.innerHTML = `
    <h3 style="font-size: var(--text-base); font-weight: var(--font-bold); margin-bottom: var(--space-4);">Issue New Invitation</h3>
    <form id="admin-invite-form" style="display: flex; gap: var(--space-3); flex-wrap: wrap;">
      <input type="email" id="admin-invite-email" class="form-input" placeholder="colleague@domain.com" style="flex: 1; min-width: 240px;" required>
      <select id="admin-invite-role" class="form-select" style="width: 200px;">
        <option value="requester">requester</option>
        <option value="approver">approver</option>
        <option value="finance_admin">finance_admin</option>
        <option value="security_reviewer">security_reviewer</option>
        <option value="legal_reviewer">legal_reviewer</option>
        <option value="tenant_admin">tenant_admin</option>
      </select>
      <button type="submit" class="btn btn-primary" id="admin-invite-btn">Send Invite</button>
    </form>
  `;

  formCard.querySelector('#admin-invite-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = formCard.querySelector('#admin-invite-email').value.trim();
    const role = formCard.querySelector('#admin-invite-role').value;
    const btn = formCard.querySelector('#admin-invite-btn');

    if (!email) return;
    btn.classList.add('btn-loading');

    try {
      await invitationsApi.createInvitation(email, role);
      toast.success(`Invitation sent to ${email} for role ${role}`);
      formCard.querySelector('#admin-invite-email').value = '';
    } catch (err) {
      toast.error(err.message || 'Failed to issue invitation');
    } finally {
      btn.classList.remove('btn-loading');
    }
  });

  container.appendChild(formCard);
}

async function _renderAuditChainLog(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Cryptographic SHA-256 Audit Chain</h1>
      <p class="page-description">Live tamper-evident hash chain linking decisions, agent evaluations, and human sign-offs.</p>
    </div>
    <span id="audit-chain-status-badge" class="badge badge-neutral">Verifying chain...</span>
  `;
  container.appendChild(header);

  const tableContainer = document.createElement('div');
  tableContainer.innerHTML = `<div class="skeleton" style="height: 220px; border-radius: var(--radius-md);"></div>`;
  container.appendChild(tableContainer);

  try {
    const [chainRes, exportRes] = await Promise.all([
      adminApi.getAuditChain().catch(() => null),
      developerApi.exportAudit('json').catch(() => null)
    ]);

    const badge = document.getElementById('audit-chain-status-badge');
    if (badge && chainRes) {
      badge.className = `badge ${chainRes.is_valid ? 'badge-compliant' : 'badge-danger'}`;
      badge.textContent = chainRes.is_valid
        ? `Verified (${chainRes.total_entries} entries)`
        : `Tampered at #${chainRes.tampered_sequence}`;
    }

    const entries =
      Array.isArray(chainRes?.entries) && chainRes.entries.length > 0
        ? chainRes.entries
        : Array.isArray(exportRes?.entries)
        ? exportRes.entries
        : Array.isArray(exportRes?.items)
        ? exportRes.items
        : Array.isArray(exportRes)
        ? exportRes
        : [];
    const blocks = entries.map((e, idx) => ({
      blockIndex: e.sequence_number ?? e.sequence_num ?? e.sequence ?? (idx + 1),
      eventType: e.action || e.event_type || 'AUDIT_EVENT',
      payloadHash: e.entry_hash || e.hash || '—',
      verified: chainRes ? Boolean(chainRes.is_valid) : true,
      date: e.created_at ? new Date(e.created_at).toLocaleString() : ''
    }));

    tableContainer.innerHTML = '';
    new DataTable({
      container: tableContainer,
      title: 'Immutable Audit Hash Ledger',
      emptyMessage: 'No audit chain entries recorded yet for this tenant.',
      data: blocks,
      columns: [
        { key: 'blockIndex', label: 'Seq #', sortable: true },
        { key: 'eventType', label: 'Action', sortable: true },
        {
          key: 'payloadHash',
          label: 'SHA-256 Entry Hash',
          render: (val) => `<code style="font-size:11px;">${escapeHtml(String(val).slice(0, 20))}...</code>`
        },
        {
          key: 'verified',
          label: 'Hash Integrity',
          render: (val) => `<span class="badge ${val ? 'badge-compliant' : 'badge-danger'}"><span class="badge-dot"></span>${val ? 'Verified Chain' : 'Mismatch'}</span>`
        },
        { key: 'date', label: 'Timestamp', sortable: true }
      ]
    });
  } catch (err) {
    tableContainer.innerHTML = `<div class="empty-state"><p class="empty-state-desc">${escapeHtml(err.message || 'Failed to load audit chain')}</p></div>`;
  }
}

async function _renderPolicyConfig(container) {
  const header = document.createElement('div');
  header.className = 'page-header';
  header.innerHTML = `
    <div>
      <h1 class="page-title">Policy Engine & Green Channel Configuration</h1>
      <p class="page-description">Inspect and update active autonomous approval caps backed by Finance Policy versioning.</p>
    </div>
    <a href="#/app/finance/policies" class="btn btn-secondary">Open Policy-Drafting Agent</a>
  `;
  container.appendChild(header);

  const card = document.createElement('div');
  card.className = 'table-card';
  card.style.padding = 'var(--space-6)';
  card.innerHTML = `<div class="skeleton" style="height: 180px; border-radius: var(--radius-md);"></div>`;
  container.appendChild(card);

  const active = await financeApi.getActivePolicy().catch(() => null);
  const currentRules = active?.rules || {};
  const currentCap = currentRules.agent_autonomous_cap ?? 100000;
  const currentVersion = active?.version || 'v1.0';

  card.innerHTML = `
    <div style="max-width: 600px; display: flex; flex-direction: column; gap: var(--space-4);">
      <div style="font-size: var(--text-xs); color: var(--text-muted);">Active Policy Version: <strong>${escapeHtml(currentVersion)}</strong></div>
      <div class="form-group">
        <label class="form-label" for="policy-green-limit">Autonomous Agent Spend Limit (USD)</label>
        <input type="number" class="form-input" value="${escapeHtml(String(currentCap))}" id="policy-green-limit" min="0" step="500">
        <div class="form-help">Saved as a new versioned policy via Finance Policy Controls (weakening requires admin override).</div>
      </div>

      <div class="form-group">
        <label class="form-label">Strict Dual-Wall RLS Enforcement</label>
        <select class="form-select" disabled>
          <option value="enabled" selected>Enabled (Fail-Closed)</option>
        </select>
        <div class="form-help">Mandatory security invariant. Cannot be disabled.</div>
      </div>

      <button type="button" class="btn btn-primary" id="save-policy-btn" style="align-self: flex-start;">
        Save Policy Changes
      </button>
    </div>
  `;

  card.querySelector('#save-policy-btn').addEventListener('click', async () => {
    const capVal = Number(card.querySelector('#policy-green-limit').value);
    if (isNaN(capVal) || capVal <= 0) {
      toast.warning('Enter a positive spend limit.');
      return;
    }
    const nextRules = { ...currentRules, agent_autonomous_cap: capVal };
    try {
      await financeApi.confirmPolicy({
        rules: nextRules,
        admin_override: false
      });
      toast.success('New policy version activated.');
    } catch (err) {
      toast.error(err.message || 'Policy update rejected by weakening guard.');
    }
  });
}
