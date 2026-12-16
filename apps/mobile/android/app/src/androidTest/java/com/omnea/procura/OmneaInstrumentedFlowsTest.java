package com.omnea.procura;

import static org.junit.Assert.*;

import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.security.NetworkSecurityPolicy;
import android.service.notification.StatusBarNotification;
import android.util.Log;
import android.view.View;
import android.view.WindowManager;
import android.webkit.WebView;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import androidx.test.uiautomator.By;
import androidx.test.uiautomator.UiDevice;
import androidx.test.uiautomator.UiObject2;
import androidx.test.uiautomator.Until;
import com.capacitorjs.plugins.pushnotifications.PushNotificationsPlugin;
import com.google.android.gms.tasks.Tasks;
import com.google.firebase.messaging.FirebaseMessaging;
import com.google.firebase.messaging.RemoteMessage;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.Assume;
import org.junit.Test;
import org.junit.runner.RunWith;

/**
 * Android instrumented hardening & WebView smoke flows for Omnea Mobile.
 */
@RunWith(AndroidJUnit4.class)
public class OmneaInstrumentedFlowsTest {

    @Test
    public void testPackageAndHardeningInvariants() {
        Context appContext = InstrumentationRegistry.getInstrumentation().getTargetContext();
        assertEquals("com.omnea.procura", appContext.getPackageName());

        ApplicationInfo appInfo = appContext.getApplicationInfo();
        assertEquals(
            "allowBackup must be disabled in AndroidManifest",
            0,
            appInfo.flags & ApplicationInfo.FLAG_ALLOW_BACKUP
        );
        assertFalse(
            "Cleartext HTTP traffic must remain disabled",
            NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted()
        );
    }

