package com.wilko.devnet.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;

/** Keeps the file provider available while another app is reading a user-selected file. */
public final class NasTransferService extends Service {
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final String CHANNEL = "nas-file";
    private static NasTransferService active;
    private static int readers;
    private final Runnable finishIfIdle = () -> { if (readers == 0) stopSelf(); };

    static void fileOpened() {
        MAIN.post(() -> {
            readers++;
            if (active != null) MAIN.removeCallbacks(active.finishIfIdle);
        });
    }

    static void fileClosed() {
        MAIN.post(() -> {
            readers--;
            if (active != null && readers == 0) active.scheduleStop(3000);
        });
    }

    private void scheduleStop(long delay) {
        MAIN.removeCallbacks(finishIfIdle);
        if (readers == 0) MAIN.postDelayed(finishIfIdle, delay);
    }

    @Override public void onCreate() {
        super.onCreate();
        active = this;
        NotificationManager notifications = getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(new NotificationChannel(CHANNEL, "NAS file access",
                NotificationManager.IMPORTANCE_LOW));
        Notification status = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentTitle("DEV-NET · NAS Files")
                .setContentText("Streaming a DEV-NET file")
                .setOngoing(true).build();
        startForeground(445, status);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        // The viewer may be starting for the first time or waiting in Android's chooser.
        scheduleStop(90000);
        return START_NOT_STICKY;
    }

    @Override public void onDestroy() {
        MAIN.removeCallbacks(finishIfIdle);
        if (active == this) active = null;
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
