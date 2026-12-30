"""Score model outputs for the renter-message -> update_profile task (finetune/SPEC.md section 3).

    python finetune/eval.py --test finetune/data/test.jsonl --outputs finetune/runs/b2_test.jsonl [--json-out report.json]

Test file, one JSON object per line:
    {"id", "profile", "last_question", "message", "label": {"changes": {...}, "change_kinds": {...}}, "style"}
Outputs file, one JSON object per line, matched to the test file by "id" (by line order if neither file has ids):
    {"id", "output": <raw model text, or an already-parsed object>, "latency_s": 0.4, "cost_usd": 0.0001}
    latency_s / cost_usd are optional.

Examples marked "needs_label" / "needs_profile" (see build_test_from_cases.py) are skipped and counted.

Definitions (all reported overall and per `style`; a missing style is grouped as "unspecified"):
- valid output: the text parses as JSON, is an object with exactly the keys `changes` and `change_kinds` (both
  objects), and app.profile.plan_update(profile, changes, kinds) returns no errors. Validation is the app's own code.
- exact match: parsed changes == label changes AND parsed change_kinds == label change_kinds. Compared by meaning:
  `move_in_date` by what app.dates.resolve_date makes of it (same "today" as chain_profiles.py), or the lower-cased
  text if neither resolves; `commute_destination` and each area ignoring case and spacing; `areas` and `bhk` as sets.
  Everything else exact: by type (True != 1), whole numbers equal whether written 30000 or 30000.0.
  Field F1 uses the same value comparison.
- field F1: micro-averaged over (field, value) pairs in `changes`; unparseable outputs predict nothing.
  None when an example set has no pairs at all.
- kind accuracy: among (field, value) pairs predicted correctly, the share whose change_kind also matches.
- no-change accuracy: among examples whose label has empty changes (no-change and injection examples), the share where
  the output is a parseable {"changes": {}, "change_kinds": {}}.
- hallucinated fields: share of ALL examples whose predicted `changes` names a field that the label does not change
  (the renter never mentioned it). Counted even if the output fails plan_update, so an invented field name counts.
- latency / cost: mean over examples that report them (latency also p95).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

os.environ.setdefault("TODAY_OVERRIDE", "2026-11-02")  # the same "today" as chain_profiles.py and the eval cases
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import today  # noqa: E402
from app.dates import resolve_date  # noqa: E402
from app.profile import RenterProfile, plan_update  # noqa: E402

KEYS = {"changes", "change_kinds"}


def _norm(v: Any) -> Any:
    """Make equal values canonical: whole floats become ints; bools stay bools (json keeps true != 1)."""
    if isinstance(v, float) and math.isfinite(v) and v == int(v):
        return int(v)
    if isinstance(v, list):
        return [_norm(x) for x in v]
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    return v


def canon(v: Any) -> str:
    return json.dumps(_norm(v), sort_keys=True, ensure_ascii=False)


SET_FIELDS = {"areas", "bhk"}  # their order carries no meaning: compared as sets


def _place(s: str) -> str:
    """A place name compared by meaning: case-insensitive, whitespace collapsed."""
    return " ".join(s.lower().split())


def _date(s: str) -> str:
    """A move-in date compared by meaning: what the app resolves it to ("1st December" == "2026-12-01"),
    or the lower-cased text when the app can't resolve it."""
    resolved = resolve_date(s, today())
    return resolved.isoformat() if resolved else "unresolved:" + _place(s)


def canon_value(field: str, v: Any) -> str:
    """Canonical text of one field's value. Compared by meaning: move_in_date (resolved by the app's own
    resolve_date), commute_destination and each area (case and spacing ignored); areas and bhk as sets.
    Everything else exact."""
    if field == "move_in_date" and isinstance(v, str):
        return canon(_date(v))
    if field == "commute_destination" and isinstance(v, str):
        return canon(_place(v))
    if field in SET_FIELDS and isinstance(v, list):
        items = [_place(x) if field == "areas" and isinstance(x, str) else x for x in v]
        return canon(sorted({canon(x) for x in items}))
    return canon(v)


