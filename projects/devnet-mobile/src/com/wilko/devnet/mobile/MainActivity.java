package com.wilko.devnet.mobile;

import android.app.Activity;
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
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;

public final class MainActivity extends Activity {
    private static final int BACKGROUND = 0xff0c1423;
    private static final int PANEL = 0xff1b2b43;
    private static final int ACCENT = 0xffa9d0ff;
    private static final int MUTED = 0xffbac8dc;
    private static final String URL_KEY = "dashboard_url";

    private enum Section {
        DASHBOARD("Dashboard"),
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
    private Button diagnosticButton;
    private boolean checking;
    private String diagnosticResult;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().setStatusBarColor(BACKGROUND);
        getWindow().setNavigationBarColor(BACKGROUND);
        preferences = getSharedPreferences("devnet", MODE_PRIVATE);
        diagnosticResult = saved == null ? null : saved.getString("diagnostic");
        show(saved == null ? Section.DASHBOARD : Section.valueOf(saved.getString("section")));
        if (urlField != null && saved != null) {
            urlField.setText(saved.getString("draft", dashboardUrl()));
        }
        if (saved != null) scroll.post(() -> scroll.scrollTo(0, saved.getInt("scroll")));
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        out.putString("section", current.name());
        out.putString("diagnostic", diagnosticResult);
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
        current = section;
        urlField = null;
        diagnosticStatus = null;
        diagnosticButton = null;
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

        addText(page, "WILKO DEVNET MOBILE", 14, ACCENT);
        TextView heading = addText(page, section.label, 32, Color.WHITE);
        heading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        heading.setAccessibilityHeading(true);

        if (section != Section.DASHBOARD) {
            addButton(page, "Back to dashboard", () -> show(Section.DASHBOARD));
        }
        switch (section) {
            case DASHBOARD:
                showDashboard();
                break;
            case SETTINGS:
                showSettings();
                break;
            case DIAGNOSTICS:
                showDiagnostics();
                break;
            case NAS:
                addText(page, "Planned · Browsing the WILKO share", 17, MUTED);
                break;
            case MEDIA:
                addText(page, "Planned · Media browsing and playback", 17, MUTED);
                break;
            case DEVICES:
                addText(page, "Planned · Device inventory and status", 17, MUTED);
                break;
            case DEVELOPMENT:
                addText(page, "Planned · Development tools and project access", 17, MUTED);
                break;
            case AI:
                addText(page, "Planned · AI workspace access", 17, MUTED);
                break;
        }
    }

    private void showDashboard() {
        String url = dashboardUrl();
        addText(page, url.isEmpty() ? "Set the landing page URL in Settings." :
                "Dashboard host · " + DashboardUrl.parse(url).getHost(), 17, MUTED);
        Button open = addButton(page, "Open dashboard in browser", () -> {
            try {
                Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(dashboardUrl()));
                intent.addCategory(Intent.CATEGORY_BROWSABLE);
                startActivity(intent);
            } catch (ActivityNotFoundException e) {
                addText(page, "No app is available to open this URL.", 16, ACCENT);
            }
        });
        open.setEnabled(!url.isEmpty());
        Section[] links = {
            Section.SETTINGS, Section.DIAGNOSTICS, Section.NAS, Section.MEDIA,
            Section.DEVICES, Section.DEVELOPMENT, Section.AI
        };
        boolean wide = getResources().getConfiguration().screenWidthDp >= 680;
        LinearLayout row = null;
        for (int i = 0; i < links.length; i++) {
            Section link = links[i];
            String label = i < 2 ? link.label : link.label + " · Planned";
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
            preferences.edit().putString(URL_KEY, value).apply();
            show(Section.DASHBOARD);
        });
    }

    private void showDiagnostics() {
        String url = dashboardUrl();
        addText(page, "Check whether the configured dashboard responds over HTTPS. The check sends a HEAD request and reports redirects.", 16, MUTED);
        diagnosticStatus = addText(page, "", 17, Color.WHITE);
        diagnosticStatus.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        diagnosticButton = addButton(page, "Check HTTPS connection", () -> checkDashboard(url));
        updateDiagnostics();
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
        new Thread(() -> {
            String result = probe(DashboardUrl.parse(url));
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                checking = false;
                if (url.equals(dashboardUrl())) diagnosticResult = result;
                updateDiagnostics();
            });
        }, "dashboard-https-check").start();
    }

    private static String probe(URI endpoint) {
        HttpsURLConnection connection = null;
        try {
            connection = (HttpsURLConnection) new URL(endpoint.toASCIIString()).openConnection();
            connection.setConnectTimeout(5000);
            connection.setReadTimeout(5000);
            connection.setInstanceFollowRedirects(false);
            connection.setRequestMethod("HEAD");
            return "HTTPS response from " + endpoint.getHost() + " · HTTP " + connection.getResponseCode();
        } catch (SSLException e) {
            return "TLS connection failed. Check the hostname and certificate.";
        } catch (IOException e) {
            return "Connection failed · " + e.getClass().getSimpleName();
        } finally {
            if (connection != null) connection.disconnect();
        }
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
