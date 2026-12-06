package com.wilko.devnet.mobile;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.widget.Toast;
import java.util.List;

final class NasViewer {
    static void open(Activity activity, NasLogin login, List<String> folder, NasClient.Entry item, boolean vlcOnly) {
        Uri uri = NasProvider.uri(login, folder, item);
        String mime = NasProvider.mime(uri);
        Intent view = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime);
        view.setClipData(ClipData.newRawUri(item.name, uri));
        view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        activity.startForegroundService(new Intent(activity, NasTransferService.class));
        if (vlcOnly || mime.startsWith("video/")) {
            try {
                activity.startActivity(new Intent(view).setPackage("org.videolan.vlc"));
                return;
            } catch (ActivityNotFoundException e) {
                if (vlcOnly) {
                    Toast.makeText(activity, "Install VLC for Android to play this movie.", Toast.LENGTH_LONG).show();
                    return;
                }
            }
        }
        try { activity.startActivity(view); }
        catch (ActivityNotFoundException e) {
            Toast.makeText(activity, "Install a viewer for this file type.", Toast.LENGTH_LONG).show();
        }
    }
}
