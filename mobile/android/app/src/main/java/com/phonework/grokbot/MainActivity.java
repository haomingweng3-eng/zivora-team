package com.phonework.grokbot;

import android.Manifest;
import android.content.Intent;
import java.util.concurrent.ConcurrentLinkedQueue;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    private final ConcurrentLinkedQueue<Intent> inbound = new ConcurrentLinkedQueue<>();

    public Intent nextInbound() { return inbound.poll(); }

    private void acceptIntent(Intent intent) {
        if (intent == null || (intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return;
        String action = intent.getAction();
        if (Intent.ACTION_SEND.equals(action) || Intent.ACTION_SEND_MULTIPLE.equals(action)
                || "com.phonework.grokbot.NOTICE".equals(action)) {
            inbound.add(intent);
            if (getBridge() != null) getBridge().triggerWindowJSEvent("phonework-inbound", "{}");
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        acceptIntent(intent);
    }

    private static long lastRendererRecovery;

    static boolean mayRestoreRenderer() {
        long now = android.os.SystemClock.elapsedRealtime();
        if (lastRendererRecovery != 0 && now - lastRendererRecovery < 30000) return false;
        lastRendererRecovery = now;
        return true;
    }

    private static final int REQ_POST_NOTIFICATIONS = 1001;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(MobileUseBridgePlugin.class);
        super.onCreate(savedInstanceState);
        getBridge().addWebViewListener(new com.getcapacitor.WebViewListener() {
            @Override public boolean onRenderProcessGone(android.webkit.WebView view, android.webkit.RenderProcessGoneDetail detail) {
                if (view.getParent() instanceof android.view.ViewGroup parent) parent.removeView(view);
                view.destroy();
                if (!isFinishing() && !isDestroyed()) {
                    if (mayRestoreRenderer()) recreate();
                    else finish();
                }
                return true;
            }
        });
        if (savedInstanceState == null) acceptIntent(getIntent());
        // Ensure WebView always sits cleanly below the Android status bar (prevents UI overlap)
        WindowCompat.setDecorFitsSystemWindows(getWindow(), true);
        boolean desktopStyle = getPackageName().endsWith(".zivora");
        getWindow().setStatusBarColor(Color.parseColor(desktopStyle ? "#121212" : "#F2F2F7"));
        if (desktopStyle) getWindow().setNavigationBarColor(Color.parseColor("#121212"));
        WindowInsetsControllerCompat controller =
            WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
        if (controller != null) {
            controller.setAppearanceLightStatusBars(!desktopStyle);
            controller.setAppearanceLightNavigationBars(!desktopStyle);
        }

        // Clear stale WebView HTTP cache on launch so APK upgrades immediately load the new UI bundle
        if (getBridge() != null && getBridge().getWebView() != null) {
            getBridge().getWebView().clearCache(true);
        }

        // Request POST_NOTIFICATIONS on Android 13+ so V0Service foreground notification stays visible
        if (!getPackageName().endsWith(".zivora") && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
                ActivityCompat.requestPermissions(
                    this,
                    new String[] { Manifest.permission.POST_NOTIFICATIONS },
                    REQ_POST_NOTIFICATIONS
                );
            }
        }
    }
}
