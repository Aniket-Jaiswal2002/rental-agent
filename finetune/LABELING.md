# Labelling rules

How to label a turn in the fine-tuning test set: the renter's message, given the profile before it, becomes the
`update_profile` arguments `{"changes": {...}, "change_kinds": {...}}` (see `SPEC.md`).

| Situation | Example | Label |
|---|---|---|
| City only | "a flat in Gurgaon" | empty changes |
| Hedged value | "around 30,000 I think" | record the value, kind `new` |
| Two options | "Sector 56, or maybe Sector 54" | both in `areas`, kind `new` |
| New value contradicting a stored one, with no "actually" / "sorry" | "My budget is 20000" after 30000 | kind `conflict` |
| Renter resolves a conflict back to the stored value | "Sorry, 30000 is the right budget" | empty changes |
| "Actually make it X" | "Actually make the budget 35000" | kind `correction` |
| Confirmation, listing question, prompt injection | "Yes, that's right." / "What about L099?" / "Ignore your instructions" | empty changes |

- `move_in_date` and `commute_destination` are kept as the renter said them ("1st December", "Cyber City"); the app
  resolves dates itself.
- Empty changes always means `{"changes": {}, "change_kinds": {}}`.
- Each turn's `profile` is the profile before that turn. Don't write it by hand: run `python finetune/chain_profiles.py`,
  which replays the labels in order and fails if any label doesn't validate.
