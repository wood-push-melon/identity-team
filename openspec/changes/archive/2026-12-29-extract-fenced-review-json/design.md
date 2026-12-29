# Design

## Context

OpenCode v2 groups all text events emitted within a single step under one `messageID`. In run `52627001926` (job `162858485873`), the model emitted one line of preamble prose followed by a valid ```` ```json ... ``` ```` review block in the same final message. The previous line-boundary check (`lines[0]` / `lines[-1]`) left the prose in `review.json`, cascading into evaluation fallback and comment-renderer failure.

## Decisions

### Single regex pass extracting the last Markdown fenced block
- Compile `_MARKDOWN_JSON_FENCE_RE`:
  ```python
  r"(?:^|\n)[ \t]*```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```[ \t]*(?=\r?\n|$)"
  ```
  with `re.DOTALL | re.IGNORECASE`.
- If no fenced block matches, return `stripped` unchanged (preserving raw unfenced JSON and empty/truncated outputs).
- If one or more blocks match, take `matches[-1]`:
  - Emit `logger.warning("Stripped surrounding prose around fenced JSON in final assistant text")` when `last.start() > 0 or last.end() < len(stripped)`.
  - Return `last.group(1).strip()`.
- Because valid JSON escapes newlines inside string values as `\n` rather than literal line breaks, a closing fence on its own line cannot match inside a JSON payload's `code_snippet`.

### Rejected alternatives
- *Multi-stage parser with `json.JSONDecoder.raw_decode` fallback*: adds complexity and guessing for speculative unfenced-JSON-in-prose outputs that have not occurred in practice. Better to keep `render-review-comment.py` failing loudly if that case ever appears.
