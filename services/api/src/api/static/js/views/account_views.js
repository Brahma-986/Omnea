/**
 * Omnea In-App & Public SPA Privacy / Account Deletion Views (account_views.js)
 */

import { authApi, notificationsApi } from '../api.js';
import { nativeBridge } from '../native_bridge.js';
import { state, escapeHtml } from '../state.js';
import { router } from '../router.js';
import { toast } from '../components/toast.js';

export function renderPrivacyView(container) {
  container.innerHTML = `
    <div style="max-width: 820px; margin: var(--space-6) auto; padding: 0 var(--space-4);">
      <div class="card">
        <div class="card-body" style="display: flex; flex-direction: column; gap: var(--space-3); line-height: 1.6;">
          <div style="display: flex; justify-content: space-between; align-items: center; gap: var(--space-3); flex-wrap: wrap;">
            <h1 style="margin: 0; font-size: var(--text-xl);">Omnea Privacy Policy</h1>
            <a href="/privacy" target="_blank" class="btn btn-secondary btn-sm">Open Public URL (/privacy)</a>
          </div>
          <p style="font-size: var(--text-xs); color: var(--text-muted); margin: 0;">
            Data collected: account email &amp; name, procurement request content, uploaded quote/SOC2 documents, and FCM device push tokens.
          </p>
          <p style="font-size: var(--text-sm);">
            Data is transmitted exclusively over HTTPS, stored in PostgreSQL with Row-Level Security (RLS) and S3-compatible object storage, and protected on Android inside Android Keystore. Third-party processors: configured LLM provider (LiteLLM), configured transactional email provider (Resend, Postmark, or AWS SES), and Firebase Cloud Messaging for optional push alerts.
          </p>
          <div style="display: flex; gap: var(--space-2); flex-wrap: wrap;">
            <a href="${state.isAuthenticated() ? '#/app/account-deletion' : '#/account-deletion'}" class="btn btn-danger btn-sm">Account &amp; Data Deletion</a>
            <a href="${state.isAuthenticated() ? '#/app' : '#/login'}" class="btn btn-ghost btn-sm">Back</a>
          </div>
        </div>
      </div>
    </div>
  `;
}

