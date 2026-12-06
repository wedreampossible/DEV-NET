#!/usr/bin/env python3
"""Measure real sequential SMB reads of one temporary, playable p3 file from wired wilko-pc."""
import ctypes
from datetime import datetime, timezone
import getpass
import hashlib
import os
from pathlib import Path
import re
import resource
import runpy
import secrets
import signal
import statistics
import sys
import sysconfig
import tempfile
import time
import warnings

SCRIPTS = Path(__file__).resolve().parent
SMB = runpy.run_path(str(SCRIPTS / "smb-deploy-wired.py"))
REPORT = SCRIPTS.parent / "Reports/SMB-MEDIA.md"
WINDOW_SECONDS = 12
CHUNK = 1024 * 1024
STATE = r"""
/usr/libexec/wilko-smb-guard storage
awk '$5=="/tmp/wilko-smb-export" {n++; if($3=="179:3" && $4=="/shared" && $6~/^rw(,|$)/ && $(NF-2)=="ext4") ok++}
    END{exit !(n==1 && ok==1)}' /proc/self/mountinfo || die "Share is not pinned to p3"
printf 'BOOT %s\n' "$boot"
awk '$5=="/overlay" || $5=="/mnt/nas" {print "MOUNT",$3,$5,$6}' /proc/self/mountinfo
echo 'SWAP /dev/zram0 only, 256 MiB'
"""


