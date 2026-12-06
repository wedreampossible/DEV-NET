package com.wilko.devnet.mobile;

import android.app.Activity;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import javax.net.ssl.SSLException;

public final class DeviceTrafficActivity extends Activity {
    static final int SIGN_IN = RESULT_FIRST_USER;
    private final DeviceTraffic traffic = new DeviceTraffic();
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler handler = new Handler();
    private final Runnable poll = this::fetch;
    private Future<?> pending;
    private int generation;
    private DeviceReader reader;
    private String mac, address, token;
    private TrafficGraph graph;
    private RecentConnectionsView recent;
    private TextView down, up, notice, serviceStatus;
    private ArrayAdapter<DeviceTraffic.Endpoint> adapter;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        mac = getIntent().getStringExtra("mac");
        address = getIntent().getStringExtra("address");
        if (mac == null || mac.isEmpty()) { finish(); return; }
        reader = new DeviceReader(this);
        token = DevicesActivity.currentSession(reader);
        if (token.isEmpty()) { setResult(SIGN_IN); finish(); return; }

        ListView list = new ListView(this);
        list.setBackgroundColor(0xff0c1423);
        list.setPadding(dp(16), dp(6), dp(16), dp(10));
        list.setClipToPadding(false);
        list.setDividerHeight(dp(1));
        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.VERTICAL);
        Button back = new Button(this);
        back.setAllCaps(false); back.setText("Back to devices");
        back.setOnClickListener(v -> finish());
        head.addView(back, new LinearLayout.LayoutParams(-2,-2));
        text(head, getIntent().getStringExtra("name"), 25).setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        String identity = address == null || address.isEmpty() ? mac : address + "  ·  " + mac;
        text(head, identity, 14);
        LinearLayout speeds = new LinearLayout(this);
        head.addView(speeds);
        down = metric(speeds, "↓ Download", TrafficGraph.DOWN);
        up = metric(speeds, "↑ Upload", TrafficGraph.UP);
        graph = new TrafficGraph(this, traffic.history);
        head.addView(graph, new LinearLayout.LayoutParams(-1, dp(155)));
        notice = text(head, "", 14);
        recent = new RecentConnectionsView(this, reader, token, mac);
        head.addView(recent);
        text(head, "Websites and services", 20).setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        serviceStatus = text(head, "", 14);
        list.addHeaderView(head, null, false);
        adapter = new ArrayAdapter<DeviceTraffic.Endpoint>(this, android.R.layout.simple_list_item_2,
                android.R.id.text1, new ArrayList<>()) {
            @Override public boolean isEnabled(int position) { return false; }
            @Override public View getView(int pos, View recycled, ViewGroup parent) {
                View row = super.getView(pos, recycled, parent);
                DeviceTraffic.Endpoint ep = getItem(pos);
                TextView title = row.findViewById(android.R.id.text1);
                title.setText(ep.label); title.setSingleLine(false);
                TextView sub = row.findViewById(android.R.id.text2);
                String count = ep.connections == 1 ? "1 connection" : ep.connections + " connections";
                sub.setText(ep.address + " · " + ep.protocol + " · " + count);
                return row;
            }
        };
        list.setAdapter(adapter);
        setContentView(list);
    }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }
    private TextView text(LinearLayout parent, String s, int size) {
        TextView v = new TextView(this);
        v.setText(s); v.setTextSize(size); v.setTextColor(0xffe5efff);
        v.setPadding(0, dp(3), 0, dp(5));
        parent.addView(v);
        return v;
    }

    private TextView metric(LinearLayout row, String label, int color) {
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        row.addView(col, new LinearLayout.LayoutParams(0,-2,1));
        text(col,label,15).setTextColor(color);
        TextView value = text(col,"—",22);
        value.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        return value;
    }

    @Override protected void onResume() {
        super.onResume();
        if (graph == null || isFinishing()) return;
        clear("Waiting for the first router sample…");
        fetch();
        recent.start();
    }

    @Override protected void onPause() {
        generation++;
        if (recent != null) recent.stop();
        handler.removeCallbacks(poll);
        if (pending != null) pending.cancel(true);
        super.onPause();
    }

    @Override protected void onDestroy() {
        if (recent != null) recent.close();
        worker.shutdownNow();
        super.onDestroy();
    }

    private void clear(String reason) {
        traffic.reset();
        down.setText("—"); up.setText("—"); graph.invalidate();
        notice.setText(reason);
        adapter.clear();
        serviceStatus.setText("Waiting for current connections.");
    }

    private void display(DeviceTraffic.Sample sample) {
        DeviceTraffic.Point p = traffic.accept(sample);
        down.setText(DeviceTraffic.rate(p.down)); up.setText(DeviceTraffic.rate(p.up));
        graph.invalidate();
        String note = "Routed IPv4 TCP/UDP · 60-second history";
        if (!sample.accounting) note = "Router traffic counters are unavailable.";
        else if (sample.partial) note = "Router sample is partial. Speeds unavailable for this interval.";
        else if (sample.unresolved) note = "Waiting for the router to identify this device’s traffic.";
        else if (!Double.isFinite(p.down)) note = "Measuring the next interval… · Routed IPv4 TCP/UDP";
        notice.setText(note);

        adapter.setNotifyOnChange(false);
        adapter.clear(); adapter.addAll(sample.endpoints); adapter.notifyDataSetChanged();
        if (!sample.accounting) serviceStatus.setText("Connection data unavailable.");
        else if (sample.endpoints.isEmpty()) serviceStatus.setText(sample.partial || sample.unresolved
                ? "No confirmed connections in this sample." : "No routed IPv4 connections observed for this device.");
        else serviceStatus.setText(sample.dns ? "Router DNS matches can refer to shared servers."
                : "DNS names unavailable · showing server addresses and protocol hints.");
    }

    private void fetch() {
        final int current = generation;
        pending = worker.submit(() -> {
            DeviceTraffic.Sample sample = null;
            String error = "";
            boolean expired = false, retry = true;
            try {
                sample = new DeviceTraffic.Sample(reader.traffic(token), mac, address);
            } catch (DeviceReader.Denied e) {
                try {
                    expired = !reader.sessionActive(token);
                    retry = false;
                    error = "This account lacks permission to read live traffic.";
                } catch (Exception probeError) {
                    error = "Couldn’t verify the router session. Retrying…";
                }
            } catch (SSLException e) {
                error = "Router certificate verification failed. Check Connection diagnostics.";
                retry = false;
            } catch (Exception e) {
                error = "Live traffic unavailable. Retrying the router connection…";
            }
            final boolean signIn = expired, again = retry;
            final String message = error;
            final DeviceTraffic.Sample result = sample;
            runOnUiThread(() -> {
                if (current != generation || isFinishing() || isDestroyed()) return;
                if (signIn) { setResult(SIGN_IN); finish(); return; }
                if (result == null) clear(message); else display(result);
                if (again) handler.postDelayed(poll, result == null ? 5000 : 2000);
            });
        });
    }
}
