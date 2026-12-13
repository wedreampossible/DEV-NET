package com.wilko.devnet.mobile;

public final class DevNasTunnelTest {
    public static void main(String[] args) {
        expect("clean bare fqdn", DevNasTunnel.cleanHost("nas.example.invalid"), "nas.example.invalid");
        expect("clean https url", DevNasTunnel.cleanHost(" https://NAS.example.invalid:8443/path "), "nas.example.invalid");
        expect("nextcloud url", DevNasTunnel.nextcloudUrl("nas.example.invalid"), "https://nas.example.invalid/");
        expect("jellyfin url", DevNasTunnel.jellyfinUrl("nas.example.invalid"), "https://nas.example.invalid:8443/");
        expect("filebrowser url", DevNasTunnel.filebrowserUrl("nas.example.invalid"), "https://nas.example.invalid:8088/");
        expect("ariang url", DevNasTunnel.ariangUrl("nas.example.invalid"), "https://nas.example.invalid:6880/");
        expect("bridge health url", DevNasTunnel.bridgeHealthUrl("nas.example.invalid"), "https://nas.example.invalid:18445/health");

        boolean rejectedHttp = false;
        try {
            DevNasTunnel.cleanHost("http://nas.example.invalid");
        } catch (IllegalArgumentException expected) {
            rejectedHttp = true;
        }
        if (!rejectedHttp) {
            throw new AssertionError("Expected http:// to be rejected by DevNasTunnel.cleanHost");
        }
        System.out.println("DevNasTunnelTest: PASS");
    }

    private static void expect(String label, String actual, String expected) {
        if (!expected.equals(actual)) {
            throw new AssertionError(label + ": expected " + expected + " got " + actual);
        }
    }
}
