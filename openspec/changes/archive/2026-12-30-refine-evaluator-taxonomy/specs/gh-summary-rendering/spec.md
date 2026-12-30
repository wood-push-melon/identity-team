# Spec Delta

## REMOVED Requirements

### Requirement: Render unified job summary from optional JSON artifacts
**Reason**: Replaced by `Render unified job summary with role-grouped checks and direct verdicts` to remove the `Summary Quality Metrics` percentage table and display categorical per-finding verdicts and counts.
**Migration**: Remove `summary_metrics` rate expectations and assert Operational/Guardrail grouping plus direct verdict counts.

## ADDED Requirements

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
