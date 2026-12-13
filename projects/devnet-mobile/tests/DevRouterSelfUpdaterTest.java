package com.wilko.devnet.mobile;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;

public final class DevRouterSelfUpdaterTest {
    public static void main(String[] args) throws Exception {
        byte[] payload = "DEV-NET-Mobile-v0.3.1-signed-test".getBytes(StandardCharsets.UTF_8);
        String sha = DevRouterSelfUpdater.sha256Hex(payload);

        String manifest = "{\n"
                + "  \"ok\": true,\n"
                + "  \"apps\": {\n"
                + "    \"com.wilko.devnet.mobile\": {\n"
                + "      \"filename\": \"DEV-NET-Mobile.apk\",\n"
                + "      \"package_name\": \"com.wilko.devnet.mobile\",\n"
                + "      \"version_code\": 20,\n"
                + "      \"version_name\": \"0.3.1\",\n"
                + "      \"size_bytes\": " + payload.length + ",\n"
                + "      \"sha256\": \"" + sha + "\",\n"
                + "      \"urls\": {\n"
                + "        \"lan\": \"http://updates.dev-router.lan:18488/files/DEV-NET-Mobile.apk\",\n"
                + "        \"lte_https\": \"https://node.example.invalid:8488/files/DEV-NET-Mobile.apk\"\n"
                + "      }\n"
                + "    }\n"
                + "  }\n"
                + "}\n";

        DevRouterSelfUpdater.ReleaseInfo rel = DevRouterSelfUpdater.parseManifest(manifest, "com.wilko.devnet.mobile");
        if (rel == null || rel.versionCode != 20 || !"0.3.1".equals(rel.versionName) || !sha.equals(rel.sha256)) {
            throw new AssertionError("Failed parsing DEV-NET Mobile v0.3.1 manifest");
        }

        File good = File.createTempFile("devnet-good-", ".apk");
        File bad = File.createTempFile("devnet-bad-", ".apk");
        try {
            try (FileOutputStream out = new FileOutputStream(good)) {
                out.write(payload);
            }
            DevRouterSelfUpdater.verifyFileSha256OrThrow(good, sha);

            byte[] tampered = payload.clone();
            tampered[tampered.length - 1] ^= 0x04;
            try (FileOutputStream out = new FileOutputStream(bad)) {
                out.write(tampered);
            }
            boolean rejected = false;
            try {
                DevRouterSelfUpdater.verifyFileSha256OrThrow(bad, sha);
            } catch (SecurityException expected) {
                rejected = true;
            }
            if (!rejected) {
                throw new AssertionError("Tampered DEV-NET APK must be rejected!");
            }
        } finally {
            good.delete();
            bad.delete();
        }
        System.out.println("DevRouterSelfUpdaterTest: PASS");
    }
}
