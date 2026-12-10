# Working on DEV-NET

Use this checkout for router and Android development. Before editing on either device, run `python3 tools/shared-build.py sync` and read the latest reports under `reports/builds/`. Current source lives under `router/Scripts/` and `projects/devnet-mobile/`.

Use `sh router/build.sh` on the laptop for a tested ARM64 bundle. Use `sh projects/devnet-mobile/build.sh` in Samsung Termux for the signed debug APK. Both commands publish the source revision and a Markdown build report to the shared main branch. Keep an existing device signing key in place. Review new files before staging. Preserve operator credentials, raw logs, backups and captured network data in local storage.

The laptop's WILKO-SmartWAN workspace holds the device-specific operations records and deployment inputs. Check the owner's instructions there before any live change. Historical files under `history/` describe earlier workflows. Use the shared build commands above for current builds.

Distribute Android releases through App updates and the single DEV-NET-latest.apk on the router microSD. WILKO has retired email distribution. Increment the Android version code for each release and verify the new APK is available on the router before announcing it.
If the signing tablet cannot reach its publisher, retry the same APK from the wired owner laptop with `python3 tools/publish-mobile.py --wired PATH_TO_APK`. This checks the latest shared mobile build receipt and publishes through the router’s normal atomic replacement.

Test new Android revisions on the connected Galaxy Tab S8 Ultra and mirror the session with scrcpy. Use its authorized ADB connection for repeatable interactions, check the changed behavior on the physical device, and distinguish tablet results from OnePlus or Pixel results.

## Multi-agent coordination & repository synchronization

- **Muse** is the primary local coding agent, coordinating with **Google Antigravity** and **GitHub Copilot CLI** within WILKO's authorized scope.
- This is a **Public** repository under `@wedreampossible` using its HTTPS GitHub remote with authentication managed by `gh`. Maintain strict zero-secret, zero-credential hygiene (never commit tokens, keys, `.env` files, signing keys, operator credentials, raw logs, backups, or captured network data).
- Preserve this checkout's branch workflow: work on `main`.
- Muse (`muse-bin-1.4.28-R10562.1`) runs alongside `devman-drive-backup.service` with `rclone` against Google Drive from `~/DEV-MAN`. Do not create transient temporary files inside tracked directories, and do not run overlapping Git index operations in `~/DEV-MAN` while an `rclone` copy or check cycle is active.
