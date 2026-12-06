from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import runpy
import unittest

trial = runpy.run_path(str(Path(__file__).resolve().parents[2] / "usb-carrier-test.py"))
SIZE = trial["SIZE"]


def pair(regular, hotspot, units="MB", basis="used"):
    return {"regular": [regular, units, basis], "hotspot": [hotspot, units, basis]}


class CarrierTest(unittest.TestCase):
    def test_distinct_settled_meters(self):
        rec = dict(carrier_before=pair("500", "100"), payload=SIZE, delta={"total": 35_000_000})
        compare = trial["compare"]
        self.assertIn("hotspot allowance", compare(rec, pair("500", "134"), True))
        self.assertIn("regular allowance", compare(rec, pair("534", "100"), True))
        self.assertEqual(compare(rec, pair("534", "134"), True), "Inconclusive")
        self.assertEqual(compare(rec, pair("500", "134"), False), "Inconclusive")
        self.assertEqual(compare(rec, pair("500", "100"), True), "Inconclusive")
        self.assertEqual(compare(rec, {"regular": None, "hotspot": None}, True), "Inconclusive")
        self.assertEqual(compare(dict(rec, error="transfer failed"), pair("500", "134"), True), "Inconclusive")
        self.assertEqual(compare(dict(rec, delta={"total": 2 * SIZE}), pair("500", "134"), True), "Inconclusive")
        rec["carrier_before"] = pair("5.000", "1.000", "GB", "remaining")
        self.assertIn("hotspot allowance", compare(rec, pair("5.000", "0.966", "GB", "remaining"), True))
        self.assertEqual(compare(rec, pair("5.0", "0.9", "GB", "remaining"), True), "Inconclusive")

    def test_interface_delta(self):
        before = dict(boot="one", ifindex=15, rx=500, tx=100)
        after = dict(before, rx=500 + SIZE + 1000, tx=4100)
        rec = dict(before=before, after=after, payload=SIZE)
        self.assertEqual(trial["delta"](rec), dict(download=SIZE + 1000, upload=4000, total=SIZE + 5000))
        for change in ({"boot": "two"}, {"ifindex": 22}, {"rx": 1000}, {"tx": 0}):
            with self.assertRaises(ValueError):
                trial["delta"](dict(rec, after=dict(after, **change)))

    def test_interactive_lifecycle_offline(self):
        main = trial["main"]
        state = main.__globals__
        before = dict(boot="one", ifindex=3, utc="2026-12-05T20:00:00Z", rx=500, tx=100)
        after = dict(before, rx=500 + SIZE + 400000, tx=20100, utc="2026-12-05T20:00:05Z")
        speed = {"TRANSPORT": {"pinned_ssh": lambda tmp: "offline-fixture"}}
        def download(ssh, record):
            self.assertEqual(ssh, "offline-fixture")
            record["payload"] = SIZE
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            path = Path(tmp)/"trial.json"
            with patch.dict(state, TRIAL=path, SPEED=speed, download=download), patch("sys.argv", ["test","run"]):
                with patch("builtins.input", side_effect=["", "1.0 GB used", "1.0 GB used"]):
                    main()
                self.assertFalse(path.exists())
                with patch("builtins.input", side_effect=["now", "0 MB used", "5 MB used", "RUN 32 MiB"]), patch.dict(
                        state, snapshot=lambda ssh, it=iter((before, after)): next(it)):
                    main()
                rec = json.loads(path.read_text())
                self.assertEqual(rec["before"], before)
                self.assertEqual(rec["after"], after)
                self.assertEqual(rec["delta"]["total"], SIZE + 420000)
                with self.assertRaises(ValueError):
                    main()
                with patch("sys.argv", ["test","reading"]):
                    for settled in ["no", "yes"]:
                        with patch("builtins.input", side_effect=["later", "0 MB used", "39 MB used", settled]):
                            main()
                updates = json.loads(path.read_text())["followups"]
                self.assertEqual(updates[0]["verdict"], "Inconclusive")
                self.assertIn("hotspot allowance", updates[1]["verdict"])


if __name__ == "__main__":
    unittest.main()
