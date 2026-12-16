/**
 * Standalone Account Deletion Page Controller (strict CSP compliant, zero inline JS).
 */
import { APP_CONFIG } from './config.js';

const baseUrl = APP_CONFIG.API_BASE_URL || '';

function setBanner(kind, text) {
  const el = document.getElementById('deletion-status-banner');
  if (!el) return;
  el.style.display = 'block';
  el.textContent = text;
  if (kind === 'success') {
    el.style.background = 'rgba(16, 185, 129, 0.14)';
    el.style.border = '1px solid #10b981';
    el.style.color = '#065f46';
  } else if (kind === 'error') {
    el.style.background = 'rgba(239, 68, 68, 0.14)';
    el.style.border = '1px solid #ef4444';
    el.style.color = '#991b1b';
  } else {
    el.style.background = 'rgba(59, 130, 246, 0.12)';
    el.style.border = '1px solid #3b82f6';
    el.style.color = 'inherit';
  }
}

async function postJson(path, body) {
  const resp = await fetch(`${baseUrl}${path}`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || `Request failed (${resp.status})`);
  }
  return data;
}

document.addEventListener('DOMContentLoaded', () => {
  const params = new URLSearchParams(window.location.search);
  const presetToken = params.get('token');
  const tokenInput = document.getElementById('del-token-input');
  if (presetToken && tokenInput) {
    tokenInput.value = presetToken;
    setBanner('info', 'Email confirmation token loaded. Type DELETE and submit to complete account deletion.');
  }

  const emailForm = document.getElementById('public-delete-email-form');
  if (emailForm) {
    emailForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const email = document.getElementById('del-req-email')?.value.trim() || '';
      if (!email || !email.includes('@')) {
        setBanner('error', 'Enter a valid email address.');
        return;
      }
      try {
        const res = await postJson('/auth/account/delete-request', { email });
        setBanner('info', res.message || 'Deletion confirmation email dispatched if account exists.');
      } catch (err) {
        setBanner('error', err.message || 'Failed to submit deletion request.');
      }
    });
  }

  const tokenForm = document.getElementById('public-delete-token-form');
  if (tokenForm) {
    tokenForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const token = document.getElementById('del-token-input')?.value.trim() || '';
      const confirmation = document.getElementById('del-token-confirm')?.value.trim() || '';
      if (!token) {
        setBanner('error', 'Paste the confirmation token from your email.');
        return;
      }
      if (confirmation.toUpperCase() !== 'DELETE') {
        setBanner('error', 'Type DELETE to confirm permanent account deletion.');
        return;
      }
      try {
        const res = await postJson('/auth/account/delete-confirm', { token, confirmation });
        setBanner('success', res.message || 'Account permanently deleted.');
        tokenForm.reset();
      } catch (err) {
        setBanner('error', err.message || 'Failed to confirm account deletion.');
      }
    });
  }

  const credsForm = document.getElementById('public-delete-creds-form');
  if (credsForm) {
    credsForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const email = document.getElementById('del-cred-email')?.value.trim() || '';
      const password = document.getElementById('del-cred-password')?.value || '';
      const totpCode = document.getElementById('del-cred-totp')?.value.trim() || '';
      const confirmation = document.getElementById('del-cred-confirm')?.value.trim() || '';
      if (!email || !password) {
        setBanner('error', 'Enter both your email and password.');
        return;
      }
      if (confirmation.toUpperCase() !== 'DELETE') {
        setBanner('error', 'Type DELETE to confirm permanent account deletion.');
        return;
      }
      try {
        const payload = { email, password, confirmation };
        if (totpCode) payload.totp_code = totpCode;
        const res = await postJson('/auth/account/delete-with-credentials', payload);
        if (res.totp_required && !totpCode) {
          const totpGroup = document.getElementById('del-cred-totp-group');
          if (totpGroup) totpGroup.style.display = 'block';
          setBanner('info', res.message || 'Enter your two-factor authenticator code and resubmit.');
          return;
        }
        setBanner('success', res.message || 'Account permanently deleted.');
        credsForm.reset();
      } catch (err) {
        setBanner('error', err.message || 'Account deletion failed.');
      }
    });
  }
});
