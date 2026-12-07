import designer
from v2.plan_adapter import plan_from_directors
from v2.schema import AdText
from v2.shipped import effective_absent, to_shipped


def test_grid_numbers_and_shipped_round_trip():
    background = {"versions": [
        {"background": "2", "logo": 3, "why": "Open space",
         "bloom": {"use": True, "number": "1", "colour": "pink", "role": "accent at an edge"}},
    ]}
    highlights = {"present": ["headline"], "absent": ["button"], "why": "Simple layout",
                  "main_picture": {"source": "illustration", "numbers": [1, "3", 99]},
                  "product_ui": ["2", 1], "charms": [3], "text": {"headline": "Less admin."}}
    plan = plan_from_directors(background, highlights, 3)

    assert plan.why == "Simple layout"
    assert [vp.picture.asset_id for vp in plan.versions] == ["illustration-01", "illustration-03", "illustration-01"]
    vp = plan.versions[0]
    assert vp.background_id == "background_template-02"
    assert vp.logo_id == "logo-03"
    assert vp.bloom.asset_id == "bloom-01"
    assert vp.product_ui_ids == ["product_ui-02", "product_ui-01"]
    assert vp.charm_ids == ["charm-03"]

    version, hi, ad_text = to_shipped(vp, plan)
    assert version == {"background": 2, "logo": 3, "why": "Open space",
                       "bloom": {"use": True, "number": 1, "colour": "pink", "role": "accent at an edge"}}
    assert hi == {"present": ["headline"], "absent": ["button"], "main_picture": {"source": "illustration"},
                  "product_ui": [2, 1], "charms": [3]}
    assert ad_text == {"headline": "Less admin.", "body": None, "cta": None}


def test_empty_lists_fall_back_to_shipped_defaults():
    plan = plan_from_directors({"versions": []}, {"main_picture": {"source": "illustration", "numbers": []},
                                                 "product_ui": None, "charms": [], "questions": None}, 2)
    for vp in plan.versions:
        assert vp.background_id == (designer.pick("backgrounds.json", 5) or {}).get("id")
        assert vp.logo_id == "logo-02"
        assert vp.bloom is None
        assert vp.picture.source == "none"
        assert vp.product_ui_ids == vp.charm_ids == []
    assert plan.questions == []
    assert plan_from_directors({}, {"main_picture": {"source": "generate_photo", "prompts": []}}, 1
                               ).versions[0].picture.source == "none"


def test_clamping_notes_and_fallback_choices():
    plan = plan_from_directors({"versions": [
        {"logo": 99, "bloom": {"use": True, "number": 1, "colour": "grey", "role": "cover everything"}}
    ]}, {"product_ui": [1, 2, 3, 99], "charms": [1, 2, 3, 1]}, 2)

    assert plan.notes.count("3 product screens → 2") == 1
    assert plan.notes.count("4 charms → 3") == 1
    assert any("logo" in note.lower() for note in plan.notes)
    assert any("blue" in note for note in plan.notes)
    for vp in plan.versions:
        assert vp.product_ui_ids == ["product_ui-01", "product_ui-02"]
        assert vp.charm_ids == ["charm-01", "charm-02", "charm-03"]
        assert vp.logo_id == "logo-02"
        assert vp.bloom.colour == "blue"
        assert vp.bloom.role == "accent at an edge"


def test_style_ad_uses_first_valid_pick_or_seventh_reference():
    assert plan_from_directors({"closest_xero_ads": [0, 99, "bad", "3", 2]}, {}, 1).style_ad == "03_xero_ad"
    assert plan_from_directors({"closest_xero_ads": [0, 99, "bad"]}, {}, 1).style_ad == "07_xero_ad"


def test_headline_none_and_absent_cta_are_normalized_at_import():
    plan = plan_from_directors({}, {"text": {"headline": None, "cta": "Sign up"}, "absent": ["CTA pill"]}, 1)
    assert plan.versions[0].text == AdText()
    assert any("headline" in note.lower() for note in plan.notes)


def test_effective_absent():
    plan = plan_from_directors({}, {"absent": ["CTA", "button label", "Body copy", "photo"]}, 2)
    edited, untouched = plan.versions
    edited.text.cta = "Book a demo"
    edited.text.body = "See how it works."
    assert effective_absent(edited, plan.absent) == ["photo"]
    assert effective_absent(untouched, plan.absent) == ["CTA", "button label", "Body copy", "photo"]
