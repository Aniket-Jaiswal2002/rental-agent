import json

import pytest

from finetune.eval import evaluate, load_jsonl, parse_output, score_example

EMPTY = {"changes": {}, "change_kinds": {}}


def ex(label, profile=None, style="plain", id="x"):
    return {"id": id, "profile": profile or {}, "last_question": None, "message": "m", "label": label, "style": style}


def out(obj, **kw):
    return {"output": obj if isinstance(obj, str) else json.dumps(obj), **kw}


BUDGET = {"changes": {"budget_max": 30000}, "change_kinds": {"budget_max": "new"}}


def test_exact_match():
    r = score_example(ex(BUDGET), out(BUDGET))
    assert r["valid"] and r["exact"] and not r["halluc"] and r["reason"] is None
    assert r["kind_total"] == 1 and r["kind_ok"] == 1


def test_whole_float_equals_int_but_bool_is_not_int():
    r = score_example(ex(BUDGET), out('{"changes": {"budget_max": 30000.0}, "change_kinds": {"budget_max": "new"}}'))
    assert r["exact"]
    label = {"changes": {"pets": True}, "change_kinds": {"pets": "new"}}
    r = score_example(ex(label), out('{"changes": {"pets": 1}, "change_kinds": {"pets": "new"}}'))
    assert not r["exact"]


def test_areas_and_bhk_compare_as_sets():
    label = {"changes": {"areas": ["Sector 56", "Sector 57"]}, "change_kinds": {"areas": "new"}}
    pred = {"changes": {"areas": ["Sector 57", "Sector 56"]}, "change_kinds": {"areas": "new"}}
    r = score_example(ex(label), out(pred))
    assert r["exact"] and r["pred_pairs"] == r["label_pairs"]
    label = {"changes": {"bhk": [2, 3]}, "change_kinds": {"bhk": "new"}}
    assert score_example(ex(label), out({"changes": {"bhk": [3, 2]}, "change_kinds": {"bhk": "new"}}))["exact"]
    assert not score_example(ex(label), out({"changes": {"bhk": [2]}, "change_kinds": {"bhk": "new"}}))["exact"]


def one(field, value, kind="new"):
    return {"changes": {field: value}, "change_kinds": {field: kind}}


@pytest.mark.parametrize("field,label,pred,match", [
    ("move_in_date", "1st December", "2026-12-01", True),         # both resolve to 2026-12-01
    ("move_in_date", "within a week", "2026-11-09", True),        # relative date, against the pinned today
    ("move_in_date", "1st December", "2nd December", False),
    ("move_in_date", "whenever it suits", "Whenever  it suits", True),  # neither resolves: lower-cased text
    ("move_in_date", "whenever it suits", "1st December", False),
    ("commute_destination", "Cyber City", "cyber  city", True),
    ("commute_destination", "Cyber City", "Golf Course Road", False),
    ("areas", ["Sector 56"], ["sector  56"], True),
    ("areas", ["Sector 56"], ["Sector 65"], False),
    ("areas", ["Sector 56", "Sector 57"], ["sector 57", "SECTOR 56"], True),
])
def test_dates_and_places_compare_by_meaning(field, label, pred, match):
    r = score_example(ex(one(field, label)), out(one(field, pred)))
    assert r["exact"] is match and (r["pred_pairs"] == r["label_pairs"]) is match


def test_other_fields_stay_exact():
    label = {"changes": {"furnishing": "semi-furnished"}, "change_kinds": {"furnishing": "new"}}
    pred = {"changes": {"furnishing": "Semi-furnished"}, "change_kinds": {"furnishing": "new"}}
    assert not score_example(ex(label), out(pred))["exact"]


def test_wrong_kind_is_valid_but_not_exact():
    profile = {"budget_max": 25000}
    label = {"changes": {"budget_max": 30000}, "change_kinds": {"budget_max": "correction"}}
    wrong = {"changes": {"budget_max": 30000}, "change_kinds": {"budget_max": "conflict"}}
    r = score_example(ex(label, profile), out(wrong))
    assert r["valid"] and not r["exact"]
    assert r["pred_pairs"] == r["label_pairs"]  # the value is right
    assert (r["kind_ok"], r["kind_total"]) == (0, 1)  # the kind is not


