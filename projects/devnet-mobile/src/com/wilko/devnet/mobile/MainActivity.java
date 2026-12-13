package com.wilko.devnet.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.List;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;

public final class MainActivity extends Activity {
    private static final int BACKGROUND = 0xff0c1423;
    private static final int PANEL = 0xff1b2b43;
    private static final int ACCENT = 0xffa9d0ff;
    private static final int MUTED = 0xffbac8dc;
    private static final String URL_KEY = "dashboard_url";

    private static final String CERT_ORIGIN = "certificate_origin";
    private static final String CERT_DIGEST = "certificate_sha256";

    private enum Section {
        DASHBOARD("Media"),
        ROUTER("Router tools"),
        DEV_NAS("DEV-NAS Tunnel"),
        DEV_ROUTER_UPDATES("Update from DEV-ROUTER"),
        NAS("NAS Files"),
        MEDIA("Media"),
        DEVICES("Devices"),
        DEVELOPMENT("Development"),
        AI("AI Workspace"),
        SETTINGS("Settings"),
        DIAGNOSTICS("Connection diagnostics");

        final String label;

        Section(String label) {
            this.label = label;
        }
    }

    private SharedPreferences preferences;
    private LinearLayout page;
    private ScrollView scroll;
    private Section current;
    private EditText urlField;
    private TextView diagnosticStatus;
    private Button diagnosticButton, updateButton;
    private SharedPreferences alerts;
    private final SharedPreferences.OnSharedPreferenceChangeListener alertListener = (prefs, key) -> {
        if (updateButton != null) updateButton.setText(UpdateAlerts.label(this));
    };
    private boolean checking;
    private String diagnosticResult;
    private EditText devNasHostField, devNasDownloadField;
    private TextView devNasStatus;
    private boolean devNasBusy;
    private String devNasResult;

