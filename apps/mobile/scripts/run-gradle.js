/**
 * Run Android Gradle tasks with automatic JDK 21 and Android SDK resolution.
 */
const { spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const task = process.argv[2] || 'assembleDebug';
const MOBILE_ROOT = path.resolve(__dirname, '..');
const ANDROID_DIR = path.join(MOBILE_ROOT, 'android');

function findJavaHome() {
  if (process.env.JAVA_HOME && fs.existsSync(path.join(process.env.JAVA_HOME, 'bin', 'java.exe'))) {
    return process.env.JAVA_HOME;
  }
  const userProfile = process.env.USERPROFILE || '';
  const candidates = [
    path.join('C:', 'Program Files', 'Android', 'Android Studio', 'jbr'),
    path.join(userProfile, '.jdks', 'openjdk-21.0.2')
  ];
  for (const dir of candidates) {
    if (fs.existsSync(path.join(dir, 'bin', 'java.exe'))) return dir;
  }
  const jdksRoot = path.join(userProfile, '.jdks');
  if (fs.existsSync(jdksRoot)) {
    for (const entry of fs.readdirSync(jdksRoot)) {
      const full = path.join(jdksRoot, entry);
      if (fs.existsSync(path.join(full, 'bin', 'java.exe'))) return full;
    }
  }
  return process.env.JAVA_HOME || '';
}

function findAndroidSdk() {
  for (const key of ['ANDROID_HOME', 'ANDROID_SDK_ROOT']) {
    if (process.env[key] && fs.existsSync(process.env[key])) return process.env[key];
  }
  const localAppData = process.env.LOCALAPPDATA || '';
  const fallback = path.join(localAppData, 'Android', 'Sdk');
  return fs.existsSync(fallback) ? fallback : '';
}

const env = { ...process.env };
const javaHome = findJavaHome();
if (javaHome) {
  env.JAVA_HOME = javaHome;
  env.PATH = `${path.join(javaHome, 'bin')}${path.delimiter}${env.PATH || ''}`;
}
const androidSdk = findAndroidSdk();
if (androidSdk) {
  env.ANDROID_HOME = androidSdk;
  env.ANDROID_SDK_ROOT = androidSdk;
}

const gradleCmd = process.platform === 'win32' ? 'gradlew.bat' : './gradlew';
const res = spawnSync(gradleCmd, [task, '--no-daemon'], {
  cwd: ANDROID_DIR,
  env,
  stdio: 'inherit',
  shell: process.platform === 'win32'
});
process.exit(res.status ?? 1);
