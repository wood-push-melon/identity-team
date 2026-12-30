#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "jinja2>=3.1,<4",
#   "pydantic>=2,<3",
# ]
# ///
"""Unit tests for scripts/render-gh-summary.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = str(REPO_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from review_models import (  # noqa: E402
    AssertionResult,
    EvalCorrelation,
    EvalReport,
    EvaluatorFailure,
    FindingEvaluation,
    FindingEvidence,
    FindingSeverity,
    ReviewFinding,
    RunContext,
    RunEvaluation,
    RunMeta,
    ScoreResult,
    TokenUsage,
    ToolCallRecord,
)


def _load_renderer():
    path = REPO_ROOT / "scripts/render-gh-summary.py"
    spec = importlib.util.spec_from_file_location("render_gh_summary", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["render_gh_summary"] = module
    spec.loader.exec_module(module)
    return module


render_mod = _load_renderer()


def _make_context() -> RunContext:
    return RunContext(
        target_repo="canonical/demo",
        pr_number=42,
        base_sha="base1234567",
        head_sha="head9876543",
        model="openrouter/deepseek/deepseek-v4-flash",
        agent_name="opencode",
        agent_version="2.6.6",
        skill_version="1.2",
        exit_code=0,
    )


def _make_meta(*, errors: list[str] | None = None) -> RunMeta:
    return RunMeta(
        session_id="ses_123",
        step_count=5,
        tokens=TokenUsage(input=100, output=40, reasoning=10, cache_read=25),
        cost_usd=0.001234,
        tool_calls=[
            ToolCallRecord(tool="read", status="completed"),
            ToolCallRecord(tool="bash", status="completed"),
            ToolCallRecord(tool="read", status="completed"),
        ],
        errors=errors or [],
        timestamp_utc="2026-12-29T00:00:00+00:00",
    )


def _make_eval_report(
    *,
    with_findings: bool = True,
    assertion_reason: str = "loaded",
    finding_reason: str = "confirmed unguarded path",
    failures: list[EvaluatorFailure] | None = None,
) -> EvalReport:
    if with_findings:
        finding = ReviewFinding(
            finding_id="blocking-1:src/app.py:12",
            severity=FindingSeverity.BLOCKING,
            file_path="src/app.py",
            line_start=12,
            line_end=14,
            title="Unguarded dereference",
            what="Calls method on None.",
            why="Crashes at runtime.",
            fix="Guard against None.",
        )
        missing_finding = ReviewFinding(
            finding_id="important-1:src/ghost.py:9",
            severity=FindingSeverity.IMPORTANT,
            file_path="src/ghost.py",
            line_start=9,
            title="Hallucinated file",
            what="Nonexistent file.",
            why="None.",
            fix="None.",
        )
        finding_evals = [
            FindingEvaluation(
                finding_id=finding.finding_id,
                severity=finding.severity,
                citation=finding.citation,
                file_path=finding.file_path,
                line_start=finding.line_start,
                line_end=finding.line_end,
                title=finding.title,
                disproof_attempt="Checked lines 1-14; no guard.",
                assertions={
                    "target_exists": AssertionResult(value=True, reason="ok"),
                },
                scores={
                    "survives_disproof": ScoreResult(
                        value="pass", reason=finding_reason
                    ),
                    "is_material_defect": ScoreResult(
                        value="pass", reason="concrete runtime crash"
                    ),
                    "severity_calibration": ScoreResult(
                        value="calibrated", reason="BLOCKING matches crash"
                    ),
                },
                finding=finding,
                evidence=FindingEvidence(target_exists=True, target_reason="ok"),
                evaluator_failures=[],
            ),
            FindingEvaluation(
                finding_id=missing_finding.finding_id,
                severity=missing_finding.severity,
                citation=missing_finding.citation,
                file_path=missing_finding.file_path,
                line_start=missing_finding.line_start,
                line_end=missing_finding.line_end,
                title=missing_finding.title,
                disproof_attempt=None,
                assertions={
                    "target_exists": AssertionResult(
                        value=False, reason="file missing at HEAD"
                    ),
                },
                scores={},
                finding=missing_finding,
                evidence=FindingEvidence(
                    target_exists=False, target_reason="file missing at HEAD"
                ),
                evaluator_failures=[],
            ),
        ]
        f1_value = 0.6667
        counts = {"blocking": 1, "important": 1, "suggestion": 0}
        verdict = "REQUEST_CHANGES"
    else:
        finding_evals = []
        f1_value = 1.0
        counts = {"blocking": 0, "important": 0, "suggestion": 0}
        verdict = "APPROVE"

    return EvalReport(
        experiment_name="code-review-post-eval",
        correlation=EvalCorrelation(
            case_id="canonical/demo#42",
            target_repo="canonical/demo",
            pr_number=42,
            base_sha="base1234567",
            head_sha="head9876543",
            session_id="ses_123",
        ),
        judge_model="openrouter:anthropic/claude-sonnet-4.6",
        verdict=verdict,
        finding_counts=counts,
        run_evaluation=RunEvaluation(
            dataset_name="code-review-run-eval",
            skill_loaded=True,
            references_read=["references/python.md"],
            assertion_pass_rate=1.0,
            assertions={
                "clean_exit": AssertionResult(value=True, reason="exit 0"),
                "no_tool_error_loops": AssertionResult(value=True, reason="no loops"),
                "no_policy_denials": AssertionResult(value=True, reason="no denials"),
                "skill_loaded": AssertionResult(value=True, reason=assertion_reason),
                "review_schema_valid": AssertionResult(value=True, reason="valid"),
            },
            scores={
                "progressive_disclosure_f1": ScoreResult(
                    value=f1_value, reason="expected=['references/python.md']"
                )
            },
            metrics={"step_count": 5},
            attributes={"model": "openrouter/deepseek/deepseek-v4-flash"},
            evaluator_failures=[],
        ),
        finding_evaluations=finding_evals,
        evaluator_failures=failures or [],
        timestamp_utc="2026-12-29T00:00:01+00:00",
    )


class RenderGhSummaryTests(unittest.TestCase):
    """Verify standalone GitHub step summary rendering and contract validation."""

    def test_renders_all_three_sections_when_all_artifacts_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx_path = tmp_path / "run-context.json"
            meta_path = tmp_path / "run-meta.json"
            eval_path = tmp_path / "eval-report.json"
            out_path = tmp_path / "gh-summary.md"

            ctx_path.write_text(_make_context().model_dump_json(), encoding="utf-8")
            meta_path.write_text(
                _make_meta(errors=["tool failed | timeout\nretry"]).model_dump_json(),
                encoding="utf-8",
            )
            eval_path.write_text(
                _make_eval_report(
                    assertion_reason="pipe | and\nnewline",
                    finding_reason="bad | call\nline two",
                    failures=[
                        EvaluatorFailure(
                            dataset="comment",
                            case="c1",
                            name="judge",
                            error_message="err | detail\nnext",
                        )
                    ],
                ).model_dump_json(),
                encoding="utf-8",
            )

            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                rc = render_mod.main(
                    [
                        "--context-json",
                        str(ctx_path),
                        "--meta-json",
                        str(meta_path),
                        "--eval-report",
                        str(eval_path),
                        "--output",
                        str(out_path),
                    ]
                )

            self.assertEqual(rc, 0)
            status = json.loads(stdout_buf.getvalue())
            self.assertEqual(status["sections"], ["context", "meta", "eval_report"])

            md = out_path.read_text(encoding="utf-8")
            self.assertIn("### OpenCode v2 Centralized Code Review Run", md)
            self.assertIn("`canonical/demo#42` (`head987`)", md)
            self.assertIn("### Agent Trace Telemetry", md)
            self.assertIn("`bash`×1, `read`×2", md)
            self.assertIn("tool failed \\| timeout retry", md)
            self.assertIn("### Code Review Evaluation Scorecard", md)
            self.assertNotIn("Summary Quality Metrics", md)
            self.assertIn("#### Operational Checks", md)
            self.assertIn("#### Guardrail Checks", md)
            self.assertIn("`clean_exit`", md)
            self.assertIn("`no_tool_error_loops`", md)
            self.assertIn("`no_policy_denials`", md)
            self.assertIn("`review_schema_valid`", md)
            self.assertIn("`progressive_disclosure_f1` | `0.6667`", md)
            self.assertIn("pipe \\| and newline", md)
            self.assertNotIn("| Check | Counts |", md)
            self.assertIn("`blocking-1:src/app.py:12`", md)
            self.assertIn("`important-1:src/ghost.py:9`", md)
            self.assertIn("`not evaluated`", md)
            self.assertIn("bad \\| call line two", md)
            self.assertIn("#### Evaluator Failures", md)
            self.assertIn("err \\| detail next", md)

    def test_omits_missing_eval_report_section_without_placeholder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx_path = tmp_path / "run-context.json"
            meta_path = tmp_path / "run-meta.json"
            missing_eval = tmp_path / "eval-report.json"
            out_path = tmp_path / "gh-summary.md"

            ctx_path.write_text(_make_context().model_dump_json(), encoding="utf-8")
            meta_path.write_text(_make_meta().model_dump_json(), encoding="utf-8")

            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                rc = render_mod.main(
                    [
                        "--context-json",
                        str(ctx_path),
                        "--meta-json",
                        str(meta_path),
                        "--eval-report",
                        str(missing_eval),
                        "--output",
                        str(out_path),
                    ]
                )

            self.assertEqual(rc, 0)
            md = out_path.read_text(encoding="utf-8")
            self.assertIn("### OpenCode v2 Centralized Code Review Run", md)
            self.assertIn("### Agent Trace Telemetry", md)
            self.assertNotIn("Code Review Evaluation Scorecard", md)
            self.assertNotIn("not available", md)

    def test_zero_finding_eval_report_omits_rates_and_skips_finding_table(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            eval_path = tmp_path / "eval-report.json"
            out_path = tmp_path / "gh-summary.md"

            eval_path.write_text(
                _make_eval_report(with_findings=False).model_dump_json(),
                encoding="utf-8",
            )

            with contextlib.redirect_stdout(io.StringIO()):
                rc = render_mod.main(
                    ["--eval-report", str(eval_path), "--output", str(out_path)]
                )

            self.assertEqual(rc, 0)
            md = out_path.read_text(encoding="utf-8")
            self.assertNotIn("Summary Quality Metrics", md)
            self.assertNotIn("Verified Actionable Rate", md)
            self.assertIn("#### Operational Checks", md)
            self.assertIn("#### Guardrail Checks", md)
            self.assertIn("`progressive_disclosure_f1` | `1.0000`", md)
            self.assertIn("0 findings extracted", md)

    def test_all_missing_inputs_writes_empty_file_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_path = tmp_path / "gh-summary.md"

            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                rc = render_mod.main(
                    [
                        "--context-json",
                        str(tmp_path / "missing-ctx.json"),
                        "--output",
                        str(out_path),
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(out_path.read_text(encoding="utf-8"), "")
            self.assertEqual(json.loads(stdout_buf.getvalue())["sections"], [])

    def test_rejects_malformed_or_schema_invalid_existing_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_path = tmp_path / "gh-summary.md"

            bad_meta = tmp_path / "run-meta.json"
            bad_meta.write_text("{not valid json", encoding="utf-8")
            with self.assertLogs("render_gh_summary", level="ERROR"):
                rc_meta = render_mod.main(
                    ["--meta-json", str(bad_meta), "--output", str(out_path)]
                )
            self.assertEqual(rc_meta, 1)
            self.assertFalse(out_path.exists())

            bad_eval = tmp_path / "eval-report.json"
            payload = _make_eval_report().model_dump(mode="json")
            payload["schema_version"] = "2.0"
            bad_eval.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertLogs("render_gh_summary", level="ERROR"):
                rc_eval = render_mod.main(
                    ["--eval-report", str(bad_eval), "--output", str(out_path)]
                )
            self.assertEqual(rc_eval, 1)
            self.assertFalse(out_path.exists())

            empty_ctx = tmp_path / "run-context.json"
            empty_ctx.write_text("   \n", encoding="utf-8")
            with self.assertLogs("render_gh_summary", level="ERROR"):
                rc_empty = render_mod.main(
                    ["--context-json", str(empty_ctx), "--output", str(out_path)]
                )
            self.assertEqual(rc_empty, 1)
            self.assertFalse(out_path.exists())


if __name__ == "__main__":
    unittest.main()