def make_clip(path):
    """Create colour bars with an advancing clock and a quiet tone using installed GStreamer."""
    import gi
    try:
        gi.require_version("Gst", "1.0")
    except ValueError:
        # The GNOME runtime supplies the introspection metadata on wilko-pc.
        gi.require_version("GIRepository", "3.0")
        from gi.repository import GIRepository
        libs = Path("/snap/gnome-46-2404/current/usr/lib") / sysconfig.get_config_var("MULTIARCH")
        GIRepository.Repository.dup_default().prepend_search_path(str(libs / "girepository-1.0"))
        gi.require_version("Gst", "1.0")
    gi.require_version("GstPbutils", "1.0")
    from gi.repository import Gst, GstPbutils
    Gst.init(None)
    pipeline = Gst.parse_launch(
        "mp4mux name=mux faststart=true ! filesink name=out "
        "videotestsrc pattern=smpte num-buffers=720 ! video/x-raw,format=I420,width=1280,height=720,framerate=30/1 "
        "! timeoverlay ! videoconvert ! video/x-raw,format=I420 "
        "! x264enc speed-preset=ultrafast tune=zerolatency bitrate=6000 key-int-max=30 "
        "! video/x-h264,profile=baseline ! h264parse ! queue ! mux. "
        "audiotestsrc wave=sine freq=440 volume=0.04 samplesperbuffer=1024 num-buffers=1125 "
        "! audio/x-raw,rate=48000,channels=2 ! audioconvert ! voaacenc bitrate=128000 ! aacparse ! queue ! mux."
    )
    pipeline.get_by_name("out").set_property("location", str(path))
    pipeline.set_state(Gst.State.PLAYING)
    try:
        msg = pipeline.get_bus().timed_pop_filtered(120 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
        if msg is None or msg.type != Gst.MessageType.EOS:
            raise RuntimeError(str(msg.parse_error()[0]) if msg else "Media encoding timed out")
    finally:
        pipeline.set_state(Gst.State.NULL)
    info = GstPbutils.Discoverer.new(15 * Gst.SECOND).discover_uri(path.as_uri())
    duration = info.get_duration() / Gst.SECOND
    vids, aud = info.get_video_streams(), info.get_audio_streams()
    if (info.get_result() != GstPbutils.DiscovererResult.OK or not 23.9 <= duration <= 24.1
            or len(vids) != 1 or len(aud) != 1 or vids[0].get_width() != 1280 or vids[0].get_height() != 720
            or vids[0].get_caps().get_structure(0).get_name() != "video/x-h264"
            or aud[0].get_caps().get_structure(0).get_value("mpegversion") != 4):
        raise RuntimeError("Generated sample failed media validation")
    return duration


def section(title, text):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    with REPORT.open("a") as report:
        report.write(f"\n## {title} · {now}\n\n{text}\n")
    print(text, flush=True)


def write_sample(client, fd, path):
    with path.open("rb") as source:
        while chunk := source.read(CHUNK):
            while chunk:
                n = client.checked(client.lib.smbc_write(fd, chunk, len(chunk)))
                if not 0 < n <= len(chunk):
                    raise IOError("Incomplete SMB write")
                chunk = chunk[n:]


def read_window(client, uri, size, expected):
    """Include SMB open, sequential reads, EOF, close and streaming SHA-256 in measured time."""
    buffer = ctypes.create_string_buffer(CHUNK)
    view = memoryview(buffer).cast("B")
    passes = 0
    start = time.monotonic()
    while True:
        count = 0
        digest = hashlib.sha256()
        with client.open(uri, os.O_RDONLY) as fd:
            while n := client.checked(client.lib.smbc_read(fd, buffer, CHUNK)):
                count += n
                if count > size:
                    raise IOError("Sample grew during SMB read")
                digest.update(view[:n])
        if count != size or digest.hexdigest() != expected:
            raise IOError("SMB content or size changed")
        passes += 1
        elapsed = time.monotonic() - start
        if elapsed >= WINDOW_SECONDS:
            return passes, passes * size, elapsed


def summarize(windows, size, duration):
    rates = [n * 8 / seconds / 1e6 for _, n, seconds in windows]
    ceiling = min(rates) * 0.75
    tiers = [t for t in (5, 10, 20, 40, 80, 120) if t <= ceiling]
    text = ["| Window | Full SMB reads | Bytes read | Seconds | MiB/s | Mbit/s |",
            "|---|---:|---:|---:|---:|---:|"]
    for i, ((passes, n, secs), rate) in enumerate(zip(windows, rates), 1):
        text.append(f"| {i} | {passes} | {n:,} | {secs:.3f} | {n/secs/2**20:.2f} | {rate:.2f} |")
    duration_sum = sum(w[2] for w in windows)
    weighted = sum(w[1] for w in windows) * 8 / duration_sum / 1e6
    text += ["", f"Wired SMB throughput was **{weighted:.2f} Mbit/s** over {duration_sum:.1f} seconds. "
             f"The median window was {statistics.median(rates):.2f} Mbit/s and the range was {min(rates):.2f}–{max(rates):.2f} Mbit/s.",
             "", f"Reserving 25% of the slowest window gives **{ceiling:.2f} Mbit/s** for one combined video, audio and container stream. "
             + ("Illustrative total stream rates within that budget are " + ", ".join(map(str, tiers)) + " Mbit/s." if tiers
                else "Even a 5 Mbit/s stream is above that budget.")
             + f" The sample averaged {size*8/duration/1e6:.2f} Mbit/s. "
             + ("It fits this wired budget." if size*8/duration/1e6 <= ceiling else "It exceeds this wired budget."),
             "", "These are full reads of a just-uploaded file over SMB with normal caching on the router. "
             "The budget is a planning margin for a single wired client. Variable-bitrate peaks, phone Wi-Fi and decoder performance can affect Android playback."]
    return "\n".join(text)


def run(tmp):
    ssh = SMB["pinned_ssh"](tmp)
    def remote(body):
        p = SMB["run_step"](ssh, SMB["GUARDS"] + "\n" + STATE + "\n" + body)
        if p.returncode:
            raise RuntimeError("Wired router check failed. " + p.stdout.decode(errors="replace").strip())
        return p.stdout.decode()

    initial = remote("")
    boot = re.search(r"^BOOT ([a-f0-9-]{36})$", initial, re.M)[1]
    same = f'[ "$boot" = {boot} ] || die "Router boot changed"\n'
    if not sys.stdin.isatty():
        raise RuntimeError("Use a private terminal for the SMB password")
    sample = tmp / "sample.mp4"
    duration = make_clip(sample)
    size = sample.stat().st_size
    with sample.open("rb") as src:
        digest = hashlib.file_digest(src, "sha256").hexdigest()
    # Reserve enough room for the generated sample before creating anything on the share.
    remote(same + f'df -Pk /mnt/nas | awk \'$NF=="/mnt/nas" && $4>{(size+1023)//1024}+1024 {{ok++}} END{{exit !(ok==1)}}\'')
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        password = getpass.getpass("Existing SMB password for wilko-smb (hidden): ")
    client = SMB["Client"](SMB["USER"], password.encode())
    del password
    name = "WILKO-media-" + secrets.token_hex(10) + ".mp4"
    uri = (SMB["SHARE"] + name).encode()
    path = "/mnt/nas/shared/" + name
    probe = ("ucode -e 'import * as fs from \"fs\"; let s=fs.lstat(ARGV[0]); "
             "if (s?.type!=\"file\" || s.dev.major!=179 || s.dev.minor!=3) exit(1); "
             "printf(\"INODE %d\\n\",s.inode);' " + path + "\n")
    created = False
    inode = None
    try:
        with client.open(uri, os.O_WRONLY | os.O_CREAT | os.O_EXCL) as fd:
            created = True
            inode = re.search(r"^INODE (\d+)$", remote(same + probe), re.M)[1]
            write_sample(client, fd, sample)
        remote(same + f'echo "{digest}  {path}" | sha256sum -cs -')
        section("Temporary sample on verified p3", f"`{name}`, {size:,} bytes, {duration:.2f} s, 1280×720 H.264/AAC. "
                f"Physical device 179:3. SHA-256 `{digest}`. Wired interface `{SMB['TRANSPORT']['WIRED']}`.")
        windows = []
        device = SMB["TRANSPORT"]["WIRED"]
        rx_bytes = Path("/sys/class/net") / device / "statistics/rx_bytes"
        received = []
        for i in range(3):
            SMB["TRANSPORT"]["wired_source"]()
            before = int(rx_bytes.read_text())
            window = read_window(client, uri, size, digest)
            received.append(int(rx_bytes.read_text()) - before)
            windows.append(window)
            print(f"SMB read window {i+1}/3 complete", flush=True)
        counters = "Ethernet received " + ", ".join(f"{n:,}" for n in received) + " bytes in the three windows."
        if any(n < window[1] * 0.95 for n, window in zip(received, windows)):
            section("Inconclusive wired read", counters + " The interface counters did not corroborate the SMB payload volume.")
            raise RuntimeError("Wired throughput could not be confirmed")
        section("Measured wired PC throughput", summarize(windows, size, duration) + "\n\n" + counters)
        print(f"Android on trusted Wi-Fi: open {SMB['SHARE']}{name} as wilko-smb.\n"
              "When finished, close the video. The following response removes the temporary sample.", flush=True)
        answer = input("Phone observation [1 played through / 2 stalled / 3 could not play / Enter untested]: ").strip()
        outcome = {"1": "Owner observed playback through the end on Android.",
                   "2": "Owner observed stalls during Android playback.",
                   "3": "Owner reported the sample could not play on Android."}.get(answer, "Android playback untested.")
        section("Android playback", outcome)
    finally:
        if created:
            if inode is None:
                raise RuntimeError(f"Sample creation succeeded but its inode was not verified. Inspect {path} before cleanup.")
            status = remote(same + probe)
            if f"INODE {inode}" not in status.splitlines():
                raise RuntimeError(f"Identity changed for {path}. Automatic cleanup stopped.")
            client.checked(client.lib.smbc_unlink(uri))
            remote(same + f'[ ! -e "{path}" ] && [ ! -L "{path}" ]')
            section("Cleanup and swap", f"Verified `{name}` removed from p3. Writable p2 and p3 passed their guards on the same boot. "
                    "The only active swap was 256 MiB /dev/zram0.")


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    def interrupt(*_):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupt)
    try:
        with tempfile.TemporaryDirectory(prefix="wilko-media-") as folder:
            run(Path(folder))
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Media test stopped. {exc}", file=sys.stderr)
        sys.exit(1)
