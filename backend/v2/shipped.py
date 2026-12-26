"""Translate version choices at the boundary with the shipped designer and editor."""

import time

from PIL import Image

import config
import designer
from v2.schema import PictureKind, Plan, VersionPlan

GENERATE_SOURCES: dict[PictureKind, str] = {
    "photo": "generate_photo", "object": "generate_object", "illustration": "generate_illustration",
}


def position(file: str, asset_id: str | None) -> int | None:
    return next((i for i, entry in enumerate(designer.load(file), 1) if entry["id"] == asset_id), None)


def mentions_button(label: str) -> bool:
    return "button" in label.lower() or "cta" in label.lower()


def effective_absent(vp: VersionPlan, absent: list[str]) -> list[str]:
    return [
        label for label in absent
        if not (vp.text.cta and mentions_button(label))
        and not (vp.text.body and "body" in label.lower())
    ]


def to_shipped(vp: VersionPlan, plan: Plan) -> tuple[dict, dict, dict]:
    bloom = {"use": False}
    if vp.bloom:
        bloom = {"use": True, "number": position("blooms.json", vp.bloom.asset_id),
                 "colour": vp.bloom.colour, "role": vp.bloom.role}
    version = {"background": position("backgrounds.json", vp.background_id), "bloom": bloom,
               "logo": position("logos.json", vp.logo_id), "why": vp.why}
    picture = vp.picture
    source = GENERATE_SOURCES[picture.kind] if picture.source == "generate" else picture.source
    highlights = {
        "product_ui": [position("product_ui.json", asset_id) for asset_id in vp.product_ui_ids],
        "charms": [position("charms.json", asset_id) for asset_id in vp.charm_ids],
        "present": list(plan.present),
        "absent": effective_absent(vp, plan.absent),
        "main_picture": {"source": source},
    }
    return version, highlights, vp.text.model_dump()


def compose_request(ref: Image.Image, style_ad: Image.Image, vp: VersionPlan, plan: Plan,
                    picture: Image.Image | None) -> tuple[list[tuple[str, Image.Image]], str]:
    version, hi, text = to_shipped(vp, plan)
    return designer.compose_inputs(ref, style_ad, version, hi, picture, text)


async def picture_request(ref: Image.Image, style_ad: Image.Image, vp: VersionPlan) -> Image.Image | None:
    picture = vp.picture
    if picture.source == "generate":
        hi = {"main_picture": {"source": GENERATE_SOURCES[picture.kind], "prompts": [picture.prompt]}}
        return (await designer.make_pictures(ref, hi, style_ad))[0]
    if picture.source == "illustration":
        entry = next(entry for entry in designer.load("illustrations.json") if entry["id"] == picture.asset_id)
        return designer.thumb(entry["url"])
    return None


def breaker_plan(vp: VersionPlan) -> dict:
    return {"highlights": {"main_picture": {"source": vp.picture.source}, "product_ui": vp.product_ui_ids,
                           "charms": vp.charm_ids, "text": {"cta": vp.text.cta}}}


def design_record(design_id: str, name: str, im: Image.Image, inspiration: str, direction: dict) -> dict:
    return {"id": design_id, "name": name, "updated_at": time.time(), "width": im.width, "height": im.height,
            "state": None, "layout": None, "image": f"/generated/ads/{design_id}.png",
            "inspiration": inspiration, "review": None, "direction": direction}


def direction(vp: VersionPlan, plan: Plan, v: int) -> dict:
    version, hi, _ = to_shipped(vp, plan)
    return designer.version_summary(version, hi, v)


def style_ad_image(style_ad_id: str | None) -> Image.Image:
    if style_ad_id is None:
        return designer.style_ad_for({"background": {}})
    return designer.flat(config.ASSETS_DIR / "references" / f"{style_ad_id}.png")
