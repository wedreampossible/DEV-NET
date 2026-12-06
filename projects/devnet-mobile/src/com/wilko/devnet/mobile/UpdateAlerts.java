package com.wilko.devnet.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.HttpsURLConnection;

public final class UpdateAlerts extends JobService {
    static final String ACTION = "com.wilko.devnet.mobile.SHOW_UPDATES";
    static final String POST = "android.permission.POST_NOTIFICATIONS";
    static final String PREFS = "update_alerts";
    private static final String CHANNEL = "app-updates";
    private static final int JOB_ID = 3348, ALERT_ID = 3349;
    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static long lastCheck;
    private JobParameters running;

    static void prepare(Context app) {
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(CHANNEL, "App updates",
                NotificationManager.IMPORTANCE_DEFAULT));
        JobScheduler scheduler = app.getSystemService(JobScheduler.class);
        if (scheduler.getPendingJob(JOB_ID) == null) {
            scheduler.schedule(new JobInfo.Builder(JOB_ID, new ComponentName(app, UpdateAlerts.class))
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPeriodic(TimeUnit.HOURS.toMillis(1)).setPersisted(true).build());
        }
    }

    static int installed(Context app) {
        try {
            PackageInfo info = app.getPackageManager().getPackageInfo(app.getPackageName(), 0);
            return info.versionCode;
        } catch (PackageManager.NameNotFoundException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    static String label(Context app) {
        SharedPreferences prefs = app.getSharedPreferences(PREFS, MODE_PRIVATE);
        if (prefs.getInt("code", 0) > installed(app)) {
            return "App updates · " + prefs.getString("version", "") + " available";
        }
        return "App updates";
    }

    static void onOpen(Context context) {
        Context app = context.getApplicationContext();
        WORKER.execute(() -> check(app));
    }

    // Called only on WORKER. The router returns just a version and code, even before sign-in.
    private static void check(Context app) {
        SharedPreferences prefs = app.getSharedPreferences(PREFS, MODE_PRIVATE);
        int current = installed(app);
        long now = SystemClock.elapsedRealtime();
        if (lastCheck == 0 || now - lastCheck >= TimeUnit.MINUTES.toMillis(1)) {
            try {
                JSONObject release;
                boolean privateRoute = false;
                try {
                    release = fetchVersion(SharedMediaActivity.libraryUrl("guest") + "?op=app-version");
                } catch (IOException publicUnavailable) {
                    release = fetchVersion(SharedRouter.updateUrl("guest") + "&op=app-version");
                    privateRoute = true;
                }
                int code = release.getInt("code");
                String version = release.getString("version");
                if (code <= 0 || version.isEmpty() || version.length() > 64) return;
                prefs.edit().putInt("code", code).putString("version", version)
                        .putBoolean("private_updates", privateRoute).apply();
                lastCheck = now;
            } catch (IOException | JSONException unavailable) {
                // Keep the most recent verified offer while offline.
            }
        }
        int code = prefs.getInt("code", 0);
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        if (code <= current) {
            manager.cancel(ALERT_ID);
            return;
        }
        if (prefs.getInt("notified", 0) >= code || !manager.areNotificationsEnabled()) return;
        NotificationChannel channel = manager.getNotificationChannel(CHANNEL);
        if (channel == null || channel.getImportance() == NotificationManager.IMPORTANCE_NONE) return;
        Intent open = new Intent(app, MainActivity.class).setAction(ACTION)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent tap = PendingIntent.getActivity(app, ALERT_ID, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification alert = new Notification.Builder(app, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_download_done)
                .setContentTitle("DEV-NET " + prefs.getString("version", "") + " is available")
                .setContentText("Tap to get the update from your router.")
                .setContentIntent(tap).setAutoCancel(true).build();
        manager.notify(ALERT_ID, alert);
        prefs.edit().putInt("notified", code).apply();
    }

    private static JSONObject fetchVersion(String url) throws IOException, JSONException {
        HttpsURLConnection connection = SharedRouter.connect(url);
        try {
            return SharedRouter.json(connection);
        } finally {
            connection.disconnect();
        }
    }

    @Override public boolean onStartJob(JobParameters params) {
        running = params;
        WORKER.execute(() -> {
            try {
                check(getApplicationContext());
            } finally {
                MAIN.post(() -> {
                    if (running == params) {
                        running = null;
                        jobFinished(params, false);
                    }
                });
            }
        });
        return true;
    }

    @Override public boolean onStopJob(JobParameters params) {
        running = null;
        return true;
    }
}
