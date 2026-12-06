package com.wilko.devnet.mobile;

import java.net.URI;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Locale;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/** Authenticate one HTTPS origin using an independently verified leaf certificate digest. */
final class RouterCertificate implements X509TrustManager {
    private final byte[] expected = new byte[32];

    private RouterCertificate(String fingerprint) {
        String hex = normalize(fingerprint);
        for (int i = 0; i < expected.length; i++) {
            expected[i] = (byte) Integer.parseInt(hex.substring(2 * i, 2 * i + 2), 16);
        }
    }

    static String normalize(String value) {
        String hex = value.trim().toLowerCase(Locale.ROOT);
        if (hex.matches("([0-9a-f]{2}:){31}[0-9a-f]{2}")) hex = hex.replace(":", "");
        if (!hex.matches("[0-9a-f]{64}")) {
            throw new IllegalArgumentException("Enter the 64 hexadecimal digits of the SHA-256 fingerprint.");
        }
        return hex;
    }

    static String origin(URI uri) {
        if (!"https".equalsIgnoreCase(uri.getScheme())) return "";
        return "https://" + uri.getHost().toLowerCase(Locale.ROOT) + ":" +
                (uri.getPort() == -1 ? 443 : uri.getPort());
    }

    static void configure(HttpsURLConnection connection, URI endpoint, String enrolledOrigin,
                          String fingerprint) throws GeneralSecurityException {
        if (fingerprint.isEmpty() || !origin(endpoint).equals(enrolledOrigin)) return;
        RouterCertificate pin = new RouterCertificate(fingerprint);
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, new TrustManager[]{pin}, null);
        connection.setSSLSocketFactory(context.getSocketFactory());
        // This private service may present a DNS name different from its enrolled VPN address.
        connection.setHostnameVerifier((host, session) -> {
            if (!endpoint.getHost().equalsIgnoreCase(host)) return false;
            try {
                pin.verify((X509Certificate) session.getPeerCertificates()[0]);
                return true;
            } catch (SSLPeerUnverifiedException | CertificateException e) {
                return false;
            }
        });
    }

    private void verify(X509Certificate leaf) throws CertificateException {
        leaf.checkValidity();
        try {
            byte[] actual = MessageDigest.getInstance("SHA-256").digest(leaf.getEncoded());
            if (!MessageDigest.isEqual(expected, actual)) {
                throw new CertificateException("Router certificate fingerprint mismatch");
            }
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new CertificateException(e);
        }
    }

    @Override public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
        if (chain == null || chain.length == 0) throw new CertificateException("Missing server certificate");
        verify(chain[0]);
    }

    @Override public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException {
        throw new CertificateException("Server verification only");
    }

    @Override public X509Certificate[] getAcceptedIssuers() {
        return new X509Certificate[0];
    }
}
