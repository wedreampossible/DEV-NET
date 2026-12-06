package com.wilko.devnet.mobile;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.text.format.Formatter;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;
import android.widget.Toast;
import com.hierynomus.mssmb2.SMBApiException;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class NasActivity extends Activity {
    private final ArrayList<String> path = new ArrayList<>();
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private LinearLayout page;
    private NasLogin login;
    private String host;
    private int request;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        host = NasLogin.host(this);
        if (saved != null && host.equals(saved.getString("host")) && saved.getStringArrayList("path") != null) {
            path.addAll(saved.getStringArrayList("path"));
        }
        try { login = NasLogin.load(this); }
        catch (Exception e) { login = null; }
        if (host.isEmpty()) {
            heading();
            label("Set the dashboard URL in Settings to choose the router for WILKO.", 17);
        } else if (login == null) signIn("");
        else browse(login, false);
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        out.putString("host", host);
        out.putStringArrayList("path", new ArrayList<>(path));
    }

    @Override public void onBackPressed() {
        if (path.isEmpty() || login == null) super.onBackPressed();
        else {
            path.remove(path.size() - 1);
            browse(login, false);
        }
    }

    @Override protected void onDestroy() {
        request++;
        worker.shutdownNow();
        super.onDestroy();
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    private TextView label(String text, int size) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(0xffe6eefb);
        view.setPadding(0, dp(4), 0, dp(8));
        page.addView(view);
        return view;
    }

    private Button button(LinearLayout parent, String name, Runnable action) {
        Button b = new Button(this);
        b.setText(name);
        b.setAllCaps(false);
        b.setOnClickListener(v -> action.run());
        parent.addView(b);
        return b;
    }

    private void heading() {
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(20), dp(14), dp(20), dp(8));
        page.setBackgroundColor(0xff0c1423);
        page.setFocusableInTouchMode(true);
        setContentView(page);
        label("NAS Files", 28).setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        label(path.isEmpty() ? "WILKO" : "WILKO / " + String.join(" / ", path), 17);
        LinearLayout row = new LinearLayout(this);
        page.addView(row);
        button(row, path.isEmpty() ? "Dashboard" : "Up", this::onBackPressed);
        if (login != null) {
            button(row, "Refresh", () -> browse(login, false));
            button(row, "Sign out", () -> {
                request++;
                getSharedPreferences("nas", 0).edit().clear().apply();
                login = null;
                path.clear();
                signIn("");
            });
        }
    }

    private void signIn(String message) {
        heading();
        label(message.isEmpty() ? "Sign in to WILKO at " + host : message, 16);
        EditText user = new EditText(this);
        user.setSingleLine(true);
        user.setContentDescription("Share username");
        user.setText("wilko-smb");
        page.addView(user);
        EditText password = new EditText(this);
        password.setSingleLine(true);
        password.setHint("Share password");
        password.setContentDescription("Share password");
        password.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        password.setSaveEnabled(false);
        page.addView(password);
        button(page, "Connect", () -> {
            String name = user.getText().toString().trim(), secret = password.getText().toString();
            if (name.isEmpty() || secret.isEmpty()) { password.setError("Enter the share login"); return; }
            browse(new NasLogin(host, name, secret, ""), true);
        });
    }

    private void browse(NasLogin account, boolean save) {
        int pending = ++request;
        ArrayList<String> folder = new ArrayList<>(path);
        heading();
        label("Opening WILKO…", 16);
        worker.execute(() -> {
            try (NasClient smb = new NasClient(account)) {
                List<NasClient.Entry> files = smb.list(folder);
                runOnUiThread(() -> {
                    if (request != pending || isFinishing() || isDestroyed()) return;
                    try { if (save) login = account.save(this); }
                    catch (Exception e) { signIn("Android could not store the share login."); return; }
                    showFiles(files);
                });
            } catch (Exception e) {
                String message = e instanceof SMBApiException
                        ? "WILKO returned " + String.valueOf(((SMBApiException) e).getStatus()) + ". Check the share login and permissions."
                        : "Could not reach WILKO. Check Tailscale, file sharing and the router address.";
                runOnUiThread(() -> {
                    if (request != pending || isFinishing() || isDestroyed()) return;
                    if (save) signIn(message);
                    else { heading(); label(message, 16); }
                });
            }
        });
    }

    private void showFiles(List<NasClient.Entry> files) {
        heading();
        if (files.isEmpty()) { label("This folder is empty.", 16); return; }
        ListView list = new ListView(this);
        page.addView(list, new LinearLayout.LayoutParams(-1, 0, 1));
        list.setAdapter(new ArrayAdapter<NasClient.Entry>(this, android.R.layout.simple_list_item_2, android.R.id.text1, files) {
            @Override public View getView(int position, View recycled, ViewGroup parent) {
                View row = super.getView(position, recycled, parent);
                NasClient.Entry file = getItem(position);
                ((TextView) row.findViewById(android.R.id.text1)).setText(file.name);
                ((TextView) row.findViewById(android.R.id.text2)).setText(file.folder ? "Folder" : Formatter.formatShortFileSize(NasActivity.this, file.size));
                return row;
            }
        });
        list.setOnItemClickListener((parent, view, index, id) -> {
            NasClient.Entry item = files.get(index);
            if (item.folder) { path.add(item.name); browse(login, false); return; }
            Uri file = NasProvider.uri(login, path, item);
            Intent open = new Intent(Intent.ACTION_VIEW).setDataAndType(file, NasProvider.mime(file));
            open.setClipData(ClipData.newRawUri(item.name, file));
            open.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startForegroundService(new Intent(this, NasTransferService.class));
            if (NasProvider.mime(file).startsWith("video/")) {
                try {
                    startActivity(new Intent(open).setPackage("org.videolan.vlc"));
                    return;
                } catch (ActivityNotFoundException ignored) { /* Use the installed video viewers. */ }
            }
            try { startActivity(open); }
            catch (ActivityNotFoundException e) { Toast.makeText(this, "Install a viewer for this file type.", Toast.LENGTH_LONG).show(); }
        });
    }
}
