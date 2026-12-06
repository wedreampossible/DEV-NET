package com.wilko.devnet.mobile;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.text.InputType;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.text.DateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.SSLException;

public final class DevicesActivity extends Activity {
    private static String session = "", sessionIdentity = "";
    private static final int DETAIL = 1;

    static String currentSession(DeviceReader reader) {
        return sessionIdentity.equals(reader.identity()) ? session : "";
    }

    static void rememberSession(DeviceReader reader, String id) {
        sessionIdentity = reader.identity();
        session = id;
    }

    private int accountGeneration;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler handler = new Handler();
    private DeviceReader reader;
    private LinearLayout page, rows;
    private TextView status;
    private Button refresh, changeAccount;
    private boolean visible, busy;
    private String updated = "";
    private final Runnable poll = () -> fetch(null, null);

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try { reader = new DeviceReader(this); }
        catch (IllegalArgumentException e) {
            header();
            label(page, e.getMessage(), 17);
            return;
        }
        if (!sessionIdentity.equals(reader.identity())) rememberSession(reader, "");
        if (session.isEmpty()) signIn("");
        else inventory();
    }

    @Override protected void onResume() {
        super.onResume();
        visible = true;
        if (reader != null && !session.isEmpty() && rows != null) fetch(null, null);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == DETAIL && result == DeviceTrafficActivity.SIGN_IN) {
            accountGeneration++;
            busy = false;
            session = "";
            updated = "";
            signIn("Your router session expired. Sign in again.");
        }
    }

    @Override protected void onPause() {
        visible = false;
        handler.removeCallbacks(poll);
        super.onPause();
    }

    @Override protected void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private TextView label(LinearLayout parent, String s, int size) {
        TextView v = new TextView(this);
        v.setText(s);
        v.setTextSize(size);
        v.setTextColor(0xffe5efff);
        v.setPadding(0,dp(3),0,dp(4));
        parent.addView(v);
        return v;
    }

    private Button button(LinearLayout parent, String s, Runnable action) {
        Button b = new Button(this);
        b.setText(s);
        b.setAllCaps(false);
        b.setOnClickListener(v -> action.run());
        parent.addView(b);
        return b;
    }

    private void header() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(0xff0c1423);
        setContentView(scroll);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(20),dp(12),dp(20),dp(16));
        page.setFocusableInTouchMode(true);
        scroll.addView(page);
        label(page,"Devices",28).setTypeface(Typeface.DEFAULT, Typeface.BOLD);
    }

    private void signIn(String message) {
        handler.removeCallbacks(poll);
        header();
        rows = null;
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN);
        label(page, "Router sign-in · " + reader.endpoint.getHost(), 18);
        label(page, "Use your LuCI dashboard login to read device usage.", 16);
        status = label(page, message, 16);
        EditText user = new EditText(this);
        user.setSingleLine(true);
        user.setHint("Router username");
        user.setText("root");
        user.setAutofillHints(View.AUTOFILL_HINT_USERNAME);
        page.addView(user);
        EditText password = new EditText(this);
        password.setSingleLine(true);
        password.setHint("Router password");
        password.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        password.setSaveEnabled(false);
        password.setAutofillHints(View.AUTOFILL_HINT_PASSWORD);
        page.addView(password);
        refresh = button(page, "Sign in", () -> {
            String name = user.getText().toString().trim(), secret = password.getText().toString();
            if (name.isEmpty() || secret.isEmpty()) { password.setError("Enter your router login"); return; }
            ((android.view.inputmethod.InputMethodManager)getSystemService(Context.INPUT_METHOD_SERVICE))
                    .hideSoftInputFromWindow(password.getWindowToken(), 0);
            password.setText("");
            fetch(name, secret);
        });
        page.requestFocus();
    }

    private void inventory() {
        header();
        label(page, "Current accounting period · Tap a device for live traffic.", 16);
        LinearLayout actions = new LinearLayout(this);
        page.addView(actions);
        refresh = button(actions, "Refresh", () -> fetch(null, null));
        changeAccount = button(actions, "Change account", () -> { session = ""; updated = ""; signIn(""); });
        changeAccount.setVisibility(View.GONE);
        status = label(page, "Reading device usage…", 15);
        rows = new LinearLayout(this);
        rows.setOrientation(LinearLayout.VERTICAL);
        page.addView(rows);
    }

    static String bytes(long n) {
        if (n < 1024) return n + " B";
        double value = n;
        String[] units = {"KiB","MiB","GiB","TiB","PiB","EiB"};
        String unit = units[0];
        for (String u : units) {
            value /= 1024; unit = u;
            if (value < 1024) break;
        }
        return String.format(Locale.getDefault(), "%.2f %s", value, unit);
    }

    private void display(DeviceReader.Snapshot snapshot) {
        rows.removeAllViews();
        int n = snapshot.devices.size();
        updated = DateFormat.getTimeInstance(DateFormat.MEDIUM).format(new Date());
        status.setText(n + (n == 1 ? " device" : " devices") + " · Updated " + updated + " · Refreshes every 15 s");
        for (String warning : snapshot.warnings) label(rows, warning, 15);
        if (n == 0) label(rows, "The router currently sees no LAN or Wi-Fi clients.", 17);
        for (DeviceReader.Device dev : snapshot.devices) {
            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setPadding(dp(14), dp(9), dp(14), dp(9));
            card.setBackgroundColor(0xff1b2b43);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
            lp.topMargin = dp(9);
            rows.addView(card, lp);
            card.setFocusable(true);
            android.util.TypedValue touch = new android.util.TypedValue();
            getTheme().resolveAttribute(android.R.attr.selectableItemBackground, touch, true);
            card.setForeground(getDrawable(touch.resourceId));
            card.setOnClickListener(v -> startActivityForResult(new Intent(this, DeviceTrafficActivity.class)
                    .putExtra("mac", dev.mac).putExtra("name", dev.title()).putExtra("address", dev.address), DETAIL));
            label(card, dev.title(), 19).setTypeface(Typeface.DEFAULT, Typeface.BOLD);
            String address = dev.name.isEmpty() || dev.address.isEmpty() ? "" : " · " + dev.address;
            label(card, dev.attachment + address, 15);
            label(card, dev.down < 0 ? "Usage unavailable" : "↓ " + bytes(dev.down) + " downloaded   ↑ " + bytes(dev.up) + " uploaded", 16);
        }
    }

    private void fetch(String user, String password) {
        if (busy || !visible) return;
        handler.removeCallbacks(poll);
        busy = true;
        refresh.setEnabled(false);
        if (user != null) status.setText("Signing in…");
        if (rows != null) changeAccount.setEnabled(false);
        final String current = session;
        final int account = accountGeneration;
        worker.execute(() -> {
            String active = current;
            DeviceReader.Snapshot snapshot = null;
            boolean denied = false, limited = false;
            String error = "";
            try {
                if (user != null) active = reader.login(user, password);
                snapshot = reader.read(active);
            } catch (DeviceReader.Denied e) {
                if (active.isEmpty()) {
                    denied = true;
                    error = "Sign-in failed. Check your router username and password.";
                } else {
                    try {
                        denied = !reader.sessionActive(active);
                        limited = !denied;
                        error = denied ? "Your router session expired. Sign in again."
                                : "You’re signed in. This account lacks permission for " + e.getMessage() + ".";
                    } catch (Exception probeError) {
                        error = "Couldn’t confirm your session. Check Tailscale and tap Refresh.";
                    }
                }
            } catch (SSLException e) {
                error = "Router certificate verification failed. Check the fingerprint in Connection diagnostics.";
            } catch (Exception e) {
                error = "Couldn’t read devices. Check Tailscale, the dashboard address and the router services.";
            }
            final String token = active, message = error;
            final boolean signInRequired = denied;
            final boolean permissionLimited = limited;
            final DeviceReader.Snapshot result = snapshot;
            runOnUiThread(() -> {
                if (account != accountGeneration || isDestroyed() || isFinishing()) return;
                busy = false;
                if (signInRequired) { session = ""; updated = ""; signIn(message); return; }
                if (!token.isEmpty()) {
                    rememberSession(reader, token);
                    if (rows == null) inventory();
                }
                refresh.setEnabled(true);
                if (rows != null) {
                    changeAccount.setEnabled(true);
                    changeAccount.setVisibility(permissionLimited ? View.VISIBLE : View.GONE);
                    if (permissionLimited) { rows.removeAllViews(); updated = ""; }
                }
                if (result != null) display(result);
                else status.setText(message + (updated.isEmpty() ? "" : " Showing data from " + updated + "."));
                if (visible && rows != null && !permissionLimited) handler.postDelayed(poll, 15000);
            });
        });
    }
}
