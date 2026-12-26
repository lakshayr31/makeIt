"""Import the shipped directors' numbered grid picks as typed catalog ids."""

import designer
from v2.schema import (
    BLOOM_ROLES, MAX_CHARMS, MAX_PRODUCT_UI, AdText, BloomChoice, PictureChoice, Plan, VersionPlan,
)
from v2.shipped import GENERATE_SOURCES, mentions_button

# Fallbacks when the directors name nothing usable; each is the shipped designer's own default.
DEFAULT_STYLE_AD_INDEX = 6  # the 7th real Xero ad; matches designer.style_ad_for
DEFAULT_BLOOM_COLOUR = "blue"  # for a colour the bloom does not come in; matches designer.compose_inputs
DEFAULT_LOGO_INDEX = 1  # logos.json's 2nd logo for an unknown logo number; matches designer.compose_inputs


def _ids(file: str, nums: list | None) -> list[str]:
    return [entry["id"] for x in nums or [] if (entry := designer.pick(file, x))]


def director_text(text: dict, absent: list[str]) -> AdText:
    return AdText(headline=text.get("headline") or "", body=text.get("body"),
                  cta=None if any(map(mentions_button, absent)) else text.get("cta"))


def _clamp(ids: list[str], limit: int, label: str, notes: list[str]) -> list[str]:
    if len(ids) > limit:
        notes.append(f"{len(ids)} {label} → {limit}")
    return ids[:limit]


def _style_ad(background: dict) -> str:
    refs = designer.XERO_ADS
    for x in background.get("closest_xero_ads") or []:
        if str(x).isdigit() and 0 < int(x) <= len(refs):
            return refs[int(x) - 1].stem
    return refs[DEFAULT_STYLE_AD_INDEX].stem


def _bloom(pick: dict, notes: list[str]) -> BloomChoice | None:
    entry = designer.pick("blooms.json", pick.get("number")) if pick.get("use") else None
    if not entry:
        return None
    colour, role = pick.get("colour"), pick.get("role")
    if colour not in entry.get("colours_available", []):
        notes.append(f"{entry['id']} colour → {DEFAULT_BLOOM_COLOUR}")
        colour = DEFAULT_BLOOM_COLOUR
    return BloomChoice(asset_id=entry["id"], colour=colour,
                       role=role if role in BLOOM_ROLES else BLOOM_ROLES[-1])


def _pictures(highlights: dict) -> list[PictureChoice]:
    mp = highlights.get("main_picture") or {}
    source = mp.get("source")
    if source == "illustration":
        return [PictureChoice(source="illustration", asset_id=i) for i in _ids("illustrations.json", mp.get("numbers"))]
    for kind, generated in GENERATE_SOURCES.items():
        if source == generated:
            return [PictureChoice(source="generate", kind=kind, prompt=p) for p in mp.get("prompts") or [] if p]
    return []


def plan_from_directors(background: dict, highlights: dict, n: int) -> Plan:
    notes: list[str] = []
    screens = _clamp(_ids("product_ui.json", highlights.get("product_ui")), MAX_PRODUCT_UI, "product screens", notes)
    charms = _clamp(_ids("charms.json", highlights.get("charms")), MAX_CHARMS, "charms", notes)
    absent = highlights.get("absent") or []
    raw_text = highlights.get("text") or {}
    text = director_text(raw_text, absent)
    if raw_text.get("headline") is None:
        notes.append("Add a headline")
    pictures = _pictures(highlights) or [PictureChoice(source="none")]
    versions = []
    for i, raw in enumerate(designer.versions_for({"background": background}, n)):
        bg = designer.pick("backgrounds.json", raw.get("background"))
        logo = designer.pick("logos.json", raw.get("logo"))
        if not logo:
            logo = designer.load("logos.json")[DEFAULT_LOGO_INDEX]
            notes.append(f"Version {i + 1} logo → {logo['id']}")
        versions.append(VersionPlan(
            background_id=bg["id"] if bg else None, bloom=_bloom(raw.get("bloom") or {}, notes), logo_id=logo["id"],
            picture=pictures[i % len(pictures)].model_copy(), product_ui_ids=screens, charm_ids=charms,
            text=text.model_copy(), why=raw.get("why") or "",
        ))
    return Plan(versions=versions, style_ad=_style_ad(background), present=highlights.get("present") or [],
                absent=absent, questions=highlights.get("questions") or [], why=highlights.get("why") or "", notes=notes)
