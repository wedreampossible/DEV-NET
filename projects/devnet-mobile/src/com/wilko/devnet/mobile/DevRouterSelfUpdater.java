package com.wilko.devnet.mobile;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Self-Hosted DEV-ROUTER (:18488 LAN / :8488 5G-LTE Tailscale HTTPS) SHA-256 Update Engine for DEV-NET Mobile.
 */
final class DevRouterSelfUpdater {
    static final String PREF_HUB_LAN_KEY = "devrouter_hub_lan_url";
    static final String PREF_HUB_LTE_KEY = "devrouter_hub_lte_url";
    static final String DEFAULT_HUB_LAN_URL = "http://updates.dev-router.lan:18488";
    static final String DEFAULT_HUB_LTE_URL = "https://node.example.invalid:8488";
    static final String DEFAULT_HUB_TS_HTTP_URL = "http://node.example.invalid:18488";
    static final long MAX_APK_BYTES = 96L * 1024L * 1024L;

    private DevRouterSelfUpdater() {}

    static final class ReleaseInfo {
        final String packageName;
        final String filename;
        final int versionCode;
        final String versionName;
        final String sha256;
        final long sizeBytes;
        final String urlLan;
        final String urlLteHttps;
        final String urlLteTailscale;

        ReleaseInfo(String packageName, String filename, int versionCode, String versionName,
                    String sha256, long sizeBytes, String urlLan, String urlLteHttps, String urlLteTailscale) {
            this.packageName = packageName;
            this.filename = filename;
            this.versionCode = versionCode;
            this.versionName = versionName;
            this.sha256 = sha256;
            this.sizeBytes = sizeBytes;
            this.urlLan = urlLan;
            this.urlLteHttps = urlLteHttps;
            this.urlLteTailscale = urlLteTailscale;
        }

        List<String> orderedDownloadUrls(String activeHubBase, boolean preferCellularLte) {
            Set<String> out = new LinkedHashSet<>();
            if (activeHubBase != null && !activeHubBase.isEmpty() && filename != null && !filename.isEmpty()) {
                String c = activeHubBase.endsWith("/") ? activeHubBase.substring(0, activeHubBase.length() - 1) : activeHubBase;
                out.add(c + "/files/" + filename);
            }
            if (preferCellularLte) {
                addUrl(out, urlLteHttps);
                addUrl(out, urlLteTailscale);
                addUrl(out, urlLan);
            } else {
                addUrl(out, urlLan);
                addUrl(out, urlLteHttps);
                addUrl(out, urlLteTailscale);
            }
            return new ArrayList<>(out);
        }

        private static void addUrl(Set<String> set, String u) {
            if (u != null && (u.startsWith("http://") || u.startsWith("https://"))) set.add(u);
        }
    }

    static final class ProbeResult {
        final boolean ok;
        final String activePath;
        final String activeBaseUrl;
        final ReleaseInfo release;
        final String error;

        ProbeResult(boolean ok, String activePath, String activeBaseUrl, ReleaseInfo release, String error) {
            this.ok = ok;
            this.activePath = activePath;
            this.activeBaseUrl = activeBaseUrl;
            this.release = release;
            this.error = error;
        }
    }

    static boolean isValidSha256(String digest) {
        if (digest == null || digest.length() != 64) return false;
        for (int i = 0; i < 64; i++) {
            char c = digest.charAt(i);
            boolean hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
            if (!hex) return false;
        }
        return true;
    }

