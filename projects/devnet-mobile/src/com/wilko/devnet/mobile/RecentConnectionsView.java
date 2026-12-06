package com.wilko.devnet.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Typeface;
import android.os.Handler;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.text.DateFormat;
import java.text.NumberFormat;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

final class RecentConnectionsView extends LinearLayout {
    private static final int PREVIEW = 3;
    private final Activity activity;
    private final DeviceReader reader;
    private final String token;
    private final RecentConnections selection;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler handler = new Handler();
    private final Runnable poll = this::refresh;
    private final DateFormat time = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT);
    private final TextView status;
    private final LinearLayout rows;
    private final Button more;
    private List<RecentConnections.Group> groups = Collections.emptyList();
    private Future<?> update, lookup;
    private AlertDialog dialog;
    private int generation;
    private boolean expanded;

    RecentConnectionsView(Activity activity, DeviceReader reader, String token, String mac) {
        super(activity);
        this.activity = activity; this.reader = reader; this.token = token;
        selection = new RecentConnections(mac);
        setOrientation(VERTICAL);
        TextView title = new TextView(activity);
        title.setText("Recent connections"); title.setTextSize(20);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD); addView(title);
        status = new TextView(activity);
        status.setTextSize(14); status.setText("Loading recent downloads…"); addView(status);
        rows = new LinearLayout(activity); rows.setOrientation(VERTICAL); addView(rows);
        more = new Button(activity);
        more.setAllCaps(false); more.setVisibility(GONE);
        more.setOnClickListener(v -> { expanded = !expanded; showRows(); });
        addView(more, new LayoutParams(-2, -2));
    }

    void start() { refresh(); }
    void stop() {
        generation++;
        handler.removeCallbacks(poll);
        if (update != null) update.cancel(true);
        if (dialog != null) dialog.dismiss();
    }
    void close() { worker.shutdownNow(); }

    private void refresh() {
        int current = generation;
        update = worker.submit(() -> {
            RecentConnections.Snapshot snapshot = null;
            boolean denied = false;
            try { snapshot = reader.history(token, selection); }
            catch (DeviceReader.Denied e) { denied = true; }
            catch (Exception ignored) { /* Retain the last successful list on a network interruption. */ }
            final RecentConnections.Snapshot result = snapshot;
            final boolean forbidden = denied;
            activity.runOnUiThread(() -> {
                if (generation != current || activity.isFinishing() || activity.isDestroyed()) return;
                if (forbidden) {
                    groups = Collections.emptyList(); showRows();
                    if (dialog != null) dialog.dismiss();
                    status.setText("Router access to connection history was denied.");
                    return;
                }
                if (result == null) {
                    status.setText(groups.isEmpty() ? "History unavailable. Retrying…" : "History unavailable. Showing the last update.");
                } else {
                    groups = result.groups;
                    String note = groups.isEmpty() ? "Waiting for a download to close or go idle." : "Tap a website for server IPs and data usage.";
                    if (!result.healthy) note = "Router collection paused. Showing retained history.";
                    else if (result.partial) note += " Router sample is partial.";
                    status.setText(note);
                    showRows();
                }
                handler.postDelayed(poll, 6000);
            });
        });
    }

    private void showRows() {
        int count = expanded ? groups.size() : Math.min(PREVIEW, groups.size());
        while (rows.getChildCount() > count) rows.removeViewAt(rows.getChildCount()-1);
        for (int i = 0; i < count; i++) {
            RecentConnections.Group g = groups.get(i);
            Button row = (Button)rows.getChildAt(i);
            if (row == null || !g.id.equals(row.getTag())) {
                if (row != null) rows.removeViewAt(i);
                row = new Button(activity);
                row.setAllCaps(false); row.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
                row.setTag(g.id); rows.addView(row, i, new LayoutParams(-1,-2));
            }
            String summary = DevicesActivity.bytes(g.total) + " total · " + g.servers
                    + (g.servers == 1 ? " server" : " servers") + " · " + time.format(new Date(g.stamp*1000));
            row.setText(g.name + "\n" + summary);
            row.setOnClickListener(v -> open(g));
        }
        more.setVisibility(groups.size() > PREVIEW ? VISIBLE : GONE);
        more.setText(expanded ? "Show fewer" : "Show all " + groups.size());
    }

    private static String usage(long rx, long tx) {
        return DevicesActivity.bytes(rx) + " received · " + DevicesActivity.bytes(tx) + " sent";
    }

    private String describe(RecentConnections.Breakdown data) {
        if (data.servers.isEmpty()) return "This entry has left the router’s recent history.";
        StringBuilder s = new StringBuilder(DevicesActivity.bytes(data.total)).append(" total (")
                .append(NumberFormat.getIntegerInstance().format(data.total)).append(" bytes)\n")
                .append(usage(data.received, data.sent)).append("\n\nServer IPs");
        for (RecentConnections.Server server : data.servers) {
            s.append("\n\n").append(server.ip).append(" · ").append(DevicesActivity.bytes(server.total))
                    .append(" total\n").append(usage(server.received, server.sent));
        }
        return s.toString();
    }

    private void open(RecentConnections.Group group) {
        if (dialog != null) dialog.dismiss();
        final AlertDialog opened = new AlertDialog.Builder(activity).setTitle(group.name)
                .setMessage("Loading server usage…").setPositiveButton("Done", null).create();
        dialog = opened;
        opened.setOnDismissListener(d -> {
            if (dialog == opened) {
                dialog = null;
                if (lookup != null) lookup.cancel(true);
            }
        });
        opened.show();
        lookup = worker.submit(() -> {
            String body;
            try { body = describe(reader.servers(token, group.id)); }
            catch (DeviceReader.Denied e) { body = "Router access to server details was denied."; }
            catch (Exception e) { body = "Couldn’t load server details. Tap the website again to retry."; }
            final String message = body;
            activity.runOnUiThread(() -> {
                if (dialog == opened && opened.isShowing()) opened.setMessage(message);
            });
        });
    }
}
