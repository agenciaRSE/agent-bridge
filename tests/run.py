"""Run isolated tests. Never use a user's real inbox or contact a model."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="puente-suite-") as home:
        for key in list(os.environ):
            if key.startswith(("PUENTE_", "CLAUDE_CODE_", "CODEX_", "KIMI_", "OPENCODE_")):
                os.environ.pop(key)
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_STATE_HOME"):
            os.environ[key] = home
        os.environ["PUENTE_HOME"] = str(Path(home) / "state")
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern="test_*.py")
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit(not result.wasSuccessful() or bool(result.skipped))
