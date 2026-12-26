from fastapi.responses import JSONResponse
from pydantic import ValidationError

from v2.schema import (
    BLOOM_ROLES,
    MAX_CHARMS,
    MAX_PRODUCT_UI,
    MAX_VERSIONS,
    Catalog,
    CatalogItem,
    Plan,
    PlanError,
    VersionPlan,
)

_MESSAGES = {
    "versions": f"Add 1 to {MAX_VERSIONS} versions",
    "style_ad": "Pick a reference ad",
    "background_id": "Pick a background",
    "bloom": "Pick a bloom",
    "bloom.asset_id": "Pick a bloom",
    "bloom.colour": "Pick one of this bloom's colours",
    "bloom.role": "Pick a bloom role",
    "logo_id": "Pick a logo",
    "picture": "Choose a main picture",
    "picture.source": "Choose a main picture",
    "picture.asset_id": "Pick an illustration",
    "picture.prompt": "Describe the picture to draw",
    "picture.kind": "Pick a picture kind",
    "product_ui_ids": f"At most {MAX_PRODUCT_UI} product screens",
    "product_ui_ids.*": "Pick a product screen",
    "charm_ids": f"At most {MAX_CHARMS} charms",
    "charm_ids.*": "Pick a charm",
    "text": "Add a headline",
    "text.headline": "Add a headline",
    "text.body": "Check the body text",
    "text.cta": "Check the button label",
}


def _message_key(field: str) -> str:
    parent, _, last = field.rpartition(".")
    return f"{parent}.*" if parent and last.isdecimal() else field


def _has_item(items: list[CatalogItem], asset_id: str | None) -> bool:
    return any(item.id == asset_id for item in items)


def validate_version(vp: VersionPlan, index: int, catalog: Catalog) -> list[PlanError]:
    errors: list[PlanError] = []

    def check(valid: bool, field: str) -> None:
        if not valid:
            errors.append(PlanError(version=index, field=field, message=_MESSAGES[_message_key(field)]))

    if vp.background_id is not None:
        check(_has_item(catalog.backgrounds, vp.background_id), "background_id")
    if vp.bloom is not None:
        bloom = next((item for item in catalog.blooms if item.id == vp.bloom.asset_id), None)
        check(bloom is not None, "bloom.asset_id")
        if bloom is not None:
            check(vp.bloom.colour in (bloom.colours or {}), "bloom.colour")
        check(vp.bloom.role in BLOOM_ROLES, "bloom.role")
    check(_has_item(catalog.logos, vp.logo_id), "logo_id")
    if vp.picture.source == "illustration" or vp.picture.asset_id is not None:
        check(_has_item(catalog.illustrations, vp.picture.asset_id), "picture.asset_id")
    if vp.picture.source == "generate":
        check(bool(vp.picture.prompt and vp.picture.prompt.strip()), "picture.prompt")

    for field, ids, items, limit in (
        ("product_ui_ids", vp.product_ui_ids, catalog.product_ui, MAX_PRODUCT_UI),
        ("charm_ids", vp.charm_ids, catalog.charms, MAX_CHARMS),
    ):
        check(len(ids) <= limit, field)
        for i, asset_id in enumerate(ids):
            check(_has_item(items, asset_id), f"{field}.{i}")

    check(bool(vp.text.headline.strip()), "text.headline")
    return errors


def validate_plan(plan: Plan, catalog: Catalog) -> list[PlanError]:
    errors = []
    if not 1 <= len(plan.versions) <= MAX_VERSIONS:
        errors.append(PlanError(version=None, field="versions", message=_MESSAGES["versions"]))
    if plan.style_ad is not None and not _has_item(catalog.references, plan.style_ad):
        errors.append(PlanError(version=None, field="style_ad", message=_MESSAGES["style_ad"]))
    for index, vp in enumerate(plan.versions):
        errors.extend(validate_version(vp, index, catalog))
    return errors


def errors_from_pydantic(exc: ValidationError, version: int | None = None) -> list[PlanError]:
    errors = []
    for error in exc.errors():
        loc = error["loc"]
        index = version
        if version is None and len(loc) >= 2 and loc[0] == "versions" and isinstance(loc[1], int):
            index = loc[1]
            loc = loc[2:]
        field = ".".join(map(str, loc)) or "versions"
        message = _MESSAGES.get(_message_key(field), error["msg"])
        if index is not None and not loc:
            message = "Check this version"
        errors.append(PlanError(version=index, field=field, message=message))
    return errors


def plan_errors(errors: list[PlanError]) -> JSONResponse:
    return JSONResponse(status_code=422, content={"errors": [error.model_dump() for error in errors]})
