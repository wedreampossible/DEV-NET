package com.wilko.devnet.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.widget.Toast;

final class VlcPlayer {
    private static final String PACKAGE = "org.videolan.vlc";

    static void open(Activity activity, Uri file, String mime) {
        Intent play = new Intent(Intent.ACTION_VIEW).setPackage(PACKAGE).setDataAndType(file, mime);
        play.setClipData(ClipData.newRawUri(file.getLastPathSegment(), file));
        play.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        if (play.resolveActivity(activity.getPackageManager()) != null) {
            try {
                activity.startForegroundService(new Intent(activity, NasTransferService.class));
                activity.startActivity(play);
                return;
            } catch (ActivityNotFoundException ignored) { /* Removed between check and launch. */ }
        }
        new AlertDialog.Builder(activity).setTitle("Play in VLC")
                .setMessage("Install VLC for Android, then return here and tap the video again.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Install VLC", (dialog, which) -> openStore(activity)).show();
    }

    private static void openStore(Activity activity) {
        try {
            activity.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=" + PACKAGE))
                    .setPackage("com.android.vending"));
        } catch (ActivityNotFoundException e) {
            try {
                activity.startActivity(new Intent(Intent.ACTION_VIEW,
                        Uri.parse("https://play.google.com/store/apps/details?id=" + PACKAGE)));
            } catch (ActivityNotFoundException unavailable) {
                Toast.makeText(activity, "Open Google Play and search for VLC for Android.", Toast.LENGTH_LONG).show();
            }
        }
    }
}
