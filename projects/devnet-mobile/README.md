# DEV-NET Mobile

Build 001 uses native Java and the installed Termux tools. The APK declares Android 8.0 or later and targets API 34. The tablet build uses the installed API 28 class stubs and the Android 15 framework resource table.

From the workspace root:

```sh
sh projects/devnet-mobile/build.sh
```

The default build inputs are `$PREFIX/share/java/android.jar` and `/system/framework/framework-res.apk`. Override them with `ANDROID_JAR` and `ANDROID_FRAMEWORK_APK` if needed. The first build generates a debug-only signing key in the ignored project `.local/` directory. The script reuses it on later builds so Android can accept updates over this build.

Open the Android package installer from Termux and approve the install there.

```sh
termux-open --view --content-type application/vnd.android.package-archive projects/devnet-mobile/build/devnet-mobile-0.2.4.apk
```

In the app, enter the landing page in **Settings**, save it, and tap **Open dashboard in browser**. A hostname without a scheme defaults to HTTPS. **Connection diagnostics** sends a certificate-validated HTTPS HEAD request. An HTTP status confirms that the server responded to that request. Use the browser to check the actual page.

For a router with a private TLS certificate, open **Connection diagnostics → Router certificate** and enter the SHA-256 fingerprint of the router's public leaf certificate, obtained independently from the router administrator. The app binds it to the configured HTTPS host and port and checks the certificate dates on each request. Saving a different origin clears the pairing. To return to platform trust, clear the fingerprint and save. Chrome manages its own trust settings.

**NAS Files** browses the WILKO share at the saved dashboard host on SMB port 445. Enable Tailscale and file sharing, then connect with your WILKO share login. Folders open in DEV-NET. Videos open directly in VLC when it is installed. Other files open in a compatible Android viewer. DEV-NET keeps the SMB transfer active while the viewer reads the file. The viewer receives a seekable, read-only stream and can request just the parts it needs. The app protects the saved password with Android Keystore and scopes the login to the router host. **Sign out** clears it from the app.

**Media** uses the same WILKO login. Open a folder and tap **Use this folder** to list movies in it and its subfolders. Tap a movie to stream it in VLC. DEV-NET remembers the folder between launches. Use **Refresh** after adding files or **Change folder** to select a different library.

**Devices** uses the saved HTTPS dashboard address and its certificate settings. Sign in with the router’s LuCI account. The screen refreshes every 15 seconds while open. Associated Wi-Fi stations and recently reachable IPv4 and IPv6 LAN neighbors appear with their current-period nlbwmon download and upload totals. LuCI host hints and names observed by DEV-NET supply display names. A lease alone does not establish that a device is present. The app keeps the router session in memory and discards the password after sign-in.

Tap a device for a 60-second graph of observed download and upload speeds. While the detail screen is open, it samples the existing DEV-NET traffic service about every two seconds and matches routed IPv4 TCP/UDP connections to the selected MAC address. Each server shows a router DNS match when available, possible names for shared IPs, or a protocol hint and address. First observations, interrupted sampling and partial snapshots leave gaps in the graph.

**Recent connections** below the device graph shows downloads the router observed closing or becoming idle. Tap a website to see its server IPs and the received, sent and combined network bytes. The view uses the router’s recent history (up to 50 groups across the router over the past 24 hours) and includes only groups attributed to the selected MAC address. Unknown or ambiguous sites are listed by server IP.

The Android build uses SMBJ and the Java libraries pinned in `dependencies.sha256`. The first build fills a verified Maven cache under `~/.cache/devnet-mobile/maven/`. License texts are included in the APK assets.


## Shared media logins

Open **Guest** to sign in and stream videos from **WILKO / Guest Videos**. Open **DEV-MAN STUDIO** to sign in to **STUDIO / Work Media**. Tap **Play in VLC** for a video in either library. If VLC is missing, choose **Install VLC** to open Google Play, then return and tap the video again. Both libraries use the public HTTPS media endpoint on Wi-Fi or cellular. **Router tools** opens the owner's existing private controls. An Android update comes from the Apps folder on the router.

On the wired owner laptop, use `python3 router/Scripts/set-media-login.py guest` or `python3 router/Scripts/set-media-login.py studio --mode write` to set a new shared password. Studio also supports `read` or `add` permissions. A password change invalidates that role's existing sessions. Sign-ins expire after eight hours or a restart of the media service.

## App updates

Tap **App updates** on the home screen or inside a signed-in Guest or Studio library. The router reads the version from the signed APK on its microSD. When a newer version is available, tap **Update to…**, then **Install update** and confirm in Android. Settings and sign-ins on the device are preserved by an in-place installation. Older apps use the update page in their library for a one-time APK download.

Starting with 0.2.3, DEV-NET checks the router’s published version when the app opens and schedules an hourly Android background check while connected. Allow notifications to receive one alert per newer version. Tap it to open App updates. Android may defer background checks to save battery. The home-screen App updates button also shows an available version when system notifications are off. Checking the version works before sign-in. Downloading and installing still use the existing media login and Android installer.
