import tempfile
import unittest
from pathlib import Path

from pi_player.build_identity import runtime_identity


class BuildIdentityTests(unittest.TestCase):
    def test_same_version_different_static_and_ignored_bytecode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("pi_player", "static", "deploy"):
                (root / name).mkdir()
            (root / "requirements.txt").write_text("fixture")
            (root / "pi_player/__init__.py").write_text('__version__ = "1.0.0"')
            asset = root / "static/player.js"
            asset.write_text("first")
            before = runtime_identity(root)
            cache = root / "pi_player/__pycache__"
            cache.mkdir()
            (cache / "fixture.pyc").write_bytes(b"cache")
            self.assertEqual(before, runtime_identity(root))
            asset.write_text("second")
            self.assertNotEqual(before, runtime_identity(root))
