# DEV-NET

DEV-NET combines an OpenWrt dashboard for the GL-AXT1800 with a native Android companion. The router balances new connections across a Wi-Fi uplink and a USB tether, measures throughput, and shows which LAN devices are using each link. The Android app saves a dashboard address, opens it in the browser, and can run a connection check.

| Component | Start here |
| --- | --- |
| Router dashboard | [LuCI interface, telemetry, and speed tests](router/Scripts/Dashboard/) |
| Router networking | [Uplink selection and automatic balancing](router/Scripts/SmartWAN/) |
| File sharing and storage | [SMB services](router/Scripts/SMB/) and [Extroot setup](router/Scripts/EXTROOT-ACTIVATE/) |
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
