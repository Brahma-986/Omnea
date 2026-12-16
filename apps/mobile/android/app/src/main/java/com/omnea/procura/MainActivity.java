package com.omnea.procura;

import android.graphics.Color;
import android.os.Bundle;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import com.getcapacitor.BridgeActivity;
import java.util.Locale;

public class MainActivity extends BridgeActivity {
    private volatile float insetTopDp = 0f;
    private volatile float insetBottomDp = 0f;
    private volatile float insetLeftDp = 0f;
    private volatile float insetRightDp = 0f;

    @Override
    @SuppressWarnings("deprecation")
    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        // Block screenshots, screen recordings, and recents switcher thumbnails of sensitive procurement data
        getWindow()
            .setFlags(
                WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE);
        // Reject obscured overlay touches (tapjacking defense)
        getWindow().getDecorView().setFilterTouchesWhenObscured(true);

        // Seamless edge-to-edge rendering: keep system bars transparent and let CSS pad headers/bottom nav
        // using real physical insets while only resizing the root view for the soft keyboard (IME).
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(Color.TRANSPARENT);

        WindowInsetsControllerCompat controller =
            WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
        if (controller != null) {
            controller.setAppearanceLightStatusBars(true);
            controller.setAppearanceLightNavigationBars(true);
        }

        if (getBridge() != null && getBridge().getWebView() != null) {
            WebView webView = getBridge().getWebView();
            webView.addJavascriptInterface(new InsetsBridge(), "OmneaInsets");
        }

        View rootContent = findViewById(android.R.id.content);
        if (rootContent != null) {
            rootContent.setBackgroundColor(Color.TRANSPARENT);
            ViewCompat.setOnApplyWindowInsetsListener(
                rootContent,
                (v, windowInsets) -> {
                    Insets sysBars =
                        windowInsets.getInsets(
                            WindowInsetsCompat.Type.systemBars()
                                | WindowInsetsCompat.Type.displayCutout());
                    Insets ime = windowInsets.getInsets(WindowInsetsCompat.Type.ime());

                    float density = getResources().getDisplayMetrics().density;
                    if (density <= 0f) {
                        density = 1f;
                    }
                    insetTopDp = sysBars.top / density;
                    insetBottomDp = sysBars.bottom / density;
                    insetLeftDp = sysBars.left / density;
                    insetRightDp = sysBars.right / density;

                    int extraImeBottom = Math.max(0, ime.bottom - sysBars.bottom);
                    v.setPadding(sysBars.left, 0, sysBars.right, extraImeBottom);
                    return WindowInsetsCompat.CONSUMED;
                });
            ViewCompat.requestApplyInsets(rootContent);
        }
    }

    private final class InsetsBridge {
        @JavascriptInterface
        public String getInsets() {
            return String.format(
                Locale.US,
                "{\"top\":%.2f,\"bottom\":%.2f,\"left\":%.2f,\"right\":%.2f}",
                insetTopDp,
                insetBottomDp,
                insetLeftDp,
                insetRightDp);
        }

        @JavascriptInterface
        public void setLightSystemBars(boolean light) {
            runOnUiThread(
                () -> {
                    WindowInsetsControllerCompat controller =
                        WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
                    if (controller != null) {
                        controller.setAppearanceLightStatusBars(light);
                        controller.setAppearanceLightNavigationBars(light);
                    }
                });
        }
    }
}
