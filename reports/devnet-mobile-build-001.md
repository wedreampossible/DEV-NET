# Build 001 verification

Built locally in Termux on the Samsung Galaxy Tab S8 Ultra, Android 15, ARM64.

| Check | Result |
| --- | --- |
| Java platform | Existing Termux `ecj` API 28 `android.jar` contains the app's Java API stubs. Android 15 `framework-res.apk` supplied the resource table for AAPT2. |
| Toolchain | JDK 21.0.13.1, AAPT/AAPT2 Android 16 r4, D8/R8 9.2.4-dev, ApkSigner 0.9, ADB 37.0.0p1. The build exercised AAPT2, javac, D8, zipalign, Keytool, and ApkSigner. |
| APK metadata | `com.wilko.devnet.mobile`, version 0.1.0, code 1, min API 26, target API 34, debuggable, launchable activity `.MainActivity`. INTERNET is the sole declared permission. |
| Archive and alignment | ZIP integrity and 4-byte alignment passed. APK size 16,787 bytes. |
| Signing | ApkSigner verified schemes v2 and v3 with the dedicated local RSA-2048 development certificate. |
| Rebuild | Two consecutive final builds with the same tools, inputs, and signer produced identical SHA-256 hashes. |
| URL handling | Eleven JVM cases passed, covering HTTPS defaulting, explicit HTTP, ports, IPv6, malformed URLs, unsupported schemes, and embedded user info. |

APK SHA-256

`43707602d52e286c28d5adf7e640352a4fa0fa4f23fcf903d63efe28829a0c52`

Development certificate SHA-256

`c9ab68370592c32593e10b610e3040753295aa135a239137daa3482bddcb07df`

The existing diagnostic reports supplied the environment baseline. Direct HTTP and certificate-validating HTTPS probes to the documented router and laptop addresses timed out. The canonical landing page remains unverified. The APK starts with the dashboard URL field empty.

Owner approval in the Android package installer is pending. ADB listed no connected device, so on-device launch, UI rotation, settings persistence, browser handoff, and live diagnostics remain to be tested. See [the project README](../projects/devnet-mobile/README.md) for the build and owner-approved installer commands.
