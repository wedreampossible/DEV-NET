package com.wilko.devnet.mobile;

import android.content.Context;
import android.content.SharedPreferences;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import javax.net.ssl.HttpsURLConnection;

/** Reads LAN membership and current-period traffic from the router's existing LuCI services. */
final class DeviceReader {
    private static final String ANONYMOUS = "00000000000000000000000000000000";
    final URI endpoint;
    final String origin, pinOrigin, pin;

    DeviceReader(Context context) {
        SharedPreferences prefs = context.getSharedPreferences("devnet", Context.MODE_PRIVATE);
        String url = prefs.getString("dashboard_url", "");
        if (url.isEmpty()) throw new IllegalArgumentException("Set the HTTPS dashboard URL in Settings first.");
        endpoint = DashboardUrl.parse(url).resolve("/ubus");
        origin = RouterCertificate.origin(endpoint);
        if (origin.isEmpty()) throw new IllegalArgumentException("Devices requires an HTTPS dashboard URL.");
        pinOrigin = prefs.getString("certificate_origin", "");
        pin = prefs.getString("certificate_sha256", "");
    }

    JSONObject traffic(String id) throws Exception {
        return call(id, "devnet.traffic", "snapshot", new JSONObject());
    }

    RecentConnections.Snapshot history(String token, RecentConnections selection) throws Exception {
        JSONObject recent = call(token, "devnet.history", "recent", new JSONObject());
        JSONObject groups = call(token, "devnet.history", "groups", new JSONObject());
        return selection.select(recent, groups);
    }

    RecentConnections.Breakdown servers(String token, String group) throws Exception {
        JSONObject response = call(token, "devnet.history", "servers", new JSONObject().put("id", group));
        return new RecentConnections.Breakdown(response.getJSONArray("servers"));
    }

    String identity() { return origin + "\n" + pinOrigin + "\n" + pin; }

    static final class Denied extends IOException {
        Denied(String operation) { super(operation); }
    }

    boolean sessionActive(String id) throws Exception {
        try {
            call(id, "session", "access", new JSONObject().put("scope", "ubus")
                    .put("object", "session").put("function", "access"));
            return true;
        } catch (Denied e) { return false; }
    }

    private JSONObject call(String session, String service, String method, JSONObject args) throws Exception {
        JSONArray params = new JSONArray().put(session).put(service).put(method).put(args);
        byte[] payload = new JSONObject().put("jsonrpc", "2.0").put("id", 1).put("method", "call")
                .put("params", params).toString().getBytes(StandardCharsets.UTF_8);
        HttpsURLConnection conn = (HttpsURLConnection)endpoint.toURL().openConnection();
        try {
            RouterCertificate.configure(conn, endpoint, pinOrigin, pin);
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(5000);
            conn.setReadTimeout(7000);
            conn.setRequestMethod("POST");
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setDoOutput(true);
            conn.setFixedLengthStreamingMode(payload.length);
            try (OutputStream out = conn.getOutputStream()) { out.write(payload); }
            int status = conn.getResponseCode();
            if (status == 401 || status == 403) throw new Denied(service + "." + method);
            if (status != 200) throw new IOException("Router HTTP " + status);
            try (InputStream input = conn.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                while ((n = input.read(buf)) != -1) {
                    if (out.size() + n > 2097152) throw new IOException("Router reply too large");
                    out.write(buf, 0, n);
                }
                JSONObject reply = new JSONObject(out.toString("UTF-8"));
                JSONObject error = reply.optJSONObject("error");
                int code = error == null ? 0 : error.optInt("code");
                if (code == -32002 || code == -32001) throw new Denied(service + "." + method);
                JSONArray result = reply.getJSONArray("result");
                if (result.getInt(0) == 6) throw new Denied(service + "." + method);
                if (result.getInt(0) != 0) throw new IOException(service + " unavailable");
                return result.getJSONObject(1);
            }
        } finally { conn.disconnect(); }
    }

    String login(String username, String password) throws Exception {
        String id = call(ANONYMOUS, "session", "login", new JSONObject().put("username", username)
                .put("password", password)).getString("ubus_rpc_session");
        if (!id.matches("[0-9a-f]{32}") || id.equals(ANONYMOUS)) throw new Denied("session.login");
        return id;
    }

    private String exec(String id, String command, String... args) throws Exception {
        JSONArray params = new JSONArray();
        for (String arg : args) params.put(arg);
        JSONObject result;
        try { result = call(id, "file", "exec", new JSONObject().put("command", command).put("params", params)); }
        catch (Denied e) { throw new Denied(command + " " + String.join(" ", args)); }
        if (result.getInt("code") != 0) throw new IOException("Router command unavailable");
        return result.getString("stdout");
    }

    static final class Device {
        final String mac;
        String name = "", address = "", attachment = "";
        long down = -1, up = -1;
        Device(String mac) { this.mac = mac; }
        String title() { return name.isEmpty() ? (address.isEmpty() ? mac : address) : name; }
    }

    static final class Snapshot {
        final List<Device> devices = new ArrayList<>();
        final List<String> warnings = new ArrayList<>();
    }

    private static String mac(String value) { return value.toLowerCase(Locale.ROOT); }

    private static String lanDevice(JSONArray interfaces) throws JSONException, IOException {
        for (int i = 0; i < interfaces.length(); i++) {
            JSONObject iface = interfaces.getJSONObject(i);
            if ("lan".equals(iface.optString("interface"))) return iface.getString("device");
        }
        throw new IOException("LAN interface unavailable");
    }

