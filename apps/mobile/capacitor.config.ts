import type { CapacitorConfig } from '@capacitor/cli';
import fs from 'fs';
import path from 'path';

const pkgJson = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, 'package.json'), 'utf8')
);

const appName = (process.env.OMNEA_MOBILE_APP_NAME || pkgJson.appName || 'Omnea').trim();
const { validateAndroidApiBaseUrl } = require('./scripts/validate-api-url');
const validatedApi = validateAndroidApiBaseUrl();
const allowNavigation: string[] = [validatedApi.hostname];

const config: CapacitorConfig = {
  appId: 'com.omnea.procura',
  appName,
  webDir: 'www',
  server: {
    androidScheme: 'https',
    cleartext: false,
    allowNavigation
  },
  android: {
    allowMixedContent: false,
    webContentsDebuggingEnabled: false
  },
  plugins: {
    SplashScreen: {
      launchShowDuration: 1200,
      launchAutoHide: true,
      backgroundColor: '#0f172a',
      androidScaleType: 'CENTER_CROP',
      showSpinner: false
    },
    PushNotifications: {
      presentationOptions: ['badge', 'sound', 'alert']
    }
  }
};

export default config;
