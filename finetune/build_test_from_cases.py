"""Turn evals/cases/*.json into turn-level test examples (finetune/SPEC.md section 2).

    python finetune/build_test_from_cases.py   ->   finetune/data/test_from_cases.jsonl

A case file only records the renter's lines and the FINAL expected profile, not what each turn changed. So a label is
written only when it follows from the file; everything else is marked "needs_label": true, with the case-file facts
that might help you label it (under "hints"). Nothing is guessed.

What is derived:
- Profile before turn 1 is empty. The profile after the last turn is `expected_profile`.
- The last turn of every case is flagged `await_read_back`, i.e. it answers the read-back. ASSUMPTION: it is a pure
  confirmation that changes nothing, so the profile before it equals `expected_profile`. This gives a complete example
  (profile = expected_profile, label empty, style "no_change") for each such case, except case 12 whose date is a range.
- Where the profile before AND after a turn are both known (turn 1 of the two-turn cases), the fields that changed are
  known. Their values are copied into "label_partial" when the case file gives them in the renter's own form, with
  kind "new" because the field was empty. Fields the case file can't pin down go in "unresolved_fields": move_in_date
  (the label keeps the renter's wording, e.g. "1st December", but the file stores a resolved ISO date) and
  commute_destination (the file lower-cases it). The example stays needs_label until you fill "label".
- Turns where the profile before is unknown get "profile": null and "needs_profile": true as well.

Fill in `label` ({"changes": {...}, "change_kinds": {...}}) and, for needs_profile rows, `profile`; then delete the
needs_* keys and any hints/label_partial/unresolved_fields. eval.py skips rows that still carry needs_label/needs_profile.
Add "style" to labelled rows (e.g. hinglish, correction, conflict, injection) so the per-style report is useful.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
CASES_DIR = ROOT / "evals" / "cases"
OUT_PATH = ROOT / "finetune" / "data" / "test_from_cases.jsonl"

# Fields whose stored form in expected_profile differs from how the renter says it, so the label can't be copied.
UNRESOLVED_FIELDS = ("move_in_date", "commute_destination")


def _is_literal(profile: dict) -> bool:
    """False if any value is an assertion (like a {"between": [...]} date range) rather than a concrete value."""
    return not any(isinstance(v, dict) for v in profile.values())


def build_case(case: dict) -> list[dict]:
    turns = case["turns"]
    n = len(turns)
    final = case["expected_profile"]
    final_known: Optional[dict] = final if _is_literal(final) else None

    # known[i] = profile after i turns (known[0] = before the first turn); None = not derivable from the case file.
    known: list[Optional[dict]] = [None] * (n + 1)
    known[0] = {}
    known[n] = final_known
    if n >= 2 and turns[-1].get("await_read_back"):
        known[n - 1] = final_known  # the last turn answers the read-back: assumed to change nothing

    expect = case.get("expect", {})
    examples = []
    for i, turn in enumerate(turns, 1):
        before, after = known[i - 1], known[i]
        ex: dict[str, Any] = {
            "id": f"{case['id']}_t{i}",
            "case": case["id"],
            "turn": i,
            "profile": before,
            "last_question": None,  # the agent's question isn't recorded in the case file
            "message": turn["say"],
        }
        if before is not None and after is not None and before == after:
            ex["label"] = {"changes": {}, "change_kinds": {}}
            ex["style"] = "no_change"
        else:
            ex["needs_label"] = True
            if before is None:
                ex["needs_profile"] = True
            if before is not None and after is not None:
                changed = {f: v for f, v in after.items() if before.get(f) != v}
                ex["label_partial"] = {"changes": {f: v for f, v in changed.items() if f not in UNRESOLVED_FIELDS},
                                       "change_kinds": {f: "new" for f in changed if f not in UNRESOLVED_FIELDS}}
                ex["unresolved_fields"] = [f for f in changed if f in UNRESOLVED_FIELDS]
            ex["hints"] = {
                "case_description": case.get("description"),
                "expected_profile_after_all_turns": final,
                "changes_contain": expect.get("changes_contain"),
                "asking_for_at_this_turn": expect.get("asking_at_turn", {}).get(str(i)),
                "await_read_back": bool(turn.get("await_read_back")),
            }
            ex["hints"] = {k: v for k, v in ex["hints"].items() if v not in (None, False)}
        examples.append(ex)
    return examples


def build_all() -> list[dict]:
    out = []
    for path in sorted(CASES_DIR.glob("*.json")):
        out += build_case(json.loads(path.read_text(encoding="utf-8")))
    return out


def main() -> None:
    examples = build_all()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8", newline="\n") as f:
        for ex in examples:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    need = [e for e in examples if e.get("needs_label")]
    print(f"wrote {len(examples)} examples to {OUT_PATH} ({len(examples) - len(need)} labelled, {len(need)} need_label)")


if __name__ == "__main__":
    main()