    static String sha256Hex(byte[] bytes) {
        try {
            return toHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    static String fileSha256Hex(File file) throws IOException {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[65536];
            try (InputStream in = new FileInputStream(file)) {
                int n;
                while ((n = in.read(buf)) != -1) md.update(buf, 0, n);
            }
            return toHex(md.digest());
        } catch (IOException ioe) {
            throw ioe;
        } catch (Exception e) {
            throw new IOException("SHA-256 error", e);
        }
    }

    static void verifyFileSha256OrThrow(File file, String expectedSha256) throws IOException {
        if (!isValidSha256(expectedSha256)) {
            throw new SecurityException("Invalid expected SHA-256");
        }
        String exp = expectedSha256.toLowerCase(Locale.ROOT);
        String actual = fileSha256Hex(file);
        if (!exp.equals(actual)) {
            throw new SecurityException("SHA-256 mismatch: expected " + exp + " got " + actual);
        }
    }

    static ReleaseInfo parseManifest(String manifestJson, String packageName) {
        if (manifestJson == null) return null;
        String block = findAppBlock(manifestJson, packageName);
        if (block == null && !"org.devnet.mobile".equals(packageName)) {
            block = findAppBlock(manifestJson, "org.devnet.mobile");
        }
        if (block == null) return null;
        String sha = jsonString(block, "sha256");
        if (!isValidSha256(sha)) return null;
        String fn = jsonString(block, "filename");
        String vn = jsonString(block, "version_name");
        int vc = (int) jsonLong(block, "version_code", 0L);
        long sz = jsonLong(block, "size_bytes", 0L);
        String urls = subObject(block, "urls");
        String uSrc = urls != null ? urls : block;
        return new ReleaseInfo(
                packageName,
                fn != null ? fn : "",
                vc,
                vn != null ? vn : "",
                sha.toLowerCase(Locale.ROOT),
                sz,
                orEmpty(jsonString(uSrc, "lan")),
                orEmpty(jsonString(uSrc, "lte_https")),
                orEmpty(jsonString(uSrc, "lte_tailscale"))
        );
    }

    private static String orEmpty(String s) {
        return s == null ? "" : s;
    }

    private static String findAppBlock(String json, String keyOrPkg) {
        String keyNeedle = "\"" + keyOrPkg + "\"";
        int idx = 0;
        while ((idx = json.indexOf(keyNeedle, idx)) >= 0) {
            int after = idx + keyNeedle.length();
            while (after < json.length() && Character.isWhitespace(json.charAt(after))) after++;
            if (after < json.length() && json.charAt(after) == ':') {
                int brace = json.indexOf('{', after);
                int end = brace >= 0 ? matchingBrace(json, brace) : -1;
                if (brace >= 0 && end > brace) {
                    return json.substring(brace, end + 1);
                }
            }
            idx += keyNeedle.length();
        }
        return null;
    }

    private static String subObject(String json, String key) {
        return findAppBlock(json, key);
    }

    private static int matchingBrace(String s, int openBrace) {
        int depth = 0;
        boolean inStr = false;
        for (int i = openBrace; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '"' && (i == 0 || s.charAt(i - 1) != '\\')) {
                inStr = !inStr;
                continue;
            }
            if (inStr) continue;
            if (c == '{') depth++;
            else if (c == '}') {
                depth--;
                if (depth == 0) return i;
            }
        }
        return -1;
    }

    private static String jsonString(String block, String key) {
        Matcher m = Pattern.compile("\"" + Pattern.quote(key) + "\"\\s*:\\s*\"([^\"]*)\"").matcher(block);
        return m.find() ? m.group(1) : null;
    }

    private static long jsonLong(String block, String key, long fallback) {
        Matcher m = Pattern.compile("\"" + Pattern.quote(key) + "\"\\s*:\\s*(-?[0-9]+)").matcher(block);
        if (m.find()) {
            try {
                return Long.parseLong(m.group(1));
            } catch (NumberFormatException ignored) {}
        }
        return fallback;
    }

    static List<String> orderedBases(String lanUrl, String lteUrl, String tsHttpUrl, boolean preferCellularLte) {
        Set<String> out = new LinkedHashSet<>();
        if (preferCellularLte) {
            addBase(out, lteUrl);
            addBase(out, tsHttpUrl);
            addBase(out, lanUrl);
        } else {
            addBase(out, lanUrl);
            addBase(out, lteUrl);
            addBase(out, tsHttpUrl);
        }
        return new ArrayList<>(out);
    }

    private static void addBase(Set<String> set, String raw) {
        if (raw == null) return;
        String c = raw.trim();
        while (c.endsWith("/")) c = c.substring(0, c.length() - 1);
        if (c.startsWith("http://") || c.startsWith("https://")) set.add(c);
    }

    static String pathLabel(String baseUrl) {
        if (baseUrl == null) return "UNKNOWN";
        String l = baseUrl.toLowerCase(Locale.ROOT);
        if (l.startsWith("https://") || l.contains(":8488")) {
            return "5G/LTE Tailscale HTTPS";
        }
        if (isOverlay(l)) return "5G/LTE Tailscale Direct";
        return "LAN / Wi-Fi (DEV-ROUTER)";
    }

