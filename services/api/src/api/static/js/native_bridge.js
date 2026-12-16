/**
 * Omnea Native Mobile Capabilities Bridge (native_bridge.js)
 * Safe wrappers around Capacitor 7 native plugins:
 *   - @capacitor/push-notifications (FCM token lifecycle & validated deep links)
 *   - @capgo/capacitor-native-biometric (fail-closed Keystore unlock & high-risk confirmation)
 *   - @capawesome/capacitor-file-picker (sandboxed quote & TPRM document selection)
 */

const BIOMETRIC_PREF_KEY = 'omnea_biometric_enabled';
const SAFE_APP_LINK_RE = /^\/app(?:\/[a-zA-Z0-9._~/-]*)?$/;
const DEFAULT_MAX_FILE_BYTES = 50 * 1024 * 1024;

let activePushToken = '';
let pushListenersBound = false;

export function sanitizeDeepLink(rawLink) {
  const cleaned = String(rawLink || '').trim().replace(/^#/, '');
  if (SAFE_APP_LINK_RE.test(cleaned)) {
    return cleaned;
  }
  return null;
}

export function isCapacitorNative() {
  if (typeof window === 'undefined' || !window.Capacitor) return false;
  if (typeof window.Capacitor.isNativePlatform === 'function') {
    return Boolean(window.Capacitor.isNativePlatform());
  }
  return Boolean(window.Capacitor.Plugins && !window.procureDesktop);
}

export function getPlatformName() {
  const capPlatform = window.Capacitor?.getPlatform?.();
  if (capPlatform === 'android' || capPlatform === 'ios') {
    return capPlatform;
  }
  return 'web';
}

function getPushPlugin() {
  return window.Capacitor?.Plugins?.PushNotifications || null;
}

function getBiometricPlugin() {
  return window.Capacitor?.Plugins?.NativeBiometric || null;
}

function getFilePickerPlugin() {
  return window.Capacitor?.Plugins?.FilePicker || null;
}

// =============================================================================
// Biometric Unlock Bridge
// =============================================================================

export function isBiometricEnabled() {
  return localStorage.getItem(BIOMETRIC_PREF_KEY) === '1';
}

export function setBiometricEnabled(enabled) {
  if (enabled) {
    localStorage.setItem(BIOMETRIC_PREF_KEY, '1');
  } else {
    localStorage.removeItem(BIOMETRIC_PREF_KEY);
  }
}

export async function isBiometricAvailable() {
  const plugin = getBiometricPlugin();
  if (!plugin || typeof plugin.isAvailable !== 'function') {
    return { available: false, reason: 'unavailable' };
  }
  try {
    const res = await plugin.isAvailable();
    return {
      available: Boolean(res?.isAvailable),
      biometryType: res?.biometryType ?? null
    };
  } catch (err) {
    return { available: false, reason: err?.message || 'unavailable' };
  }
}

export async function verifyBiometricIdentity(reason = 'Verify your identity to unlock Omnea') {
  const plugin = getBiometricPlugin();
  if (!plugin || typeof plugin.verifyIdentity !== 'function') {
    return { ok: false, error: 'Biometric hardware unavailable on this device.' };
  }
  try {
    await plugin.verifyIdentity({
      reason,
      title: 'Omnea Security Verification',
      subtitle: 'Biometric authentication required',
      description: reason,
      negativeButtonText: 'Cancel'
    });
    return { ok: true };
  } catch (err) {
    return {
      ok: false,
      error: err?.message || 'Biometric verification cancelled or failed.'
    };
  }
}

// =============================================================================
// Push Notification Bridge
// =============================================================================

export function isPushSupported() {
  return Boolean(getPushPlugin() && isCapacitorNative());
}

export function getActivePushToken() {
  return activePushToken;
}

export async function getPushPermissionState() {
  const plugin = getPushPlugin();
  if (!plugin || typeof plugin.checkPermissions !== 'function') {
    return 'unavailable';
  }
  try {
    const status = await plugin.checkPermissions();
    return status?.receive || 'prompt';
  } catch {
    return 'unavailable';
  }
}

export function bindPushListeners({
  onToken = null,
  onNotificationReceived = null,
  onNotificationAction = null
} = {}) {
  const plugin = getPushPlugin();
  if (!plugin || !isCapacitorNative() || pushListenersBound || typeof plugin.addListener !== 'function') {
    return;
  }
  pushListenersBound = true;

  plugin.addListener('registration', async (tokenObj) => {
    const value = String(tokenObj?.value || '').trim();
    if (!value) return;
    activePushToken = value;
    if (typeof onToken === 'function') {
      try {
        await onToken(value, getPlatformName());
      } catch (err) {
        console.warn('Push token backend registration failed:', err);
      }
    }
  });

  plugin.addListener('registrationError', (err) => {
    console.warn('Native push registration error:', err?.error || err);
  });

  plugin.addListener('pushNotificationReceived', (notification) => {
    if (typeof onNotificationReceived === 'function') {
      onNotificationReceived({
        title: String(notification?.title || 'Omnea Notification'),
        body: String(notification?.body || ''),
        link: sanitizeDeepLink(notification?.data?.link)
      });
    }
  });

  plugin.addListener('pushNotificationActionPerformed', (event) => {
    const safePath = sanitizeDeepLink(event?.notification?.data?.link) || '/app';
    if (typeof onNotificationAction === 'function') {
      onNotificationAction(safePath);
    }
  });
}

export async function initPushNotifications({
  onToken = null,
  onNotificationReceived = null,
  onNotificationAction = null,
  promptUser = true
} = {}) {
  const plugin = getPushPlugin();
  if (!plugin || !isCapacitorNative()) {
    return { registered: false, status: 'unavailable' };
  }

  bindPushListeners({ onToken, onNotificationReceived, onNotificationAction });

  try {
    let receiveStatus = await getPushPermissionState();
    if (receiveStatus === 'prompt' && promptUser && typeof plugin.requestPermissions === 'function') {
      const permRes = await plugin.requestPermissions();
      receiveStatus = permRes?.receive || 'denied';
    }
    if (receiveStatus === 'granted' && typeof plugin.register === 'function') {
      await plugin.register();
      return { registered: true, status: receiveStatus };
    }
    return { registered: false, status: receiveStatus };
  } catch (err) {
    console.warn('Push permission/register failed cleanly:', err);
    return { registered: false, status: 'error' };
  }
}

export async function unregisterPushNotifications(unregisterCallback = null) {
  const tokenToRevoke = activePushToken;
  activePushToken = '';
  if (typeof unregisterCallback === 'function') {
    try {
      await unregisterCallback(tokenToRevoke);
    } catch (err) {
      console.warn('Device push unregister error:', err);
    }
  }
  const plugin = getPushPlugin();
  if (plugin && typeof plugin.removeAllListeners === 'function') {
    try {
      await plugin.removeAllListeners();
    } catch {
      // ignore plugin cleanup errors
    }
  }
  pushListenersBound = false;
}

// =============================================================================
// Native File Picker Bridge
// =============================================================================

export function isNativeFilePickerAvailable() {
  const plugin = getFilePickerPlugin();
  return Boolean(plugin && typeof plugin.pickFiles === 'function' && isCapacitorNative());
}

function base64ToUint8Array(base64Str) {
  const raw = String(base64Str || '').replace(/^data:[^;]+;base64,/, '');
  const binary = atob(raw);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

export async function pickNativeAttachment({
  types = ['application/pdf', 'image/png', 'image/jpeg', 'image/webp'],
  maxSizeBytes = DEFAULT_MAX_FILE_BYTES
} = {}) {
  const plugin = getFilePickerPlugin();
  if (!plugin || typeof plugin.pickFiles !== 'function') {
    return null;
  }

  let res;
  try {
    res = await plugin.pickFiles({
      types,
      limit: 1,
      readData: true
    });
  } catch (err) {
    const msg = String(err?.message || '').toLowerCase();
    if (msg.includes('cancel') || msg.includes('dismiss')) {
      return null;
    }
    throw err;
  }

  const picked = res?.files?.[0];
  if (!picked) return null;

  const mimeType = String(picked.mimeType || 'application/octet-stream').toLowerCase();
  const fileName = String(picked.name || 'attachment.pdf');
  const lowerName = fileName.toLowerCase();
  const allowedExts = ['.pdf', '.png', '.jpg', '.jpeg', '.webp'];
  const matchesMime = types.includes(mimeType);
  const matchesExt = allowedExts.some((ext) => lowerName.endsWith(ext));
  if (!matchesMime && !matchesExt) {
    throw new Error('Unsupported file type selected. Please choose a PDF or image file.');
  }

  let fileObj = null;
  if (picked.blob instanceof Blob) {
    fileObj = new File([picked.blob], fileName, { type: mimeType });
  } else if (picked.data) {
    const bytes = base64ToUint8Array(picked.data);
    fileObj = new File([bytes], fileName, { type: mimeType });
  } else {
    throw new Error('Unable to read selected file bytes.');
  }

  if (fileObj.size <= 0) {
    throw new Error('Selected file is empty.');
  }
  if (fileObj.size > maxSizeBytes) {
    throw new Error(`Selected file exceeds the ${Math.round(maxSizeBytes / (1024 * 1024))}MB limit.`);
  }

  return fileObj;
}

export const nativeBridge = {
  isCapacitorNative,
  getPlatformName,
  sanitizeDeepLink,
  isBiometricEnabled,
  setBiometricEnabled,
  isBiometricAvailable,
  verifyBiometricIdentity,
  isPushSupported,
  getActivePushToken,
  getPushPermissionState,
  initPushNotifications,
  bindPushListeners,
  unregisterPushNotifications,
  isNativeFilePickerAvailable,
  pickNativeAttachment
};
