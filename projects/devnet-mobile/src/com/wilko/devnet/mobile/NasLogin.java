package com.wilko.devnet.mobile;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.Locale;
import java.util.UUID;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

final class NasLogin {
    private static final String ALIAS = "devnet.smb.password";
    final String host, user, password, id, share;

    NasLogin(String host, String user, String password, String id) {
        this(host, user, password, id, "WILKO");
    }

    NasLogin(String host, String user, String password, String id, String share) {
        this.host = host;
        this.user = user;
        this.password = password;
        this.id = id;
        this.share = (share == null || share.trim().isEmpty()) ? "WILKO" : share.trim();
    }

    static String host(Context context) {
        String url = context.getSharedPreferences("devnet", 0).getString("dashboard_url", "");
        return url.isEmpty() ? "" : DashboardUrl.parse(url).getHost().toLowerCase(Locale.ROOT);
    }

    private static SecretKey key(boolean create) throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (create && !store.containsAlias(ALIAS)) {
            KeyGenerator gen = KeyGenerator.getInstance("AES", "AndroidKeyStore");
            gen.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            return gen.generateKey();
        }
        return (SecretKey) store.getKey(ALIAS, null);
    }

    private static byte[] binding(String host, String user, String id) {
        return (host + "\n445/WILKO\n" + user + "\n" + id).getBytes(StandardCharsets.UTF_8);
    }

    NasLogin save(Context context) throws Exception {
        String newId = UUID.randomUUID().toString();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key(true));
        cipher.updateAAD(binding(host, user, newId));
        byte[] sealed = cipher.doFinal(password.getBytes(StandardCharsets.UTF_8));
        context.getSharedPreferences("nas", 0).edit().clear().putString("host", host).putString("user", user)
                .putString("share", share)
                .putString("id", newId).putString("iv", Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP))
                .putString("sealed", Base64.encodeToString(sealed, Base64.NO_WRAP)).apply();
        return new NasLogin(host, user, password, newId, share);
    }

    static NasLogin load(Context context) throws Exception {
        SharedPreferences prefs = context.getSharedPreferences("nas", 0);
        String host = host(context), user = prefs.getString("user", ""), id = prefs.getString("id", "");
        String share = prefs.getString("share", "WILKO");
        if (host.isEmpty() || !host.equals(prefs.getString("host", "")) || id.isEmpty()) return null;
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key(false),
                new GCMParameterSpec(128, Base64.decode(prefs.getString("iv", ""), Base64.DEFAULT)));
        cipher.updateAAD(binding(host, user, id));
        byte[] password = cipher.doFinal(Base64.decode(prefs.getString("sealed", ""), Base64.DEFAULT));
        return new NasLogin(host, user, new String(password, StandardCharsets.UTF_8), id, share);
    }
}
