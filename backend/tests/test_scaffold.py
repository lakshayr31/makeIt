"""The scaffold itself: the app imports with no keys, and a missing key fails the call, not the import."""

import pytest


def test_app_imports_without_keys():
    import main  # noqa: F401  (FastAPI app + every route module)


def test_missing_key_fails_on_use_not_import():
    from config import LLMS, image_client

    with pytest.raises(RuntimeError, match="Missing DEEPSEEK_FLASH"):
        LLMS["flash"]
    with pytest.raises(RuntimeError, match="Missing OPENAI_API_KEY"):
        image_client.images  # noqa: B018


def test_synthetic_kit_is_in_use(data_root):
    import designer

    assert designer.CATALOG.is_relative_to(data_root)
    assert [e["id"] for e in designer.load("blooms.json")] == ["bloom-01", "bloom-02", "bloom-03"]


def test_v2_schema_round_trips():
    from v2.schema import Plan

    plan = Plan.model_validate({"versions": [{"logo_id": "logo-01", "picture": {"source": "none"},
                                               "text": {"headline": "Get paid faster."}}]})
    assert Plan.model_validate_json(plan.model_dump_json()) == plan


def test_kit_paths_follow_assets_dir(data_root):
    import build
    import designer

    logo = designer.load("logos.json")[0]["url"]
    assert designer.kit_path(logo) == data_root / "assets" / logo.removeprefix("/assets/")
    assert designer.kit_path(logo).exists()
    assert build._local(logo) == designer.kit_path(logo)
    # the shipped compose builder runs unchanged on the synthetic kit
    images, prompt = designer.compose_inputs(
        designer.flat(designer.kit_path(logo)), designer.style_ad_for({"background": {}}),
        {"background": 1, "bloom": {"use": True, "number": 1, "colour": "pink", "role": "accent"}, "logo": 1},
        {"product_ui": [1], "charms": [2], "present": [], "absent": []}, None,
        {"headline": "Hi", "body": None, "cta": "Go"})
    assert [name for name, _ in images] == ["competitor", "xero_style", "background", "bloom", "product_ui-01",
                                            "logo", "charm"]
    assert '- button (navy pill, white label): "Go"' in prompt
