/**
 * Fail-closed startup guard for Android release builds.
 * Never accepts OMNEA_ALLOW_DEV_URL=1 or local dev hosts.
 */
const { validateAndroidApiBaseUrl } = require('./validate-api-url');

try {
  const res = validateAndroidApiBaseUrl({ releaseBuild: true });
  console.log(`✓ Release API origin verified: ${res.origin}`);
} catch (err) {
  console.error(err.message || String(err));
  process.exit(1);
}
