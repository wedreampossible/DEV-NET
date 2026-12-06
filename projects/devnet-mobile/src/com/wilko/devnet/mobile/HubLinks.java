package com.wilko.devnet.mobile;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.widget.Toast;
import java.net.URI;

final class HubLinks {
    private HubLinks() {}

    static void open(Activity activity, boolean network, String folder) {
        String saved = activity.getSharedPreferences("devnet", 0).getString("dashboard_url", "");
        try {
            URI endpoint = DashboardUrl.parse(saved);
            String fragment = network ? "network" : "files?library=WILKO&folder=" + Uri.encode(folder);
            Uri uri = Uri.parse(endpoint.toString()).buildUpon().encodedFragment(fragment).build();
            activity.startActivity(new Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE));
        } catch (IllegalArgumentException | ActivityNotFoundException e) {
            Toast.makeText(activity, "Set the router address in Settings and open it with a browser.", Toast.LENGTH_LONG).show();
        }
    }
}
