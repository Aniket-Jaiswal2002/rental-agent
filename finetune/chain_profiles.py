"""Fill each test example's "profile" (the profile BEFORE that turn) by replaying the labels in order.

    python finetune/chain_profiles.py [--file finetune/data/test_from_cases.jsonl] [--check]

For each case: start from an empty profile; for each turn in order, set that turn's "profile" to the current
profile, then apply the turn's label with the app's own plan_update + apply_update. Conflicts are held, not
applied (plan_update leaves them out of plan.apply), exactly as in the live agent.

Fails loudly, writing nothing, if a turn has no label yet or a label doesn't validate (plan_update errors, e.g. a
"correction" of an empty field or "new" over a stored value). --check reports what would change without writing.
Relative dates resolve against TODAY_OVERRIDE, 2026-11-02 by default, the same "today" the eval cases use.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("TODAY_OVERRIDE", "2026-11-02")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.profile import RenterProfile, apply_update, plan_update  # noqa: E402

DEFAULT = Path(__file__).parent / "data" / "test_from_cases.jsonl"


class ChainError(Exception):
    pass


def chain(rows: list[dict]) -> list[dict]:
    """Return new rows with every turn's profile set from the labels before it. Raises ChainError on any problem."""
    by_case: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_case[r["case"]].append(r)
    unlabelled = [r["id"] for r in rows if "label" not in r or r.get("needs_label")]
    if unlabelled:
        raise ChainError(f"{len(unlabelled)} turn(s) have no label yet, so later profiles can't be derived: "
                         + ", ".join(unlabelled))
    out = {}
    for case, turns in by_case.items():
        turns = sorted(turns, key=lambda r: r["turn"])
        if [t["turn"] for t in turns] != list(range(1, len(turns) + 1)):
            raise ChainError(f"{case}: turns are not 1..{len(turns)}: {[t['turn'] for t in turns]}")
        profile = RenterProfile()
        for t in turns:
            new = {k: v for k, v in t.items() if k != "needs_profile"}
            new["profile"] = _plain(profile)
            changes, kinds = t["label"]["changes"], t["label"]["change_kinds"]
            try:
                plan = plan_update(profile, changes, kinds)
            except Exception as e:
                raise ChainError(f"{t['id']}: label raised {type(e).__name__}: {e}") from None
            if plan.errors:
                raise ChainError(f"{t['id']}: label does not validate against the profile before it: "
                                 + "; ".join(plan.errors))
            if plan.apply:
                profile, _ = apply_update(profile, plan.apply)
            out[t["id"]] = new
    return [out[r["id"]] for r in rows]


def _plain(profile: RenterProfile) -> dict:
    """The profile as the model will see it: only fields that are set."""
    return {k: v for k, v in profile.model_dump(mode="json").items() if v not in (None, [])}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", default=str(DEFAULT))
    ap.add_argument("--check", action="store_true", help="report changes without writing")
    args = ap.parse_args()
    path = Path(args.file)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    try:
        new_rows = chain(rows)
    except ChainError as e:
        raise SystemExit(f"chain_profiles: {e}")
    changed = [n["id"] for o, n in zip(rows, new_rows) if o != n]
    print(f"{len(rows)} turns in {len({r['case'] for r in rows})} cases; {len(changed)} row(s) changed"
          + (" (not written: --check)" if args.check and changed else ""))
    if changed and not args.check:
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new_rows), encoding="utf-8")


if __name__ == "__main__":
    main()