def canon_changes(changes: dict) -> str:
    return canon({f: canon_value(f, v) for f, v in changes.items()})


def parse_output(raw: Any) -> tuple[Optional[dict], Optional[str]]:
    """Return (obj, None) if raw is an object with exactly changes/change_kinds dicts, else (None, reason)."""
    obj = raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return None, "not_json"
    if not isinstance(obj, dict):
        return None, "not_object"
    if set(obj) != KEYS:
        return None, "bad_keys"
    if not isinstance(obj["changes"], dict) or not isinstance(obj["change_kinds"], dict):
        return None, "bad_types"
    return obj, None


def score_example(ex: dict, out: Optional[dict]) -> dict:
    """Score one example. `out` is the outputs-file row ({"output": ..., "latency_s"?, "cost_usd"?}) or None."""
    label = ex["label"]
    lab_changes, lab_kinds = label["changes"], label["change_kinds"]
    res = {"id": ex.get("id"), "style": ex.get("style") or "unspecified", "missing": out is None,
           "latency_s": (out or {}).get("latency_s"), "cost_usd": (out or {}).get("cost_usd"),
           "reason": None, "valid": False, "exact": False, "pred_pairs": set(), "label_pairs": set(),
           "kind_ok": 0, "kind_total": 0, "label_empty": not lab_changes, "nochange_ok": False, "halluc": False}
    res["label_pairs"] = {(f, canon_value(f, v)) for f, v in lab_changes.items()}

    if out is None:
        res["reason"] = "missing_output"
        return res
    obj, reason = parse_output(out.get("output"))
    if obj is None:
        res["reason"] = reason
        return res
    changes, kinds = obj["changes"], obj["change_kinds"]

    try:
        plan = plan_update(RenterProfile.model_validate(ex["profile"] or {}), changes, kinds)
        res["valid"] = not plan.errors
        if plan.errors:
            res["reason"] = "plan_update: " + "; ".join(plan.errors)
    except Exception as e:  # malformed values can break the app's validators; that is an invalid output
        res["reason"] = f"plan_update raised {type(e).__name__}: {e}"

    res["exact"] = canon_changes(changes) == canon_changes(lab_changes) and canon(kinds) == canon(lab_kinds)
    res["pred_pairs"] = {(f, canon_value(f, v)) for f, v in changes.items()}
    for f, _ in res["pred_pairs"] & res["label_pairs"]:
        res["kind_total"] += 1
        res["kind_ok"] += canon(kinds.get(f)) == canon(lab_kinds.get(f))
    res["nochange_ok"] = not changes and not kinds
    res["halluc"] = any(f not in lab_changes for f in changes)
    return res


def _pct(a: int, b: int) -> Optional[float]:
    return None if b == 0 else a / b


def aggregate(results: list[dict]) -> dict:
    n = len(results)
    tp = sum(len(r["pred_pairs"] & r["label_pairs"]) for r in results)
    fp = sum(len(r["pred_pairs"] - r["label_pairs"]) for r in results)
    fn = sum(len(r["label_pairs"] - r["pred_pairs"]) for r in results)
    f1 = None if tp + fp + fn == 0 else 2 * tp / (2 * tp + fp + fn)
    nc = [r for r in results if r["label_empty"]]
    lat = sorted(r["latency_s"] for r in results if r["latency_s"] is not None)
    cost = [r["cost_usd"] for r in results if r["cost_usd"] is not None]
    return {
        "n": n,
        "valid_output": _pct(sum(r["valid"] for r in results), n),
        "exact_match": _pct(sum(r["exact"] for r in results), n),
        "field_f1": f1,
        "kind_accuracy": _pct(sum(r["kind_ok"] for r in results), sum(r["kind_total"] for r in results)),
        "no_change_accuracy": _pct(sum(r["nochange_ok"] for r in nc), len(nc)),
        "no_change_n": len(nc),
        "hallucinated_fields": _pct(sum(r["halluc"] for r in results), n),
        "latency_mean_s": sum(lat) / len(lat) if lat else None,
        "latency_p95_s": lat[min(len(lat) - 1, math.ceil(0.95 * len(lat)) - 1)] if lat else None,
        "cost_mean_usd": sum(cost) / len(cost) if cost else None,
    }


