/**
 * Strict fail-closed validator for Android Capacitor OMNEA_API_BASE_URL.
 * Enforces https:// and blocks local dev hosts unless OMNEA_ALLOW_DEV_URL=1
 * on a non-release build (release builds never accept OMNEA_ALLOW_DEV_URL=1).
 */

const DEV_ONLY_HOSTS = new Set([
  'localhost',
  '127.0.0.1',
  '10.0.2.2',
  '0.0.0.0',
  '::1',
  '[::1]'
]);

function isDevHost(hostname) {
  const host = String(hostname || '').trim().toLowerCase().replace(/^\[|\]$/g, '');
  if (!host) return false;
  return DEV_ONLY_HOSTS.has(host) || host === '::1' || host.endsWith('.localhost');
}

function validateAndroidApiBaseUrl({
  apiBaseUrl = process.env.OMNEA_API_BASE_URL,
  allowDevUrl = process.env.OMNEA_ALLOW_DEV_URL,
  releaseBuild = process.env.OMNEA_RELEASE_BUILD === '1' || process.argv.includes('--release')
} = {}) {
  const raw = String(apiBaseUrl || '').trim();
  const devFlag = String(allowDevUrl || '').trim() === '1';
  const isRelease = Boolean(releaseBuild);
  const failPrefix = isRelease ? 'RELEASE BUILD FAILED' : 'ANDROID BUILD FAILED';

  if (isRelease && devFlag) {
    throw new Error(
      `${failPrefix}: OMNEA_ALLOW_DEV_URL=1 is strictly forbidden for Android release builds.`
    );
  }

  if (!raw) {
    throw new Error(
      `${failPrefix}: OMNEA_API_BASE_URL is required for every Android build and must use https://<domain>.`
    );
  }

  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    throw new Error(
      `${failPrefix}: OMNEA_API_BASE_URL is not a valid URL ("${raw}"). Expected https://<domain>.`
    );
  }

  if (parsed.protocol !== 'https:' || !parsed.hostname) {
    throw new Error(
      `${failPrefix}: OMNEA_API_BASE_URL must use https:// (got "${raw}").`
    );
  }

  if (isDevHost(parsed.hostname)) {
    if (isRelease) {
      throw new Error(
        `${failPrefix}: OMNEA_API_BASE_URL cannot point to local dev host "${parsed.hostname}" in release builds (OMNEA_ALLOW_DEV_URL=1 is ignored/forbidden in release).`
      );
    }
    if (!devFlag) {
      throw new Error(
        `${failPrefix}: OMNEA_API_BASE_URL points to local dev host "${parsed.hostname}". Set an https://<domain> URL, or pass OMNEA_ALLOW_DEV_URL=1 explicitly for debug-only USB testing.`
      );
    }
  }

  return {
    origin: parsed.origin,
    hostname: parsed.hostname,
    isDevOverride: devFlag && isDevHost(parsed.hostname)
  };
}

module.exports = {
  DEV_ONLY_HOSTS,
  isDevHost,
  validateAndroidApiBaseUrl
};

if (require.main === module) {
  try {
    const res = validateAndroidApiBaseUrl();
    const label = res.isDevOverride ? 'Android dev override' : 'Android API origin';
    console.log(`✓ ${label} verified: ${res.origin}`);
  } catch (err) {
    console.error(err.message || String(err));
    process.exit(1);
  }
}
