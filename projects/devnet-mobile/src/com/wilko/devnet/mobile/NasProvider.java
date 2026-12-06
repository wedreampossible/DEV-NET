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
import android.webkit.MimeTypeMap;
import com.hierynomus.msfscc.fileinformation.FileStandardInformation;
import com.hierynomus.smbj.share.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.util.List;
import java.util.Locale;

/** Grants an Android viewer seekable, read-only access to one selected SMB file. */
public final class NasProvider extends ContentProvider {
    private static final String AUTHORITY = "com.wilko.devnet.mobile.nas";

    static Uri uri(NasLogin login, List<String> folder, NasClient.Entry file) {
        Uri.Builder builder = new Uri.Builder().scheme("content").authority(AUTHORITY).appendPath(login.id);
        for (String name : folder) builder.appendPath(name);
        return builder.appendPath(file.name).appendQueryParameter("size", Long.toString(file.size)).build();
    }

    static String mime(Uri uri) {
        return mime(uri.getLastPathSegment());
    }

    static String mime(String name) {
        int dot = name == null ? -1 : name.lastIndexOf('.');
        String ext = dot < 0 ? "" : name.substring(dot + 1).toLowerCase(Locale.ROOT);
        String type = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
        if (type != null && type.startsWith("video/")) return type;
        switch (ext) {
            case "mkv": return "video/x-matroska";
            case "m4v": case "mp4": return "video/mp4";
            case "avi": return "video/x-msvideo";
            case "ts": case "mts": case "m2ts": return "video/mp2t";
            case "vob": case "mpg": case "mpeg": return "video/mpeg";
            case "mov": return "video/quicktime";
            case "webm": return "video/webm";
            case "wmv": return "video/x-ms-wmv";
            case "flv": return "video/x-flv";
            default: break;
        }
        if (type != null) return type;
        return ext.equals("md") ? "text/plain" : "application/octet-stream";
    }

    @Override public boolean onCreate() { return true; }
    @Override public String getType(Uri uri) { return mime(uri); }
    @Override public Cursor query(Uri uri, String[] columns, String where, String[] args, String sort) {
        String[] wanted = columns == null ? new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE} : columns;
        MatrixCursor result = new MatrixCursor(wanted, 1);
        MatrixCursor.RowBuilder row = result.newRow();
        for (String column : wanted) {
            if (OpenableColumns.DISPLAY_NAME.equals(column)) row.add(uri.getLastPathSegment());
            else if (OpenableColumns.SIZE.equals(column)) row.add(Long.valueOf(uri.getQueryParameter("size")));
            else row.add(null);
        }
        return result;
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new FileNotFoundException("Read-only file");
        List<String> segments = uri.getPathSegments();
        NasLogin login;
        try { login = NasLogin.load(getContext()); }
        catch (Exception e) { throw new FileNotFoundException("Sign in to WILKO again"); }
        if (login == null || segments.size() < 2 || !login.id.equals(segments.get(0))) {
            throw new FileNotFoundException("The share login has changed");
        }
        List<String> path = segments.subList(1, segments.size());
        for (String name : path) if (!NasClient.validName(name)) throw new FileNotFoundException("Invalid path");
        HandlerThread io = new HandlerThread("devnet-file");
        io.start();
        RemoteFile transfer = new RemoteFile(login, path, io);
        NasTransferService.fileOpened();
        try {
            StorageManager storage = getContext().getSystemService(StorageManager.class);
            return storage.openProxyFileDescriptor(ParcelFileDescriptor.MODE_READ_ONLY,
                    transfer, new Handler(io.getLooper()));
        } catch (IOException | RuntimeException e) {
            transfer.onRelease();
            throw new FileNotFoundException("Could not open file descriptor");
        }
    }

    private static final class RemoteFile extends ProxyFileDescriptorCallback {
        final NasLogin login;
        final List<String> path;
        final HandlerThread io;
        NasClient client;
        File file;
        long length = -1;
        boolean released;

        RemoteFile(NasLogin login, List<String> path, HandlerThread io) {
            this.login = login;
            this.path = path;
            this.io = io;
        }

        private File handle() throws IOException {
            if (client == null) client = new NasClient(login);
            if (file == null) file = client.open(path);
            return file;
        }

        private long size() throws IOException {
            if (length < 0) length = handle().getFileInformation(FileStandardInformation.class).getEndOfFile();
            return length;
        }

        private ErrnoException ioError(String operation, Exception failure) {
            // Keep server names, file paths and credentials out of device logs.
            StringBuilder detail = new StringBuilder(operation);
            for (Throwable t = failure; t != null; t = t.getCause()) {
                detail.append(" ").append(t.getClass().getSimpleName());
                StackTraceElement[] trace = t.getStackTrace();
                if (trace.length > 0) detail.append(" at ").append(trace[0]);
            }
            android.util.Log.w("DevNetNas", detail.toString());
            return new ErrnoException(operation, OsConstants.EIO);
        }

        @Override public long onGetSize() throws ErrnoException {
            try { return size(); }
            catch (Exception e) { throw ioError("stat", e); }
        }

        @Override public int onRead(long offset, int size, byte[] data) throws ErrnoException {
            try {
                long remaining = size() - offset;
                if (remaining <= 0) return 0;
                int wanted = (int) Math.min(size, remaining);
                File source = handle();
                int total = 0;
                while (total < wanted) {
                    int read = source.read(data, offset + total, total, wanted - total);
                    if (read <= 0) throw new IOException("File ended before its reported size");
                    total += read;
                }
                return total;
            } catch (Exception e) { throw ioError("read", e); }
        }

        @Override public synchronized void onRelease() {
            if (released) return;
            released = true;
            try { if (file != null) file.close(); }
            catch (RuntimeException ignored) { /* The remote end may already have closed. */ }
            finally {
                if (client != null) client.close();
                io.quitSafely();
                NasTransferService.fileClosed();
            }
        }
    }

    @Override public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri uri, String where, String[] args) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues values, String where, String[] args) { throw new UnsupportedOperationException(); }
}
