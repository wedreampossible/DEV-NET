package com.wilko.devnet.mobile;

import com.hierynomus.msdtyp.AccessMask;
import com.hierynomus.msfscc.FileAttributes;
import com.hierynomus.msfscc.fileinformation.FileIdBothDirectoryInformation;
import com.hierynomus.mssmb2.SMB2CreateDisposition;
import com.hierynomus.mssmb2.SMB2CreateOptions;
import com.hierynomus.mssmb2.SMB2ShareAccess;
import com.hierynomus.smbj.SMBClient;
import com.hierynomus.smbj.SmbConfig;
import com.hierynomus.smbj.auth.AuthenticationContext;
import com.hierynomus.smbj.share.DiskShare;
import com.hierynomus.smbj.share.File;
import java.io.Closeable;
import java.io.IOException;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.List;
import java.util.concurrent.TimeUnit;

final class NasClient implements Closeable {
    private final SMBClient client;
    private final DiskShare share;

    NasClient(NasLogin login) throws IOException {
        client = new SMBClient(SmbConfig.builder().withSigningRequired(true)
                // Viewers can pause or consume buffered data for minutes between reads.
                // Bound outstanding requests while leaving an idle SMB session connected.
                .withTimeout(12, TimeUnit.SECONDS)
                .withDfsEnabled(false).withDirectoryLeasingEnabled(false).build());
        try {
            share = (DiskShare) client.connect(login.host).authenticate(
                    new AuthenticationContext(login.user, login.password.toCharArray(), ""))
                    .connectShare("WILKO");
        } catch (IOException | RuntimeException e) {
            client.close();
            throw e;
        }
    }

    static boolean validName(String name) {
        return !name.isEmpty() && !name.equals(".") && !name.equals("..") && name.indexOf('/') < 0
                && name.indexOf('\\') < 0 && name.indexOf(':') < 0 && name.indexOf('\0') < 0;
    }

    static final class Entry {
        final String name;
        final boolean folder;
        final long size;
        Entry(FileIdBothDirectoryInformation item) {
            name = item.getFileName();
            folder = (item.getFileAttributes() & FileAttributes.FILE_ATTRIBUTE_DIRECTORY.getValue()) != 0;
            size = item.getEndOfFile();
        }
    }

    List<Entry> list(List<String> path) {
        List<Entry> entries = new ArrayList<>();
        for (FileIdBothDirectoryInformation item : share.list(String.join("\\", path))) {
            if (validName(item.getFileName()) && (item.getFileAttributes() & FileAttributes.FILE_ATTRIBUTE_REPARSE_POINT.getValue()) == 0) {
                entries.add(new Entry(item));
            }
        }
        entries.sort((left, right) -> left.folder == right.folder
                ? left.name.compareToIgnoreCase(right.name) : left.folder ? -1 : 1);
        return entries;
    }

    File open(List<String> path) {
        return share.openFile(String.join("\\", path), EnumSet.of(AccessMask.GENERIC_READ),
                EnumSet.noneOf(FileAttributes.class), SMB2ShareAccess.ALL, SMB2CreateDisposition.FILE_OPEN,
                EnumSet.of(SMB2CreateOptions.FILE_NON_DIRECTORY_FILE));
    }

    @Override public void close() { client.close(); }
}
