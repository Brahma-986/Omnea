/**
 * Omnea Frontend State Management (state.js)
 * Manages user auth, tenant context, active roles, theme preferences,
 * notifications, SSE event streaming, and pub/sub subscriptions.
 */

import { APP_CONFIG } from './config.js';
import { nativeBridge } from './native_bridge.js';

export function getConfiguredHostName() {
  const raw = String(APP_CONFIG.API_BASE_URL || '').trim();
  if (raw) {
    try {
      return new URL(raw).hostname || raw;
    } catch {
      return raw.replace(/^https?:\/\//i, '').split('/')[0] || 'server';
    }
  }
  if (typeof window !== 'undefined' && window.location?.hostname) {
    return window.location.hostname;
  }
  return 'localhost';
}

export function isJwtStaleOrExpired(token, skewSeconds = 15) {
  if (!token || typeof token !== 'string') return false;
  const parts = token.split('.');
  if (parts.length !== 3) return false;
  try {
    const b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const padded = b64.padEnd(b64.length + ((4 - (b64.length % 4)) % 4), '=');
    const payload = JSON.parse(atob(padded));
    if (typeof payload.exp !== 'number') return false;
    return payload.exp <= Math.floor(Date.now() / 1000) + skewSeconds;
  } catch {
    return false;
  }
}

// Safe XSS Escaping Utility
export function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  const text = String(str);
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

class Store {
  constructor() {
    this._subscribers = new Map();
    // Never persist secret auth tokens in localStorage; keep only non-secret UI prefs
    localStorage.removeItem('omnea_token');
    localStorage.removeItem('omnea_csrf_token');
    localStorage.removeItem('omnea_refresh_token');

    this._state = {
      token: '',
      csrfToken: '',
      refreshToken: '',
      user: this._loadJson('omnea_user', null),
      tenantId: localStorage.getItem('omnea_tenant_id') || '',
      roles: this._loadJson('omnea_roles', []),
      activeRole: localStorage.getItem('omnea_active_role') || '',
      theme: localStorage.getItem('omnea_theme') || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'),
      notifications: this._loadJson('omnea_notifications', [
        {
          id: 'n-1',
          title: 'Security Review Completed',
          message: 'Datadog SOC2 analysis completed with compliant status.',
          time: '5m ago',
          is_read: false,
          link: '/app/security/reviews'
        },
        {
          id: 'n-2',
          title: 'Approval Request Assigned',
          message: 'Snowflake renewal requires finance budget approval.',
          time: '1h ago',
          is_read: false,
          link: '/app/approvals'
        }
      ]),
      unreadCount: 2,
      onboarding: this._loadJson('omnea_onboarding', {
        orgSetup: true,
        inviteTeam: false,
        configRules: false,
        connectErp: false
      })
    };

    // Apply theme on load
    this.setTheme(this._state.theme);
    this._sseSource = null;
    this._reconnectTimeout = null;
    this._pollingTimer = null;
    this._sseFailures = 0;
    this._tenantStreamListeners = new Set();
    this._connectivityRetryTimer = null;
    this._connectivityRetryAttempt = 0;
    this._state.connectionStatus = {
      offline: typeof navigator !== 'undefined' && navigator.onLine === false,
      errorType: (typeof navigator !== 'undefined' && navigator.onLine === false) ? 'offline' : null,
      host: getConfiguredHostName()
    };

    this._bindNetworkAndLifecycleListeners();

    if (this.isAuthenticated()) {
      if (!this._sseSource || this._sseSource.readyState === 2) {
        this.initSseStream();
      }
    }
  }

  _bindNetworkAndLifecycleListeners() {
    if (typeof window === 'undefined') return;
    window.addEventListener('online', () => {
      this._connectivityRetryAttempt = 0;
      this.scheduleConnectivityReconnect(250);
    });
    window.addEventListener('offline', () => {
      this.setConnectionIssue('offline');
    });
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') {
          this.handleAppResume();
        }
      });
    }
    const capApp = window.Capacitor?.Plugins?.App;
    if (capApp && typeof capApp.addListener === 'function') {
      try {
        capApp.addListener('appStateChange', (info) => {
          if (info && info.isActive) {
            this.handleAppResume();
          }
        });
      } catch {
        // Optional Capacitor App listener
      }
    }
  }

  getConnectionStatus() {
    return this._state.connectionStatus || {
      offline: false,
      errorType: null,
      host: getConfiguredHostName()
    };
  }

  setConnectionIssue(errorType = 'offline') {
    const prev = this.getConnectionStatus();
    const next = {
      offline: true,
      errorType: errorType || 'offline',
      host: getConfiguredHostName()
    };
    this._state.connectionStatus = next;
    if (!prev.offline || prev.errorType !== next.errorType) {
      this._notify('connectionStatus');
    }
    this.scheduleConnectivityReconnect();
  }

  clearConnectionIssue() {
    const prev = this.getConnectionStatus();
    if (this._connectivityRetryTimer) {
      clearTimeout(this._connectivityRetryTimer);
      this._connectivityRetryTimer = null;
    }
    this._connectivityRetryAttempt = 0;
    const next = {
      offline: false,
      errorType: null,
      host: getConfiguredHostName()
    };
    this._state.connectionStatus = next;
    if (prev.offline || prev.errorType !== null) {
      this._notify('connectionStatus');
      this._notifyTenantStream({ event: 'connectivity_restored', data: { host: next.host } });
    }
  }

  scheduleConnectivityReconnect(explicitDelayMs = null) {
    if (this._connectivityRetryTimer) return;
    if (typeof navigator !== 'undefined' && navigator.onLine === false) return;
    const attempt = this._connectivityRetryAttempt;
    const delayMs = explicitDelayMs !== null
      ? explicitDelayMs
      : Math.min(30000, 1500 * Math.pow(2, attempt));
    this._connectivityRetryTimer = setTimeout(async () => {
      this._connectivityRetryTimer = null;
      await this.probeBackendConnectivity();
    }, delayMs);
  }

  async probeBackendConnectivity() {
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      this.setConnectionIssue('offline');
      return false;
    }
    const apiBase = APP_CONFIG.API_BASE_URL || '';
    try {
      const resp = await fetch(`${apiBase}/health`, {
        method: 'GET',
        credentials: 'include'
      });
      let coreDbHealthy = false;
      if (resp.status === 503) {
        const healthBody = await resp.json().catch(() => null);
        coreDbHealthy = healthBody?.dependencies?.postgres?.healthy === true;
      }
      if (resp.ok || coreDbHealthy) {
        this.clearConnectionIssue();
        await this.refreshSessionOnResume();
        if (this.isAuthenticated() && (!this._sseSource || this._sseSource.readyState === 2)) {
          this.initSseStream();
        }
        return true;
      }
      this._connectivityRetryAttempt = Math.min(4, this._connectivityRetryAttempt + 1);
      this.setConnectionIssue(resp.status >= 500 || resp.status === 302 ? 'server_error' : 'offline');
      return false;
    } catch {
      this._connectivityRetryAttempt = Math.min(4, this._connectivityRetryAttempt + 1);
      this.scheduleConnectivityReconnect();
      return false;
    }
  }

  async refreshSessionOnResume() {
    if (!this.isAuthenticated()) return false;
    const st = this._state;
    if (!st.token || (!isJwtStaleOrExpired(st.token, 120) && !this.getConnectionStatus().offline)) {
      return true;
    }
    const apiBase = APP_CONFIG.API_BASE_URL || '';
    try {
      const refHeaders = { 'Content-Type': 'application/json' };
      if (window.Capacitor) {
        refHeaders['X-Omnea-Client'] = 'capacitor';
      } else if (window.procureDesktop) {
        refHeaders['X-Omnea-Client'] = 'desktop';
      }
      const refBody = st.refreshToken ? { refresh_token: st.refreshToken } : {};
      const refRes = await fetch(`${apiBase}/auth/refresh`, {
        method: 'POST',
        credentials: 'include',
        headers: refHeaders,
        body: JSON.stringify(refBody)
      });
      if (refRes.status === 401 || refRes.status === 403) {
        // Explicit server rejection clears session; transient network errors keep session intact
        return false;
      }
      if (!refRes.ok) {
        return false;
      }
      const refData = await refRes.json();
      if (refData?.access_token) {
        this.setSession(
          refData.access_token,
          refData.csrf_token || st.csrfToken || '',
          st.user,
          refData.tenant_id || st.tenantId || 'default',
          refData.roles || st.roles,
          refData.refresh_token || st.refreshToken || ''
        );
        this.clearConnectionIssue();
        return true;
      }
      return false;
    } catch {
      // Preserve session across transient network errors during resume
      return false;
    }
  }

  async handleAppResume() {
    if (!this.isAuthenticated()) return;
    const refreshed = await this.refreshSessionOnResume();
    if (refreshed && (!this._sseSource || this._sseSource.readyState === 2)) {
      this.initSseStream();
    }
  }

  _loadJson(key, defaultValue) {
    try {
      const val = localStorage.getItem(key);
      return val ? JSON.parse(val) : defaultValue;
    } catch {
      return defaultValue;
    }
  }

  getState() {
    return this._state;
  }

  setState(partial) {
    if (!partial || typeof partial !== 'object') return;
    Object.assign(this._state, partial);
    Object.keys(partial).forEach(key => this._notify(key));
  }

  subscribe(key, callback) {
    if (!this._subscribers.has(key)) {
      this._subscribers.set(key, new Set());
    }
    this._subscribers.get(key).add(callback);
    return () => this._subscribers.get(key).delete(callback);
  }

  _notify(key) {
    if (this._subscribers.has(key)) {
      const val = this._state[key];
      this._subscribers.get(key).forEach(cb => {
        try { cb(val); } catch (e) { console.error('Subscription error:', e); }
      });
    }
  }

  isAuthenticated() {
    return Boolean(this._state.token && this._state.user);
  }

  getToken() {
    return this._state.token;
  }

  getCsrfToken() {
    return this._state.csrfToken;
  }

  getTenantId() {
    return this._state.tenantId;
  }

  getUser() {
    return this._state.user;
  }

  getRoles() {
    return this._state.roles || [];
  }

  getActiveRole() {
    if (this._state.activeRole && this._state.roles.includes(this._state.activeRole)) {
      return this._state.activeRole;
    }
    return this._state.roles[0] || 'requester';
  }

  setActiveRole(role) {
    if (this._state.roles.includes(role)) {
      this._state.activeRole = role;
      localStorage.setItem('omnea_active_role', role);
      this._notify('activeRole');
    }
  }

  hasRole(role) {
    return this._state.roles.includes(role);
  }

  async _readNativeTokens() {
    if (window.procureMobile?.getAuthTokens) {
      try {
        return await window.procureMobile.getAuthTokens();
      } catch {
        return null;
      }
    }
    const capSecure = window.Capacitor?.Plugins?.SecureStoragePlugin;
    if (capSecure?.get) {
      try {
        const res = await capSecure.get({ key: 'omnea_auth_session' });
        return res?.value ? JSON.parse(res.value) : null;
      } catch {
        return null;
      }
    }
    if (window.procureDesktop?.getAuthTokens) {
      try {
        return await window.procureDesktop.getAuthTokens();
      } catch {
        return null;
      }
    }
    return null;
  }

  async _writeNativeTokens(payload) {
    if (window.procureMobile?.saveAuthTokens) {
      try {
        await window.procureMobile.saveAuthTokens(payload);
      } catch (err) {
        console.warn('Mobile saveAuthTokens error in state:', err);
      }
    }
    const capSecure = window.Capacitor?.Plugins?.SecureStoragePlugin;
    if (capSecure?.set) {
      try {
        await capSecure.set({ key: 'omnea_auth_session', value: JSON.stringify(payload) });
      } catch (err) {
        console.warn('Capacitor SecureStorage set error in state:', err);
      }
    }
    if (window.procureDesktop?.saveAuthTokens) {
      try {
        await window.procureDesktop.saveAuthTokens(payload);
      } catch (err) {
        console.warn('Desktop saveAuthTokens error in state:', err);
      }
    }
  }

  async _clearNativeTokens() {
    if (window.procureMobile?.clearAuthTokens) {
      try {
        await window.procureMobile.clearAuthTokens();
      } catch (err) {
        console.warn('Mobile clearAuthTokens error in state:', err);
      }
    }
    const capSecure = window.Capacitor?.Plugins?.SecureStoragePlugin;
    if (capSecure?.remove) {
      try {
        await capSecure.remove({ key: 'omnea_auth_session' });
      } catch {
        // ignore missing key
      }
    }
    if (window.procureDesktop?.clearAuthTokens) {
      try {
        await window.procureDesktop.clearAuthTokens();
      } catch (err) {
        console.warn('Desktop clearAuthTokens error in state:', err);
      }
    }
  }

  normalizeNativeTokens(nativeTokens) {
    if (!nativeTokens || !(nativeTokens.accessToken || nativeTokens.token)) return null;
    const email = nativeTokens.email || this._state.user?.email || 'user@omnea.ai';
    return {
      accessToken: nativeTokens.accessToken || nativeTokens.token,
      csrfToken: nativeTokens.csrfToken || nativeTokens.csrf_token || '',
      user: nativeTokens.user || this._state.user || {
        userId: nativeTokens.userId || nativeTokens.user_id || email,
        email,
        fullName: nativeTokens.fullName || nativeTokens.name || email
      },
      tenantId: nativeTokens.tenantId || nativeTokens.tenant_id || this._state.tenantId || 'default',
      roles: (nativeTokens.roles && nativeTokens.roles.length > 0)
        ? nativeTokens.roles
        : (this._state.roles.length > 0 ? this._state.roles : ['requester']),
      refreshToken: nativeTokens.refreshToken || ''
    };
  }

  async hydrateSession() {
    if (this.isAuthenticated()) return true;

    const nativeTokens = await this._readNativeTokens();
    const norm = this.normalizeNativeTokens(nativeTokens);
    const networkUnavailable = typeof navigator !== 'undefined' && navigator.onLine === false;

    if (norm && !isJwtStaleOrExpired(norm.accessToken)) {
      if (nativeBridge.isBiometricEnabled()) {
        const bio = await nativeBridge.verifyBiometricIdentity('Unlock your Omnea procurement session');
        if (!bio.ok) {
          return false;
        }
      }
      this.setSession(norm.accessToken, norm.csrfToken, norm.user, norm.tenantId, norm.roles, norm.refreshToken);
      if (networkUnavailable) {
        this.setConnectionIssue('offline');
      }
      return true;
    }
    if (norm && nativeBridge.isBiometricEnabled()) {
      const bio = await nativeBridge.verifyBiometricIdentity('Unlock your Omnea procurement session');
      if (!bio.ok) {
        return false;
      }
    }

    // If launching cold while offline and Keystore tokens exist, restore read-only session without calling network
    if (norm && networkUnavailable) {
      this.setSession(norm.accessToken, norm.csrfToken, norm.user, norm.tenantId, norm.roles, norm.refreshToken);
      this.setConnectionIssue('offline');
      return true;
    }

    const hasHint = localStorage.getItem('omnea_has_session') === '1';
    const currentHash = window.location.hash.slice(1) || '';
    const isProtectedNav = currentHash.startsWith('/app') || window.location.pathname.startsWith('/app');
    if (!hasHint && !isProtectedNav && !nativeTokens?.refreshToken) {
      return false;
    }

    const apiBase = APP_CONFIG.API_BASE_URL || '';
    try {
      const refBody = nativeTokens?.refreshToken ? { refresh_token: nativeTokens.refreshToken } : {};
      const refHeaders = { 'Content-Type': 'application/json' };
      if (window.Capacitor) {
        refHeaders['X-Omnea-Client'] = 'capacitor';
      } else if (window.procureDesktop) {
        refHeaders['X-Omnea-Client'] = 'desktop';
      }
      const refRes = await fetch(`${apiBase}/auth/refresh`, {
        method: 'POST',
        credentials: 'include',
        headers: refHeaders,
        body: JSON.stringify(refBody)
      });
      if (!refRes.ok) {
        if (refRes.status === 401 || refRes.status === 403) {
          localStorage.removeItem('omnea_has_session');
          return false;
        }
        if (norm) {
          this.setSession(norm.accessToken, norm.csrfToken, norm.user, norm.tenantId, norm.roles, norm.refreshToken);
          this.setConnectionIssue('server_error');
          return true;
        }
        return false;
      }
      const refData = await refRes.json();
      if (!refData?.access_token) return false;

      let user = this._state.user;
      let tenantId = this._state.tenantId || 'default';
      let roles = this._state.roles || [];

      try {
        const meRes = await fetch(`${apiBase}/auth/me`, {
          method: 'GET',
          credentials: 'include',
          headers: { Authorization: `Bearer ${refData.access_token}` }
        });
        if (meRes.ok) {
          const me = await meRes.json();
          user = {
            userId: me.user_id || me.email,
            email: me.email,
            fullName: me.full_name || me.email
          };
          tenantId = me.tenant_id || tenantId;
          roles = me.roles && me.roles.length > 0 ? me.roles : roles;
        }
      } catch {
        // Keep cached non-secret user metadata if /auth/me fails transiently
      }

      if (!user) return false;
      this.setSession(
        refData.access_token,
        refData.csrf_token || '',
        user,
        tenantId,
        roles.length > 0 ? roles : ['requester'],
        refData.refresh_token || nativeTokens?.refreshToken || ''
      );
      return true;
    } catch {
      // On network outage at cold launch, preserve Keystore session for offline read-only mode
      if (norm) {
        this.setSession(norm.accessToken, norm.csrfToken, norm.user, norm.tenantId, norm.roles, norm.refreshToken);
        this.setConnectionIssue('offline');
        return true;
      }
      return false;
    }
  }

  setSession(token, csrfToken, user, tenantId, roles, refreshToken = '') {
    const prevActive = this._state.activeRole;
    this._state.token = token;
    this._state.csrfToken = csrfToken || '';
    if (refreshToken) {
      this._state.refreshToken = refreshToken;
    }
    this._state.user = user;
    this._state.tenantId = tenantId;
    this._state.roles = roles || [];
    this._state.activeRole =
      prevActive && this._state.roles.includes(prevActive)
        ? prevActive
        : (roles && roles.length > 0 ? roles[0] : 'requester');

    localStorage.removeItem('omnea_token');
    localStorage.removeItem('omnea_csrf_token');
    localStorage.removeItem('omnea_refresh_token');
    localStorage.setItem('omnea_has_session', '1');
    localStorage.setItem('omnea_user', JSON.stringify(user));
    localStorage.setItem('omnea_tenant_id', tenantId);
    localStorage.setItem('omnea_roles', JSON.stringify(roles || []));
    localStorage.setItem('omnea_active_role', this._state.activeRole);

    // Sync auth tokens to native secure storage (Capacitor / Desktop) without localStorage
    this._writeNativeTokens({
      accessToken: token,
      refreshToken: refreshToken || this._state.refreshToken || '',
      csrfToken: this._state.csrfToken,
      tenantId: tenantId,
      email: (user && user.email) ? user.email : '',
      userId: (user && user.userId) ? user.userId : '',
      fullName: (user && user.fullName) ? user.fullName : '',
      roles: this._state.roles
    });

    this._notify('token');
    this._notify('user');
    this._notify('activeRole');

    if (!this._sseSource || this._sseSource.readyState === 2) {
      this.initSseStream();
    }
  }

  clearSession() {
    this._state.token = '';
    this._state.csrfToken = '';
    this._state.refreshToken = '';
    this._state.user = null;
    this._state.tenantId = '';
    this._state.roles = [];
    this._state.activeRole = '';

    localStorage.removeItem('omnea_token');
    localStorage.removeItem('omnea_csrf_token');
    localStorage.removeItem('omnea_refresh_token');
    localStorage.removeItem('omnea_has_session');
    localStorage.removeItem('omnea_user');
    localStorage.removeItem('omnea_tenant_id');
    localStorage.removeItem('omnea_roles');
    localStorage.removeItem('omnea_active_role');
    try {
      for (let i = localStorage.length - 1; i >= 0; i -= 1) {
        const k = localStorage.key(i);
        if (k && k.startsWith('omnea_offline_cache:')) {
          localStorage.removeItem(k);
        }
      }
    } catch {
      // ignore storage cleanup errors
    }
    nativeBridge.setBiometricEnabled(false);

    // Clear native secure storage tokens and reset desktop badge
    this._clearNativeTokens();
    if (window.procureDesktop?.setBadgeCount) {
      try {
        window.procureDesktop.setBadgeCount(0);
      } catch (err) {
        // ignore
      }
    }

    if (this._sseSource) {
      this._sseSource.close();
      this._sseSource = null;
    }
    if (this._reconnectTimeout) {
      clearTimeout(this._reconnectTimeout);
      this._reconnectTimeout = null;
    }
    this._stopPollingFallback();
    this._sseFailures = 0;

    this._notify('token');
    this._notify('user');
  }

  clearAuth() {
    this.clearSession();
  }

  setTheme(theme) {
    const nextTheme = theme === 'dark' ? 'dark' : 'light';
    this._state.theme = nextTheme;
    localStorage.setItem('omnea_theme', nextTheme);
    document.documentElement.setAttribute('data-theme', nextTheme);
    try {
      window.OmneaInsets?.setLightSystemBars?.(nextTheme !== 'dark');
    } catch {
      // Optional native Android inset bridge
    }
    this._notify('theme');
  }

  toggleTheme() {
    this.setTheme(this._state.theme === 'dark' ? 'light' : 'dark');
  }

  // Real-Time Notification Management
  addNotification(notification) {
    const item = {
      id: notification.id || 'notif-' + Date.now(),
      title: notification.title || 'Notification',
      message: notification.message || '',
      time: notification.time || 'Just now',
      is_read: false,
      link: notification.link || '/app'
    };
    this._state.notifications.unshift(item);
    this._recomputeUnreadCount();
    this._persistNotifications();
    this._notify('notifications');
  }

  markNotificationAsRead(id) {
    const item = this._state.notifications.find(n => n.id === id);
    if (item && !item.is_read) {
      item.is_read = true;
      this._recomputeUnreadCount();
      this._persistNotifications();
      this._notify('notifications');
    }
  }

  markAllNotificationsAsRead() {
    this._state.notifications.forEach(n => { n.is_read = true; });
    this._recomputeUnreadCount();
    this._persistNotifications();
    this._notify('notifications');
  }

  _recomputeUnreadCount() {
    this._state.unreadCount = this._state.notifications.filter(n => !n.is_read).length;
    this._notify('unreadCount');
  }

  _persistNotifications() {
    localStorage.setItem('omnea_notifications', JSON.stringify(this._state.notifications.slice(0, 50)));
  }

  // Onboarding Step Management
  completeOnboardingStep(stepKey) {
    if (this._state.onboarding[stepKey] !== undefined) {
      this._state.onboarding[stepKey] = true;
      localStorage.setItem('omnea_onboarding', JSON.stringify(this._state.onboarding));
      this._notify('onboarding');
    }
  }

  // Server-Sent Events (SSE) Stream & Tenant Subscriptions
  subscribeToTenantStream(callback) {
    if (typeof callback !== 'function') return () => {};
    this._tenantStreamListeners.add(callback);
    return () => {
      this._tenantStreamListeners.delete(callback);
    };
  }

  _notifyTenantStream(eventPayload) {
    this._tenantStreamListeners.forEach(cb => {
      try {
        cb(eventPayload);
      } catch (err) {
        console.error('Tenant stream listener error:', err);
      }
    });
  }

  _startPollingFallback() {
    if (this._pollingTimer || !this.isAuthenticated()) return;
    const pollMs = APP_CONFIG.SSE_POLL_FALLBACK_MS || 15000;
    const pollOnce = async () => {
      if (!this.isAuthenticated()) {
        this._stopPollingFallback();
        return;
      }
      try {
        const apiBase = APP_CONFIG.API_BASE_URL || '';
        const headers = {};
        const token = this.getToken();
        if (token) headers.Authorization = `Bearer ${token}`;
        const res = await fetch(`${apiBase}/api/v1/notifications`, {
          method: 'GET',
          credentials: 'include',
          headers
        });
        if (res.ok) {
          const data = await res.json();
          this._notifyTenantStream({ event: 'poll_sync', data });
        }
      } catch {
        // Tolerate transient offline polls silently
      }
    };
    this._pollingTimer = setInterval(pollOnce, pollMs);
  }

  _stopPollingFallback() {
    if (this._pollingTimer) {
      clearInterval(this._pollingTimer);
      this._pollingTimer = null;
    }
  }

  async initSseStream() {
    if (this._sseConnecting) return;
    if (this._reconnectTimeout) {
      clearTimeout(this._reconnectTimeout);
      this._reconnectTimeout = null;
    }
    if (this._sseSource) {
      this._sseSource.close();
      this._sseSource = null;
    }

    if (!this.isAuthenticated()) return;
    if (typeof EventSource === 'undefined') {
      this._startPollingFallback();
      return;
    }
    this._sseConnecting = true;

    try {
      const apiBase = APP_CONFIG.API_BASE_URL || '';
      let streamUrl = `${apiBase}/api/v1/events/stream`;
      const token = this.getToken();
      if (token) {
        try {
          const res = await fetch(`${apiBase}/api/v1/events/ticket`, {
            method: 'POST',
            credentials: 'include',
            headers: {
              'Authorization': `Bearer ${token}`,
              'Content-Type': 'application/json'
            }
          });
          if (res.ok) {
            const data = await res.json();
            if (data && data.ticket) {
              streamUrl = `${apiBase}/api/v1/events/stream?ticket=${encodeURIComponent(data.ticket)}`;
            }
          }
        } catch {
          // Fall back to cookie-authenticated stream endpoint
        }
      }

      this._sseSource = new EventSource(streamUrl, { withCredentials: true });
      this._sseSource.onopen = () => {
        this._sseFailures = 0;
        this._stopPollingFallback();
      };

      this._sseSource.onmessage = (event) => {
        this._sseFailures = 0;
        this._stopPollingFallback();
        let parsed = null;
        try {
          parsed = JSON.parse(event.data);
          this.addNotification({
            title: parsed.title || 'Workflow Event',
            message: parsed.message || JSON.stringify(parsed),
            time: 'Just now',
            link: parsed.link || '/app'
          });
        } catch {
          // Fallback plain message
          this.addNotification({
            title: 'Procurement Update',
            message: event.data,
            time: 'Just now'
          });
        }
        this._notifyTenantStream({ event: 'message', data: parsed || event.data });
      };

      const customEvents = [
        'request.created',
        'request_created',
        'request.updated',
        'request_updated',
        'approval_request',
        'approval.decided',
        'approval_updated',
        'agent_step',
        'status_updated',
        'comment.created',
        'connected'
      ];

      customEvents.forEach(eventType => {
        this._sseSource.addEventListener(eventType, (event) => {
          this._sseFailures = 0;
          this._stopPollingFallback();
          let data = null;
          try {
            data = JSON.parse(event.data);
          } catch {
            data = event.data;
          }
          if (eventType === 'approval_request' && data) {
            this.addNotification({
              title: 'Action Required: Approval',
              message: `Request #${data.request_id || ''} requires your review`,
              link: '/app/approvals'
            });
          }
          this._notifyTenantStream({ event: eventType, data });
        });
      });

      this._sseSource.onerror = () => {
        if (this._sseSource) {
          this._sseSource.close();
          this._sseSource = null;
        }
        this._sseFailures += 1;
        if (this._sseFailures >= 2) {
          this._startPollingFallback();
        }
        const retryMs = this._sseFailures >= 2 ? 30000 : 15000;
        this._reconnectTimeout = setTimeout(() => {
          if (this.isAuthenticated()) {
            if (!this._sseSource || this._sseSource.readyState === 2) {
              this.initSseStream();
            }
          }
        }, retryMs);
      };
    } catch (e) {
      console.warn('SSE stream initialization failed or unsupported:', e);
      this._startPollingFallback();
    } finally {
      this._sseConnecting = false;
    }
  }
}

export const state = new Store();
