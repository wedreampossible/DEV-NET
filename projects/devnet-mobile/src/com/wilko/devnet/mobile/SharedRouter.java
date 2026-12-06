package com.wilko.devnet.mobile;

import android.net.Uri;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONException;
import org.json.JSONObject;

final class SharedRouter {
    static final String ORIGIN = "https://100.110.245.99:8443";
    static final String DASHBOARD = ORIGIN + "/smartwan/";
    static final String PIN = "483cf541f034a478f9d33879b00088ac351b194ec0e6ffa3ff563cf692d13b9e";

    private SharedRouter() {}

    static String updateUrl(String role) {
        return ORIGIN + "/cgi-bin/devnet-media?update=android&role=" + Uri.encode(role);
    }

    static HttpsURLConnection connect(String url) throws IOException {
        URI endpoint = URI.create(url);
        HttpsURLConnection connection = (HttpsURLConnection) endpoint.toURL().openConnection();
        if (ORIGIN.equals(RouterCertificate.origin(endpoint))) {
            try {
                RouterCertificate.configure(connection, endpoint, ORIGIN, PIN);
            } catch (GeneralSecurityException e) {
                throw new IOException("Could not verify the private router.", e);
            }
        }
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(4000);
        connection.setReadTimeout(7000);
        connection.setUseCaches(false);
        return connection;
    }

    static JSONObject json(HttpsURLConnection connection) throws IOException, JSONException {
        if (connection.getResponseCode() != 200) throw new IOException("Version unavailable");
        try (InputStream input = connection.getInputStream()) {
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            byte[] buffer = new byte[512];
            for (int n; (n = input.read(buffer)) != -1;) {
                if (body.size() + n > 1024) throw new IOException("Invalid release response");
                body.write(buffer, 0, n);
            }
            return new JSONObject(new String(body.toByteArray(), StandardCharsets.UTF_8));
        }
    }
}
