"""Test setup: a synthetic kit and empty data folders, set BEFORE any backend module imports config.

Nothing here (or in any test) may call a real model: the keys are unset on purpose, so a stray
live call fails loudly with "Missing ... in .env".
"""

import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BACKEND), str(BACKEND.parent)]  # backend modules + the repo-root review/ package

_ROOT = Path(tempfile.mkdtemp(prefix="makeit-tests-"))
os.environ["MAKEIT_SKIP_DOTENV"] = "1"
os.environ["MAKEIT_ASSETS_DIR"] = str(_ROOT / "assets")
os.environ["MAKEIT_GENERATED_DIR"] = str(_ROOT / "generated")
os.environ["MAKEIT_DESIGNS_DIR"] = str(_ROOT / "designs")
for key in [k for k in os.environ if k.startswith(("OPENAI_", "DEEPSEEK_"))]:
    del os.environ[key]

from tests.kit import make_kit  # noqa: E402

make_kit(_ROOT / "assets")

import pytest  # noqa: E402


@pytest.fixture
def data_root() -> Path:
    """The temp folder holding assets/, generated/ and designs/ for this test session."""
    return _ROOT
