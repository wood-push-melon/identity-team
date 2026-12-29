# Tasks

- [x] 1.1 Add `_MARKDOWN_JSON_FENCE_RE` and simplify `strip_json_fence()` in `scripts/extract-review-trace.py` to extract the last fenced JSON block and log a warning when surrounding prose is stripped
- [x] 1.2 Add unit tests in `tests/test_review_scripts.py` covering preamble prose, multiple fenced blocks with trailing prose, and malformed outer-fenced JSON preservation
- [x] 1.3 Verify with `uv run tests/test_review_scripts.py` and replay the failing `review.json` from run `52627001926`
