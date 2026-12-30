# gh-summary-rendering Specification

## Purpose

Deterministically renders a unified GitHub Actions job step summary Markdown document (`gh-summary.md`) from validated JSON run-context, trace-telemetry, and evaluation-report artifacts without mixing presentation logic into data-producing scripts or workflow shell steps.

## Requirements

### Requirement: Render unified job summary with role-grouped checks and direct verdicts
The renderer SHALL read optional `run-context.json`, `run-meta.json`, and `eval-report.json` inputs and render each present section (`OpenCode v2 Centralized Code Review Run`, `Agent Trace Telemetry`, `Code Review Evaluation Scorecard`). The scorecard MUST omit any `Summary Quality Metrics` percentage table and per-finding counts summary table, group run checks into **Operational** and **Guardrail** (with `progressive_disclosure_f1`), and show direct per-finding categorical verdicts.

#### Scenario: All three JSON artifacts are present
- **WHEN** the renderer is invoked with existing valid `run-context.json`, `run-meta.json`, and `eval-report.json` files containing findings with both evaluated and short-circuited records
- **THEN** it writes a single Markdown document containing the run header line, the agent trace telemetry table (plus trace errors if any), and the evaluation scorecard with Operational and Guardrail run checks (no percentage rate table and no per-finding counts table), a per-finding table showing `target_exists`, `survives_disproof`, `is_material_defect`, `severity_calibration`, and `not evaluated` for omitted short-circuit scores, and evaluator failures if any, and exits `0`

#### Scenario: Evaluation report is missing
- **WHEN** `run-context.json` and `run-meta.json` exist and are valid, while `eval-report.json` is omitted or does not exist
- **THEN** the renderer emits only the run header and trace telemetry sections, omits the evaluation scorecard section without emitting placeholder text, and exits `0`

#### Scenario: Zero-finding evaluation report skips per-finding table
- **WHEN** `eval-report.json` contains `0` finding evaluations
- **THEN** the scorecard omits any percentage rate table, displays the Operational and Guardrail run checks (including `progressive_disclosure_f1`), skips the per-finding table with an explicit zero-finding note, and exits `0`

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
