package com.wilko.devnet.mobile;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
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
    private static final boolean GUEST_CELLULAR_ONLY = true;
    private boolean guest;
    private WebView browser;
    private ValueCallback<Uri[]> chooser;
    private Uri pendingDownload;
    private ConnectivityManager connectivity;
    private boolean monitoring;
    private boolean resumed;

    private final ConnectivityManager.NetworkCallback networkChanges = new ConnectivityManager.NetworkCallback() {
        @Override public void onAvailable(Network n) { runOnUiThread(() -> refresh()); }
        @Override public void onLost(Network n) { runOnUiThread(() -> refresh()); }
        @Override public void onCapabilitiesChanged(Network n, NetworkCapabilities c) { runOnUiThread(() -> refresh()); }
    };

    @Override protected void onCreate(Bundle data) {
        super.onCreate(data);
        guest = !"studio".equals(getIntent().getStringExtra("library"));
        connectivity = (ConnectivityManager)getSystemService(Context.CONNECTIVITY_SERVICE);
        if (data != null) pendingDownload = data.getParcelable("download");
    }

    @Override protected void onResume() {
        super.onResume(); resumed = true;
        if (guest && GUEST_CELLULAR_ONLY && !monitoring) {
            connectivity.registerDefaultNetworkCallback(networkChanges);
            monitoring = true;
        }
        refresh();
        if (browser != null) browser.onResume();
    }

    @Override protected void onPause() {
        resumed = false;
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

    private boolean onCellular() {
        NetworkCapabilities caps = connectivity.getNetworkCapabilities(connectivity.getActiveNetwork());
        return caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)
                && !caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
    }

    private String route() { return guest ? "/media/guest/" : "/media/studio/"; }

    private boolean trusted(Uri uri) {
        return uri != null && "https".equals(uri.getScheme()) && HOST.equals(uri.getHost())
                && uri.getPort() == PORT && uri.getUserInfo() == null && route().equals(uri.getEncodedPath());
    }

    private void refresh() {
        if (isFinishing() || isDestroyed()) return;
        if (guest && GUEST_CELLULAR_ONLY && !onCellular()) {
            TextView hint = new TextView(this);
            hint.setTextSize(20);
            hint.setPadding(40,64,40,40);
            hint.setText("Guest videos use mobile data. Turn off Wi-Fi and turn on mobile data to watch.");
            setContentView(hint);
            discardBrowser();
            return;
        }
        if (!resumed || browser != null) return;
        browser = new WebView(this);
        WebSettings settings = browser.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptThirdPartyCookies(browser, false);
        browser.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !trusted(request.getUrl());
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
        browser.loadUrl("https://" + HOST + ":" + PORT + route());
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
        if(monitoring)connectivity.unregisterNetworkCallback(networkChanges);
        setContentView(new TextView(this));
        discardBrowser();super.onDestroy();
    }
}