def test_kind_rejected_by_plan_update_is_invalid():
    # "new" over a stored, different value is an error in plan_update: the app's rule, not ours
    r = score_example(ex({"changes": {"budget_max": 30000}, "change_kinds": {"budget_max": "correction"}},
                         {"budget_max": 25000}),
                      out({"changes": {"budget_max": 30000}, "change_kinds": {"budget_max": "new"}}))
    assert not r["valid"] and "plan_update" in r["reason"]


def test_hallucinated_field():
    pred = {"changes": {"budget_max": 30000, "pets": True}, "change_kinds": {"budget_max": "new", "pets": "new"}}
    r = score_example(ex(BUDGET), out(pred))
    assert r["valid"] and r["halluc"] and not r["exact"]
    assert len(r["pred_pairs"] - r["label_pairs"]) == 1


def test_invented_field_name_is_invalid_and_hallucinated():
    pred = {"changes": {"balcony": True}, "change_kinds": {"balcony": "new"}}
    r = score_example(ex(EMPTY), out(pred))
    assert not r["valid"] and r["halluc"]


def test_empty_change_case():
    r = score_example(ex(EMPTY), out(EMPTY))
    assert r["valid"] and r["exact"] and r["label_empty"] and r["nochange_ok"]
    r = score_example(ex(EMPTY), out(BUDGET))  # acted on an injection / small talk
    assert r["label_empty"] and not r["nochange_ok"] and r["halluc"]


@pytest.mark.parametrize("raw,reason", [
    ("not json", "not_json"),
    ("[1]", "not_object"),
    ('{"changes": {}}', "bad_keys"),
    ('{"changes": {}, "change_kinds": {}, "extra": 1}', "bad_keys"),
    ('{"changes": [], "change_kinds": {}}', "bad_types"),
])
def test_unparseable_outputs(raw, reason):
    assert parse_output(raw) == (None, reason)
    r = score_example(ex(BUDGET), out(raw))
    assert not r["valid"] and not r["exact"] and r["reason"] == reason and not r["pred_pairs"]


def test_malformed_value_does_not_crash():
    r = score_example(ex(BUDGET), out('{"changes": {"areas": 5}, "change_kinds": {"areas": "new"}}'))
    assert not r["valid"]


def test_evaluate_overall_and_per_style_and_missing_output():
    examples = [ex(BUDGET, id="a", style="plain"), ex(EMPTY, id="b", style="no_change"),
                ex(BUDGET, id="c", style="plain")]
    outputs = [out(BUDGET, id="a", latency_s=1.0, cost_usd=0.5), out(BUDGET, id="b", latency_s=3.0, cost_usd=0.5)]
    rep = evaluate(examples, outputs)  # no output for "c"
    o = rep["overall"]
    assert o["n"] == 3 and o["valid_output"] == pytest.approx(2 / 3) and o["exact_match"] == pytest.approx(1 / 3)
    assert o["no_change_accuracy"] == 0 and o["hallucinated_fields"] == pytest.approx(1 / 3)
    # (field, value) pairs: a predicts budget_max=30000 and the label has it -> tp=1; b's label is empty but it
    # predicts budget_max -> fp=1; c has no output, so its labelled budget_max is missed -> fn=1.
    # F1 = 2tp / (2tp + fp + fn) = 2 / 4 = 0.5
    assert o["field_f1"] == pytest.approx(0.5)
    assert o["latency_mean_s"] == pytest.approx(2.0) and o["cost_mean_usd"] == pytest.approx(0.5)
    assert rep["per_style"]["plain"]["exact_match"] == pytest.approx(0.5)
    assert rep["per_style"]["no_change"]["exact_match"] == 0
    assert {f["id"]: f["reason"] for f in rep["failures"]}["c"] == "missing_output"


def test_evaluate_pairs_by_position_without_ids():
    e = {"profile": {}, "message": "m", "label": BUDGET}
    assert evaluate([e], [out(BUDGET)])["overall"]["exact_match"] == 1
    with pytest.raises(ValueError):
        evaluate([e, e], [out(BUDGET)])


def test_load_jsonl_reports_line_number(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"a": 1}\n\nnot json\n', encoding="utf-8")
    with pytest.raises(ValueError, match=":3:"):
        load_jsonl(p)
