package com.wilko.devnet.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.provider.Settings;
import android.webkit.CookieManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.util.Arrays;
import javax.net.ssl.HttpsURLConnection;

/** Download a single authenticated release, then let Android confirm the in-place update. */
public final class UpdateActivity extends Activity {
    private static final long MAX_SIZE = 64L * 1024 * 1024;
    private static final int ALLOW_INSTALL = 1;
    private TextView status;
    private Button install;
    private File verified;
    private String digest;
    private boolean privateUpdates;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        int pad = Math.round(24 * getResources().getDisplayMetrics().density);
        panel.setPadding(pad, pad, pad, pad);
        panel.setBackgroundColor(0xff0c1423);
        status = new TextView(this);
        status.setTextColor(Color.WHITE);
        status.setTextSize(20);
        status.setAccessibilityLiveRegion(android.view.View.ACCESSIBILITY_LIVE_REGION_POLITE);
        status.setText("Checking the update from the router…");
        panel.addView(status);
        install = new Button(this);
        install.setText("Install update");
        install.setEnabled(false);
        install.setOnClickListener(v -> installUpdate());
        panel.addView(install);
        Button back = new Button(this);
        back.setText("Back");
        back.setOnClickListener(v -> finish());
        panel.addView(back);
        setContentView(panel);
        String role = getIntent().getStringExtra("role");
        digest = getIntent().getStringExtra("digest");
        if (!("guest".equals(role) || "studio".equals(role))) { finish(); return; }
        privateUpdates = getIntent().getBooleanExtra("private_updates", false);
        if (privateUpdates) {
            String cookie = CookieManager.getInstance().getCookie(SharedMediaActivity.libraryUrl(role));
            new Thread(() -> privateRelease(role, cookie, null), "devnet-private-update").start();
            return;
        }
        if (digest == null || !digest.matches("[0-9a-f]{64}")) {
            status.setText("Check for updates again."); return;
        }
        String library = SharedMediaActivity.libraryUrl(role);
        String cookie = CookieManager.getInstance().getCookie(library);
        new Thread(() -> prepare(library, cookie), "devnet-app-update").start();
    }

    private void askForLogin(String role, boolean retry) {
        if (isFinishing() || isDestroyed()) return;
        EditText password = new EditText(this);
        password.setSingleLine(true);
        password.setInputType(android.text.InputType.TYPE_CLASS_TEXT |
                android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
        String name = "guest".equals(role) ? "Guest" : "DEV-MAN STUDIO";
        new AlertDialog.Builder(this).setTitle(name + " media password")
                .setMessage(retry ? "Check the password and try again." : "Sign in to download the update.")
                .setView(password).setNegativeButton("Cancel", (d, b) -> finish())
                .setPositiveButton("Sign in", (d, b) -> {
                    String value = password.getText().toString();
                    password.setText("");
                    new Thread(() -> privateRelease(role, null, value), "devnet-private-login").start();
                }).show();
    }

    private void privateRelease(String role, String cookie, String password) {
        String library = SharedRouter.updateUrl(role);
        HttpsURLConnection connection = null;
        try {
            connection = SharedRouter.connect(library + "&op=app-version");
            JSONObject latest = SharedRouter.json(connection);
            if (latest.getInt("code") <= UpdateAlerts.installed(this)) {
                runOnUiThread(() -> status.setText("Your DEV-NET app is up to date."));
                return;
            }
            connection.disconnect();
            if (password != null) {
                connection = SharedRouter.connect(library + "&op=login");
                connection.setRequestMethod("POST");
                connection.setDoOutput(true);
                connection.setRequestProperty("X-Devnet-Login", "1");
                connection.setRequestProperty("Content-Type", "application/json");
                byte[] payload = new JSONObject().put("password", password).toString().getBytes(StandardCharsets.UTF_8);
                connection.setFixedLengthStreamingMode(payload.length);
                try (OutputStream out = connection.getOutputStream()) { out.write(payload); }
                int code = connection.getResponseCode();
                if (code == 401) { runOnUiThread(() -> askForLogin(role, true)); return; }
                if (code != 200) throw new IOException("Media sign-in is unavailable. Try again later.");
                String session = connection.getHeaderField("Set-Cookie");
                if (session == null || !session.startsWith("devnet_media_" + role + "="))
                    throw new IOException("No media session received.");
                cookie = session.split(";", 2)[0];
                connection.disconnect();
            }
            connection = SharedRouter.connect(library + "&op=app-release");
            if (cookie != null) connection.setRequestProperty("Cookie", cookie);
            if (connection.getResponseCode() == 401) {
                runOnUiThread(() -> askForLogin(role, false));
                return;
            }
            digest = SharedRouter.json(connection).getString("sha256");
            if (!digest.matches("[0-9a-f]{64}")) throw new IOException("Invalid release digest.");
            connection.disconnect();
            prepare(library, cookie);
        } catch (Exception e) {
            runOnUiThread(() -> status.setText("Could not check the private release. Check Tailscale and try again."));
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    @SuppressWarnings("deprecation")
    private void prepare(String library, String cookie) {
        HttpsURLConnection connection = null;
        File temp = null;
        try {
            File dir = UpdateProvider.directory(this);
            if (!dir.isDirectory() && !dir.mkdirs() && !dir.isDirectory()) throw new IOException("Update storage is unavailable.");
            File apk = new File(dir, digest + ".apk");
            if (!apk.isFile()) {
                if (cookie == null) throw new IOException("Sign in to check for updates again.");
                Uri url = Uri.parse(library).buildUpon().appendQueryParameter("op", "file")
                        .appendQueryParameter("release", "android").appendQueryParameter("name", "DEV-NET-latest.apk")
                        .appendQueryParameter("sha256", digest).build();
                connection = SharedRouter.connect(url.toString());
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(15000);
                connection.setReadTimeout(30000);
                connection.setRequestProperty("Cookie", cookie);
                connection.setRequestProperty("Accept-Encoding", "identity");
                int code = connection.getResponseCode();
                if (code == 401) throw new IOException("Your session expired. Sign in and check again.");
                if (code == 409) throw new IOException("The router has a newer release. Check again.");
                if (code != 200) throw new IOException("The router could not serve the update.");
                long expected = connection.getContentLengthLong();
                if (expected > MAX_SIZE || expected == 0) throw new IOException("Invalid APK size.");
                temp = File.createTempFile("download-", ".tmp", dir);
                MessageDigest hash = MessageDigest.getInstance("SHA-256");
                long size = 0;
                try (InputStream in = connection.getInputStream(); FileOutputStream out = new FileOutputStream(temp)) {
                    byte[] block = new byte[65536];
                    int n;
                    while ((n = in.read(block)) != -1) {
                        size += n;
                        if (size > MAX_SIZE) throw new IOException("Invalid APK size.");
                        out.write(block, 0, n);
                        hash.update(block, 0, n);
                    }
                }
                if (size == 0 || (expected > 0 && size != expected) || !digest.equals(hex(hash.digest()))) {
                    throw new IOException("The download did not match the published APK. Check again.");
                }
                Files.move(temp.toPath(), apk.toPath(), StandardCopyOption.ATOMIC_MOVE);
            }
            PackageManager pm = getPackageManager();
            PackageInfo current = pm.getPackageInfo(getPackageName(), PackageManager.GET_SIGNATURES);
            PackageInfo next = pm.getPackageArchiveInfo(apk.toString(), PackageManager.GET_SIGNATURES);
            if (next == null || !getPackageName().equals(next.packageName) || current.signatures == null ||
                    current.signatures.length == 0 || !Arrays.equals(current.signatures, next.signatures)) {
                throw new IOException("The APK does not match your installed DEV-NET app.");
            }
            if (next.versionCode <= current.versionCode) throw new IOException("Your installed DEV-NET is already up to date.");
            // An older staged APK cannot be needed once that version is installed.
            File[] staged = dir.listFiles();
            if (staged != null) for (File previous : staged) {
                if (previous.equals(apk) || !previous.getName().matches("[0-9a-f]{64}\\.apk")) continue;
                PackageInfo other = pm.getPackageArchiveInfo(previous.getPath(), 0);
                if (other != null && other.versionCode <= current.versionCode) previous.delete();
            }
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                verified = apk;
                status.setText("DEV-NET " + current.versionName + " → " + next.versionName);
                install.setEnabled(true);
            });
        } catch (Exception e) {
            String message = e instanceof IOException && e.getClass() == IOException.class ? e.getMessage()
                    : "Could not verify the update. Check your connection and try again.";
            runOnUiThread(() -> status.setText(message));
        } finally {
            if (connection != null) connection.disconnect();
            if (temp != null) temp.delete();
        }
    }

    private static String hex(byte[] bytes) {
        char[] digits = "0123456789abcdef".toCharArray();
        StringBuilder text = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) text.append(digits[(b & 255) >>> 4]).append(digits[b & 15]);
        return text.toString();
    }

    private void installUpdate() {
        if (verified == null) return;
        try {
            if (!getPackageManager().canRequestPackageInstalls()) {
                status.setText("Allow DEV-NET to install this update, then return here.");
                startActivityForResult(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + getPackageName())), ALLOW_INSTALL);
                return;
            }
            Uri uri = UpdateProvider.uri(this, digest);
            Intent view = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, UpdateProvider.TYPE);
            view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(view);
        } catch (ActivityNotFoundException | SecurityException denied) {
            status.setText("Android could not open the installer. Check this device’s installation settings.");
        }
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == ALLOW_INSTALL && getPackageManager().canRequestPackageInstalls()) installUpdate();
    }
}
