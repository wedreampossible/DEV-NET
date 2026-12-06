"""Install the Xubuntu desktop launchers for the DEV-NET wizard and build backups."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".local/state/devnet-wizard"


def replace(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data.encode())
            os.fchmod(f.fileno(), mode)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink()
            raise
    tmp.replace(path)


def desktop_arg(path):
    s = str(path)
    if any(c in s for c in '"$\\`%\n'):
        raise ValueError("Unsupported desktop launcher path")
    return '"' + s + '"'


def install(kit):
    kit = kit.resolve(strict=True)
    sp.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=kit, check=True)
    if not (kit / "kit.json").is_file() or not (kit / "laptop.py").is_file():
        raise ValueError("Choose a verified DEV-NET wizard kit")
    desktop = Path(sp.check_output(["xdg-user-dir", "DESKTOP"], text=True).strip())
    if not desktop.is_dir():
        raise ValueError("Xubuntu desktop directory missing")
    replace(STATE / "current-kit", str(kit) + "\n", 0o600)
    for name, icon, command in [
        ("DEV-NET Setup", "network-server", "/usr/bin/python3 " + desktop_arg(ROOT / "router/provisioning/wizard/laptop.py")),
        ("Back Up DEV-NET", "drive-harddisk", "xfce4-terminal --disable-server --title=\"Back Up DEV-NET\" --execute /usr/bin/python3 "
         + desktop_arg(ROOT / "tools/backup-devnet.py") + " --menu"),
    ]:
        path = desktop / (name + ".desktop")
        replace(path, f"[Desktop Entry]\nType=Application\nName={name}\nIcon={icon}\nTerminal=false\nExec={command}\n", 0o755)
        sp.run(["desktop-file-validate", path], check=True)
        sp.run(["gio", "set", path, "metadata::trusted", "true"], check=True)
        print(path)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kit", type=Path)
    install(p.parse_args().kit)
