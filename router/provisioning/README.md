# A second DEV-NET Slate AX

Start with one spare GL.iNet Slate AX, model **GL-AXT1800**. The goal is for each owner to copy files at local Wi-Fi or Ethernet speed, browse their own router over Tailscale when away, and exchange the contents of STUDIO when both sites are online. The December 2026 reference runs upstream OpenWrt 25.12.6 on `qualcommax/ipq60xx`.

## Laptop setup wizard

On the owner’s Xubuntu laptop, double-click **DEV-NET Setup**. Choose the correct image for the spare’s existing firmware, prepare its fresh microSD, set separate owner and Studio passwords, and sign into Tailscale. Two commissioned units can exchange pairing codes to synchronize STUDIO. Verify the first physical spare before flashing additional units. [Wizard guide](wizard/START-HERE.md)

## Back up and restore a build

Successful builds now get their own verified laptop snapshot in `~/WILKO-SmartWAN/Backups/Build snapshots/Automatic/`. The date and ID match the build receipt. Each folder includes the triggering binary, its exact committed source, Git history, the laptop working tree and the enrolled flash kit. It also includes the most recent available companion build. Automatic backups use the build-only option. The manual shortcut can still include the wired router and NAS.

A laptop build wakes the collector. While Xubuntu’s user services are running, a two-minute timer looks for Android receipts and retries missed builds. On the enrolled Samsung, the file `~/.config/devnet-build-backup/retain` enables artifact retention. Termux keeps each successful APK privately by its SHA-256 so newer builds can reuse the same output name. For Android the laptop can read the enrolled Samsung over authorized ADB, the matching published APK from the wired router, or a verified local copy. A missing artifact waits for a later retry. No backup or signing key is uploaded to GitHub.

The laptop service is installed with `python3 tools/auto-backup.py install --tablet-serial SERIAL`. Reinstalling keeps the original starting point. Check `systemctl --user status devnet-build-backup.timer` for scheduling and `journalctl --user -u devnet-build-backup.service -n 20` for saved or pending builds. Use `systemctl --user disable --now devnet-build-backup.timer` and remove the laptop’s `~/.config/devnet-build-backup/config.json` to turn off both polling and build-triggered wake-ups. Snapshot files stay in their dated folders.

Double-click **Back Up DEV-NET** and press Enter to save the source, uncommitted project files, tested ARM64 bundle, signed APK, build receipts, custom firmware and offline rebuild inputs. Completed snapshots appear under `~/WILKO-SmartWAN/Backups/Build snapshots/`. The optional second menu choice also captures the wired reference router and NAS. That private snapshot contains account keys and media.

Use `python3 tools/backup-devnet.py --destination "/path/to/backup-drive/DEV-NET"` for an independent disk. Open a dated backup and run `sha256sum --quiet -c SHA256SUMS`. Its RESTORE.txt explains how to recover the source and reopen the wizard. To reinstall both shortcuts from a recovered checkout, run `python3 tools/install-build-shortcuts.py "/path/to/flash-kit-1"`.

## Prepare the upstream base on a laptop