    @Test
    public void testMainActivityEnforcesFlagSecureRendersWebViewAndHandlesDeepLinkIntent() {
        try (ActivityScenario<MainActivity> scenario = ActivityScenario.launch(MainActivity.class)) {
            UiDevice device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation());
            boolean appWindowVisible = device.wait(
                Until.hasObject(By.pkg("com.omnea.procura")),
                30000L
            );
            assertTrue("MainActivity window must be visible on launch", appWindowVisible);

            scenario.onActivity(activity -> {
                int flags = activity.getWindow().getAttributes().flags;
                assertTrue(
                    "MainActivity must enforce WindowManager.LayoutParams.FLAG_SECURE",
                    (flags & WindowManager.LayoutParams.FLAG_SECURE) != 0
                );
                assertTrue(
                    "MainActivity must reject obscured overlay touches (tapjacking defense)",
                    activity.getWindow().getDecorView().getFilterTouchesWhenObscured()
                );
                WebView webView = activity.getBridge().getWebView();
                assertNotNull("Capacitor Bridge WebView must be initialized", webView);
                assertEquals(View.VISIBLE, webView.getVisibility());
                assertTrue(
                    "WebView must serve bundled app origin over https://localhost",
                    webView.getUrl() != null && webView.getUrl().startsWith("https://localhost")
                );
            });

            Intent deepLinkIntent = new Intent(Intent.ACTION_VIEW, Uri.parse("https://localhost/#/app/requests"));
            deepLinkIntent.setPackage("com.omnea.procura");
            deepLinkIntent.putExtra("google.message_id", "instrumented-msg-1");
            deepLinkIntent.putExtra("link", "/app/requests");
            scenario.onActivity(activity -> {
                InstrumentationRegistry.getInstrumentation().callActivityOnNewIntent(activity, deepLinkIntent);
                int flags = activity.getWindow().getAttributes().flags;
                assertTrue((flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
                WebView webView = activity.getBridge().getWebView();
                assertNotNull(webView);
                assertFalse(webView.getUrl().contains("evil.example"));
            });
            assertTrue("Instrumented test verified API >= 26 compatibility", Build.VERSION.SDK_INT >= 26);
        }
    }

    @Test
    public void testFcmTokenRegistrationAndPushNotificationDeepLink() throws Exception {
        Bundle args = InstrumentationRegistry.getArguments();
        String testEmail = args.getString("omnea_test_email", "");
        String testPassword = args.getString("omnea_test_password", "");
        String testRequestId = args.getString("omnea_test_request_id", "");
        Assume.assumeFalse(
            "Pass -e omnea_test_email / omnea_test_password / omnea_test_request_id to run live FCM API test",
            testEmail.isEmpty() || testPassword.isEmpty() || testRequestId.isEmpty()
        );

        Context targetCtx = InstrumentationRegistry.getInstrumentation().getTargetContext();
        UiDevice device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation());

        // 1. Obtain live FCM token from FirebaseMessaging + Google Play Services
        String fcmToken = Tasks.await(FirebaseMessaging.getInstance().getToken(), 30, TimeUnit.SECONDS);
        assertNotNull("FCM registration token must not be null", fcmToken);
        assertTrue("FCM registration token must be valid (>32 chars)", fcmToken.length() > 32);
        Log.i("OmneaFcmTest", "FCM_TOKEN_RECEIVED length=" + fcmToken.length() + " prefix=" + fcmToken.substring(0, 10));

        try (ActivityScenario<MainActivity> scenario = ActivityScenario.launch(MainActivity.class)) {
            assertTrue(
                "MainActivity must open",
                device.wait(Until.hasObject(By.pkg("com.omnea.procura")), 30000L)
            );

            // 2. Sign in inside WebView so _setupMobileBridge registers the FCM token with backend API
            String safeEmail = testEmail.replace("\\", "\\\\").replace("'", "\\'");
            String safePass = testPassword.replace("\\", "\\\\").replace("'", "\\'");
            long deadline = System.currentTimeMillis() + 30000L;
            boolean loginDispatched = false;
            while (System.currentTimeMillis() < deadline && !loginDispatched) {
                AtomicReference<String> res = new AtomicReference<>("");
                scenario.onActivity(act -> {
                    WebView wv = act.getBridge().getWebView();
                    wv.evaluateJavascript(
                        "(function(){"
                            + "if(window.__omnea&&window.__omnea.state&&window.__omnea.state.isAuthenticated()){"
                            + "window.__omnea.state.clearSession();window.location.hash='#/login';"
                            + "return 'LOGOUT_FIRST';"
                            + "}"
                            + "const e=document.querySelector('#login-email');"
                            + "const p=document.querySelector('#login-password');"
                            + "const f=document.querySelector('#login-form');"
                            + "if(!e||!p||!f){if(window.location.hash!=='#/login'){window.location.hash='#/login';}return 'WAIT';}"
                            + "e.value='" + safeEmail + "';"
                            + "p.value='" + safePass + "';"
                            + "f.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));"
                            + "return 'SUBMITTED';"
                            + "})()",
                        res::set
                    );
                });
                Thread.sleep(700L);
                if (res.get() != null && res.get().contains("SUBMITTED")) {
                    loginDispatched = true;
                }
            }
            assertTrue("Login form must render and submit in WebView", loginDispatched);

            // Wait for authenticated app shell + device registration via POST /api/v1/notifications/devices
            boolean deviceRegistered = false;
            long apiDeadline = System.currentTimeMillis() + 35000L;
            while (System.currentTimeMillis() < apiDeadline && !deviceRegistered) {
                AtomicReference<String> urlRef = new AtomicReference<>("");
                AtomicReference<String> checkRef = new AtomicReference<>("");
                scenario.onActivity(act -> {
                    WebView wv = act.getBridge().getWebView();
                    urlRef.set(wv.getUrl() != null ? wv.getUrl() : "");
                    if (wv.getUrl() != null && wv.getUrl().contains("#/app")) {
                        wv.evaluateJavascript(
                            "(function(){"
                                + "if(window.__omneaTestDevices) return window.__omneaTestDevices;"
                                + "if(window.__omnea&&window.__omnea.notificationsApi&&!window.__omneaTestFetching){"
                                + "window.__omneaTestFetching=true;"
                                + "window.__omnea.notificationsApi.getDevices().then(function(devs){"
                                + "if(devs&&devs.length>0){window.__omneaTestDevices=JSON.stringify(devs);}"
                                + "window.__omneaTestFetching=false;"
                                + "}).catch(function(e){window.__omneaTestFetching=false;});"
                                + "}"
                                + "return 'PENDING';"
                                + "})()",
                            checkRef::set
                        );
                    }
                });
                Thread.sleep(1200L);
                String rawDevs = checkRef.get() != null ? checkRef.get() : "";
                if (urlRef.get().contains("#/app") && rawDevs.contains("android") && rawDevs.contains("is_active")) {
                    deviceRegistered = true;
                    Log.i("OmneaFcmTest", "API_DEVICE_REGISTERED devices=" + rawDevs);
                }
            }
            assertTrue("Authenticated app must register Android FCM token with /api/v1/notifications/devices", deviceRegistered);

            // 3. Background the app and dispatch a push notification with deep link /app/requests/<id>
            device.pressHome();
            Thread.sleep(1000L);

            Bundle msgBundle = new Bundle();
            msgBundle.putString("google.message_id", "omnea-fcm-e2e-" + System.currentTimeMillis());
            msgBundle.putString("from", "omnea-fcm-e2e");
            msgBundle.putString("gcm.notification.e", "1");
            msgBundle.putString("gcm.notification.title", "Approval Required");
            msgBundle.putString("gcm.notification.body", "Request ready for review");
            msgBundle.putString("link", "/app/requests/" + testRequestId);
            RemoteMessage remoteMessage = new RemoteMessage(msgBundle);
            PushNotificationsPlugin.sendRemoteMessage(remoteMessage);
            Log.i("OmneaFcmTest", "TEST_PUSH_DISPATCHED link=/app/requests/" + testRequestId);

            // 4. Verify Android NotificationManager shows the system notification
            NotificationManager nm = (NotificationManager) targetCtx.getSystemService(Context.NOTIFICATION_SERVICE);
            boolean notifPosted = false;
            long notifDeadline = System.currentTimeMillis() + 10000L;
            while (System.currentTimeMillis() < notifDeadline && !notifPosted) {
                for (StatusBarNotification sbn : nm.getActiveNotifications()) {
                    CharSequence title = sbn.getNotification().extras.getCharSequence(android.app.Notification.EXTRA_TITLE);
                    if (title != null && title.toString().contains("Approval Required")) {
                        notifPosted = true;
                        break;
                    }
                }
                if (!notifPosted) Thread.sleep(400L);
            }
            assertTrue("System tray notification must be displayed", notifPosted);
            Log.i("OmneaFcmTest", "SYSTEM_NOTIFICATION_VISIBLE title=Approval Required");

            // 5. Open notification shade, tap the notification, and verify WebView opens request deep link
            device.openNotification();
            UiObject2 notifObj = device.wait(Until.findObject(By.textContains("Approval Required")), 10000L);
            assertNotNull("Notification 'Approval Required' must appear in shade", notifObj);
            notifObj.click();

            assertTrue(
                "Tapping notification must return Omnea to foreground",
                device.wait(Until.hasObject(By.pkg("com.omnea.procura")), 15000L)
            );

            boolean deepLinkOpened = false;
            long navDeadline = System.currentTimeMillis() + 15000L;
            while (System.currentTimeMillis() < navDeadline && !deepLinkOpened) {
                AtomicReference<String> currentUrl = new AtomicReference<>("");
                scenario.onActivity(act -> {
                    WebView wv = act.getBridge().getWebView();
                    if (wv != null && wv.getUrl() != null) {
                        currentUrl.set(wv.getUrl());
                    }
                });
                String u = currentUrl.get();
                if (u != null && u.contains("/app/requests/" + testRequestId)) {
                    deepLinkOpened = true;
                    Log.i("OmneaFcmTest", "DEEP_LINK_OPENED url=" + u);
                    break;
                }
                Thread.sleep(500L);
            }
            assertTrue("WebView must navigate to request deep link /app/requests/" + testRequestId, deepLinkOpened);
        }
    }