    private static boolean isOverlay(String url) {
        try {
            String host = new URL(url).getHost().toLowerCase(Locale.ROOT);
            if (host.endsWith(".lan") || host.equals("localhost")) return false;
            if (host.matches("[0-9.]+")) {
                String[] parts = host.split("[.]");
                if (parts.length != 4 || !parts[0].equals("100")) return false;
                int subnet = Integer.parseInt(parts[1]);
                return subnet >= 64 && subnet < 128;
            }
            return host.contains(".");
        } catch (Exception ignored) {
            return false;
        }
    }

    static ProbeResult probeManifest(List<String> hubBases, String packageName) {
        String lastErr = "No Update Hub configured";
        for (String base : hubBases) {
            HttpURLConnection conn = null;
            try {
                boolean isLan = !base.startsWith("https://") && !isOverlay(base);
                conn = (HttpURLConnection) new URL(base + "/api/manifest.json").openConnection();
                conn.setRequestMethod("GET");
                conn.setConnectTimeout(isLan ? 2200 : 5000);
                conn.setReadTimeout(isLan ? 3500 : 7500);
                int code = conn.getResponseCode();
                if (code != 200) {
                    lastErr = base + " HTTP " + code;
                    continue;
                }
                String body = readBody(conn.getInputStream());
                ReleaseInfo rel = parseManifest(body, packageName);
                if (rel == null) {
                    lastErr = "DEV-NET Mobile not published yet on " + base;
                    continue;
                }
                return new ProbeResult(true, pathLabel(base), base, rel, "");
            } catch (Exception e) {
                lastErr = base + ": " + e.getClass().getSimpleName();
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
        return new ProbeResult(false, "OFFLINE", "", null, lastErr);
    }

    static File downloadAndVerify(ReleaseInfo rel, String activeBase, boolean preferCellularLte, File targetDir) throws IOException {
        if (rel == null || !isValidSha256(rel.sha256)) throw new IOException("Invalid release metadata");
        if (!targetDir.isDirectory() && !targetDir.mkdirs() && !targetDir.isDirectory()) {
            throw new IOException("Update cache unavailable");
        }
        File finalApk = new File(targetDir, rel.sha256 + ".apk");
        if (finalApk.isFile()) {
            try {
                verifyFileSha256OrThrow(finalApk, rel.sha256);
                return finalApk;
            } catch (Exception ignored) {
                finalApk.delete();
            }
        }
        IOException lastEx = new IOException("No reachable URL for " + rel.filename);
        for (String dlUrl : rel.orderedDownloadUrls(activeBase, preferCellularLte)) {
            HttpURLConnection conn = null;
            File tmp = null;
            try {
                conn = (HttpURLConnection) new URL(dlUrl).openConnection();
                conn.setRequestMethod("GET");
                conn.setConnectTimeout(5000);
                conn.setReadTimeout(30000);
                conn.setRequestProperty("Accept-Encoding", "identity");
                if (conn.getResponseCode() != 200) {
                    throw new IOException("HTTP " + conn.getResponseCode());
                }
                tmp = File.createTempFile("devrouter-", ".tmp", targetDir);
                long size = 0L;
                byte[] buf = new byte[65536];
                try (InputStream in = conn.getInputStream(); FileOutputStream out = new FileOutputStream(tmp)) {
                    int n;
                    while ((n = in.read(buf)) != -1) {
                        size += n;
                        if (size > MAX_APK_BYTES) throw new IOException("APK too large");
                        out.write(buf, 0, n);
                    }
                }
                if (size <= 0) throw new IOException("Empty APK");
                verifyFileSha256OrThrow(tmp, rel.sha256);
                if (finalApk.exists()) finalApk.delete();
                if (!tmp.renameTo(finalApk)) throw new IOException("Failed saving verified APK");
                return finalApk;
            } catch (SecurityException se) {
                if (tmp != null) tmp.delete();
                throw se;
            } catch (IOException ioe) {
                if (tmp != null) tmp.delete();
                lastEx = ioe;
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
        throw lastEx;
    }

    private static String readBody(InputStream in) throws IOException {
        StringBuilder sb = new StringBuilder();
        try (BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            String ln;
            while ((ln = br.readLine()) != null) {
                sb.append(ln);
                if (sb.length() > 262144) break;
            }
        }
        return sb.toString();
    }

    private static String toHex(byte[] bytes) {
        char[] hex = "0123456789abcdef".toCharArray();
        char[] out = new char[bytes.length * 2];
        for (int i = 0; i < bytes.length; i++) {
            int v = bytes[i] & 0xFF;
            out[i * 2] = hex[v >>> 4];
            out[i * 2 + 1] = hex[v & 0x0F];
        }
        return new String(out);
    }
}