def evaluate(examples: list[dict], outputs: list[dict]) -> dict:
    """Pair examples with outputs (by id if every row on both sides has one, else by position) and score them."""
    if all("id" in e for e in examples) and all("id" in o for o in outputs):
        by_id = {o["id"]: o for o in outputs}
        if len(by_id) != len(outputs):
            raise ValueError("duplicate ids in outputs file")
        paired = [(e, by_id.get(e["id"])) for e in examples]
    else:
        if len(examples) != len(outputs):
            raise ValueError(f"no ids to match on and {len(examples)} examples != {len(outputs)} outputs")
        paired = list(zip(examples, outputs))
    results = [score_example(e, o) for e, o in paired]
    by_style: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_style[r["style"]].append(r)
    return {
        "overall": aggregate(results),
        "per_style": {s: aggregate(rs) for s, rs in sorted(by_style.items())},
        "failures": [{"id": r["id"], "style": r["style"], "reason": r["reason"]} for r in results if not r["exact"]],
    }


def load_jsonl(path: str | Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise ValueError(f"{path}:{i}: {e}") from None
    return rows


def _fmt(v: Optional[float], pct: bool) -> str:
    if v is None:
        return "-"
    return f"{v * 100:.1f}%" if pct else f"{v:.3g}"


def format_report(report: dict) -> str:
    cols = [("n", "n", None), ("valid", "valid_output", True), ("exact", "exact_match", True), ("F1", "field_f1", True),
            ("kind", "kind_accuracy", True), ("no-chg", "no_change_accuracy", True),
            ("halluc", "hallucinated_fields", True), ("lat s", "latency_mean_s", False), ("$/ex", "cost_mean_usd", False)]
    rows = [("OVERALL", report["overall"])] + list(report["per_style"].items())
    width = max(len(name) for name, _ in rows)
    lines = [f"{'style':<{width}}  " + "  ".join(f"{h:>7}" for h, _, _ in cols)]
    for name, m in rows:
        cells = [f"{m[k]:>7}" if p is None else f"{_fmt(m[k], p):>7}" for _, k, p in cols]
        lines.append(f"{name:<{width}}  " + "  ".join(cells))
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--test", required=True, help="JSONL of {profile, last_question, message, label}")
    ap.add_argument("--outputs", required=True, help="JSONL of model outputs")
    ap.add_argument("--json-out", help="also write the full report as JSON here")
    args = ap.parse_args()

    examples = load_jsonl(args.test)
    skipped = [e for e in examples if e.get("needs_label") or e.get("needs_profile") or "label" not in e]
    examples = [e for e in examples if e not in skipped]
    if skipped:
        print(f"skipped {len(skipped)} example(s) still marked needs_label/needs_profile", file=sys.stderr)
    outputs = load_jsonl(args.outputs)
    if all("id" in o for o in outputs) and all("id" in e for e in examples):
        ids = {e["id"] for e in examples}  # outputs for skipped examples are ignored, not an error
        outputs = [o for o in outputs if o["id"] in ids]
    report = evaluate(examples, outputs)
    report["skipped_needs_label"] = len(skipped)
    print(format_report(report))
    bad = [f for f in report["failures"] if f["reason"]]
    if bad:
        print(f"\n{len(bad)} output(s) with a problem (first 10):")
        for f in bad[:10]:
            print(f"  {f['id']} [{f['style']}]: {f['reason']}")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
