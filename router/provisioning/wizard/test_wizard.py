import os
from pathlib import Path
import socket
import subprocess as sp
import tempfile
import time
import unittest
from xml.etree import ElementTree as ET

import laptop


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class WizardTests(unittest.TestCase):
    def test_address_and_password_validation(self):
        self.assertEqual(laptop.tail(str(laptop.ipaddress.ip_address(0x64400002))), str(laptop.ipaddress.ip_address(0x64400002)))
        with self.assertRaises(ValueError):
            laptop.lan(str(laptop.ipaddress.ip_address(0x64400002)))
        with self.assertRaises(ValueError):
            laptop.invite("broken")
        with self.assertRaises(ValueError):
            laptop.account_records("same-password", "same-password")

    @unittest.skipUnless(os.getenv("SYNCTHING_FOR_TESTS"), "Set SYNCTHING_FOR_TESTS to the v2 binary")
    def test_two_studio_peers(self):
        binary = os.environ["SYNCTHING_FOR_TESTS"]
        with tempfile.TemporaryDirectory() as tmp:
            houses = [Path(tmp) / x for x in ("left", "right")]
            ports = [free_port(), free_port()]
            ids = []
            for house in houses:
                (house / "STUDIO").mkdir(parents=True)
                (house / "PRIVATE").mkdir()
                (house / "PRIVATE/owner.txt").write_text(house.name)
                sp.run([binary, "generate", "--home", house / "cfg"], check=True,
                       env=dict(os.environ, STNODEFAULTFOLDER="1"), capture_output=True)
                ids.append(sp.check_output([binary, "device-id", "--home", house / "cfg"], text=True).strip())
            self.assertNotEqual(*ids)
            procs = []
            try:
                for i, house in enumerate(houses):
                    path = house / "cfg/config.xml"
                    raw = laptop.sync_xml(path.read_bytes(), ids[i], "127.0.0.1", ids[1-i], "127.0.0.1",
                                          str(house / "STUDIO"), ports[i], ports[1-i])
                    root = ET.fromstring(raw)
                    self.assertEqual([f.get("id") for f in root.findall("folder")], [laptop.FOLDER_ID])
                    path.write_bytes(raw)
                    (house / "STUDIO" / house.name).write_bytes(os.urandom(1048576))
                    procs.append(sp.Popen([binary, "serve", "--home", house / "cfg", "--no-browser",
                                           "--no-restart", "--no-upgrade"], stdout=sp.DEVNULL, stderr=sp.DEVNULL))
                for _ in range(90):
                    if any(p.poll() is not None for p in procs):
                        self.fail("Sync process exited early")
                    if all((h / "STUDIO" / houses[1-i].name).is_file() for i,h in enumerate(houses)):
                        break
                    time.sleep(1)
                for house in houses:
                    name = house.name
                    self.assertEqual((houses[0] / "STUDIO" / name).read_bytes(),
                                     (houses[1] / "STUDIO" / name).read_bytes())
                    self.assertEqual((house / "PRIVATE/owner.txt").read_text(), name)
                    self.assertFalse((house / "STUDIO/owner.txt").exists())
            finally:
                for p in procs:
                    p.terminate()
                for p in procs:
                    p.wait(timeout=20)


if __name__ == "__main__":
    unittest.main()
