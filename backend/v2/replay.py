"""Replay a recorded run with no keys and no spend (docs/v2/tdd.md §4.1, PRD R9)."""

import asyncio
import json
import os
import re
import shutil
from bisect import bisect_right
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from config import GENERATED_DIR
from v2 import hook
from v2.registry import Route
from v2.schema import Review


def list_recordings() -> list[str]:
    return sorted(
        path.name for path in (GENERATED_DIR / "recordings").glob("*")
        if path.is_dir() and (path / "plan.json").is_file() and (path / "final_1.png").is_file()
        and any(upload.is_file() for upload in path.glob("upload.*"))
    )


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as err:
        raise hook.ReplayMiss(f"Recording {path.parent.name} has no {path.name}") from err


class Recording:
    """Read-only view of GENERATED_DIR/recordings/<id>/. `slot` is 0-based (see slot())."""

    def __init__(self, recording_id: str) -> None:
        self.id = recording_id

    @property
    def path(self) -> Path:
        return GENERATED_DIR / "recordings" / self.id

    def upload(self) -> tuple[bytes, str]:
        """(bytes, extension) of the recorded competitor ad."""
        for path in sorted(self.path.glob("upload.*")):
            if path.is_file():
                return path.read_bytes(), path.suffix.removeprefix(".")
        raise hook.ReplayMiss(f"Recording {self.id} has no upload")

    def plan(self) -> dict:
        return _read_json(self.path / "plan.json")

    def copy(self) -> dict | None:
        path = self.path / "copy.json"
        return _read_json(path) if path.is_file() else None

    def count(self) -> int:
        """How many finals were recorded."""
        total = sum(
            1 for path in self.path.glob("final_*.png") if re.fullmatch(r"final_[1-9][0-9]*\.png", path.name) and path.is_file()
        )
        if not total:
            raise hook.ReplayMiss(f"Recording {self.id} has no finished ads")
        return total

    def slot(self, version: int, attempt: int) -> int:
        """Which recorded version answers try `attempt` of `version`: (version + attempt - 1) % count()."""
        return (version + attempt - 1) % self.count()


def _load_image(path: Path) -> Image.Image:
    try:
        with Image.open(path) as image:
            return image.copy()
    except FileNotFoundError as err:
        raise hook.ReplayMiss(f"Recording {path.parent.name} has no {path.name}") from err


STAMP_MAX_PAD_PX = 8  # largest padding around the stamp text; small images get less
STAMP_MAX_FONT_PX = 20  # largest stamp font size; short images, or a heading that does not fit, get less
STAMP_COLOUR = "#15223b"  # the band behind the white stamp text


def _truncate_to_width(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, width: float) -> str:
    """Longest prefix plus … that fits in width (binary search)."""
    if font.getlength(text) <= width:
        return text
    end = bisect_right(range(len(text)), width, key=lambda length: font.getlength(text[:length] + "…")) - 1
    return text[:max(0, end)].rstrip() + "…"


def _stamp(image: Image.Image, version: int, attempt: int, note: str) -> Image.Image:
    stamped = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    width, height = stamped.size
    pad = min(STAMP_MAX_PAD_PX, width // 20, height // 8)
    available = width - 2 * pad
    heading = f"Replay · V{version + 1} · try {attempt}"
    size = min(STAMP_MAX_FONT_PX, max(1, height // 4))
    font = ImageFont.load_default(size=size)
    if font.getlength(heading) > available:
        font = ImageFont.load_default(size=max(1, int(size * available / font.getlength(heading))))
    text = f"{heading} · {' '.join(note.split())}" if note.strip() else heading
    text = _truncate_to_width(text, font, available)
    _, top, _, bottom = font.getbbox(text)
    y = max(0, height - (bottom - top) - 2 * pad)
    draw = ImageDraw.Draw(stamped)
    draw.rectangle((0, y, width - 1, height - 1), fill=STAMP_COLOUR)
    draw.text((pad, y + pad - top), text, fill="white", font=font)
    return stamped


class ReplayProvider:
    """Answers calls by hook.current().purpose from a Recording (satisfies gateway.Provider)."""

    def __init__(self, recording: Recording, delay: float | None = None) -> None:
        self.recording = recording
        self.delay = float(os.getenv("MAKEIT_REPLAY_DELAY", "0.8")) if delay is None else delay

    async def chat_json(self, route: Route, messages: list[dict], timeout: float | None) -> tuple[dict, Any]:
        await asyncio.sleep(self.delay)
        scope = hook.current()
        if scope is None:
            raise hook.ScopeMissing("A replay call has no step scope")
        if scope.purpose in ("plan.background", "plan.highlights"):
            field = scope.purpose.split(".")[1]
            plan = self.recording.plan()
            if field in plan:
                return plan[field], None
        if scope.purpose == "copy.rewrite":
            return (self.recording.copy() or {}).get("text") or {}, None
        raise hook.ReplayMiss(scope.purpose)

    async def image_edit(self, route: Route, images: list[tuple[str, Any]], prompt: str, size: str,
                         background: str | None, timeout: float | None) -> tuple[Any, Any]:
        await asyncio.sleep(self.delay)
        scope = hook.current()
        if scope is None:
            raise hook.ScopeMissing("A replay call has no step scope")
        version = scope.version if scope.version is not None else 0
        attempt = scope.attempt if scope.attempt is not None else 1
        if scope.purpose == "adjust" and images:
            return _stamp(images[0][1], version, attempt, scope.note), None
        if scope.purpose not in ("picture", "compose"):
            raise hook.ReplayMiss(scope.purpose)
        file_number = self.recording.slot(version, attempt) + 1
        if scope.purpose == "picture":
            return _load_image(self.recording.path / f"picture_{file_number}.png"), None
        final = _load_image(self.recording.path / f"final_{file_number}.png")
        return _stamp(final, version, attempt, scope.note), None


def replay_layers(recording: Recording, slot: int, design_id: str) -> dict | None:
    """Copy layers_<slot+1>/ to ads/<design_id>/ and return design_<slot+1>'s layout with its srcs
    re-pointed there; None when that slot recorded no layers."""
    layers = recording.path / f"layers_{slot + 1}"
    if not layers.is_dir():
        return None
    layout = _read_json(recording.path / f"design_{slot + 1}.json").get("layout")
    if layout is None:
        return None
    shutil.copytree(layers, GENERATED_DIR / "ads" / design_id, dirs_exist_ok=True)
    for layer in layout.get("layers", []):
        props = layer.get("props") or {}
        src = props.get("src")
        if isinstance(src, str):
            props["src"] = re.sub(r"^/generated/ads/[^/]+/", f"/generated/ads/{design_id}/", src)
    return layout


def replay_review(recording: Recording, slot: int) -> Review | None:
    review = _read_json(recording.path / f"design_{slot + 1}.json").get("review")
    return Review.model_validate(review) if review is not None else None
