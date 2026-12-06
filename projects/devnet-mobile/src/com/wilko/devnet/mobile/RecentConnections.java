package com.wilko.devnet.mobile;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** The groups API supplies totals; retained connection records establish device ownership. */
final class RecentConnections {
    private final String mac;
    private final Set<String> owned = new HashSet<>();
    RecentConnections(String mac) { this.mac = mac; }

    static class Usage {
        final long received, sent, total;
        Usage(JSONObject row) throws JSONException {
            received = row.getLong("rx"); sent = row.getLong("tx");
            if (received < 0 || sent < 0) throw new JSONException("Invalid usage");
            total = Math.addExact(received, sent);
        }
    }

    static final class Group extends Usage {
        final String id, name;
        final long stamp;
        final int servers;
        Group(JSONObject row) throws JSONException {
            super(row);
            id = row.getString("id");
            String ip = row.getString("ip");
            String host = row.isNull("host") ? "" : row.getString("host");
            name = row.optBoolean("shared") ? "Shared IP · " + ip : host.isEmpty() ? ip : host;
            stamp = row.getLong("stamp"); servers = row.getInt("servers");
        }
    }

    static final class Snapshot {
        final List<Group> groups = new ArrayList<>();
        final boolean healthy, partial;
        Snapshot(boolean healthy, boolean partial) { this.healthy = healthy; this.partial = partial; }
    }

    Snapshot select(JSONObject recent, JSONObject grouped) throws JSONException {
        JSONArray records = recent.getJSONArray("records"), rows = grouped.getJSONArray("rows");
        Set<String> proven = new HashSet<>(owned), other = new HashSet<>(), retained = new HashSet<>();
        for (int i = 0; i < records.length(); i++) {
            JSONObject record = records.getJSONObject(i);
            if (record.isNull("mac") || record.isNull("group")) continue;
            String group = record.getString("group");
            if (mac.equalsIgnoreCase(record.getString("mac"))) proven.add(group);
            else other.add(group);
        }
        proven.removeAll(other);
        Snapshot result = new Snapshot(recent.getBoolean("healthy") && grouped.getBoolean("healthy"),
                recent.optBoolean("partial") || grouped.optBoolean("partial"));
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.getJSONObject(i);
            String id = row.getString("id");
            if (proven.contains(id) && retained.add(id)) result.groups.add(new Group(row));
        }
        // The raw flow ring and group ring age independently. Retain verified IDs only
        // while the router still has the group; a recycled LAN IP is never proof.
        owned.clear(); owned.addAll(retained);
        result.groups.sort((a,b) -> Long.compare(b.stamp, a.stamp));
        return result;
    }

    static final class Server extends Usage {
        final String ip;
        Server(JSONObject row) throws JSONException { super(row); ip = row.getString("ip"); }
    }

    static final class Breakdown {
        final List<Server> servers = new ArrayList<>();
        final long received, sent, total;
        Breakdown(JSONArray rows) throws JSONException {
            long rx = 0, tx = 0;
            for (int i = 0; i < rows.length(); i++) {
                Server s = new Server(rows.getJSONObject(i));
                servers.add(s);
                rx = Math.addExact(rx, s.received); tx = Math.addExact(tx, s.sent);
            }
            received = rx; sent = tx; total = Math.addExact(rx, tx);
            servers.sort((a,b) -> {
                int cmp = Long.compare(b.total, a.total);
                return cmp == 0 ? a.ip.compareTo(b.ip) : cmp;
            });
        }
    }
}
