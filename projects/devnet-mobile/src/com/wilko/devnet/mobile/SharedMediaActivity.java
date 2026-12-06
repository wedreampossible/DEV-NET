package com.wilko.devnet.mobile;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.TextView;
import android.widget.Toast;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;

/** The publicly shared libraries use their own HTTPS origin and browser sessions. */
public final class SharedMediaActivity extends Activity {
    private static final String HOST = "wilko-smartwan.tailf00386.ts.net";
    private static final int PORT = 10000;
    private static final int UPLOAD = 1, DOWNLOAD = 2;
    private boolean guest;
    private WebView browser;
    private ValueCallback<Uri[]> chooser;
    private Uri pendingDownload;
    @Override protected void onCreate(Bundle data) {
        super.onCreate(data);
        guest = !"studio".equals(getIntent().getStringExtra("library"));
        if (data != null) pendingDownload = data.getParcelable("download");
        openLibrary();
    }

    @Override protected void onResume() {
        super.onResume();
        if (browser != null) browser.onResume();
    }

    @Override protected void onPause() {
        if (browser != null) {
            browser.evaluateJavascript("document.querySelectorAll('video,audio').forEach(v=>v.pause())", null);
            browser.onPause();
        }
        super.onPause();
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putParcelable("download",pendingDownload);
    }

    static String libraryUrl(String role) {
        if (!"guest".equals(role) && !"studio".equals(role)) throw new IllegalArgumentException("Unknown library");
        return "https://" + HOST + ":" + PORT + "/media/" + role + "/";
    }

    private String route() { return guest ? "/media/guest/" : "/media/studio/"; }

    private boolean trusted(Uri uri) {
        return uri != null && "https".equals(uri.getScheme()) && HOST.equals(uri.getHost())
                && uri.getPort() == PORT && uri.getUserInfo() == null && route().equals(uri.getEncodedPath());
    }

