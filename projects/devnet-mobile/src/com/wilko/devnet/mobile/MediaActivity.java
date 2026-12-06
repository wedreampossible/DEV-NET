package com.wilko.devnet.mobile;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Typeface;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;
import com.hierynomus.mssmb2.SMBApiException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

public final class MediaActivity extends Activity {
    private static final int CHOOSE_FOLDER = 1;
    private static final String FOLDER = "movie_folder";
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private Future<?> scan;
    private int generation;
    private NasLogin login;
    private ArrayList<String> root;
    private TextView folderLabel, status;
    private Button choose, refresh;
    private ListView list;

    private static final class Movie {
        final List<String> parent;
        final String location;
        final NasClient.Entry file;

        Movie(List<String> parent, int rootDepth, NasClient.Entry file) {
            this.parent = parent;
            this.location = String.join(" / ", parent.subList(rootDepth, parent.size()));
            this.file = file;
        }
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setBackgroundColor(0xff0c1423);
        page.setPadding(dp(20), dp(14), dp(20), dp(8));
        setContentView(page);
        text(page, "Media", 28).setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        folderLabel = text(page, "", 18);
        LinearLayout actions = new LinearLayout(this);
        page.addView(actions);
        choose = button(actions, "Choose folder", this::pick);
        refresh = button(actions, "Refresh", this::load);
        status = text(page, "", 16);
        list = new ListView(this);
        page.addView(list, new LinearLayout.LayoutParams(-1, 0, 1));
        list.setOnItemClickListener((parent, view, index, id) -> {
            Movie movie = (Movie) parent.getItemAtPosition(index);
            NasViewer.open(this, login, movie.parent, movie.file, true);
        });
        restoreSelection();
        load();
        if (saved == null && root == null) pick();
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    private TextView text(LinearLayout parent, String value, int size) {
        TextView view = new TextView(this);
        view.setTextSize(size);
        view.setText(value);
        view.setPadding(0, dp(4), 0, dp(6));
        parent.addView(view);
        return view;
    }

    private Button button(LinearLayout parent, String title, Runnable action) {
        Button b = new Button(this);
        b.setAllCaps(false);
        b.setText(title);
        b.setOnClickListener(v -> action.run());
        parent.addView(b);
        return b;
    }

    private void restoreSelection() {
        try { login = NasLogin.load(this); }
        catch (Exception e) { login = null; }
        // The NAS preferences are cleared when changing accounts or signing out.
        String path = getSharedPreferences("nas", MODE_PRIVATE).getString(FOLDER, null);
        root = null;
        if (login == null || path == null) return;
        root = new ArrayList<>();
        if (!path.isEmpty()) root.addAll(Arrays.asList(path.split("/")));
    }

    private void cancelScan() {
        generation++;
        if (scan != null) scan.cancel(true);
    }

    private void pick() {
        cancelScan();
        startActivityForResult(new Intent(this, NasActivity.class).putExtra(NasActivity.PICK_FOLDER, true), CHOOSE_FOLDER);
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != CHOOSE_FOLDER) return;
        restoreSelection();
        if (result == RESULT_OK && data != null && login != null && login.id.equals(data.getStringExtra(NasActivity.RESULT_ACCOUNT))) {
            ArrayList<String> selected = data.getStringArrayListExtra(NasActivity.RESULT_PATH);
            if (selected != null && selected.stream().allMatch(NasClient::validName)) {
                root = selected;
                getSharedPreferences("nas", MODE_PRIVATE).edit().putString(FOLDER, String.join("/", root)).apply();
            }
        }
        load();
    }

    private void load() {
        cancelScan();
        list.setAdapter(null);
        folderLabel.setText(root == null || root.isEmpty() ? "WILKO" : "WILKO / " + String.join(" / ", root));
        refresh.setVisibility(root == null ? View.GONE : View.VISIBLE);
        choose.setText(root == null ? "Choose folder" : "Change folder");
        if (root == null) {
            status.setText("Choose the WILKO folder that holds your movies.");
            return;
        }
        status.setText("Looking for movies in this folder and its subfolders…");
        final int pending = generation;
        ArrayList<String> folder = new ArrayList<>(root);
        NasLogin account = login;
        scan = worker.submit(() -> {
            List<Movie> movies = new ArrayList<>();
            ArrayDeque<List<String>> folders = new ArrayDeque<>();
            folders.add(folder);
            int skipped = 0;
            try (NasClient smb = new NasClient(account)) {
                while (!folders.isEmpty()) {
                    if (Thread.currentThread().isInterrupted()) return;
                    List<String> parent = folders.removeFirst();
                    List<NasClient.Entry> entries;
                    try { entries = smb.list(parent); }
                    catch (SMBApiException e) {
                        switch (e.getStatus()) {
                            case STATUS_ACCESS_DENIED:
                            case STATUS_OBJECT_NAME_NOT_FOUND:
                            case STATUS_OBJECT_PATH_NOT_FOUND:
                                if (parent.size() > folder.size()) { skipped++; continue; }
                                break;
                            default: break;
                        }
                        throw e;
                    }
                    for (NasClient.Entry entry : entries) {
                        if (entry.folder) {
                            List<String> child = new ArrayList<>(parent);
                            child.add(entry.name);
                            folders.addLast(child);
                        } else if (NasProvider.mime(entry.name).startsWith("video/")) {
                            movies.add(new Movie(parent, folder.size(), entry));
                        }
                    }
                }
                movies.sort((a, b) -> {
                    int byName = a.file.name.compareToIgnoreCase(b.file.name);
                    return byName != 0 ? byName : a.location.compareToIgnoreCase(b.location);
                });
                final int missing = skipped;
                runOnUiThread(() -> { if (pending == generation) showMovies(movies, missing); });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (pending == generation) status.setText("Couldn’t read this folder. Check Tailscale and WILKO access, then refresh or choose another folder.");
                });
            }
        });
    }

    private void showMovies(List<Movie> movies, int skipped) {
        String count = movies.isEmpty() ? "No movies found." : movies.size() + (movies.size() == 1 ? " movie" : " movies");
        if (skipped > 0) count += " · Couldn’t read " + skipped + (skipped == 1 ? " subfolder." : " subfolders.");
        status.setText(count);
        String selected = root.isEmpty() ? "WILKO" : root.get(root.size() - 1);
        list.setAdapter(new ArrayAdapter<Movie>(this, android.R.layout.simple_list_item_2, android.R.id.text1, movies) {
            @Override public View getView(int position, View recycled, ViewGroup parent) {
                View row = super.getView(position, recycled, parent);
                Movie movie = getItem(position);
                ((TextView) row.findViewById(android.R.id.text1)).setText(movie.file.name);
                ((TextView) row.findViewById(android.R.id.text2)).setText(movie.location.isEmpty() ? selected : selected + " / " + movie.location);
                return row;
            }
        });
    }

    @Override protected void onDestroy() {
        cancelScan();
        worker.shutdownNow();
        super.onDestroy();
    }
}
