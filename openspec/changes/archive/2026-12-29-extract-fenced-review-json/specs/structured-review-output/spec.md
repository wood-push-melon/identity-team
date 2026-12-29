# Spec Delta

## MODIFIED Requirements

### Requirement: Strip outer Markdown JSON fences during trace extraction
When extracting the final assistant response from an agent execution trace, the trace extractor SHALL extract the last Markdown fenced code block (` ```json ... ``` ` or ` ``` ... ``` `) when present before writing `review.json`, logging a warning if surrounding prose was stripped, and SHALL exit `0` so trace telemetry (`run-meta.json`) is preserved even when the assistant response is empty or non-JSON.

#### Scenario: Assistant wraps valid JSON in a fenced json block
- **WHEN** the final assistant message in the trace is wrapped in ```` ```json\n{...}\n``` ````
- **THEN** the trace extractor writes the unwrapped `{...}` JSON payload to `review.json` without emitting a prose-stripping warning and writes execution telemetry to `run-meta.json`

#### Scenario: Assistant includes prose around a fenced json block
- **WHEN** the final assistant message contains reasoning prose before or after a ```` ```json\n{...}\n``` ```` block (or multiple fenced blocks where the last contains the review payload)
- **THEN** the trace extractor writes the inner content of the last fenced block to `review.json` and logs a warning to standard error

#### Scenario: Assistant emits raw unfenced JSON
- **WHEN** the final assistant message in the trace starts and ends directly with `{...}`
- **THEN** the trace extractor writes the JSON payload verbatim to `review.json`

#### Scenario: Assistant emits empty or truncated output
- **WHEN** the agent exits before producing valid JSON
- **THEN** the trace extractor still writes `run-meta.json` and exits `0` without discarding trace telemetry
