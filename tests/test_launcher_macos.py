"""Mac launcher keeps runtime state local when the personal database is external."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import hashlib
import json
import tempfile
import unittest
import launcher_macos


class MacLauncherTests(unittest.TestCase):
    def test_start_with_external_database_creates_local_runtime_directory(self):
        root = Path(tempfile.mkdtemp(prefix="mac-launcher-regression-"))
        external = root / "personal"
        external.mkdir()
        database = external / "archive.sqlite3"
        database.write_bytes(b"existing personal database must not be replaced")
        digest = hashlib.sha256(database.read_bytes()).hexdigest()
        (root / ".lianban-storage.json").write_text(json.dumps({"directory": str(external)}))
        (root / "BUNDLE.json").write_text(json.dumps({"id": "regression-fixture"}))
        marker = root / ".runtime/macos-installed.json"
        marker.parent.mkdir()
        marker.write_text(json.dumps({"bundle": "regression-fixture"}))
        ready = {"port": 18765}
        def launch(args, **kwargs):
            self.assertEqual(kwargs["stdout"].name, str(root / "data/server.log"))
            self.assertEqual(kwargs["stderr"].name, str(root / "data/server-error.log"))
            return SimpleNamespace(poll=lambda: None)
        with patch.object(launcher_macos, "ROOT", root), patch("sys.argv", ["launcher_macos.py", "start", "--no-browser"]), patch.object(launcher_macos, "session", side_effect=[None, ready]), patch.object(launcher_macos.subprocess, "Popen", side_effect=launch):
            launcher_macos.main()
        self.assertTrue((root / "data/server.log").is_file())
        self.assertTrue((root / "data/server-error.log").is_file())
        self.assertEqual(hashlib.sha256(database.read_bytes()).hexdigest(), digest)
        self.assertFalse((root / "data/archive.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
