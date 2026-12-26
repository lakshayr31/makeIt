"""Env + API clients. Keys live in ../.env (never committed).

The app must start with no keys at all (replay mode, tests): clients are built on first
use, and a missing key fails that call with a clear message instead of the import.
Folders can be moved with MAKEIT_ASSETS_DIR / MAKEIT_GENERATED_DIR / MAKEIT_DESIGNS_DIR
(the tests point them at a temporary synthetic kit).
"""

import os
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

ROOT = Path(__file__).resolve().parent.parent

if not os.getenv("MAKEIT_SKIP_DOTENV"):
    load_dotenv(ROOT / ".env")

ASSETS_DIR = Path(os.getenv("MAKEIT_ASSETS_DIR") or ROOT / "assets")
GENERATED_DIR = Path(os.getenv("MAKEIT_GENERATED_DIR") or Path(__file__).resolve().parent / "generated")
GENERATED_DIR.mkdir(parents=True, exist_ok=True)
DESIGNS_DIR = Path(os.getenv("MAKEIT_DESIGNS_DIR") or Path(__file__).resolve().parent / "designs")
DESIGNS_DIR.mkdir(parents=True, exist_ok=True)


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing {name} in .env (see .env.example)")
    return value


class _LazyClient:
    """An AsyncOpenAI client built on first attribute access (so importing needs no keys)."""

    def __init__(self, make: Callable[[], AsyncOpenAI], options: dict | None = None):
        self._make = make
        self._options = options or {}
        self._client: AsyncOpenAI | None = None

    def with_options(self, **options) -> "_LazyClient":
        return _LazyClient(self._make, {**self._options, **options})

    def __getattr__(self, name: str):
        if self._client is None:
            client = self._make()
            self._client = client.with_options(**self._options) if self._options else client
        return getattr(self._client, name)


class _LazyLLMs(Mapping):
    """LLMS["flash"] → (client, model name), built from env on first use."""

    def __init__(self, prefixes: dict[str, str]):
        self._prefixes = prefixes
        self._built: dict[str, tuple[AsyncOpenAI, str]] = {}

    def __getitem__(self, name: str) -> tuple[AsyncOpenAI, str]:
        if name not in self._built:
            prefix = self._prefixes[name]  # KeyError for an unknown model name, like a dict
            client = AsyncOpenAI(base_url=_require(f"{prefix}_BASE_URL"), api_key=_require(f"{prefix}_API_KEY"))
            self._built[name] = (client, _require(f"{prefix}_MODEL"))
        return self._built[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._prefixes)

    def __len__(self) -> int:
        return len(self._prefixes)


IMAGE_MODEL = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2.5-flare")
image_client = _LazyClient(lambda: AsyncOpenAI(api_key=_require("OPENAI_API_KEY")))

# "flash" reads images and is fast; "pro" for heavier planning.
LLMS = _LazyLLMs({"flash": "DEEPSEEK_FLASH", "pro": "DEEPSEEK_PRO"})