    private void openLibrary() {
        browser = new WebView(this);
        WebSettings settings = browser.getSettings();
        try {
            int version = getPackageManager().getPackageInfo(getPackageName(), 0).versionCode;
            settings.setUserAgentString(settings.getUserAgentString() + " DEVNET-VLC/1 DEVNET-UPDATE/" + version);
        } catch (android.content.pm.PackageManager.NameNotFoundException impossible) {
            throw new IllegalStateException(impossible);
        }
        settings.setJavaScriptEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptThirdPartyCookies(browser, false);
        browser.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (!trusted(url)) return true;
                String fragment = url.getFragment();
                if ("install-update".equals(fragment)) {
                    if (request.isForMainFrame() && request.hasGesture() && "GET".equals(request.getMethod())
                            && "file".equals(url.getQueryParameter("op")) && "android".equals(url.getQueryParameter("release"))) {
                        String digest = url.getQueryParameter("sha256");
                        if (digest != null && digest.matches("[0-9a-f]{64}")) {
                            startActivity(new Intent(SharedMediaActivity.this, UpdateActivity.class)
                                    .putExtra("role", guest ? "guest" : "studio").putExtra("digest", digest));
                        }
                    }
                    return true;
                }
                if (fragment != null && fragment.startsWith("vlc=")) {
                    if (request.isForMainFrame() && request.hasGesture() && "GET".equals(request.getMethod())
                            && "file".equals(url.getQueryParameter("op")) && "1".equals(url.getQueryParameter("play"))) {
                        openVideo(url, fragment.substring(4));
                    }
                    return true;
                }
                return false;
            }
        });
        browser.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (chooser != null) chooser.onReceiveValue(null);
                chooser = callback;
                if (guest) { finishChooser(null); return true; }
                Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true);
                try { startActivityForResult(picker,UPLOAD); }
                catch (ActivityNotFoundException ex) { finishChooser(null); }
                return true;
            }
        });
        browser.setDownloadListener((url,agent,disposition,type,length) -> {
            Uri uri = Uri.parse(url);
            if (guest || !trusted(uri) || !"file".equals(uri.getQueryParameter("op"))) return;
            Intent save = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE,uri.getQueryParameter("name"));
            pendingDownload = uri;
            try { startActivityForResult(save,DOWNLOAD); }
            catch (ActivityNotFoundException ex) { pendingDownload = null; }
        });
        setContentView(browser);
        browser.loadUrl(libraryUrl(guest ? "guest" : "studio") + (getIntent().getBooleanExtra("updates", false) ? "#updates" : ""));
    }

    private void openVideo(Uri url, String sizeText) {
        String name = url.getQueryParameter("name");
        if (name == null || name.isEmpty()) return;
        long size;
        try { size = Long.parseLong(sizeText); }
        catch (NumberFormatException invalid) { return; }
        if (size < 0) return;
        Uri file = url.buildUpon().clearQuery().fragment(null)
                .appendQueryParameter("op", "file")
                .appendQueryParameter("dir", url.getQueryParameter("dir") == null ? "" : url.getQueryParameter("dir"))
                .appendQueryParameter("name", name).appendQueryParameter("play", "1").build();
        String cookie = CookieManager.getInstance().getCookie(file.toString());
        if (cookie == null || cookie.isEmpty()) {
            Toast.makeText(this, "Sign in to play this video.", Toast.LENGTH_LONG).show();
            return;
        }
        Uri selected = SharedVideoProvider.select(file, name, size, cookie);
        VlcPlayer.open(this, selected, NasProvider.mime(name));
    }

    private void finishChooser(Uri[] selected) {
        if (chooser != null) { chooser.onReceiveValue(selected); chooser = null; }
    }

    @Override protected void onActivityResult(int code,int result,Intent data) {
        super.onActivityResult(code,result,data);
        if (code == UPLOAD) {
            java.util.ArrayList<Uri> files = new java.util.ArrayList<>();
            if (result == RESULT_OK && data != null) {
                if (data.getClipData() != null) {
                    for (int i=0;i<data.getClipData().getItemCount();i++) files.add(data.getClipData().getItemAt(i).getUri());
                } else if (data.getData()!=null) files.add(data.getData());
            }
            files.removeIf(uri -> uri == null || !"content".equals(uri.getScheme()));
            finishChooser(files.isEmpty() ? null : files.toArray(new Uri[0]));
        } else if (code == DOWNLOAD) {
            Uri from = pendingDownload; pendingDownload = null;
            if (result!=RESULT_OK || data==null || data.getData()==null || !trusted(from) || guest) return;
            Uri to = data.getData();
            if (!"content".equals(to.getScheme())) return;
            String cookie = CookieManager.getInstance().getCookie(from.toString());
            if (cookie != null) new Thread(() -> saveFile(from,to,cookie)).start();
        }
    }

    private void saveFile(Uri from, Uri to, String cookie) {
        HttpsURLConnection c = null;
        try {
            c = (HttpsURLConnection)new URL(from.toString()).openConnection();
            c.setInstanceFollowRedirects(false);c.setConnectTimeout(15000);c.setReadTimeout(30000);
            c.setRequestProperty("Cookie",cookie);
            if (c.getResponseCode()!=200) throw new java.io.IOException();
            long copied=0;
            try (InputStream in=c.getInputStream(); OutputStream out=getContentResolver().openOutputStream(to,"wt")) {
                if (out==null) throw new java.io.IOException();
                byte[] buffer=new byte[32768];int n;
                while((n=in.read(buffer))!=-1){out.write(buffer,0,n);copied+=n;}
                if(c.getContentLengthLong()>=0 && copied!=c.getContentLengthLong()) throw new java.io.IOException();
            }
            runOnUiThread(() -> Toast.makeText(this,"File saved",Toast.LENGTH_SHORT).show());
        } catch (Exception e) {
            runOnUiThread(() -> Toast.makeText(this,"Download incomplete. Sign in and try again.",Toast.LENGTH_LONG).show());
        } finally { if(c!=null)c.disconnect(); }
    }

    private void discardBrowser() {
        finishChooser(null);
        if (browser!=null) {browser.stopLoading();browser.destroy();browser=null;}
    }
    @Override protected void onDestroy() {
        setContentView(new TextView(this));
        discardBrowser();super.onDestroy();
    }
}
