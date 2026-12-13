from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fleet_settings as fleet


class SettingsTests(unittest.TestCase):
    def test_local_precedence_and_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            cfg, prop = base / "settings.json", base / "local.properties"
            cfg.write_text('{"devnet_templates":{"203.0.113.10":"192.0.2.6"}}')
            prop.write_text("router.ip=192.0.2.7\n")
            cfg.chmod(0o600)
            prop.chmod(0o600)
            with patch.multiple(fleet, CONFIG=cfg, PROPERTIES=prop):
                self.assertEqual(fleet.settings()[fleet.ROUTER], "192.0.2.7")
                prop.chmod(0o644)
                with self.assertRaises(ValueError):
                    fleet.settings()
                prop.unlink()
                self.assertEqual(fleet.settings()[fleet.ROUTER], "192.0.2.6")
                prop.symlink_to(cfg)
                with self.assertRaises(OSError):
                    fleet.settings()

    def test_no_partial_matches_or_injection(self):
        mapping = {"192.0.2.1": "192.0.2.8"}
        self.assertEqual(fleet.render("192.0.2.10 192.0.2.1/24", mapping), "192.0.2.10 192.0.2.8/24")
        with tempfile.TemporaryDirectory() as d:
            props = Path(d) / "local.properties"
            props.write_text('router.host=example.invalid";')
            props.chmod(0o600)
            with patch.multiple(fleet, CONFIG=Path(d) / "absent", PROPERTIES=props):
                with self.assertRaises(ValueError):
                    fleet.settings()


if __name__ == "__main__":
    unittest.main()
