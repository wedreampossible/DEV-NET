package com.wilko.devnet.mobile;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import javax.net.ssl.HttpsURLConnection;

/** Pure-HTTPS Tailscale Serve helper for DEV-NAS Nextcloud, Jellyfin, FileBrowser & Aria2 over LTE/Wi-Fi. */
final class DevNasTunnel {
    static final String PREF_HOST_KEY = "devnas_host";

    private DevNasTunnel() {}

    static String cleanHost(String raw) {
        if (raw == null) return "";
        String v = raw.trim();
        if (v.isEmpty()) return "";
        if (!v.contains("://")) v = "https://" + v;
        URI uri = DashboardUrl.parse(v);
        if (!"https".equalsIgnoreCase(uri.getScheme())) {
            throw new IllegalArgumentException("Use an HTTPS Tailscale MagicDNS host for DEV-NAS.");
        }
        return uri.getHost().toLowerCase(Locale.ROOT);
    }

    static String nextcloudUrl(String host) {
        return "https://" + cleanHost(host) + "/";
    }

    static String jellyfinUrl(String host) {
        return "https://" + cleanHost(host) + ":8443/";
    }

    static String filebrowserUrl(String host) {
        return "https://" + cleanHost(host) + ":8088/";
    }

    static String ariangUrl(String host) {
        return "https://" + cleanHost(host) + ":6880/";
    }

    static String bridgeHealthUrl(String host) {
        return "https://" + cleanHost(host) + ":18445/health";
    }

    static String bridgeDownloadsUrl(String host) {
        return "https://" + cleanHost(host) + ":18445/downloads";
    }

    static String checkHealth(String rawHost) {
        String url;
        try {
            url = bridgeHealthUrl(rawHost);
        } catch (IllegalArgumentException e) {
            return e.getMessage();
        }
        HttpsURLConnection conn = null;
        try {
            conn = (HttpsURLConnection) new URL(url).openConnection();
            conn.setConnectTimeout(6500);
            conn.setReadTimeout(8500);
            conn.setInstanceFollowRedirects(false);
            conn.setRequestMethod("GET");
            int code = conn.getResponseCode();
            if (code != 200) {
                return "DEV-NAS responded with HTTP " + code;
            }
            String body = readBody(conn.getInputStream());
            JSONObject h = new JSONObject(body);
            if (!h.optBoolean("ok", false)) {
                return "DEV-NAS bridge reported not ready.";
            }
            return String.format(Locale.US,
                    "ONLINE · Vault %.1f / %.1f GiB free · Services %d/%d DONE · DEV-ROUTER: %s (Fast Wi-Fi 6) + %s (Long-Range Wi-Fi)",
                    h.optDouble("vault_free_gb", 0.0),
                    h.optDouble("vault_total_gb", 0.0),
                    h.optInt("services_online", 0),
                    h.optInt("services_total", 12),
                    h.optString("router_ssid_5g", "DEV-ROUTER-5ghz"),
                    h.optString("router_ssid_2g", "DEV-ROUTER-2.4ghz"));
        } catch (Exception e) {
            return "Connection failed · " + e.getClass().getSimpleName();
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    static String queueDownload(String rawHost, String downloadUrl) {
        String target = downloadUrl == null ? "" : downloadUrl.trim();
        if (target.isEmpty()) {
            return "Paste an HTTP, HTTPS, FTP, or magnet link first.";
        }
        String endpoint;
        try {
            endpoint = bridgeDownloadsUrl(rawHost);
        } catch (IllegalArgumentException e) {
            return e.getMessage();
        }
        HttpsURLConnection conn = null;
        try {
            JSONObject payload = new JSONObject().put("url", target);
            conn = (HttpsURLConnection) new URL(endpoint).openConnection();
            conn.setConnectTimeout(6500);
            conn.setReadTimeout(9500);
            conn.setInstanceFollowRedirects(false);
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json");
            byte[] bytes = payload.toString().getBytes(StandardCharsets.UTF_8);
            try (OutputStream os = conn.getOutputStream()) {
                os.write(bytes);
            }
            int code = conn.getResponseCode();
            InputStream stream = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String body = stream != null ? readBody(stream) : "{}";
            JSONObject res = new JSONObject(body);
            if (res.optBoolean("ok", false)) {
                return res.optString("message", "Queued download on DEV-NAS Aria2.");
            }
            return "Aria2 error · " + res.optString("error", "HTTP " + code);
        } catch (Exception e) {
            return "Queue failed · " + e.getClass().getSimpleName();
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private static String readBody(InputStream in) throws Exception {
        StringBuilder sb = new StringBuilder();
        try (BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            String ln;
            while ((ln = br.readLine()) != null) {
                sb.append(ln);
                if (sb.length() > 32768) break;
            }
        }
        return sb.toString();
    }
}
