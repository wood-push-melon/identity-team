# Proposal

## Why

In GitHub Actions run `52627001926` (job `162858485873`), OpenCode v2 placed a single line of reasoning prose and the final ```` ```json ... ``` ```` review block inside the same final assistant `messageID`. Because `strip_json_fence()` in `scripts/extract-review-trace.py` only unwrapped a fence spanning the entire message (`lines[0]` and `lines[-1]`), the leading prose remained in `review.json`, causing `evaluate-review.py` to fall back to `0` findings (`UNKNOWN`) and `render-review-comment.py` to exit `1` without publishing the PR comment.

## What Changes

- Update `strip_json_fence()` in `scripts/extract-review-trace.py` to match Markdown ```` ```json ```` / ```` ``` ```` fenced blocks via `_MARKDOWN_JSON_FENCE_RE`, return the last matched fenced block's body when present (logging a `WARNING` if surrounding prose was stripped), and otherwise return the trimmed text unchanged.
- Add unit tests in `tests/test_review_scripts.py` covering preamble prose before fenced JSON, multiple fenced blocks with trailing prose, and malformed outer-fenced JSON preservation.
- Update `structured-review-output` specification so it accurately documents extracting the last fenced JSON block when surrounding prose is present.

## Capabilities

### Modified Capabilities
- `structured-review-output`: Extract the last fenced JSON code block when surrounding prose precedes or follows the fence, logging a warning instead of leaving prose inside `review.json`.

## Impact

- Affected code: `scripts/extract-review-trace.py`, `tests/test_review_scripts.py`.
- Affected spec: `openspec/specs/structured-review-output/spec.md`.
- Unchanged: `scripts/render-review-comment.py`, `scripts/review_models.py`, `.agents/skills/code-review/assets/review-schema.json`, and downstream CI workflow steps.
