# DEV-NET

DEV-NET combines an OpenWrt dashboard for the GL-AXT1800 with a native Android companion. The router balances new connections across a Wi-Fi uplink and a USB tether, measures throughput, and shows which LAN devices are using each link. The Android app saves a dashboard address, opens it in the browser, and can run a connection check.

| Component | Start here |
| --- | --- |
| Router dashboard | [LuCI interface, telemetry, and speed tests](router/Scripts/Dashboard/) |
| Router networking | [Uplink selection and automatic balancing](router/Scripts/SmartWAN/) |
| File sharing and storage | [SMB services](router/Scripts/SMB/) and [Extroot setup](router/Scripts/EXTROOT-ACTIVATE/) |
| Back up a build | Double-click **Back Up DEV-NET** on the owner laptop or run `python3 tools/backup-devnet.py`. [Backup and restore](router/provisioning/README.md#back-up-and-restore-a-build) |
| A second Slate AX | [Firmware preparation and two-router STUDIO pilot](router/provisioning/README.md) |
| Android companion | [Build and install in Termux](projects/devnet-mobile/README.md) |
| Tablet progress | [Build 001 verification](reports/devnet-mobile-build-001.md) and [machine-readable checkpoint](checkpoints/mobile/2c5e5121-7509-4e86-91a1-701593aee89f.json) |

## Working with the router source

The router scripts were developed for a specific OpenWrt installation. Deployment tools check board identity, storage, interfaces, and firewall configuration. They also reference operator-owned files, including trusted SSH keys, package caches, and earlier deployment records. Supply the appropriate local inputs before running a deployment. The tablet enrollment tool takes the tablet identity from a local JSON file via `--enrollment`.

To run the traffic-rate and DNS-name fixtures locally with Node.js:

```sh
node router/Scripts/Dashboard/traffic/test-rates.cjs
```

## Building the Android app

From the root of this checkout in Termux, with the Android build tools listed in the companion README installed, run:

```sh
sh projects/devnet-mobile/build.sh
```

The Android source was imported from tablet revision `b328065`. The Build 001 report records the build environment, APK checksum, completed checks, and outstanding device tests.

## Shared builds

The laptop and Samsung work from `main` in this repository. Start a session by updating the local checkout.

```sh
python3 tools/shared-build.py sync
```

| Where | Command from the project root | Local build output |
| --- | --- | --- |
| Xubuntu or OnePlus Termux with Go, Node and Python 3.11+ | `sh router/build.sh` | `router/build/devnet-router-arm64.tar.gz` |
| Samsung Termux with the Android toolchain and Python 3.11+ | `sh projects/devnet-mobile/build.sh` | `projects/devnet-mobile/build/devnet-mobile-0.2.4.apk` |

Each command fetches the latest project, commits source changes, and builds a clean copy of that commit. Tracked edits and recognized source files are included automatically. For other new files, review and stage them with `git add -- <path>` or add local-only paths to your Git excludes. Each build publishes the source and a [dated build report](reports/builds/) with the result and source revision. Successful reports also give the output size and SHA-256. Open GitHub for the latest report, or run the sync command on the other device. A connection to GitHub is required for this workflow. If a push fails, run sync again to publish the saved commits. Overlapping edits require a normal Git merge.

The router build runs the dashboard fixtures and Go tests, then packages the scripts and five Linux ARM64 helpers. Device deployment is a separate operation. The Android build signs and verifies the APK with the tablet's local development key. Build products, signing keys, operator backups and traffic logs stay on their respective devices.

## Developing from the OnePlus

Open **DEV-NET Codex** on the home screen to pull `main` and start Codex in `~/DEV-NET`. The landing page source is in `router/Scripts/Dashboard/`. From the repository root, run `python3 router/compile.py` for a local test build. Run `sh router/build.sh` when ready to publish reviewed changes and a build report for the other devices.

The owner's private operations notes are in `~/WILKO-SmartWAN/` in Termux. For remote maintenance, connect Tailscale and use the enrolled device's `ssh devnet-router` alias. Each phone needs its own enrollment. Run `python3 tools/phone-dashboard.py` to compare the four landing page files with the live router. To publish an approved, committed frontend change, run `python3 tools/phone-dashboard.py --apply-from <previously-deployed-commit>`. The command checks the live file hashes against the selected baseline, installs the changed files and verifies the result. Read the operator notes before deploying.

## Private fleet settings

The checked-in addresses, interface names, router fingerprints and card identifiers are examples. Keep installed devices on their saved settings. Enroll each new deployment individually.

Linux builds read ~/.config/devman/fleet-local-overrides.json with mode 0600. Existing fleet keys provide the app's endpoint defaults. The optional devnet_templates object maps each template string to its private value. Run tools/fleet_settings.py with --router to render private settings and run a command inside a temporary directory. For example, this checks a local template without deploying it.

    python3 tools/fleet_settings.py --router sh -n router/Scripts/03-verify-extroot.sh

Android keeps saved app preferences. The mobile build also accepts router.ip, router.host and router.pin in the ignored, owner-only projects/devnet-mobile/local.properties. The pin is a lowercase SHA-256 certificate fingerprint. These values override matching template settings in the temporary Java source directory. A public build without local settings uses example addresses. Keep locally configured builds private.
