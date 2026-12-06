# WILKO DevNet Mobile checkpoint

Build 001 · 0.1.0 · Samsung Galaxy Tab S8 Ultra · Android 15 ARM64

The source is in `projects/devnet-mobile/`. The verified debug APK is at `projects/devnet-mobile/build/wilko-devnet-mobile-0.1.0-debug.apk`. The [build report](reports/devnet-mobile-build-001.md) records the verification and the [project README](projects/devnet-mobile/README.md) gives the build and installer commands.

The dashboard opens the owner-configured URL in a browser. Settings persist the URL on the tablet. Connection diagnostics checks the configured HTTPS endpoint with Android's certificate and hostname verification. NAS Files, Media, Devices, Development, and AI Workspace are marked **Planned**.

## Handoff for SAM AI and Codex Desktop

- Confirm the canonical landing page URL, including its path and any custom port. The documented router and laptop addresses did not provide a verified landing page, so the app starts with an empty URL.
- After owner-approved installation, test Settings persistence, browser handoff, HTTPS diagnostics, and navigation in portrait and landscape. ADB listed no connected device at the checkpoint.
- Rebuild from source on the tablet with `sh projects/devnet-mobile/build.sh`. Preserve the local development signer for device upgrades. The build APK and signing state are Git-ignored.
