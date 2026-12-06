package com.wilko.devnet.mobile;

import java.net.URI;
import java.net.URISyntaxException;

final class DashboardUrl {
    private DashboardUrl() {}

    static URI parse(String input) {
        String value = input.trim();
        if (!value.contains("://")) value = "https://" + value;
        try {
            URI uri = new URI(value).parseServerAuthority();
            String scheme = uri.getScheme();
            if (("https".equalsIgnoreCase(scheme) || "http".equalsIgnoreCase(scheme))
                    && uri.getHost() != null && uri.getRawUserInfo() == null
                    && uri.getPort() != 0 && uri.getPort() <= 65535) {
                return uri;
            }
        } catch (URISyntaxException ignored) {
            // Use the same validation message for malformed input.
        }
        throw new IllegalArgumentException("Enter a valid HTTP or HTTPS URL without embedded credentials.");
    }
}
