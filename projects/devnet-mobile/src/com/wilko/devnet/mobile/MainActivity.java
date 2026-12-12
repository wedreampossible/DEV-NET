package com.wilko.devnet.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.net.URI;
import java.security.GeneralSecurityException;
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

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().setStatusBarColor(BACKGROUND);
        getWindow().setNavigationBarColor(BACKGROUND);
        preferences = getSharedPreferences("devnet", MODE_PRIVATE);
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
        show(saved == null ? Section.DASHBOARD : Section.valueOf(saved.getString("section")));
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
        if (UpdateAlerts.ACTION.equals(intent.getAction())) openUpdates();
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
        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BACKGROUND);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(24), dp(20), dp(24), dp(24));
        page.setFocusableInTouchMode(true);
        scroll.addView(page);
        setContentView(scroll);
        page.requestFocus();

        addText(page, "DEV-NET", 14, ACCENT);
        TextView heading = addText(page, section == Section.DASHBOARD ? "Media NAS" : section.label, 32, Color.WHITE);
        heading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        heading.setAccessibilityHeading(true);

        if (section != Section.DASHBOARD) {
            addButton(page, "Back to dashboard", () -> show(Section.DASHBOARD));
        }
        switch (section) {
            case DASHBOARD:
                addButton(page, "DEV-NAS · Nextcloud, Stream & Downloads", () -> show(Section.DEV_NAS));
                addButton(page, "Guest · Watch videos", () -> openSharedMedia("guest"));
                addButton(page, "DEV-MAN STUDIO · Work media", () -> openSharedMedia("studio"));
                addButton(page, "Router tools", () -> show(Section.ROUTER));
                updateButton = addButton(page, UpdateAlerts.label(this), this::openUpdates);
                break;
            case DEV_NAS:
                showDevNas();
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