From the shared DEV-NET checkout, run the following with Python 3.11 or later. Re-running it checks the files already present. The tool writes three upstream images to the workstation and checks their exact sizes and SHA-256 digests. The pins come from the signed OpenWrt checksums for this release. An optional `--cache DIRECTORY` reuses existing downloads. [Official target and release files](https://downloads.openwrt.org/releases/25.12.6/targets/qualcommax/ipq60xx/)

```sh
python3 tools/prepare-slate-ax.py ~/Downloads/DEV-NET-Slate-AX-25.12.6
```

| Starting point on the spare | Upstream image for this board |
| --- | --- |
| Factory GL.iNet firmware, verified compatible stock upgrade page | `…-squashfs-factory.bin`, clear the option to preserve settings |
| U-Boot web recovery on the exact model | `…-squashfs-factory.ubi` |
| An existing compatible upstream OpenWrt installation | `…-squashfs-sysupgrade.bin` |

The onboard flash holds the base OS. Inserting the microSD alone does not install the firmware. Identify the model and current firmware on a direct wired connection to the spare, with the production router and data drives disconnected from that setup. Preserve each unit’s own factory partitions, MAC addresses and radio calibration. The files above contain stock upstream OpenWrt. The custom desktop kit adds the DEV-NET application and enrollment tools. The spare still needs a physical pilot. [Upstream device installation notes](https://github.com/openwrt/openwrt/commit/c3f2bb7afc72a6b6af99ff466bc22d9f123e36ab) · [GL.iNet recovery procedure](https://docs.gl-inet.com/router/en/4/faq/debrick/)

## What belongs on each unit

| Location | Contents |
| --- | --- |
| Internal flash | Bootable OpenWrt base and wired recovery access |
| Enrolled microSD | Extroot for DEV-NET services, local state and the published Android APK. Keep existing card-free recovery and RAM-based ZRAM behavior. |
| Enrolled USB data drive | Two sibling directories, `PRIVATE` and `STUDIO`. Each owner reaches their own drive through authenticated file sharing. |
| Device-specific setup | Unique name, credentials, SSH host keys, HTTPS certificate, Tailscale registration, sync device identity and enrolled filesystem UUIDs |

Use a fresh upstream base and reviewed application files as build inputs. A production backup or disk copy includes things such as keys, file-share users, tailnet state, media or logs. Keep those out of distributable builds. The existing ARM64 build is an application bundle and still contains single-router assumptions. Likewise the companion APK needs a per-router profile covering the dashboard, its certificate, media and updates.

The Slate AX has one USB 3.0 data port and a separate microSD slot. Using a USB disk alongside phone tethering requires testing a suitable powered hub with the actual disk and phone. Multiple units can use their own Tailscale addresses even when the local LAN addresses overlap. [Slate AX specifications](https://www.gl-inet.com/products/gl-axt1800/)

## Sharing model for the pilot

Use two-way Syncthing over Tailscale for **STUDIO only**. Pair each router's sync identity explicitly and grant the two peers only the sync transport they need. The buddy’s existing Pixel enrollment continues to serve phone access. The new router gets its own identity. A share to a person's phone does not by itself authorize router-to-router synchronization. Select a reachable connection initiator if the routers belong to separate tailnets. [Tailscale machine sharing](https://tailscale.com/kb/1084/sharing)

Either owner can create or change a file locally. A disconnected peer catches up after reconnecting. STUDIO deletions propagate, simultaneous edits can create conflict copies, and media occupies space on each participating drive. Start with versioning at both ends and maintain an independent backup. `PRIVATE` stays outside every sync root and public link. Each owner should administer their own unit if privacy from the other administrator matters. Full router administration can expose its local files. [Syncthing synchronization](https://docs.syncthing.net/users/syncing.html) · [File versioning](https://docs.syncthing.net/users/versioning.html)

## Next implementation and acceptance

1. Add a per-unit configuration and dry-run provisioner. Convert the hard-coded microSD device numbers, export paths, Tailscale peers, Android dashboard address, certificate pin and media hostname into enrolled values. Keep the existing router working with its current configuration.
2. Let each owner select and enroll their card and USB data drive by identity. Keep existing drive contents by default. Start file sharing and sync only on a verified data mount. A missing, replaced or read-only disk must pause transfers before anything is written to the underlying mountpoint. Keep sync state and the APK independent of USB drive presence.
3. Add an owner setup and phone pairing flow. A locally displayed pairing code or QR can identify the intended router and its verified certificate. Each owner signs into Tailscale. Record credentials and private keys only on the unit or in the owner's private recovery material.
4. Test the spare alongside the existing router using disposable media first. Check card-absent recovery, USB removal and wrong-drive refusal, reconnect after a reboot, bidirectional STUDIO checksums, private-folder denial with the other person's ordinary account, conflicting edits, deletion recovery, and a phone upload over LTE. Measure CPU, RAM and throughput while syncing a large video.
5. When a clean spare passes, repeat the setup from scratch and record its board, image digest, DEV-NET release and public identity. Use that process for a batch. Give each subsequent unit an explicit choice of STUDIO membership.

The first rehearsal on the laptop used two independent Syncthing 1.29.5 processes, separate configurations, keys and storage, and loopback-only peer traffic. A 3 MiB file matched byte-for-byte at the second site. A return write and an offline edit arrived, a propagated deletion left a recoverable copy on the receiving side, and each private test file stayed at its origin. Physical USB removal, real router resource usage, tailnet grants and phone behavior on a second router remain hardware tests.

### CLI handoff

> Continue the DEV-NET two-router pilot. Read AGENTS.md and router/provisioning/README.md. Implement the per-unit configuration and workstation dry run in step 1. Use two synthetic owners and volumes. Show that installing the same build produces distinct identities, accommodates different data-volume UUIDs, exports each owner's PRIVATE folder locally to that owner, and pairs only STUDIO. Preserve the existing installation and Android defaults for current users. Report what passed in fixtures and what needs the spare GL-AXT1800. Leave flashing, formatting and live access-policy changes for the physical pilot.