    private static boolean recentlyReachable(JSONArray states) {
        if (states == null) return false;
        for (int i = 0; i < states.length(); i++) {
            String state = states.optString(i);
            if ("REACHABLE".equals(state) || "DELAY".equals(state) || "PROBE".equals(state)) return true;
        }
        return false;
    }

    private final Map<String,String> aliases = new HashMap<>();
    private long nextAliasLookup;

    private void resolveUnnamed(String id, Map<String,Device> devices) {
        boolean missing = false;
        for (Device dev : devices.values()) {
            if (dev.name.isEmpty() && !aliases.containsKey(dev.mac)) missing = true;
        }
        long now = android.os.SystemClock.elapsedRealtime();
        if (missing && now >= nextAliasLookup) {
            nextAliasLookup = now + 60000;
            // Use the dashboard's public RPC contract for optional local names.
            try {
                JSONObject known = traffic(id).getJSONObject("devices");
                for (Iterator<String> it = known.keys(); it.hasNext();) {
                    JSONObject item = known.getJSONObject(it.next());
                    if (item.isNull("mac") || item.isNull("name")) continue;
                    String mac = mac(item.getString("mac"));
                    if (devices.containsKey(mac)) aliases.put(mac, item.getString("name"));
                }
            } catch (Exception ignored) { /* Host hints and addresses remain usable. */ }
        }
        for (Device dev : devices.values())
            if (dev.name.isEmpty() && aliases.containsKey(dev.mac)) dev.name = aliases.get(dev.mac);
    }

    Snapshot read(String id) throws Exception {
        Snapshot result = new Snapshot();
        Map<String,Device> devices = new HashMap<>();
        String bridge = lanDevice(call(id, "network.interface", "dump", new JSONObject()).getJSONArray("interface"));
        JSONObject network = call(id, "luci-rpc", "getNetworkDevices", new JSONObject());
        JSONArray members = network.getJSONObject(bridge).getJSONArray("ports");
        // These are the same read-only neighbor queries used by LuCI's Routing page.
        for (String family : new String[] {"-4", "-6"}) {
            JSONArray neighbors = new JSONArray(exec(id, "/sbin/ip", family, "-j", "neigh", "show"));
            for (int i = 0; i < neighbors.length(); i++) {
                JSONObject row = neighbors.getJSONObject(i);
                if (!bridge.equals(row.optString("dev")) || row.isNull("lladdr")
                        || !recentlyReachable(row.optJSONArray("state"))) continue;
                Device dev = devices.computeIfAbsent(mac(row.getString("lladdr")), Device::new);
                dev.attachment = "LAN · recently seen";
                if (dev.address.isEmpty()) dev.address = row.optString("dst");
            }
        }
        for (int i = 0; i < members.length(); i++) {
            String member = members.getString(i);
            JSONObject port = network.optJSONObject(member);
            if (port == null || !port.optBoolean("wireless")) continue;
            JSONArray stations = call(id, "iwinfo", "assoclist", new JSONObject().put("device", member)).getJSONArray("results");
            for (int k = 0; k < stations.length(); k++) {
                JSONObject station = stations.getJSONObject(k);
                if (!station.optBoolean("authorized", true)) continue;
                Device dev = devices.computeIfAbsent(mac(station.getString("mac")), Device::new);
                dev.attachment = "Wi-Fi · connected";
            }
        }
        // DHCP and host hints label observed clients. They never establish presence.
        JSONObject hints = call(id, "luci-rpc", "getHostHints", new JSONObject());
        for (Iterator<String> it = hints.keys(); it.hasNext();) {
            String key = it.next();
            Device dev = devices.get(mac(key));
            if (dev == null) continue;
            JSONObject hint = hints.getJSONObject(key);
            dev.name = hint.optString("name", "");
            JSONArray ips = hint.optJSONArray("ipaddrs");
            if (ips == null || ips.length() == 0) ips = hint.optJSONArray("ip6addrs");
            if (ips != null && dev.address.isEmpty()) dev.address = ips.optString(0, "");
        }
        resolveUnnamed(id, devices);
        try {
            JSONObject usage = new JSONObject(exec(id, "/usr/libexec/nlbwmon-action", "download", "-g", "mac"));
            JSONArray columns = usage.getJSONArray("columns"), rows = usage.getJSONArray("data");
            int m = column(columns, "mac"), down = column(columns, "rx_bytes"), up = column(columns, "tx_bytes");
            for (int i = 0; i < rows.length(); i++) {
                JSONArray row = rows.getJSONArray(i);
                Device dev = devices.get(mac(row.getString(m)));
                if (dev != null) { dev.down = row.getLong(down); dev.up = row.getLong(up); }
            }
        } catch (Denied e) {
            if (!sessionActive(id)) throw e;
            result.warnings.add("Your signed-in account lacks access to bandwidth totals.");
        } catch (Exception e) { result.warnings.add("Usage unavailable. Check the router’s bandwidth monitor."); }
        result.devices.addAll(devices.values());
        result.devices.sort((a,b) -> {
            int byUse = Long.compare(b.down + b.up, a.down + a.up);
            return byUse == 0 ? a.title().compareToIgnoreCase(b.title()) : byUse;
        });
        return result;
    }

    private static int column(JSONArray columns, String key) throws JSONException {
        for (int i = 0; i < columns.length(); i++) if (key.equals(columns.getString(i))) return i;
        throw new JSONException("Missing usage column");
    }
}
