"""A tiny synthetic brand kit, laid out like assets/ so designer.py and the catalog work on it.

Tests never read the real kit (it is git-ignored brand material) and never call a model.
Every image is a small solid-colour PNG; catalog entries keep the fields the code reads.
"""

import json
from pathlib import Path

from PIL import Image

COLOURS = {"blue": "#13B5EA", "navy": "#000856", "green": "#00A35C", "pink": "#FF6EC7"}


def _png(path: Path, colour: str, size: tuple[int, int] = (64, 64), mode: str = "RGB") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new(mode, size, colour).save(path)


def _entry(kind: str, i: int, url: str, **extra) -> dict:
    return {"id": f"{kind}-{i:02d}", "name": f"{kind} {i}", "kind": kind, "url": url,
            "width": 64, "height": 64, "aspect": 1.0, "has_transparency": False,
            "content_box": [0, 0, 1, 1], **extra}


def make_kit(assets: Path) -> Path:
    """Write the synthetic kit under `assets` (the MAKEIT_ASSETS_DIR) and return it."""
    kit = assets / "brand-kit"
    catalog: dict[str, list[dict]] = {k: [] for k in
                                      ("backgrounds", "blooms", "logos", "illustrations", "product_ui", "charms")}
    for i in (1, 2, 3):
        name = f"{i:02d}_template.png"
        _png(kit / "24_Background_Templates/24_Background_Templates" / name, "#FFFFFF")
        _png(kit / "_originals/24_Background_Templates" / name, "#EEEEEE")
        catalog["backgrounds"].append(_entry("background_template", i,
                                             f"/assets/brand-kit/24_Background_Templates/24_Background_Templates/{name}"))
        for kind, folder in (("bloom", "blooms_hd"), ("charm", "charms")):
            variants = {}
            for colour, hex_ in COLOURS.items():
                rel = f"parts/{folder}/{i:02d}/{colour}.png"
                _png(kit / rel, hex_, mode="RGBA")
                variants[colour] = f"/assets/brand-kit/{rel}"
            catalog["blooms" if kind == "bloom" else "charms"].append(
                _entry(kind, i, variants["blue"], colours_available=list(COLOURS), variants=variants))
        for kind, folder, key in (("logo", "10_Logo", "logos"), ("illustration", "07_Illustration", "illustrations"),
                                  ("product_ui", "11_Product_UI_References", "product_ui")):
            rel = f"{folder}/{folder}/{i:02d}_{kind}.png"
            _png(kit / rel, "#000856", mode="RGBA")
            catalog[key].append(_entry(kind, i, f"/assets/brand-kit/{rel}"))
    (kit / "catalog").mkdir(parents=True, exist_ok=True)
    for key, items in catalog.items():
        (kit / "catalog" / f"{key}.json").write_text(json.dumps(items, indent=1))
    for i in range(1, 8):  # 7, so designer.style_ad_for's default (the 7th Xero ad) exists
        _png(assets / "references" / f"{i:02d}_xero_ad.png", "#13B5EA", size=(80, 100))
    return assets
