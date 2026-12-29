# gh-summary-rendering Specification

## Purpose

Deterministically renders a unified GitHub Actions job step summary Markdown document (`gh-summary.md`) from validated JSON run-context, trace-telemetry, and evaluation-report artifacts without mixing presentation logic into data-producing scripts or workflow shell steps.

## Requirements

### Requirement: Render unified job summary from optional JSON artifacts
The renderer SHALL accept optional paths to run-context JSON, trace-metadata JSON, and evaluation-report JSON alongside a required output path, and SHALL deterministically render each corresponding Markdown section (`OpenCode v2 Centralized Code Review Run`, `Agent Trace Telemetry`, and `Code Review Evaluation Scorecard`) only when its input file is present.

#### Scenario: All three JSON artifacts are present
- **WHEN** the renderer is invoked with existing valid `run-context.json`, `run-meta.json`, and `eval-report.json` files
- **THEN** it writes a single Markdown document containing the run header line, the agent trace telemetry table (plus trace errors if any), and the evaluation scorecard (summary quality metrics, run/trajectory checks, per-finding audit table, and evaluator failures if any) and exits `0`

#### Scenario: Evaluation report is missing
- **WHEN** `run-context.json` and `run-meta.json` exist and are valid, while `eval-report.json` is omitted or does not exist
- **THEN** the renderer emits only the run header and trace telemetry sections, omits the evaluation scorecard section without emitting placeholder text, and exits `0`

#### Scenario: Zero-finding evaluation report renders not applicable rates
- **WHEN** `eval-report.json` contains `0` finding evaluations and `null` finding rate metrics (`verified_actionable_rate`, `false_positive_rate`, `nitpick_rate`)
- **THEN** the scorecard displays `not applicable` for those rates and skips the per-finding table with an explicit zero-finding note

#### Scenario: All input files are missing
- **WHEN** none of the supplied input JSON files exist on disk (or no input flags are provided)
- **THEN** the renderer writes an empty output file and exits `0`

### Requirement: Escape dynamic values in Markdown tables
The renderer SHALL escape pipe characters and collapse newlines inside dynamic text rendered into single-line Markdown table cells so arbitrary error messages, reasons, or identifiers cannot break table formatting.

#### Scenario: Dynamic reason contains pipe and newline characters
- **WHEN** a run assertion reason, finding audit reason, or trace error contains `|` or newline characters
- **THEN** the rendered table cell escapes `|` as `\|` and replaces newlines with spaces so the table row remains valid Markdown

### Requirement: Reject malformed or schema-invalid existing input artifacts
When a supplied input file exists on disk but is empty, malformed JSON, or violates its artifact contract schema, the renderer SHALL exit non-zero with a diagnostic error on standard error rather than silently dropping the section or writing partial corrupt output.

#### Scenario: Existing evaluation report violates schema contract
- **WHEN** `eval-report.json` exists on disk with missing required fields or unexpected extra fields
- **THEN** the renderer exits non-zero, prints a validation diagnostic to standard error, and does not write the output file

#### Scenario: Existing run metadata file is malformed JSON
- **WHEN** `run-meta.json` exists on disk containing invalid JSON
- **THEN** the renderer exits non-zero, prints a diagnostic to standard error, and does not write the output file

### Requirement: Run unified summary rendering without blocking workflow outcomes
In the centralized review GitHub Actions workflow, summary rendering SHALL execute in a single dedicated step after pull-request review comment publication and before artifact upload, SHALL always run regardless of prior step outcome, SHALL never block subsequent steps on failure, SHALL skip appending empty output to `$GITHUB_STEP_SUMMARY`, and SHALL archive `gh-summary.md` instead of `eval-summary.md`.

#### Scenario: Evaluation step is skipped or fails in CI
- **WHEN** evaluation does not produce `eval-report.json` (for example, `run_eval` is `false` or evaluation times out)
- **THEN** the pull-request review comment step still executes normally, the summary step renders the available run-context and trace sections to `$GITHUB_STEP_SUMMARY`, and `gh-summary.md` is uploaded with the trace and evaluation artifacts

#### Scenario: Summary rendering fails in CI
- **WHEN** the summary rendering step exits non-zero due to an invalid artifact file
- **THEN** the workflow still proceeds to upload trace and evaluation artifacts without altering the outcome of pull-request review comment publication