export function renderAccountDeletionView(container, params = {}) {
  const isAuth = state.isAuthenticated();
  const user = state.getUser();

  if (isAuth) {
    container.innerHTML = `
      <div style="max-width: 640px; margin: 0 auto;">
        <div class="page-header">
          <div>
            <h1 class="page-title">Account &amp; Data Deletion</h1>
            <p class="page-subtitle">Permanently delete your personal Omnea user account, credentials, and push tokens.</p>
          </div>
        </div>

        <div class="card">
          <div class="card-body" style="display: flex; flex-direction: column; gap: var(--space-4);">
            <div style="padding: var(--space-3); border-radius: var(--radius-md); border: 1px solid var(--danger); background: rgba(239, 68, 68, 0.08); font-size: var(--text-sm);">
              <strong>Permanent Action:</strong> Deleting <strong>${escapeHtml(user?.email || '')}</strong> immediately erases your user email, name, password hash, TOTP secret, active sessions, notification preferences, and Android push tokens. Organization audit-chain entries remain anonymized for procurement compliance.
            </div>

            <form id="inapp-account-delete-form" novalidate>
              <div class="form-group">
                <label class="form-label form-label-required" for="inapp-del-password">Current Password</label>
                <input type="password" id="inapp-del-password" class="form-input" placeholder="Enter your current password" required>
              </div>
              <div class="form-group">
                <label class="form-label form-label-required" for="inapp-del-confirm">Type DELETE to Confirm</label>
                <input type="text" id="inapp-del-confirm" class="form-input" placeholder="DELETE" required>
              </div>
              <div style="display: flex; gap: var(--space-3); flex-wrap: wrap; align-items: center;">
                <button type="submit" class="btn btn-danger" id="inapp-del-submit-btn" style="min-height: 44px;">
                  Permanently Delete My Account
                </button>
                <a href="/privacy" target="_blank" class="btn-link" style="font-size: var(--text-xs);">Review Privacy Policy</a>
              </div>
            </form>
          </div>
        </div>
      </div>
    `;

    const form = container.querySelector('#inapp-account-delete-form');
    const submitBtn = container.querySelector('#inapp-del-submit-btn');
    form?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const password = container.querySelector('#inapp-del-password')?.value || '';
      const confirmation = container.querySelector('#inapp-del-confirm')?.value.trim() || '';
      if (!password) {
        toast.error('Please enter your current password.');
        return;
      }
      if (confirmation.toUpperCase() !== 'DELETE') {
        toast.error('Type DELETE to confirm permanent deletion.');
        return;
      }
      submitBtn?.classList.add('btn-loading');
      try {
        await nativeBridge.unregisterPushNotifications((tok) => notificationsApi.unregisterDevice(tok));
        await authApi.deleteOwnAccount({ password, confirmation });
        toast.success('Your account has been permanently deleted.');
        router.navigate('/login');
      } catch (err) {
        toast.error(err.message || 'Account deletion failed.');
      } finally {
        submitBtn?.classList.remove('btn-loading');
      }
    });
    return;
  }

  const presetToken = params.token || '';
  container.innerHTML = `
    <div style="max-width: 680px; margin: var(--space-6) auto; padding: 0 var(--space-4);">
      <div class="card">
        <div class="card-body" style="display: flex; flex-direction: column; gap: var(--space-4);">
          <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: var(--space-2);">
            <h1 style="margin: 0; font-size: var(--text-xl);">Delete Omnea Account</h1>
            <a href="/account-deletion" target="_blank" class="btn btn-secondary btn-sm">Open Public URL (/account-deletion)</a>
          </div>
          <p style="font-size: var(--text-sm); color: var(--text-secondary); margin: 0;">
            Sign in inside the app or verify via email/credentials below to permanently erase your personal account, credentials, and push tokens.
          </p>
          <form id="spa-public-del-email-form" novalidate>
            <div class="form-group">
              <label class="form-label form-label-required" for="spa-del-email">Account Email</label>
              <input type="email" id="spa-del-email" class="form-input" placeholder="you@company.com" required>
            </div>
            <button type="submit" class="btn btn-secondary" style="min-height: 44px;">Send Deletion Link via Email</button>
          </form>
          ${presetToken ? `
            <form id="spa-public-del-token-form" novalidate>
              <div class="form-group">
                <label class="form-label" for="spa-del-token">Confirmation Token</label>
                <input type="text" id="spa-del-token" class="form-input" value="${escapeHtml(presetToken)}" required>
              </div>
              <div class="form-group">
                <label class="form-label" for="spa-del-confirm">Type DELETE</label>
                <input type="text" id="spa-del-confirm" class="form-input" placeholder="DELETE" required>
              </div>
              <button type="submit" class="btn btn-danger" style="min-height: 44px;">Confirm Permanent Deletion</button>
            </form>
          ` : ''}
        </div>
      </div>
    </div>
  `;

  container.querySelector('#spa-public-del-email-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = container.querySelector('#spa-del-email')?.value.trim() || '';
    try {
      const res = await authApi.requestAccountDeletion(email);
      toast.info(res.message || 'Check your email for the deletion confirmation link.');
    } catch (err) {
      toast.error(err.message || 'Unable to submit request.');
    }
  });

  container.querySelector('#spa-public-del-token-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const token = container.querySelector('#spa-del-token')?.value.trim() || '';
    const confirmation = container.querySelector('#spa-del-confirm')?.value.trim() || '';
    try {
      await authApi.confirmAccountDeletion(token, confirmation);
      toast.success('Account permanently deleted.');
      router.navigate('/login');
    } catch (err) {
      toast.error(err.message || 'Token confirmation failed.');
    }
  });
}
