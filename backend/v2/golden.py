"""Check the adapter against recorded prompts and the shipped image order."""

import difflib
import json
from pathlib import Path

from PIL import Image

import config
import designer
from v2 import shipped
from v2.plan_adapter import director_text, plan_from_directors


def _diff(label: str, expected: str, actual: str) -> None:
    print(f"{label}")
    for line in difflib.unified_diff(expected.splitlines(keepends=True), actual.splitlines(keepends=True),
                                     fromfile="expected", tofile="adapter"):
        print(line, end="" if line.endswith("\n") else "\n")


def _check_recording(path: Path) -> tuple[int, int, bool]:
    original = json.loads((path / "plan.json").read_text())
    hi = original["highlights"]
    copy_path = path / "copy.json"
    text = json.loads(copy_path.read_text())["text"] if copy_path.exists() else hi["text"]
    count = len(list(path.glob("compose_*.txt")))
    if not count:
        raise ValueError(f"{path.name} has no recorded compose prompts")
    plan = plan_from_directors(original["background"], hi, count)
    if copy_path.exists():
        for vp in plan.versions:
            vp.text = director_text(text, plan.absent)
    ref = designer.flat(next(path.glob("upload.*")))
    style_ad = shipped.style_ad_image(plan.style_ad)
    old_style = designer.style_ad_for(original)
    old_versions = designer.versions_for(original, count)
    pictures = []
    for i in range(1, len(list(path.glob("picture_*.png"))) + 1):
        with Image.open(path / f"picture_{i}.png") as image:
            pictures.append(image.convert("RGB"))

    identical, names_match = 0, True
    for i, vp in enumerate(plan.versions):
        picture = pictures[i % len(pictures)] if pictures else None
        images, actual = shipped.compose_request(ref, style_ad, vp, plan, picture)
        old_images, _ = designer.compose_inputs(ref, old_style, old_versions[i], hi, picture, text)
        prompt_path = path / f"compose_{i + 1}.txt"
        expected = prompt_path.read_bytes().decode("utf-8")
        if actual == expected:
            identical += 1
        else:
            _diff(f"{path.name}/{prompt_path.name}", expected, actual)
        old_names, names = [[name for name, _ in items] for items in (old_images, images)]
        if old_names != names:
            names_match = False
            _diff(f"{path.name}/{prompt_path.name} image names", "\n".join(old_names), "\n".join(names))
    return identical, count, names_match


def main() -> int:
    identical, total, names_match = 0, 0, True
    root = config.GENERATED_DIR / "recordings"
    for path in sorted(p for p in root.iterdir() if p.is_dir()):
        matched, count, names_ok = _check_recording(path)
        identical += matched
        total += count
        names_match = names_match and names_ok
    print(f"{identical}/{total} prompts identical")
    return 0 if total and identical == total and names_match else 1


if __name__ == "__main__":
    raise SystemExit(main())
