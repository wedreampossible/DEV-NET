package com.wilko.devnet.mobile;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** One device's observed IPv4 flows. The first observation of a flow establishes its baseline. */
final class DeviceTraffic {
    static final int WINDOW_SECONDS = 60;
    static final class Point {
        final double time, down, up;
        Point(double time, double down, double up) { this.time = time; this.down = down; this.up = up; }
    }

    static final class Endpoint {
        final String address, protocol, label;
        int connections;
        long changedBytes;
        Endpoint(String address, String protocol, String label) {
            this.address = address; this.protocol = protocol; this.label = label;
        }
    }

    static final class Sample {
        final double time;
        final String boot;
        final boolean partial, accounting, dns;
        boolean unresolved;
        final Map<String,long[]> counters = new HashMap<>();
        final Map<String,Endpoint> activeFlows = new HashMap<>();
        final List<Endpoint> endpoints = new ArrayList<>();

        Sample(JSONObject raw, String mac, String selectedAddress) throws JSONException {
            time = raw.getDouble("seconds");
            boot = raw.getString("boot");
            if (boot.isEmpty() || !Double.isFinite(time)) throw new JSONException("Invalid snapshot clock");
            accounting = raw.getBoolean("accounting");
            partial = raw.getBoolean("partial");
            dns = raw.optBoolean("dnsAvailable");
            JSONObject devices = raw.getJSONObject("devices"), names = raw.optJSONObject("names");
            JSONArray flows = raw.getJSONArray("flows");
            Map<String,Endpoint> groups = new HashMap<>();
            for (int i = 0; i < flows.length(); i++) {
                JSONArray f = flows.getJSONArray(i);
                String client = f.getString(0);
                JSONObject device = devices.optJSONObject(client);
                if (device == null || device.isNull("mac")) {
                    if (client.equals(selectedAddress)) unresolved = true;
                    continue;
                }
                if (!mac.equalsIgnoreCase(device.getString("mac"))) continue;
                String ip = f.getString(1), proto = f.getString(4);
                int port = f.getInt(3);
                String endpointKey = ip + ":" + port + "/" + proto;
                String key = client + "|" + f.getInt(2) + "|" + endpointKey + "|" + f.getString(5);
                long down = f.getLong(6), up = f.getLong(7);
                if (down < 0 || up < 0) throw new JSONException("Invalid traffic counters");
                counters.put(key, new long[]{down, up});
                if (f.optBoolean(8)) continue;
                Endpoint endpoint = groups.get(endpointKey);
                if (endpoint == null) {
                    JSONObject hint = names == null ? null : names.optJSONObject(ip);
                    endpoint = new Endpoint(ip + ":" + port, proto.toUpperCase(Locale.ROOT), service(hint, proto, port));
                    groups.put(endpointKey, endpoint);
                }
                endpoint.connections++;
                activeFlows.put(key, endpoint);
            }
            endpoints.addAll(groups.values());
        }
    }

    private static String service(JSONObject hint, String protocol, int port) throws JSONException {
        JSONArray names = hint == null ? null : hint.optJSONArray("names");
        List<String> hosts = new ArrayList<>();
        if (names != null) for (int i = 0; i < names.length(); i++) hosts.add(names.getString(i));
        if (hint != null && (hint.optBoolean("shared") || hosts.size() > 1))
            return hosts.isEmpty() ? "Shared IP · multiple DNS names" : "Possible names · " + String.join(", ", hosts);
        if (hosts.size() == 1) return hosts.get(0) + " · DNS match";
        if (port == 443) return protocol.equals("udp") ? "Likely QUIC" : "Likely HTTPS";
        if (port == 80 && protocol.equals("tcp")) return "Likely HTTP";
        if (port == 53) return "Likely DNS";
        return "Unidentified service";
    }

    final ArrayDeque<Point> history = new ArrayDeque<>();
    private Sample previous;

    void reset() { history.clear(); previous = null; }

    Point accept(Sample sample) {
        double dt = previous == null ? 0 : sample.time - previous.time;
        if (previous != null && (!sample.boot.equals(previous.boot) || dt <= 0 || dt >= 12)) reset();
        boolean comparable = previous != null && usable(previous) && usable(sample);
        long down = 0, up = 0;
        boolean measured = sample.counters.isEmpty();
        if (comparable) {
            for (Map.Entry<String,long[]> item : sample.counters.entrySet()) {
                long[] old = previous.counters.get(item.getKey()), now = item.getValue();
                if (old == null || now[0] < old[0] || now[1] < old[1]) continue;
                long rx = now[0] - old[0], tx = now[1] - old[1];
                down += rx; up += tx; measured = true;
                Endpoint endpoint = sample.activeFlows.get(item.getKey());
                if (endpoint != null) endpoint.changedBytes += rx + tx;
            }
        }
        sample.endpoints.sort((a,b) -> {
            int cmp = Long.compare(b.changedBytes, a.changedBytes);
            if (cmp == 0) cmp = a.label.compareToIgnoreCase(b.label);
            if (cmp == 0) cmp = a.address.compareTo(b.address);
            return cmp != 0 ? cmp : a.protocol.compareTo(b.protocol);
        });
        boolean valid = comparable && measured;
        Point point = new Point(sample.time, valid ? down * 8.0 / dt / 1e6 : Double.NaN,
                valid ? up * 8.0 / dt / 1e6 : Double.NaN);
        while (!history.isEmpty() && history.peekFirst().time < sample.time - WINDOW_SECONDS) history.removeFirst();
        history.addLast(point);
        previous = sample;
        return point;
    }

    private static boolean usable(Sample s) { return s.accounting && !s.partial && !s.unresolved; }

    static String rate(double mbps) {
        if (!Double.isFinite(mbps)) return "—";
        if (mbps > 0 && mbps < 1) return String.format(Locale.getDefault(), "%.1f kbps", mbps * 1000);
        return String.format(Locale.getDefault(), "%.2f Mbps", mbps);
    }
}
