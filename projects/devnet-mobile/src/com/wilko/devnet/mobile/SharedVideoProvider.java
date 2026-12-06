package com.wilko.devnet.mobile;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.ParcelFileDescriptor;
import android.os.ProxyFileDescriptorCallback;
import android.os.storage.StorageManager;
import android.provider.OpenableColumns;
import android.system.ErrnoException;
import android.system.OsConstants;
import java.io.BufferedInputStream;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import java.util.UUID;
import javax.net.ssl.HttpsURLConnection;

/** Android grants VLC read access to one selected movie. DEV-NET retains its HTTPS session. */
public final class SharedVideoProvider extends ContentProvider {
    private static final String AUTHORITY = "com.wilko.devnet.mobile.sharedvideo";
    private static volatile Selection selected;

    private static final class Selection {
        final Uri uri, source;
        final String cookie;
        final long size;

        Selection(Uri source, String name, long size, String cookie) {
            this.uri = new Uri.Builder().scheme("content").authority(AUTHORITY)
                    .appendPath(UUID.randomUUID().toString()).appendPath(name).build();
            this.source = source;
            this.size = size;
            this.cookie = cookie;
        }
    }

    static Uri select(Uri source, String name, long size, String cookie) {
        Selection video = new Selection(source, name, size, cookie);
        selected = video;
        return video.uri;
    }

    @Override public boolean onCreate() { return true; }
    @Override public String getType(Uri uri) { return NasProvider.mime(uri); }

    @Override public Cursor query(Uri uri, String[] projection, String where, String[] args, String order) {
        String[] columns = projection != null ? projection : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor result = new MatrixCursor(columns, 1);
        Selection video = selected;
        if (video != null && video.uri.equals(uri)) {
            MatrixCursor.RowBuilder row = result.newRow();
            for (String column : columns) {
                if (OpenableColumns.DISPLAY_NAME.equals(column)) row.add(uri.getLastPathSegment());
                else if (OpenableColumns.SIZE.equals(column)) row.add(video.size);
                else row.add(null);
            }
        }
        return result;
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        Selection video = selected;
        if (!"r".equals(mode) || video == null || !video.uri.equals(uri)) {
            throw new FileNotFoundException("Choose the video in DEV-NET again");
        }
        HandlerThread worker = new HandlerThread("devnet-video");
        worker.start();
        Reader reader = new Reader(video, worker);
        NasTransferService.fileOpened();
        try {
            return getContext().getSystemService(StorageManager.class).openProxyFileDescriptor(
                    ParcelFileDescriptor.MODE_READ_ONLY, reader, new Handler(worker.getLooper()));
        } catch (IOException | RuntimeException e) {
            reader.onRelease();
            throw new FileNotFoundException("Could not open video");
        }
    }

    private static final class Reader extends ProxyFileDescriptorCallback {
        final Selection video;
        final HandlerThread worker;
        HttpsURLConnection connection;
        InputStream stream;
        long position;
        boolean released;

        Reader(Selection video, HandlerThread worker) {
            this.video = video;
            this.worker = worker;
        }

        @Override public long onGetSize() { return video.size; }

        // Sequential reads use one connection. VLC seeks reopen at the requested byte.
        private void seek(long offset) throws IOException {
            closeStream();
            connection = (HttpsURLConnection) new URL(video.source.toString()).openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(30000);
            connection.setRequestProperty("Cookie", video.cookie);
            connection.setRequestProperty("Accept-Encoding", "identity");
            connection.setRequestProperty("Range", "bytes=" + offset + "-");
            int status = connection.getResponseCode();
            String range = "bytes " + offset + "-" + (video.size - 1) + "/" + video.size;
            boolean partial = status == 206 && range.equals(connection.getHeaderField("Content-Range"));
            boolean whole = status == 200 && offset == 0 && connection.getContentLengthLong() == video.size;
            if (!partial && !whole) throw new IOException("Video unavailable or changed");
            stream = new BufferedInputStream(connection.getInputStream(), 65536);
            position = offset;
        }

        @Override public int onRead(long offset, int count, byte[] data) throws ErrnoException {
            if (offset >= video.size || count == 0) return 0;
            try {
                if (stream == null || offset != position) seek(offset);
                int wanted = (int) Math.min(count, video.size - offset);
                int total = 0;
                while (total < wanted) {
                    int n = stream.read(data, total, wanted - total);
                    if (n < 0) throw new IOException("Unexpected end of video");
                    total += n;
                }
                position += total;
                return total;
            } catch (IOException e) {
                closeStream();
                throw new ErrnoException("Read video", OsConstants.EIO);
            }
        }

        private void closeStream() {
            if (stream != null) {
                try { stream.close(); } catch (IOException ignored) { }
                stream = null;
            }
            if (connection != null) {
                connection.disconnect();
                connection = null;
            }
        }

        @Override public synchronized void onRelease() {
            if (released) return;
            released = true;
            closeStream();
            worker.quitSafely();
            NasTransferService.fileClosed();
        }
    }

    @Override public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri uri, String where, String[] args) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues values, String where, String[] args) { throw new UnsupportedOperationException(); }
}