    private static final int REQ_ALLOW_DEVROUTER_INSTALL = 3101;
    private JSONObject bundledFleetDefaults = new JSONObject();
    private EditText devRouterLanField, devRouterLteField;
    private TextView devRouterUpdateStatus;
    private boolean devRouterUpdateBusy;
    private String devRouterUpdateResult;
    private File pendingDevRouterApk;
    private String pendingDevRouterSha;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().setStatusBarColor(BACKGROUND);
        getWindow().setNavigationBarColor(BACKGROUND);
        preferences = getSharedPreferences("devnet", MODE_PRIVATE);
        loadBundledFleetDefaults();
        if (!preferences.contains(DevNasTunnel.PREF_HOST_KEY)) {
            String bundledNas = bundledDefault("dev_nas_ts_fqdn", "");
            if (!bundledNas.isEmpty()) {
                preferences.edit().putString(DevNasTunnel.PREF_HOST_KEY, bundledNas).apply();
            }
        }
        if (!preferences.getBoolean("shared_router_setup", false)) {
            if (dashboardUrl().isEmpty() || (SharedRouter.DASHBOARD.equals(dashboardUrl())
                    && !preferences.contains(CERT_DIGEST))) {
                useSharedRouter();
            }
            preferences.edit().putBoolean("shared_router_setup", true).apply();
        }
        alerts = getSharedPreferences(UpdateAlerts.PREFS, MODE_PRIVATE);
        UpdateAlerts.prepare(this);
        diagnosticResult = saved == null ? null : saved.getString("diagnostic");
        devNasResult = saved == null ? null : saved.getString("devnas_result");
        devRouterUpdateResult = saved == null ? null : saved.getString("devrouter_update_result");
        Section startSec = saved == null ? Section.DASHBOARD : Section.valueOf(saved.getString("section"));
        if (saved == null && getIntent() != null && getIntent().getBooleanExtra("open_dev_router_updates", false)) {
            startSec = Section.DEV_ROUTER_UPDATES;
        }
        show(startSec);
        if (saved == null && getIntent() != null && getIntent().getBooleanExtra("auto_check_dev_router", false)) {
            show(Section.DEV_ROUTER_UPDATES);
            runDevRouterSelfUpdate(true);
        }
        if (urlField != null && saved != null) {
            urlField.setText(saved.getString("draft", dashboardUrl()));
        }
        if (saved != null) scroll.post(() -> scroll.scrollTo(0, saved.getInt("scroll")));
        if (saved == null && UpdateAlerts.ACTION.equals(getIntent().getAction())) {
            openUpdates();
        } else if (saved == null && android.os.Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(UpdateAlerts.POST) != android.content.pm.PackageManager.PERMISSION_GRANTED
                && !alerts.getBoolean("asked", false)) {
            alerts.edit().putBoolean("asked", true).apply();
            requestPermissions(new String[]{UpdateAlerts.POST}, 226);
        }
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent != null && intent.getBooleanExtra("auto_check_dev_router", false)) {
            show(Section.DEV_ROUTER_UPDATES);
            runDevRouterSelfUpdate(true);
            return;
        }
        if (intent != null && intent.getBooleanExtra("open_dev_router_updates", false)) {
            show(Section.DEV_ROUTER_UPDATES);
            return;
        }
        if (UpdateAlerts.ACTION.equals(intent != null ? intent.getAction() : null)) openUpdates();
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_ALLOW_DEVROUTER_INSTALL
                && pendingDevRouterApk != null
                && pendingDevRouterSha != null
                && getPackageManager().canRequestPackageInstalls()) {
            launchDevRouterInstaller(pendingDevRouterApk, pendingDevRouterSha);
        }
    }

    @Override protected void onStart() {
        super.onStart();
        alerts.registerOnSharedPreferenceChangeListener(alertListener);
        if (updateButton != null) updateButton.setText(UpdateAlerts.label(this));
        UpdateAlerts.onOpen(this);
    }

    @Override protected void onStop() {
        alerts.unregisterOnSharedPreferenceChangeListener(alertListener);
        super.onStop();
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(request, permissions, grants);
        if (request == 226) UpdateAlerts.onOpen(this);
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        out.putString("section", current.name());
        out.putString("diagnostic", diagnosticResult);
        out.putString("devnas_result", devNasResult);
        out.putString("devrouter_update_result", devRouterUpdateResult);
        out.putInt("scroll", scroll.getScrollY());
        if (urlField != null) out.putString("draft", urlField.getText().toString());
        super.onSaveInstanceState(out);
    }

    @Override
    public void onBackPressed() {
        if (current == Section.DASHBOARD) {
            super.onBackPressed();
        } else {
            show(Section.DASHBOARD);
        }
    }

    private void show(Section section) {
        Class<? extends Activity> detail = null;
        switch (section) {
            case NAS: detail = NasActivity.class; break;
            case MEDIA: detail = MediaActivity.class; break;
            case DEVICES: detail = DevicesActivity.class; break;
            default: break;
        }
        if (detail != null) {
            if (page == null) show(Section.DASHBOARD);
            startActivity(new Intent(this, detail));
            return;
        }
        current = section;
        urlField = null;
        diagnosticStatus = null;
        diagnosticButton = null;
        updateButton = null;
        devNasHostField = null;
        devNasDownloadField = null;
        devNasStatus = null;
        devRouterLanField = null;
        devRouterLteField = null;
        devRouterUpdateStatus = null;
        scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BACKGROUND);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(24), dp(20), dp(24), dp(24));
        page.setFocusableInTouchMode(true);
        scroll.addView(page);
        setContentView(scroll);
        page.requestFocus();

        addText(page, "DEV-NET v" + currentVersionName(), 14, ACCENT);
        TextView heading = addText(page, section == Section.DASHBOARD ? "Media NAS" : section.label, 32, Color.WHITE);
        heading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        heading.setAccessibilityHeading(true);

        if (section != Section.DASHBOARD) {
            addButton(page, "Back to dashboard", () -> show(Section.DASHBOARD));
        }
        switch (section) {
            case DASHBOARD:
                addButton(page, "DEV-NAS · Nextcloud, Stream & Downloads", () -> show(Section.DEV_NAS));
                addButton(page, "Update from DEV-ROUTER (:18488 / 5G-LTE :8488)", () -> show(Section.DEV_ROUTER_UPDATES));
                addButton(page, "Open DEV-APP & AURGA KVM", this::openDevAppAndAurgaKvm);
                addButton(page, "Guest · Watch videos", () -> openSharedMedia("guest"));
                addButton(page, "DEV-MAN STUDIO · Work media", () -> openSharedMedia("studio"));
                addButton(page, "Router tools", () -> show(Section.ROUTER));
                updateButton = addButton(page, UpdateAlerts.label(this), this::openUpdates);
                break;
            case DEV_NAS:
                showDevNas();
                break;
            case DEV_ROUTER_UPDATES:
                showDevRouterUpdates();
                break;
            case ROUTER:
                showDashboard();
                break;
            case SETTINGS:
                showSettings();
                break;
            case DIAGNOSTICS:
                showDiagnostics();
                break;
            case DEVELOPMENT:
                addText(page, "Planned · Development tools and project access", 17, MUTED);
                break;
            case AI:
                addText(page, "Planned · AI workspace access", 17, MUTED);
                break;
        }
    }

    private void openSharedMedia(String library) {
        startActivity(new Intent(this, SharedMediaActivity.class).putExtra("library",library));
    }

    private void openUpdates() {
        for (String role : new String[]{"guest", "studio"}) {
            String cookies = android.webkit.CookieManager.getInstance().getCookie(SharedMediaActivity.libraryUrl(role));
            if (cookies != null && cookies.contains("devnet_media_" + role + "=")) {
                openUpdates(role);
                return;
            }
        }
        new AlertDialog.Builder(this).setTitle("Sign in for app updates")
                .setItems(new String[]{"Guest", "DEV-MAN STUDIO"},
                        (dialog, which) -> openUpdates(which == 0 ? "guest" : "studio")).show();
    }

    private void openUpdates(String role) {
        if (alerts.getBoolean("private_updates", false)) {
            startActivity(new Intent(this, UpdateActivity.class).putExtra("role", role)
                    .putExtra("private_updates", true));
            return;
        }
        startActivity(new Intent(this, SharedMediaActivity.class)
                .putExtra("library", role).putExtra("updates", true));
    }

    private void showDashboard() {
        String url = dashboardUrl();
        addText(page, url.isEmpty() ? "Set the landing page URL in Settings." :
                "Dashboard host · " + DashboardUrl.parse(url).getHost(), 17, MUTED);
        if (url.isEmpty()) {
            addButton(page, "Connect to the shared DEV-NET router", () -> {
                useSharedRouter();
                show(Section.DASHBOARD);
                HubLinks.open(this, false, "");
            });
        }
        LinearLayout tabs = new LinearLayout(this);
        page.addView(tabs);
        tabs.addView(makeButton("Files", () -> HubLinks.open(this, false, "")), new LinearLayout.LayoutParams(0, -2, 1));
        tabs.addView(makeButton("Network", () -> HubLinks.open(this, true, "")), new LinearLayout.LayoutParams(0, -2, 1));
        Section[] links = {
            Section.DEV_NAS, Section.NAS, Section.MEDIA, Section.DEVICES, Section.DIAGNOSTICS, Section.SETTINGS
        };
        boolean wide = getResources().getConfiguration().screenWidthDp >= 680;
        LinearLayout row = null;
        for (int i = 0; i < links.length; i++) {
            Section link = links[i];
            String label = link == Section.NAS ? "Browse files on tablet" : link == Section.MEDIA ? "Movies in VLC" : link.label;
            if (!wide) {
                addButton(page, label, () -> show(link));
                continue;
            }
            if (i % 2 == 0) {
                row = new LinearLayout(this);
                page.addView(row);
            }
            Button button = makeButton(label, () -> show(link));
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, -2, 1);
            params.topMargin = dp(10);
            params.setMarginStart(i % 2 == 0 ? 0 : dp(10));
            row.addView(button, params);
            if (i == links.length - 1 && i % 2 == 0) {
                row.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1));
            }
        }
    }

    private void showDevNas() {
        addText(page, "Access DEV-NAS Nextcloud Hub, Jellyfin Media, FileBrowser/WebDAV, SMB Shares & Aria2 Downloads securely over Tailscale HTTPS (cellular LTE or Wi-Fi).", 16, MUTED);
        addText(page, "DEV-NAS Tailscale HTTPS Host", 17, Color.WHITE);
        devNasHostField = new EditText(this);
        devNasHostField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        devNasHostField.setSingleLine(true);
        devNasHostField.setContentDescription("DEV-NAS Tailscale Host");
        devNasHostField.setHint("nas.example.invalid");
        devNasHostField.setTextColor(Color.WHITE);
        devNasHostField.setHintTextColor(MUTED);
        devNasHostField.setText(preferences.getString(DevNasTunnel.PREF_HOST_KEY, ""));
        page.addView(devNasHostField, new LinearLayout.LayoutParams(-1, -2));

        devNasStatus = addText(page, devNasResult != null ? devNasResult : "Enter DEV-NAS Tailscale MagicDNS host and tap Save & Check DEV-NAS.", 16, Color.WHITE);
        devNasStatus.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);

        addButton(page, "Save & Check DEV-NAS", () -> {
            if (devNasBusy) return;
            String host = saveDevNasHost();
            if (host == null) return;
            devNasBusy = true;
            devNasStatus.setText("Checking DEV-NAS over Tailscale HTTPS…");
            new Thread(() -> {
                String res = DevNasTunnel.checkHealth(host);
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    devNasBusy = false;
                    devNasResult = res;
                    if (devNasStatus != null) devNasStatus.setText(res);
                });
            }, "devnas-health").start();
        });

        addButton(page, "Open DEV-NAS Nextcloud Hub", () -> {
            String host = saveDevNasHost();
            if (host != null) openExternalHttps(DevNasTunnel.nextcloudUrl(host));
        });
        addButton(page, "Open Jellyfin Media Stream", () -> {
            String host = saveDevNasHost();
            if (host != null) openExternalHttps(DevNasTunnel.jellyfinUrl(host));
        });
        addButton(page, "Open FileBrowser & WebDAV", () -> {
            String host = saveDevNasHost();
            if (host != null) openExternalHttps(DevNasTunnel.filebrowserUrl(host));
        });
        addButton(page, "Open AriaNg Download Manager", () -> {
            String host = saveDevNasHost();
            if (host != null) openExternalHttps(DevNasTunnel.ariangUrl(host));
        });
        addButton(page, "Browse DEV-NAS SMB Shares", () -> {
            saveDevNasHost();
            show(Section.NAS);
        });

        addText(page, "Queue Download to DEV-NAS Aria2", 17, Color.WHITE);
        devNasDownloadField = new EditText(this);
        devNasDownloadField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        devNasDownloadField.setSingleLine(true);
        devNasDownloadField.setContentDescription("Download URL for DEV-NAS");
        devNasDownloadField.setHint("https://example.org/file.iso or magnet:?xt=...");
        devNasDownloadField.setTextColor(Color.WHITE);
        devNasDownloadField.setHintTextColor(MUTED);
        page.addView(devNasDownloadField, new LinearLayout.LayoutParams(-1, -2));

        addButton(page, "Send URL to DEV-NAS", () -> {
            if (devNasBusy) return;
            String host = saveDevNasHost();
            if (host == null) return;
            String dlUrl = devNasDownloadField != null ? devNasDownloadField.getText().toString().trim() : "";
            if (dlUrl.isEmpty()) {
                if (devNasDownloadField != null) devNasDownloadField.setError("Enter a download URL");
                return;
            }
            devNasBusy = true;
            if (devNasStatus != null) devNasStatus.setText("Sending URL to DEV-NAS Aria2…");
            new Thread(() -> {
                String res = DevNasTunnel.queueDownload(host, dlUrl);
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    devNasBusy = false;
                    devNasResult = res;
                    if (devNasStatus != null) devNasStatus.setText(res);
                });
            }, "devnas-aria2").start();
        });
    }

    private String saveDevNasHost() {
        if (devNasHostField == null) return null;
        String raw = devNasHostField.getText().toString().trim();
        if (raw.isEmpty()) {
            devNasHostField.setError("Enter DEV-NAS Tailscale MagicDNS host");
            return null;
        }
        try {
            String clean = DevNasTunnel.cleanHost(raw);
            preferences.edit().putString(DevNasTunnel.PREF_HOST_KEY, clean).apply();
            devNasHostField.setText(clean);
            return clean;
        } catch (IllegalArgumentException e) {
            devNasHostField.setError(e.getMessage());
            return null;
        }
    }

    private void openExternalHttps(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (ActivityNotFoundException e) {
            if (devNasStatus != null) devNasStatus.setText("No browser installed to open " + url);
        }
    }

    private void showSettings() {
        addText(page, "Dashboard URL", 17, Color.WHITE);
        urlField = new EditText(this);
        urlField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        urlField.setSingleLine(true);
        urlField.setContentDescription("Dashboard URL");
        urlField.setHint("https://dashboard.example");
        urlField.setTextColor(Color.WHITE);
        urlField.setHintTextColor(MUTED);
        urlField.setText(dashboardUrl());
        page.addView(urlField, new LinearLayout.LayoutParams(-1, -2));
        addText(page, "HTTPS is the default. An explicit HTTP URL opens in your browser. Clear the field to remove the URL.", 15, MUTED);
        addButton(page, "Save dashboard URL", () -> {
            String value = urlField.getText().toString().trim();
            try {
                if (!value.isEmpty()) value = DashboardUrl.parse(value).toASCIIString();
            } catch (IllegalArgumentException e) {
                urlField.setError(e.getMessage());
                return;
            }
            if (!value.equals(dashboardUrl())) diagnosticResult = null;
            SharedPreferences.Editor edit = preferences.edit().putString(URL_KEY, value);
            String newOrigin = value.isEmpty() ? "" : RouterCertificate.origin(DashboardUrl.parse(value));
            if (!newOrigin.equals(preferences.getString(CERT_ORIGIN, ""))) {
                edit.remove(CERT_ORIGIN).remove(CERT_DIGEST);
            }
            edit.apply();
            show(Section.DASHBOARD);
        });
    }

    private void showDiagnostics() {
        String url = dashboardUrl();
        addText(page, "Check whether the configured dashboard responds over HTTPS. The check sends a HEAD request and reports redirects.", 16, MUTED);
        diagnosticStatus = addText(page, "", 17, Color.WHITE);
        diagnosticStatus.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        diagnosticButton = addButton(page, "Check HTTPS connection", () -> checkDashboard(url));
        if (!url.isEmpty() && "https".equalsIgnoreCase(DashboardUrl.parse(url).getScheme())) {
            addButton(page, "Router certificate", () -> editCertificate(DashboardUrl.parse(url)));
        }
        updateDiagnostics();
    }

    private void editCertificate(URI endpoint) {
        String origin = RouterCertificate.origin(endpoint);
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        input.setContentDescription("SHA-256 fingerprint");
        if (origin.equals(preferences.getString(CERT_ORIGIN, ""))) {
            input.setText(preferences.getString(CERT_DIGEST, ""));
            input.selectAll();
        }
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("Router certificate")
                .setMessage("For " + origin + ", enter the SHA-256 fingerprint verified through a trusted router connection. Clear it to use Android's certificate authorities.")
                .setView(input).setNegativeButton("Cancel", null).setPositiveButton("Save", null).create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String value = input.getText().toString().trim();
            SharedPreferences.Editor edit = preferences.edit();
            if (value.isEmpty()) {
                edit.remove(CERT_ORIGIN).remove(CERT_DIGEST);
            } else {
                try {
                    edit.putString(CERT_DIGEST, RouterCertificate.normalize(value)).putString(CERT_ORIGIN, origin);
                } catch (IllegalArgumentException e) {
                    input.setError(e.getMessage());
                    return;
                }
            }
            edit.apply();
            diagnosticResult = null;
            updateDiagnostics();
            dialog.dismiss();
        });
    }

    private void updateDiagnostics() {
        if (diagnosticStatus == null) return;
        String url = dashboardUrl();
        boolean https = !url.isEmpty() && "https".equalsIgnoreCase(DashboardUrl.parse(url).getScheme());
        String status = url.isEmpty() ? "Set a dashboard URL in Settings." : "Use an HTTPS URL to run this check.";
        if (https) {
            status = checking ? "Checking connection…" :
                    diagnosticResult == null ? "Ready to check " + DashboardUrl.parse(url).getHost() : diagnosticResult;
        }
        diagnosticStatus.setText(status);
        diagnosticButton.setEnabled(https && !checking);
    }

    private void checkDashboard(String url) {
        checking = true;
        updateDiagnostics();
        String origin = preferences.getString(CERT_ORIGIN, "");
        String fingerprint = preferences.getString(CERT_DIGEST, "");
        new Thread(() -> {
            String result = probe(DashboardUrl.parse(url), origin, fingerprint);
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                checking = false;
                if (url.equals(dashboardUrl()) && origin.equals(preferences.getString(CERT_ORIGIN, ""))
                        && fingerprint.equals(preferences.getString(CERT_DIGEST, ""))) diagnosticResult = result;
                updateDiagnostics();
            });
        }, "dashboard-https-check").start();
    }

    private static String probe(URI endpoint, String origin, String fingerprint) {
        HttpsURLConnection connection = null;
        try {
            connection = (HttpsURLConnection) endpoint.toURL().openConnection();
            RouterCertificate.configure(connection, endpoint, origin, fingerprint);
            connection.setConnectTimeout(5000);
            connection.setReadTimeout(5000);
            connection.setInstanceFollowRedirects(false);
            connection.setRequestMethod("HEAD");
            int code = connection.getResponseCode();
            String identity = !fingerprint.isEmpty() && RouterCertificate.origin(endpoint).equals(origin)
                    ? " · Router certificate verified" : "";
            return "HTTPS response from " + endpoint.getHost() + " · HTTP " + code + identity;
        } catch (SSLException e) {
            return fingerprint.isEmpty()
                    ? "TLS verification failed. For a private router, set its verified certificate fingerprint."
                    : "TLS verification failed. Check the saved router fingerprint and certificate dates.";
        } catch (GeneralSecurityException e) {
            return "Could not initialize secure certificate verification.";
        } catch (IOException e) {
            return "Connection failed · " + e.getClass().getSimpleName();
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private void loadBundledFleetDefaults() {
        try (InputStream is = getAssets().open("fleet-defaults.json");
             BufferedReader br = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8))) {
            StringBuilder sb = new StringBuilder();
            String ln;
            while ((ln = br.readLine()) != null) sb.append(ln);
            bundledFleetDefaults = new JSONObject(sb.toString());
        } catch (Exception ignored) {
            bundledFleetDefaults = new JSONObject();
        }
    }

    private String bundledDefault(String key, String fallback) {
        if (bundledFleetDefaults != null) {
            String v = bundledFleetDefaults.optString(key, "").trim();
            if (!v.isEmpty()) return v;
        }
        return fallback;
    }

    private boolean isOnWifiTransport() {
        try {
            ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) return false;
            for (Network n : cm.getAllNetworks()) {
                NetworkCapabilities nc = cm.getNetworkCapabilities(n);
                if (nc != null && nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                        && nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) {
                    return true;
                }
            }
        } catch (Exception ignored) {}
        return false;
    }

    private int currentVersionCode() {
        try {
            PackageInfo pi = getPackageManager().getPackageInfo(getPackageName(), 0);
            return Build.VERSION.SDK_INT >= 28 ? (int) pi.getLongVersionCode() : pi.versionCode;
        } catch (Exception e) {
            return 21;
        }
    }

    private String currentVersionName() {
        try {
            PackageInfo pi = getPackageManager().getPackageInfo(getPackageName(), 0);
            return pi.versionName != null ? pi.versionName : "0.3.2";
        } catch (Exception e) {
            return "0.3.2";
        }
    }

    private void openDevAppAndAurgaKvm() {
        try {
            Intent intent = new Intent();
            intent.setComponent(new ComponentName("org.devman.fieldops", "org.devman.fieldops.MainActivity"));
            intent.putExtra("open_tab", 7);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            startActivity(intent);
        } catch (Exception e) {
            Intent launch = getPackageManager().getLaunchIntentForPackage("org.devman.fieldops");
            if (launch != null) {
                launch.putExtra("open_tab", 7);
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(launch);
            } else {
                Toast.makeText(this, "DEV-APP is not installed yet — check DEV-ROUTER Release Hub.", Toast.LENGTH_LONG).show();
                show(Section.DEV_ROUTER_UPDATES);
            }
        }
    }

    private void showDevRouterUpdates() {
        addText(page, "Self-Hosted DEV-ROUTER Update & Release Hub (Wi-Fi/LAN :18488 -> 5G/LTE Tailscale HTTPS :8488). Verifies 100% cryptographic SHA-256 with zero Google Drive dependency.", 16, MUTED);

        String defLan = bundledDefault("update_hub_lan_url", DevRouterSelfUpdater.DEFAULT_HUB_LAN_URL);
        String defLte = bundledDefault("update_hub_lte_url", DevRouterSelfUpdater.DEFAULT_HUB_LTE_URL);

        addText(page, "DEV-ROUTER LAN / Wi-Fi Update Hub", 16, Color.WHITE);
        devRouterLanField = new EditText(this);
        devRouterLanField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        devRouterLanField.setSingleLine(true);
        devRouterLanField.setTextColor(Color.WHITE);
        devRouterLanField.setHintTextColor(MUTED);
        devRouterLanField.setText(preferences.getString(DevRouterSelfUpdater.PREF_HUB_LAN_KEY, defLan));
        page.addView(devRouterLanField, new LinearLayout.LayoutParams(-1, -2));

        addText(page, "5G / LTE Tailscale HTTPS Update Hub", 16, Color.WHITE);
        devRouterLteField = new EditText(this);
        devRouterLteField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        devRouterLteField.setSingleLine(true);
        devRouterLteField.setTextColor(Color.WHITE);
        devRouterLteField.setHintTextColor(MUTED);
        devRouterLteField.setText(preferences.getString(DevRouterSelfUpdater.PREF_HUB_LTE_KEY, defLte));
        page.addView(devRouterLteField, new LinearLayout.LayoutParams(-1, -2));

        String initialStatus = devRouterUpdateResult != null
                ? devRouterUpdateResult
                : ("Installed: DEV-NET Mobile v" + currentVersionName() + " (code " + currentVersionCode() + ")\n"
                   + "Active Transport: " + (isOnWifiTransport() ? "Wi-Fi / LAN" : "5G / LTE + Tailscale") + "\n"
                   + "Tap 'Check & Pull Update from DEV-ROUTER' to verify manifest & SHA-256.");
        devRouterUpdateStatus = addText(page, initialStatus, 15, Color.WHITE);
        devRouterUpdateStatus.setTypeface(Typeface.MONOSPACE);
        devRouterUpdateStatus.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);

        addButton(page, "Update from DEV-ROUTER (SHA-256 Verified)", () -> runDevRouterSelfUpdate(true));
        addButton(page, "Open DEV-APP / AURGA KVM", this::openDevAppAndAurgaKvm);
        addButton(page, "Open Live Touch Browser KVM", () -> {
            saveDevRouterUrls();
            String lan = preferences.getString(DevRouterSelfUpdater.PREF_HUB_LAN_KEY, defLan);
            String lte = preferences.getString(DevRouterSelfUpdater.PREF_HUB_LTE_KEY, defLte);
            String base = isOnWifiTransport() ? lan : lte;
            while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
            openExternalHttps(base + "/kvm?touch=1");
        });
        addButton(page, "Open DEV-ROUTER Release Hub Portal", () -> {
            saveDevRouterUrls();
            String lan = preferences.getString(DevRouterSelfUpdater.PREF_HUB_LAN_KEY, defLan);
            String lte = preferences.getString(DevRouterSelfUpdater.PREF_HUB_LTE_KEY, defLte);
            openExternalHttps(isOnWifiTransport() ? lan : lte);
        });
    }

    private void saveDevRouterUrls() {
        SharedPreferences.Editor ed = preferences.edit();
        if (devRouterLanField != null) {
            String v = devRouterLanField.getText().toString().trim();
            if (!v.isEmpty()) ed.putString(DevRouterSelfUpdater.PREF_HUB_LAN_KEY, v);
        }
        if (devRouterLteField != null) {
            String v = devRouterLteField.getText().toString().trim();
            if (!v.isEmpty()) ed.putString(DevRouterSelfUpdater.PREF_HUB_LTE_KEY, v);
        }
        ed.apply();
    }

    private void runDevRouterSelfUpdate(final boolean verifyDownloadEvenIfCurrent) {
        if (devRouterUpdateBusy) return;
        saveDevRouterUrls();
        devRouterUpdateBusy = true;
        final boolean onWifi = isOnWifiTransport();
        final String lan = preferences.getString(DevRouterSelfUpdater.PREF_HUB_LAN_KEY,
                bundledDefault("update_hub_lan_url", DevRouterSelfUpdater.DEFAULT_HUB_LAN_URL));
        final String lte = preferences.getString(DevRouterSelfUpdater.PREF_HUB_LTE_KEY,
                bundledDefault("update_hub_lte_url", DevRouterSelfUpdater.DEFAULT_HUB_LTE_URL));
        final String tsHttp = bundledDefault("update_hub_ts_http_url", DevRouterSelfUpdater.DEFAULT_HUB_TS_HTTP_URL);
        final int curCode = currentVersionCode();
        final String curName = currentVersionName();

        if (devRouterUpdateStatus != null) {
            devRouterUpdateStatus.setText("Checking DEV-ROUTER manifest (" + (onWifi ? "LAN -> 5G/LTE" : "5G/LTE -> LAN") + ") & verifying SHA-256…");
        }

        new Thread(() -> {
            List<String> bases = DevRouterSelfUpdater.orderedBases(lan, lte, tsHttp, !onWifi);
            DevRouterSelfUpdater.ProbeResult probe = DevRouterSelfUpdater.probeManifest(bases, getPackageName());
            if (!probe.ok || probe.release == null) {
                final String err = "DEV-ROUTER Update Hub unreachable: " + probe.error;
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    devRouterUpdateBusy = false;
                    devRouterUpdateResult = err;
                    if (devRouterUpdateStatus != null) devRouterUpdateStatus.setText(err);
                });
                return;
            }
            final DevRouterSelfUpdater.ReleaseInfo rel = probe.release;
            try {
                File verified = null;
                if (rel.versionCode > curCode || verifyDownloadEvenIfCurrent) {
                    verified = DevRouterSelfUpdater.downloadAndVerify(
                            rel,
                            probe.activeBaseUrl,
                            !onWifi,
                            UpdateProvider.directory(MainActivity.this));
                }
                final File fVerified = verified;
                final boolean newer = rel.versionCode > curCode;
                final String msg = "Status      : " + (newer
                        ? "100% SHA-256 VERIFIED — Starting Upgrade"
                        : "UP TO DATE · 100% SHA-256 VERIFIED (" + (fVerified != null ? (fVerified.length() / 1024) + " KiB verified" : "current") + ")") + "\n"
                        + "Installed   : DEV-NET Mobile v" + curName + " (code " + curCode + ")\n"
                        + "DEV-ROUTER  : v" + rel.versionName + " (code " + rel.versionCode + ")\n"
                        + "Active Path : " + probe.activePath + " (" + probe.activeBaseUrl + ")\n"
                        + "SHA-256     : " + rel.sha256;
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    devRouterUpdateBusy = false;
                    devRouterUpdateResult = msg;
                    if (devRouterUpdateStatus != null) devRouterUpdateStatus.setText(msg);
                    if (newer && fVerified != null) {
                        launchDevRouterInstaller(fVerified, rel.sha256);
                    }
                });
            } catch (Exception e) {
                final String fail = "Update verification failed: " + e.getMessage();
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    devRouterUpdateBusy = false;
                    devRouterUpdateResult = fail;
                    if (devRouterUpdateStatus != null) devRouterUpdateStatus.setText(fail);
                });
            }
        }, "devrouter-self-update").start();
    }

    private void launchDevRouterInstaller(File verifiedApk, String sha256Hex) {
        pendingDevRouterApk = verifiedApk;
        pendingDevRouterSha = sha256Hex;
        if (!getPackageManager().canRequestPackageInstalls()) {
            Toast.makeText(this, "Allow DEV-NET to install verified updates from DEV-ROUTER.", Toast.LENGTH_LONG).show();
            startActivityForResult(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + getPackageName())), REQ_ALLOW_DEVROUTER_INSTALL);
            return;
        }
        Uri uri = UpdateProvider.uri(this, sha256Hex);
        Intent view = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, UpdateProvider.TYPE);
        view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        startActivity(view);
    }

    private void useSharedRouter() {
        preferences.edit().putString(URL_KEY, SharedRouter.DASHBOARD)
                .putString(CERT_ORIGIN, SharedRouter.ORIGIN).putString(CERT_DIGEST, SharedRouter.PIN).apply();
    }

    private String dashboardUrl() {
        return preferences.getString(URL_KEY, "");
    }

    private TextView addText(LinearLayout parent, String value, int size, int color) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextColor(color);
        view.setTextSize(size);
        view.setPadding(0, dp(6), 0, dp(6));
        parent.addView(view, new LinearLayout.LayoutParams(-1, -2));
        return view;
    }

    private Button makeButton(String label, Runnable action) {
        Button button = new Button(this);
        GradientDrawable background = new GradientDrawable();
        background.setColor(PANEL);
        background.setCornerRadius(dp(12));
        button.setBackgroundTintList(null);
        button.setBackground(background);
        android.util.TypedValue selectable = new android.util.TypedValue();
        getTheme().resolveAttribute(android.R.attr.selectableItemBackground, selectable, true);
        button.setForeground(getDrawable(selectable.resourceId));
        button.setText(label);
        button.setTextColor(new android.content.res.ColorStateList(
                new int[][] { new int[] { -android.R.attr.state_enabled }, new int[] {} },
                new int[] { MUTED, ACCENT }));
        button.setTextSize(16);
        button.setAllCaps(false);
        button.setMinHeight(dp(56));
        button.setPadding(dp(14), dp(10), dp(14), dp(10));
        button.setOnClickListener(view -> action.run());
        return button;
    }

    private Button addButton(LinearLayout parent, String label, Runnable action) {
        Button button = makeButton(label, action);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(10);
        parent.addView(button, params);
        return button;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
