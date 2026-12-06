"""Exercise the publication protocol with an in-memory GitHub Git database."""

import base64
import hashlib
import runpy
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SYNC = runpy.run_path(str(ROOT / "devnet-sync"))
Bridge = SYNC["Bridge"]
SyncError = SYNC["SyncError"]
ApiError = SYNC["ApiError"]
canonical = SYNC["canonical"]


class GitDatabase:
    def __init__(self):
        self.private = True
        self.blobs = {}
        self.trees = {}
        self.commits = {}
        self.before_update = None
        tree = self.add_tree({"README.md": b"# Starter README\n"})
        self.head = self.add_commit(tree, [])

    def add_tree(self, files):
        entries = []
        for path, content in sorted(files.items()):
            sha = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
            self.blobs[sha] = content
            entries.append({"path": path, "type": "blob", "mode": "100644", "size": len(content), "sha": sha})
        sha = hashlib.sha1(canonical(entries)).hexdigest()
        self.trees[sha] = entries
        return sha

    def add_commit(self, tree, parents):
        record = {"tree": {"sha": tree}, "parents": parents}
        sha = hashlib.sha1(canonical(record)).hexdigest()
        self.commits[sha] = record
        return sha

    def __call__(self, method, path, data=None):
        base = "/repos/wilko/WILKO-AI-SYNC"
        if path == base and method == "GET":
            return {"private": self.private, "visibility": "private" if self.private else "public",
                    "name": "WILKO-AI-SYNC", "fork": False, "archived": False, "default_branch": "main",
                    "owner": {"type": "User", "login": "wilko"}}
        tail = path.removeprefix(base + "/git/")
        if method == "GET":
            if tail == "ref/heads/main":
                return {"object": {"sha": self.head}}
            kind, sha = tail.split("/", 1)
            if kind == "commits":
                return self.commits[sha]
            if kind == "trees":
                return {"truncated": False, "tree": self.trees[sha.split("?")[0]]}
            if kind == "blobs":
                return {"encoding": "base64", "content": base64.b64encode(self.blobs[sha]).decode()}
        if method == "POST":
            if tail == "trees":
                files = {entry["path"]: self.blobs[entry["sha"]] for entry in self.trees[data["base_tree"]]}
                files.update({entry["path"]: entry["content"].encode("ascii") for entry in data["tree"]})
                return {"sha": self.add_tree(files)}
            if tail == "commits":
                return {"sha": self.add_commit(data["tree"], data["parents"])}
        if method == "PATCH" and tail == "refs/heads/main":
            assert data["force"] is False
            hook, self.before_update = self.before_update, None
            if hook:
                hook()
            if self.commits[data["sha"]]["parents"] != [self.head]:
                raise ApiError(method, 422)
            self.head = data["sha"]
            return {"object": {"sha": self.head}}
        raise AssertionError(f"Unexpected API call: {method} {path}")


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.remote = GitDatabase()
        self.bridge = Bridge(self.remote, "wilko")
        self.sample = SYNC["read_local"](ROOT / "mobile-build-001.json")

    def test_publish_retrieve_and_verify(self):
        commit, path = self.bridge.publish(self.sample)
        reader = Bridge(self.remote, "wilko")
        head, _, entries = reader.snapshot()
        self.assertEqual(head, commit)
        self.assertEqual(reader.latest(entries), (path, self.sample, canonical(self.sample)))
        self.assertEqual(reader.select(entries, "mobile", self.sample["checkpoint_id"])[0], path)
        self.assertEqual(self.bridge.publish(self.sample), (commit, path))

    def test_concurrent_device_publish_preserves_both(self):
        desktop = dict(self.sample, device="desktop", checkpoint_id=str(uuid.uuid4()), apk=None)
        self.remote.before_update = lambda: Bridge(self.remote, "wilko").publish(desktop)
        _, mobile_path = self.bridge.publish(self.sample)
        _, _, entries = self.bridge.snapshot()
        self.assertEqual(self.bridge.latest(entries)[0], mobile_path)
        self.assertEqual(self.bridge.select(entries, "desktop", None)[1], desktop)

    def test_immutable_id(self):
        self.bridge.publish(self.sample)
        head = self.remote.head
        for changed in (dict(self.sample, task="Edited report"), dict(self.sample, device="desktop")):
            with self.assertRaises(SyncError):
                self.bridge.publish(changed)
        self.assertEqual(self.remote.head, head)

    def test_tampered_blob_is_rejected(self):
        _, path = self.bridge.publish(self.sample)
        _, _, entries = self.bridge.snapshot()
        sha = entries[path]["sha"]
        self.remote.blobs[sha] = self.remote.blobs[sha].replace(b"acceptance", b"untrusted!")
        with self.assertRaisesRegex(SyncError, "integrity"):
            self.bridge.latest(entries)

    def test_public_repository_refused(self):
        self.remote.private = False
        head = self.remote.head
        with self.assertRaisesRegex(SyncError, "private"):
            self.bridge.publish(self.sample)
        self.assertEqual(self.remote.head, head)

    def test_schema_and_sensitive_content(self):
        for key, value in (
            ("extra", "unexpected"),
            ("completed_work", ["ssh://example.invalid"]),
            ("task", "Some endpoint is 192.0.2.1"),
            ("build_results", "-----BEGIN " + "PRIVATE KEY-----"),
            ("test_results", ["fake github_pat_placeholder"]),
            ("files_changed", ["config/runtime.json"]),
            ("timestamp_utc", "2026-02-30T00:00:00Z"),
        ):
            with self.subTest(field=key), self.assertRaises(SyncError):
                SYNC["parse_checkpoint"](canonical(dict(self.sample, **{key: value})))
        duplicate = canonical(self.sample).replace(b'{\n  "apk"', b'{\n  "device": "desktop",\n  "apk"', 1)
        with self.assertRaisesRegex(SyncError, "Duplicate"):
            SYNC["parse_checkpoint"](duplicate)


if __name__ == "__main__":
    unittest.main()
