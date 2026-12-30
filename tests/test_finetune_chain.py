import pytest

from finetune.chain_profiles import ChainError, chain


def row(case, turn, changes, kinds, **kw):
    return {"id": f"{case}_t{turn}", "case": case, "turn": turn, "profile": None, "message": "m",
            "label": {"changes": changes, "change_kinds": kinds}, **kw}


def test_profiles_chain_turn_by_turn_and_conflicts_are_held():
    rows = [row("c", 1, {"budget_max": 30000, "bhk": [2]}, {"budget_max": "new", "bhk": "new"}),
            row("c", 2, {"budget_max": 20000}, {"budget_max": "conflict"}, needs_profile=True),
            row("c", 3, {}, {}, needs_profile=True),
            row("c", 4, {"budget_max": 35000}, {"budget_max": "correction"})]
    out = chain(rows)
    assert out[0]["profile"] == {}
    assert out[1]["profile"] == {"budget_max": 30000, "bhk": [2]}
    assert out[2]["profile"] == {"budget_max": 30000, "bhk": [2]}  # the conflict was held, not applied
    assert out[3]["profile"] == {"budget_max": 30000, "bhk": [2]}
    assert "needs_profile" not in out[1] and out[1]["label"] == rows[1]["label"]


def test_cases_are_independent_and_row_order_is_kept():
    rows = [row("b", 1, {"bhk": [3]}, {"bhk": "new"}), row("a", 1, {"bhk": [2]}, {"bhk": "new"}),
            row("a", 2, {}, {}), row("b", 2, {}, {})]
    out = chain(rows)
    assert [r["id"] for r in out] == ["b_t1", "a_t1", "a_t2", "b_t2"]
    assert out[2]["profile"] == {"bhk": [2]} and out[3]["profile"] == {"bhk": [3]}


def test_relative_date_is_resolved_in_the_next_profile():
    rows = [row("c", 1, {"move_in_date": "1st December"}, {"move_in_date": "new"}), row("c", 2, {}, {})]
    assert chain(rows)[1]["profile"] == {"move_in_date": "2026-12-01"}


@pytest.mark.parametrize("rows,match", [
    ([row("c", 1, {"budget_max": 30000}, {"budget_max": "correction"})], "does not validate"),  # nothing to correct
    ([row("c", 1, {"budget_max": 30000}, {"budget_max": "new"}),
      row("c", 2, {"budget_max": 20000}, {"budget_max": "new"})], "does not validate"),  # "new" over a stored value
    ([row("c", 1, {"balcony": True}, {"balcony": "new"})], "does not validate"),
    ([{"id": "c_t1", "case": "c", "turn": 1, "profile": {}, "message": "m", "needs_label": True}], "no label yet"),
    ([row("c", 2, {}, {})], "turns are not"),
])
def test_fails_loudly(rows, match):
    with pytest.raises(ChainError, match=match):
        chain(rows)
