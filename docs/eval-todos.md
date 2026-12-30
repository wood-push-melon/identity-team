# Code Review Evaluation TODOs

Deferred evaluator improvements to revisit once real online CI traces accumulate.

- **Widen judge evidence window when `unknown` verdicts are frequent**: `scripts/evaluate-review.py` currently feeds only a `±30`-line window of the cited file and that file's diff hunk (`MAX_FILE_DIFF_CHARS = 12_000`). Track how often `survives_disproof`, `is_material_defect`, or `severity_calibration` returns `unknown` on cross-file findings (for example, `charmcraft.yaml` ↔ `terraform/outputs.tf`) or far-away guards in long files; if frequent, consider full-file slices, cross-file diff hunks, or read-tool-equipped judging.
- **Calibrate the LLM judge against human labels**: Sample and manually label 10–20 real findings per outcome class (including `unknown`, `fail`, `over_severed`, and `under_severed`), check per-class agreement, refine judge instructions for criteria drift, and validate before trusting rates or considering any gating.
- **Build an offline benchmark & recall suite**: Wire `evals/code-review/review-cases.json` into a separate Pydantic Evals offline experiment dataset to measure recall on known defects, clean-PR restraint, and prompt-injection resistance when evaluating skill/model changes.
- **Revisit deferred checks only when observed in real traces**: Defer `fix_quality`, `duplicate_findings`, `in_diff_scope`, and user feedback signals until error analysis shows recurring failures worth tracking.
- **Tighten `_DENIAL_MARKERS` matching if false positives appear**: `derive_denied_tool_calls()` currently matches bare substrings `"permission denied"` and `"policy"` in tool error strings; narrow the match if unrelated OS or application errors trigger false-positive `no_policy_denials` failures.