    @Test
    public void testRegisterFcmTokenForRealPush() throws Exception {
        Bundle args = InstrumentationRegistry.getArguments();
        String testEmail = args.getString("omnea_test_email", "");
        String testPassword = args.getString("omnea_test_password", "");
        Assume.assumeFalse(
            "Pass -e omnea_test_email / omnea_test_password to register live FCM token",
            testEmail.isEmpty() || testPassword.isEmpty()
        );

        UiDevice device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation());
        String fcmToken = Tasks.await(FirebaseMessaging.getInstance().getToken(), 30, TimeUnit.SECONDS);
        assertNotNull("FCM registration token must not be null", fcmToken);
        assertTrue("FCM registration token must be valid (>32 chars)", fcmToken.length() > 32);
        Log.i("OmneaFcmTest", "FCM_TOKEN_RECEIVED length=" + fcmToken.length());

        try (ActivityScenario<MainActivity> scenario = ActivityScenario.launch(MainActivity.class)) {
            assertTrue(
                "MainActivity must open",
                device.wait(Until.hasObject(By.pkg("com.omnea.procura")), 30000L)
            );

            String safeEmail = testEmail.replace("\\", "\\\\").replace("'", "\\'");
            String safePass = testPassword.replace("\\", "\\\\").replace("'", "\\'");
            long deadline = System.currentTimeMillis() + 30000L;
            boolean loginDispatched = false;
            while (System.currentTimeMillis() < deadline && !loginDispatched) {
                UiObject2 anrWait = device.findObject(By.res("android:id/aerr_wait"));
                if (anrWait != null) anrWait.click();

                AtomicReference<String> res = new AtomicReference<>("");
                scenario.onActivity(act -> {
                    WebView wv = act.getBridge().getWebView();
                    if (wv == null) return;
                    wv.evaluateJavascript(
                        "(function(){"
                            + "if(window.__omnea&&window.__omnea.state&&window.__omnea.state.isAuthenticated()){"
                            + "window.__omnea.state.clearSession();window.location.hash='#/login';"
                            + "return 'LOGOUT_FIRST';"
                            + "}"
                            + "const e=document.querySelector('#login-email');"
                            + "const p=document.querySelector('#login-password');"
                            + "const f=document.querySelector('#login-form');"
                            + "if(!e||!p||!f){if(window.location.hash!=='#/login'){window.location.hash='#/login';}return 'WAIT';}"
                            + "e.value='" + safeEmail + "';"
                            + "p.value='" + safePass + "';"
                            + "f.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));"
                            + "return 'SUBMITTED';"
                            + "})()",
                        res::set
                    );
                });
                Thread.sleep(700L);
                if (res.get() != null && res.get().contains("SUBMITTED")) {
                    loginDispatched = true;
                }
            }
            assertTrue("Login form must render and submit in WebView", loginDispatched);

            boolean deviceRegistered = false;
            long apiDeadline = System.currentTimeMillis() + 75000L;
            while (System.currentTimeMillis() < apiDeadline && !deviceRegistered) {
                for (String allowRes : new String[] {
                    "com.android.permissioncontroller:id/permission_allow_button",
                    "com.android.permissioncontroller:id/permission_allow_one_time_button"
                }) {
                    UiObject2 allowBtn = device.findObject(By.res(allowRes));
                    if (allowBtn != null) {
                        allowBtn.click();
                        Thread.sleep(600L);
                    }
                }
                UiObject2 allowTextBtn = device.findObject(By.text("Allow"));
                if (allowTextBtn == null) {
                    allowTextBtn = device.findObject(By.text("ALLOW"));
                }
                if (allowTextBtn != null) {
                    allowTextBtn.click();
                    Thread.sleep(600L);
                }

                AtomicReference<String> urlRef = new AtomicReference<>("");
                AtomicReference<String> checkRef = new AtomicReference<>("");
                scenario.onActivity(act -> {
                    WebView wv = act.getBridge().getWebView();
                    if (wv == null) return;
                    urlRef.set(wv.getUrl() != null ? wv.getUrl() : "");
                    if (wv.getUrl() != null && wv.getUrl().contains("#/app")) {
                        wv.evaluateJavascript(
                            "(function(){"
                                + "if(window.__omneaTestDevices) return window.__omneaTestDevices;"
                                + "if(window.__omnea&&window.__omnea.notificationsApi&&!window.__omneaTestFetching){"
                                + "window.__omneaTestFetching=true;"
                                + "window.__omnea.notificationsApi.getDevices().then(function(devs){"
                                + "if(devs&&devs.length>0){window.__omneaTestDevices=JSON.stringify(devs);}"
                                + "window.__omneaTestFetching=false;"
                                + "}).catch(function(e){window.__omneaTestFetching=false;});"
                                + "}"
                                + "return 'PENDING';"
                                + "})()",
                            checkRef::set
                        );
                    }
                });
                Thread.sleep(1200L);
                String rawDevs = checkRef.get() != null ? checkRef.get() : "";
                if (urlRef.get().contains("#/app") && rawDevs.contains("android") && rawDevs.contains("is_active")) {
                    deviceRegistered = true;
                    Log.i("OmneaFcmTest", "API_DEVICE_REGISTERED devices=" + rawDevs);
                }
            }
            assertTrue("Authenticated app must register Android FCM token with /api/v1/notifications/devices", deviceRegistered);
        }
    }
}
