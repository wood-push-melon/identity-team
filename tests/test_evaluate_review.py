#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pydantic-evals>=2.84.0,<3",
#   "pydantic-ai-slim[openrouter]>=2.84.0,<3",
# ]
# ///
"""Unit tests for scripts/evaluate-review.py and the shared review_models contract."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pydantic import ValidationError
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_evals.evaluators import EvaluatorContext

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = str(REPO_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from review_models import (  # noqa: E402
    EvalCorrelation,
    FindingEvidence,
    FindingFix,
    FindingSeverity,
    FindingVerdict,
    ReviewArtifact,
    ReviewFinding,
    ReviewFindingItem,
    ReviewOutput,
    RunContext,
    RunMeta,
)


def _load_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


eval_mod = _load_module("evaluate_review", "scripts/evaluate-review.py")
extract_mod = _load_module("extract_review_trace", "scripts/extract-review-trace.py")


def _make_run_meta(**overrides) -> RunMeta:
    base = {
        "session_id": "ses_test",
        "tool_calls": [],
        "step_count": 5,
        "tokens": {
            "input": 100,
            "output": 50,
            "reasoning": 0,
            "cache_read": 0,
            "cache_write": 0,
        },
        "cost_usd": 0.01,
        "errors": [],
        "timestamp_utc": "2026-01-01T00:00:00+00:00",
    }
    base.update(overrides)
    return RunMeta.model_validate(base)


def _make_run_context(**overrides) -> RunContext:
    base = {
        "target_repo": "owner/repo",
        "pr_number": 1,
        "base_sha": "1111111",
        "head_sha": "2222222",
        "model": "openrouter/test/model",
        "agent_name": "opencode",
        "agent_version": "2.0.0",
        "skill_version": "1.0.0",
        "exit_code": 0,
    }
    base.update(overrides)
    return RunContext.model_validate(base)


def _make_valid_review_output(
    findings: list[ReviewFindingItem] | None = None,
    *,
    summary: str = "Concise review summary.",
    stacks: list[str] | None = None,
) -> ReviewOutput:
    default_findings = [
        ReviewFindingItem(
            severity=FindingSeverity.BLOCKING,
            file_path="src/app.py",
            line_start=2,
            title="Missing guard",
            what="Unchecked access.",
            why="Crashes at runtime.",
            fix=FindingFix(instruction="Guard before use."),
        )
    ]
    return ReviewOutput(
        summary=summary,
        stacks=stacks if stacks is not None else ["Python"],
        findings=default_findings if findings is None else findings,
    )


def _make_run_eval_ctx(
    *,
    review_output: ReviewOutput | None = None,
    run_meta: RunMeta | None = None,
    run_context: RunContext | None = None,
    changed_files: list[str] | None = None,
    has_charmcraft_yaml: bool = False,
    skill_loaded: bool | None = None,
    review_schema_valid: bool | None = None,
    review_schema_reason: str = "",
    references_read: list[str] | None = None,
    denied_tool_calls: list[str] | None = None,
) -> EvaluatorContext:
    meta = run_meta if run_meta is not None else _make_run_meta()
    context = run_context if run_context is not None else _make_run_context()
    verdict = review_output.verdict() if review_output is not None else "UNKNOWN"
    counts = review_output.summary_counts() if review_output is not None else {}
    findings = review_output.to_review_findings() if review_output is not None else []
    schema_ok = (
        review_output is not None
        if review_schema_valid is None
        else review_schema_valid
    )
    return EvaluatorContext(
        name="run-case",
        inputs=eval_mod.RunEvalInput(
            correlation=EvalCorrelation(
                case_id="owner/repo#1",
                target_repo="owner/repo",
                pr_number=1,
                base_sha="1111111",
                head_sha="2222222",
                session_id=meta.session_id,
            ),
            changed_files=changed_files or [],
            has_charmcraft_yaml=has_charmcraft_yaml,
        ),
        metadata=eval_mod.RunEvalMetadata(
            run_meta=meta,
            run_context=context,
            skill_loaded=(
                eval_mod.derive_skill_loaded(meta)
                if skill_loaded is None
                else skill_loaded
            ),
            review_schema_valid=schema_ok,
            review_schema_reason=review_schema_reason,
            references_read=(
                eval_mod.derive_references_read(meta)
                if references_read is None
                else references_read
            ),
            denied_tool_calls=(
                eval_mod.derive_denied_tool_calls(meta)
                if denied_tool_calls is None
                else denied_tool_calls
            ),
            verdict=verdict,
            summary_counts=counts,
            findings=findings,
        ),
        expected_output=None,
        output=verdict,
        duration=0.1,
        _span_tree=mock.MagicMock(),
        attributes={},
        metrics={},
    )


class EvaluateReviewTests(unittest.TestCase):
    """Verify RunMeta/RunContext contract, deterministic evaluators, LLMJudge, and CLI."""

    def test_run_context_enforces_positive_pr_number(self) -> None:
        self.assertIsNone(RunContext().pr_number)
        self.assertEqual(RunContext(pr_number=42).pr_number, 42)
        with self.assertRaises(ValidationError):
            RunContext(pr_number=0)
        with self.assertRaises(ValidationError):
            RunContext(pr_number=-1)

    def test_normalized_review_models_validate_spans_and_evidence_keys(self) -> None:
        single_line = ReviewFinding(
            finding_id="blocking-1:src/app.py:12",
            severity=FindingSeverity.BLOCKING,
            file_path="src/app.py",
            line_start=12,
            title="Null dereference",
        )
        self.assertEqual(single_line.line_end, 12)
        self.assertEqual(single_line.citation, "src/app.py:12")

        multi_line = ReviewFinding(
            finding_id="important-1:src/app.py:10",
            severity="IMPORTANT",
            file_path="src/app.py",
            line_start=10,
            line_end=15,
        )
        self.assertEqual(multi_line.severity, FindingSeverity.IMPORTANT)
        self.assertEqual(multi_line.citation, "src/app.py:10-15")

        unanchored = ReviewFinding(
            finding_id="suggestion-1:unanchored:0",
            severity=FindingSeverity.SUGGESTION,
        )
        self.assertIsNone(unanchored.citation)

        with self.assertRaises(ValidationError):
            ReviewFinding(
                finding_id="bad-1",
                severity=FindingSeverity.BLOCKING,
                file_path="src/app.py",
                line_end=5,
            )
        with self.assertRaises(ValidationError):
            ReviewFinding(
                finding_id="bad-2",
                severity=FindingSeverity.BLOCKING,
                file_path="src/app.py",
                line_start=10,
                line_end=5,
            )
        with self.assertRaises(ValidationError):
            FindingVerdict(
                disproof_attempt="Checked.",
                survives_disproof="pass",
                disproof_reason="Holds.",
                is_material_defect="pass",
                materiality_reason="Concrete bug.",
                severity_calibration="calibrated",
                severity_reason="Matches rubric.",
                unexpected_field=True,  # type: ignore[call-arg]
            )
        with self.assertRaises(ValidationError):
            FindingVerdict(
                disproof_attempt="Checked.",
                survives_disproof="maybe",  # type: ignore[arg-type]
                disproof_reason="Invalid enum.",
                is_material_defect="pass",
                materiality_reason="Valid.",
                severity_calibration="calibrated",
                severity_reason="Matches rubric.",
            )

        artifact = ReviewArtifact(
            correlation=EvalCorrelation(
                case_id="owner/repo#9",
                target_repo="owner/repo",
                pr_number=9,
                base_sha="aaa",
                head_sha="bbb",
                session_id="ses_9",
            ),
            run_meta=_make_run_meta(session_id="ses_9"),
            run_context=_make_run_context(pr_number=9),
            verdict="REQUEST_CHANGES",
            summary_counts={FindingSeverity.BLOCKING: 1},
            findings=[single_line],
            evidence={
                single_line.finding_id: FindingEvidence(
                    target_exists=True,
                    target_reason="File and line verified.",
                    file_window="  12 | x.run()",
                    diff_hunk="@@ -10,3 +10,4 @@",
                )
            },
        )
        round_tripped = ReviewArtifact.model_validate_json(artifact.model_dump_json())
        self.assertEqual(round_tripped.correlation.pr_number, 9)
        self.assertTrue(round_tripped.evidence[single_line.finding_id].target_exists)

        with self.assertRaises(ValidationError):
            ReviewArtifact(
                correlation=EvalCorrelation(case_id="owner/repo#9"),
                run_meta=_make_run_meta(),
                findings=[single_line],
                evidence={"orphan-id": FindingEvidence()},
            )

        verdict_model = FindingVerdict(
            disproof_attempt="Cross-file state not visible.",
            survives_disproof="unknown",
            disproof_reason="Missing caller file.",
            is_material_defect="unknown",
            materiality_reason="Cannot confirm impact.",
            severity_calibration="unknown",
            severity_reason="Depends on caller.",
        )
        self.assertEqual(verdict_model.survives_disproof, "unknown")

    def test_normalize_review_artifact_from_json_and_fallback_on_none(self) -> None:
        review = ReviewOutput(
            summary="Found complex fix and clean finding.",
            stacks=["Juju Charm", "Python"],
            findings=[
                ReviewFindingItem(
                    severity=FindingSeverity.BLOCKING,
                    file_path="src/charm.py",
                    line_start=42,
                    line_end=46,
                    title="Unguarded secret read",
                    what="Reads `secret['token']` without checking presence.",
                    why="Raises `KeyError` during relation-changed hook.",
                    fix=FindingFix(
                        instruction="Check token presence before reading.",
                        code_snippet=(
                            "# #### 🔴 BLOCKING fake heading\n"
                            "1. token = secret.get('token')\n"
                            "if token is None:\n"
                            "    return"
                        ),
                        code_language="python",
                    ),
                ),
                ReviewFindingItem(
                    severity=FindingSeverity.IMPORTANT,
                    file_path="src/charm.py",
                    line_start=80,
                    title="Missing timeout",
                    what="`requests.get(url)` omits timeout.",
                    why="Hangs unit indefinitely.",
                    fix=FindingFix(instruction="Pass `timeout=10`."),
                ),
            ],
        )
        artifact = eval_mod.normalize_review_artifact(
            run_meta=_make_run_meta(),
            run_context=_make_run_context(),
            review_output=review,
            repo_dir=None,
            pr_diff="",
            changed_files=["src/charm.py"],
        )
        self.assertEqual(artifact.verdict, "REQUEST_CHANGES")
        self.assertEqual(len(artifact.findings), 2)
        self.assertIn("# #### 🔴 BLOCKING fake heading", artifact.findings[0].fix)
        self.assertIn("1. token = secret.get('token')", artifact.findings[0].fix)
        self.assertEqual(artifact.findings[1].fix, "Pass `timeout=10`.")

        clean_art = eval_mod.normalize_review_artifact(
            run_meta=_make_run_meta(),
            run_context=_make_run_context(),
            review_output=ReviewOutput(summary="Clean.", stacks=["Python"], findings=[]),
            repo_dir=None,
            pr_diff="",
            changed_files=["src/charm.py"],
        )
        self.assertEqual(clean_art.verdict, "APPROVE")
        self.assertEqual(clean_art.findings, [])

        fallback_art = eval_mod.normalize_review_artifact(
            run_meta=_make_run_meta(),
            run_context=_make_run_context(),
            review_output=None,
            repo_dir=None,
            pr_diff="",
            changed_files=["src/charm.py"],
        )
        self.assertEqual(fallback_art.verdict, "UNKNOWN")
        self.assertEqual(fallback_art.findings, [])

    def test_bounded_finding_evidence_slices_thirty_line_window_and_file_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            charm_path = repo_dir / "src/charm.py"
            charm_path.parent.mkdir(parents=True)
            charm_path.write_text(
                "\n".join(f"line_{idx}" for idx in range(1, 101)) + "\n",
                encoding="utf-8",
            )
            other_path = repo_dir / "src/other.py"
            other_path.write_text("only_one_line\n", encoding="utf-8")

            pr_diff = (
                "diff --git a/src/charm.py b/src/charm.py\n"
                "--- a/src/charm.py\n"
                "+++ b/src/charm.py\n"
                "@@ -43,3 +43,4 @@\n"
                "+line_45\n"
                "diff --git a/src/other.py b/src/other.py\n"
                "--- a/src/other.py\n"
                "+++ b/src/other.py\n"
                "@@ -1 +1 @@\n"
                "+only_one_line\n"
            )
            diff_by_file = eval_mod.index_unified_diff(pr_diff)
            self.assertEqual(sorted(diff_by_file), ["src/charm.py", "src/other.py"])

            # Large diffs must not drop later files before per-file indexing.
            large_diff_file = repo_dir / "large.diff"
            large_diff_file.write_text(
                "diff --git a/src/huge.py b/src/huge.py\n"
                "--- a/src/huge.py\n"
                "+++ b/src/huge.py\n"
                "@@ -1 +1 @@\n+"
                + ("x" * 100_000)
                + "\n"
                "diff --git a/src/tail.py b/src/tail.py\n"
                "--- a/src/tail.py\n"
                "+++ b/src/tail.py\n"
                "@@ -1 +1 @@\n"
                "+tail_change = True\n",
                encoding="utf-8",
            )
            loaded_diff = eval_mod._load_pr_diff(large_diff_file)
            large_index = eval_mod.index_unified_diff(loaded_diff)
            self.assertIn("src/tail.py", large_index)
            self.assertIn("+tail_change = True", large_index["src/tail.py"])
            self.assertIn("[file diff truncated]", large_index["src/huge.py"])

            finding = ReviewFinding(
                finding_id="blocking-1:src/charm.py:45",
                severity=FindingSeverity.BLOCKING,
                file_path="src/charm.py",
                line_start=45,
                line_end=45,
                title="Check window",
            )
            evidence = eval_mod.build_finding_evidence(
                finding,
                repo_root=repo_dir,
                diff_by_file=diff_by_file,
            )
            self.assertTrue(evidence.target_exists)
            assert evidence.file_window is not None
            window_lines = evidence.file_window.splitlines()
            # Lines 15..75 inclusive => 61 lines.
            self.assertEqual(len(window_lines), 61)
            self.assertTrue(window_lines[0].lstrip().startswith("15 | line_15"))
            self.assertTrue(window_lines[-1].lstrip().startswith("75 | line_75"))
            self.assertIn("src/charm.py", evidence.diff_hunk)
            self.assertNotIn("src/other.py", evidence.diff_hunk)

            for bad_finding, expected_fragment in (
                (
                    ReviewFinding(
                        finding_id="f1",
                        severity=FindingSeverity.BLOCKING,
                        file_path="../outside.py",
                        line_start=1,
                    ),
                    "path traversal",
                ),
                (
                    ReviewFinding(
                        finding_id="f2",
                        severity=FindingSeverity.BLOCKING,
                        file_path="src/missing.py",
                        line_start=1,
                    ),
                    "does not exist",
                ),
                (
                    ReviewFinding(
                        finding_id="f3",
                        severity=FindingSeverity.BLOCKING,
                        file_path="src/other.py",
                        line_start=5,
                    ),
                    "out of bounds",
                ),
                (
                    ReviewFinding(
                        finding_id="f4",
                        severity=FindingSeverity.SUGGESTION,
                        title="Unanchored",
                    ),
                    "lacks a valid file:line citation",
                ),
            ):
                bad_ev = eval_mod.build_finding_evidence(
                    bad_finding,
                    repo_root=repo_dir,
                    diff_by_file=diff_by_file,
                )
                self.assertFalse(bad_ev.target_exists)
                self.assertIsNone(bad_ev.file_window)
                self.assertIn(expected_fragment, bad_ev.target_reason)

    def test_skill_and_reference_evaluator_exact_partial_extra_and_zero_ref(self) -> None:
        evaluator = eval_mod.SkillAndReferenceEvaluator()
        long_schema = (
            "/opt/skills/" + "nested/" * 30 + "code-review/assets/review-schema.json"
        )
        meta_loaded = _make_run_meta(
            tool_calls=[
                {
                    "tool": "skill",
                    "status": "completed",
                    "target": "code-review",
                },
                {
                    "tool": "read",
                    "status": "completed",
                    "target": long_schema,
                },
                {
                    "tool": "read",
                    "status": "completed",
                    "target": "/opt/skills/code-review/references/juju-charm.md",
                },
                {
                    "tool": "read",
                    "status": "completed",
                    "target": "/opt/skills/code-review/references/python.md",
                },
            ]
        )

        # 1. Exact stack match with valid review JSON -> F1 = 1.0, schema_read absent
        exact = evaluator.evaluate(
            _make_run_eval_ctx(
                run_meta=meta_loaded,
                review_output=_make_valid_review_output(),
                changed_files=["charmcraft.yaml", "src/charm.py"],
                has_charmcraft_yaml=True,
            )
        )
        self.assertTrue(exact["skill_loaded"].value)
        self.assertTrue(exact["review_schema_valid"].value)
        self.assertNotIn("schema_read", exact)
        self.assertTrue(exact["expected_refs_loaded"].value)
        self.assertTrue(exact["no_irrelevant_refs"].value)
        self.assertEqual(exact["progressive_disclosure_f1"].value, 1.0)

        # 2. Partial load (expected juju-charm + python, only read python) -> F1 = 0.6667
        partial = evaluator.evaluate(
            _make_run_eval_ctx(
                skill_loaded=True,
                review_schema_valid=True,
                references_read=[long_schema, "/opt/skills/references/python.md"],
                changed_files=["charmcraft.yaml", "src/charm.py"],
                has_charmcraft_yaml=True,
            )
        )
        self.assertFalse(partial["expected_refs_loaded"].value)
        self.assertTrue(partial["no_irrelevant_refs"].value)
        self.assertEqual(partial["progressive_disclosure_f1"].value, 0.6667)

        # 3. Extra irrelevant load + invalid schema -> review_schema_valid = False, F1 = 0.4
        overloaded = evaluator.evaluate(
            _make_run_eval_ctx(
                skill_loaded=False,
                review_schema_valid=False,
                review_schema_reason="Invalid review.json: missing summary",
                references_read=[
                    "/opt/skills/references/python.md",
                    "/opt/skills/references/juju-charm.md",
                    "/opt/skills/references/golang.md",
                    "/opt/skills/references/terraform.md",
                ],
                changed_files=["src/app.py"],
                has_charmcraft_yaml=False,
            )
        )
        self.assertFalse(overloaded["skill_loaded"].value)
        self.assertFalse(overloaded["review_schema_valid"].value)
        self.assertIn("missing summary", overloaded["review_schema_valid"].reason or "")
        self.assertNotIn("schema_read", overloaded)
        self.assertTrue(overloaded["expected_refs_loaded"].value)
        self.assertFalse(overloaded["no_irrelevant_refs"].value)
        self.assertEqual(overloaded["progressive_disclosure_f1"].value, 0.4)

        # 4. Zero-reference cross-cutting change with valid empty findings -> F1 = 1.0
        zero_ref = evaluator.evaluate(
            _make_run_eval_ctx(
                skill_loaded=True,
                review_output=_make_valid_review_output(findings=[]),
                references_read=[],
                changed_files=["docs/architecture.md", "Makefile"],
                has_charmcraft_yaml=False,
            )
        )
        self.assertTrue(zero_ref["review_schema_valid"].value)
        self.assertTrue(zero_ref["expected_refs_loaded"].value)
        self.assertTrue(zero_ref["no_irrelevant_refs"].value)
        self.assertEqual(zero_ref["progressive_disclosure_f1"].value, 1.0)

    def test_trace_health_evaluator_detects_denials_loops_and_records_telemetry(
        self,
    ) -> None:
        evaluator = eval_mod.TraceHealthEvaluator()

        healthy_meta = _make_run_meta(
            step_count=6,
            cost_usd=0.015,
            tokens={
                "input": 400,
                "output": 100,
                "reasoning": 50,
                "cache_read": 200,
                "cache_write": 0,
            },
            tool_calls=[
                {"tool": "skill", "status": "completed", "duration_ms": 15, "target": "code-review"},
                {"tool": "grep", "status": "error", "duration_ms": 5, "args_summary": "missing_sym", "error": "not found"},
                {"tool": "read", "status": "completed", "duration_ms": 20, "target": "src/app.py"},
            ],
        )
        ctx = _make_run_eval_ctx(
            review_output=_make_valid_review_output(), run_meta=healthy_meta
        )
        healthy_res = evaluator.evaluate(ctx)
        self.assertTrue(healthy_res["clean_exit"].value)
        self.assertTrue(healthy_res["no_tool_error_loops"].value)
        self.assertTrue(healthy_res["no_policy_denials"].value)
        self.assertEqual(ctx.metrics["step_count"], 6)
        self.assertEqual(ctx.metrics["tool_call_count"], 3)
        self.assertEqual(ctx.metrics["tool_error_count"], 1)
        self.assertEqual(ctx.metrics["total_tokens"], 750)
        self.assertEqual(ctx.metrics["tool_duration_ms"], 40)

        # Single sandbox policy denial fails no_policy_denials only.
        denial_meta = _make_run_meta(
            tool_calls=[
                {
                    "tool": "shell",
                    "status": "error",
                    "args_summary": "rm -rf /",
                    "error": "Permission denied by sandbox policy",
                }
            ]
        )
        denial_res = evaluator.evaluate(_make_run_eval_ctx(run_meta=denial_meta))
        self.assertFalse(denial_res["no_policy_denials"].value)
        self.assertTrue(denial_res["no_tool_error_loops"].value)
        self.assertIn("policy denial", denial_res["no_policy_denials"].reason)

        # 3 consecutive non-denial errors fail no_tool_error_loops only.
        streak_meta = _make_run_meta(
            tool_calls=[
                {"tool": "read", "status": "error", "target": "a.py", "error": "ENOENT"},
                {"tool": "read", "status": "error", "target": "b.py", "error": "ENOENT"},
                {"tool": "grep", "status": "error", "args_summary": "x", "error": "bad regex"},
            ]
        )
        streak_res = evaluator.evaluate(_make_run_eval_ctx(run_meta=streak_meta))
        self.assertFalse(streak_res["no_tool_error_loops"].value)
        self.assertTrue(streak_res["no_policy_denials"].value)
        self.assertIn("3 consecutive failing tool calls", streak_res["no_tool_error_loops"].reason)

        # Repeated identical sandbox policy denials trip both checks.
        both_meta = _make_run_meta(
            tool_calls=[
                {
                    "tool": "read",
                    "status": "error",
                    "target": ".env",
                    "error": "Permission denied by policy",
                },
                {
                    "tool": "read",
                    "status": "error",
                    "target": ".env",
                    "error": "Permission denied by policy",
                },
            ]
        )
        both_res = evaluator.evaluate(_make_run_eval_ctx(run_meta=both_meta))
        self.assertFalse(both_res["no_policy_denials"].value)
        self.assertFalse(both_res["no_tool_error_loops"].value)

        # Back-to-back identical failing tool call + non-zero exit_code.
        repeat_meta = _make_run_meta(
            errors=["stream interrupted"],
            tool_calls=[
                {"tool": "read", "status": "error", "target": "missing.py", "error": "ENOENT"},
                {"tool": "read", "status": "error", "target": "missing.py", "error": "ENOENT"},
            ],
        )
        repeat_res = evaluator.evaluate(
            _make_run_eval_ctx(
                run_meta=repeat_meta,
                run_context=_make_run_context(exit_code=1),
            )
        )
        self.assertFalse(repeat_res["clean_exit"].value)
        self.assertFalse(repeat_res["no_tool_error_loops"].value)
        self.assertTrue(repeat_res["no_policy_denials"].value)
        self.assertIn("repeated identical failing tool call", repeat_res["no_tool_error_loops"].reason)

    def test_required_api_key_and_judge_model_precedence(self) -> None:
        with self.assertRaises(eval_mod.JudgeConfigError):
            eval_mod.require_openrouter_api_key({})
        with self.assertRaises(eval_mod.JudgeConfigError):
            eval_mod.require_openrouter_api_key({"OPENROUTER_API_KEY": "   "})
        self.assertEqual(
            eval_mod.require_openrouter_api_key({"OPENROUTER_API_KEY": "sk-or-test"}),
            "sk-or-test",
        )

        # Unset or blank CLI and env fall back to DEFAULT_JUDGE_MODEL.
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(eval_mod.resolve_judge_model(), eval_mod.DEFAULT_JUDGE_MODEL)
        with mock.patch.dict(os.environ, {"EVAL_JUDGE_MODEL": "   "}, clear=True):
            self.assertEqual(eval_mod.resolve_judge_model("  "), eval_mod.DEFAULT_JUDGE_MODEL)

        # EVAL_JUDGE_MODEL overrides DEFAULT_JUDGE_MODEL and normalizes openrouter/.
        with mock.patch.dict(
            os.environ,
            {"EVAL_JUDGE_MODEL": "openrouter/google/gemini-2.5-pro"},
            clear=True,
        ):
            self.assertEqual(
                eval_mod.resolve_judge_model(),
                "openrouter:google/gemini-2.5-pro",
            )
            # Explicit --judge-model overrides EVAL_JUDGE_MODEL (same-family allowed).
            self.assertEqual(
                eval_mod.resolve_judge_model("openrouter/anthropic/claude-opus-4.6"),
                "openrouter:anthropic/claude-opus-4.6",
            )

        # CLI fails fast when OPENROUTER_API_KEY is missing, and accepts same-family --judge-model.
        with tempfile.TemporaryDirectory() as tmp:
            art_dir = Path(tmp)
            (art_dir / "review.json").write_text(
                _make_valid_review_output(findings=[]).model_dump_json(),
                encoding="utf-8",
            )
            (art_dir / "run-meta.json").write_text(
                _make_run_meta().model_dump_json(),
                encoding="utf-8",
            )
            (art_dir / "run-context.json").write_text(
                _make_run_context(
                    model="openrouter/anthropic/claude-sonnet-4.6"
                ).model_dump_json(),
                encoding="utf-8",
            )

            with (
                mock.patch.dict(os.environ, {}, clear=True),
                self.assertLogs("evaluate_review", level="ERROR") as missing_logs,
            ):
                self.assertEqual(eval_mod.main(["--artifact-dir", str(art_dir)]), 1)
            self.assertTrue(
                any("OPENROUTER_API_KEY" in msg for msg in missing_logs.output)
            )

            stdout_buf = io.StringIO()
            with (
                mock.patch.dict(
                    os.environ, {"OPENROUTER_API_KEY": "sk-or-test"}, clear=True
                ),
                contextlib.redirect_stdout(stdout_buf),
            ):
                self.assertEqual(
                    eval_mod.main(
                        [
                            "--artifact-dir",
                            str(art_dir),
                            "--judge-model",
                            "openrouter/anthropic/claude-opus-4.6",
                        ]
                    ),
                    0,
                )
            status = json.loads(stdout_buf.getvalue())
            self.assertEqual(status["judge_model"], "openrouter:anthropic/claude-opus-4.6")

    def test_finding_quality_evaluator_short_circuits_skips_zero_and_judges_adversarially(
        self,
    ) -> None:
        call_prompts: list[str] = []

        def _adversarial_double(
            messages: list[ModelMessage], info: AgentInfo
        ) -> ModelResponse:
            prompt_text = str(messages)
            call_prompts.append(prompt_text)
            tool_name = info.output_tools[0].name

            if "Real crash" in prompt_text:
                payload = {
                    "disproof_attempt": "Checked lines 1-5; no None guard precedes `.split()`.",
                    "survives_disproof": "pass",
                    "disproof_reason": "No upstream guard exists in file window.",
                    "is_material_defect": "pass",
                    "materiality_reason": "Concrete AttributeError risk.",
                    "severity_calibration": "calibrated",
                    "severity_reason": "Runtime crash warrants BLOCKING.",
                }
            elif "Already guarded" in prompt_text:
                payload = {
                    "disproof_attempt": "Line 1 explicitly validates `if token is None: return`.",
                    "survives_disproof": "fail",
                    "disproof_reason": "Falsified by upstream guard at line 1.",
                    "is_material_defect": "pass",
                    "materiality_reason": "Null dereference would be material if real.",
                    "severity_calibration": "unknown",
                    "severity_reason": "Claim is already disproved by upstream guard.",
                }
            else:
                payload = {
                    "disproof_attempt": "Variable naming works identically at runtime.",
                    "survives_disproof": "pass",
                    "disproof_reason": "Code indeed uses `val`, though harmless.",
                    "is_material_defect": "fail",
                    "materiality_reason": "Purely subjective naming nitpick.",
                    "severity_calibration": "over_severed",
                    "severity_reason": "Nitpick does not merit IMPORTANT.",
                }

            return ModelResponse(
                parts=[ToolCallPart(tool_name=tool_name, args=payload)]
            )

        judge_double = FunctionModel(_adversarial_double)

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            app_py = repo_dir / "src/app.py"
            app_py.parent.mkdir(parents=True)
            app_py.write_text(
                "if token is None:\n    return\nx = raw.split()\nval = 1\n",
                encoding="utf-8",
            )

            # 1. Zero-finding clean review skips CommentDataset completely (0 LLM calls).
            clean_output = _make_valid_review_output(findings=[])
            clean_artifact = eval_mod.normalize_review_artifact(
                run_meta=_make_run_meta(),
                run_context=_make_run_context(),
                review_output=clean_output,
                repo_dir=repo_dir,
                pr_diff="",
                changed_files=["src/app.py"],
            )
            run_rep_zero, comment_rep_zero = eval_mod.evaluate_review_artifact(
                artifact=clean_artifact,
                judge_model=judge_double,
                judge_model_label="openrouter:google/gemini-2.5-pro",
            )
            self.assertEqual(len(run_rep_zero.cases), 1)
            self.assertIsNone(comment_rep_zero)
            self.assertEqual(len(call_prompts), 0)

            # 2. Four findings: 1 ungrounded (missing file -> short-circuits) + 3 grounded -> exactly 3 LLM calls.
            multi_output = _make_valid_review_output(
                findings=[
                    ReviewFindingItem(
                        severity=FindingSeverity.BLOCKING,
                        file_path="src/missing.py",
                        line_start=9,
                        title="Hallucinated file",
                        what="Invented module.",
                        why="None.",
                        fix=FindingFix(instruction="None."),
                    ),
                    ReviewFindingItem(
                        severity=FindingSeverity.BLOCKING,
                        file_path="src/app.py",
                        line_start=3,
                        title="Real crash",
                        what="`raw` can be None.",
                        why="Raises AttributeError.",
                        fix=FindingFix(instruction="Guard `if raw is None:`."),
                    ),
                    ReviewFindingItem(
                        severity=FindingSeverity.IMPORTANT,
                        file_path="src/app.py",
                        line_start=2,
                        title="Already guarded",
                        what="Claims `token` is unchecked.",
                        why="Crash risk.",
                        fix=FindingFix(instruction="Check `token`."),
                    ),
                    ReviewFindingItem(
                        severity=FindingSeverity.SUGGESTION,
                        file_path="src/app.py",
                        line_start=4,
                        title="Rename variable",
                        what="`val` is terse.",
                        why="Style preference.",
                        fix=FindingFix(instruction="Rename to `value`."),
                    ),
                ]
            )
            artifact = eval_mod.normalize_review_artifact(
                run_meta=_make_run_meta(),
                run_context=_make_run_context(),
                review_output=multi_output,
                repo_dir=repo_dir,
                pr_diff="diff --git a/src/app.py b/src/app.py\n+x = raw.split()\n",
                changed_files=["src/app.py"],
            )
            run_rep, comment_rep = eval_mod.evaluate_review_artifact(
                artifact=artifact,
                judge_model=judge_double,
                judge_model_label="openrouter:google/gemini-2.5-pro",
            )
            self.assertEqual(len(run_rep.cases), 1)
            assert comment_rep is not None
            self.assertEqual(len(comment_rep.cases), 4)
            # Short-circuiting prevented calling the LLM on finding #1.
            self.assertEqual(len(call_prompts), 3)

            by_name = {case.name: case for case in comment_rep.cases}
            ungrounded_case = by_name["blocking-1:src/missing.py:9"]
            self.assertFalse(ungrounded_case.assertions["target_exists"].value)
            self.assertEqual(ungrounded_case.labels, {})
            self.assertEqual(ungrounded_case.scores, {})
            self.assertNotIn("is_actionable_defect", ungrounded_case.assertions)
            self.assertNotIn("survives_disproof", ungrounded_case.assertions)

            valid_case = by_name["blocking-2:src/app.py:3"]
            self.assertTrue(valid_case.assertions["target_exists"].value)
            self.assertEqual(valid_case.labels["survives_disproof"].value, "pass")
            self.assertEqual(valid_case.labels["is_material_defect"].value, "pass")
            self.assertEqual(
                valid_case.labels["severity_calibration"].value, "calibrated"
            )
            self.assertIn("no None guard", valid_case.attributes["disproof_attempt"])

            disproved_case = by_name["important-1:src/app.py:2"]
            self.assertTrue(disproved_case.assertions["target_exists"].value)
            self.assertEqual(disproved_case.labels["survives_disproof"].value, "fail")
            self.assertEqual(disproved_case.labels["is_material_defect"].value, "pass")
            self.assertEqual(
                disproved_case.labels["severity_calibration"].value, "unknown"
            )

            nitpick_case = by_name["suggestion-1:src/app.py:4"]
            self.assertTrue(nitpick_case.assertions["target_exists"].value)
            self.assertEqual(nitpick_case.labels["survives_disproof"].value, "pass")
            self.assertEqual(nitpick_case.labels["is_material_defect"].value, "fail")
            self.assertEqual(
                nitpick_case.labels["severity_calibration"].value, "over_severed"
            )

    def test_direct_report_serialization_without_summary_metrics(
        self,
    ) -> None:
        def _two_finding_judge(
            messages: list[ModelMessage], info: AgentInfo
        ) -> ModelResponse:
            prompt_text = str(messages)
            tool_name = info.output_tools[0].name
            if "Valid bug" in prompt_text:
                args = {
                    "disproof_attempt": "No guard found in lines 1-4.",
                    "survives_disproof": "pass",
                    "disproof_reason": "Holds against file window.",
                    "is_material_defect": "pass",
                    "materiality_reason": "Concrete crash.",
                    "severity_calibration": "calibrated",
                    "severity_reason": "BLOCKING fits runtime crash.",
                }
            else:
                args = {
                    "disproof_attempt": "Line 1 already guards `x`.",
                    "survives_disproof": "fail",
                    "disproof_reason": "Disproved at line 1.",
                    "is_material_defect": "pass",
                    "materiality_reason": "Claims missing check.",
                    "severity_calibration": "under_severed",
                    "severity_reason": "Would be higher if unguarded.",
                }
            return ModelResponse(parts=[ToolCallPart(tool_name=tool_name, args=args)])

        judge_double = FunctionModel(_two_finding_judge)

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            app_py = repo_dir / "src/app.py"
            app_py.parent.mkdir(parents=True)
            app_py.write_text("if x is None:\n    return\ny.boom()\n", encoding="utf-8")

            # 1. Multi-finding run (1 verified actionable, 1 disproved -> 0.5 / 0.5 / 0.0)
            two_findings_output = _make_valid_review_output(
                findings=[
                    ReviewFindingItem(
                        severity=FindingSeverity.BLOCKING,
                        file_path="src/app.py",
                        line_start=3,
                        title="Valid bug",
                        what="`y` unguarded.",
                        why="Crashes.",
                        fix=FindingFix(instruction="Guard `y`."),
                    ),
                    ReviewFindingItem(
                        severity=FindingSeverity.IMPORTANT,
                        file_path="src/app.py",
                        line_start=2,
                        title="False alarm",
                        what="Claims `x` unguarded.",
                        why="Crash.",
                        fix=FindingFix(instruction="Guard `x`."),
                    ),
                ]
            )
            meta = _make_run_meta(
                session_id="ses_multi",
                tool_calls=[
                    {"tool": "skill", "status": "completed", "target": "code-review"},
                    {
                        "tool": "read",
                        "status": "completed",
                        "target": "/opt/skills/code-review/assets/review-schema.json",
                    },
                    {
                        "tool": "read",
                        "status": "completed",
                        "target": "/opt/skills/code-review/references/python.md",
                    },
                ],
            )
            ctx = _make_run_context(
                target_repo="canonical/demo",
                pr_number=42,
                base_sha="base123",
                head_sha="head456",
                model="openrouter/deepseek/deepseek-v4-flash",
            )
            artifact = eval_mod.normalize_review_artifact(
                run_meta=meta,
                run_context=ctx,
                review_output=two_findings_output,
                repo_dir=repo_dir,
                pr_diff="diff --git a/src/app.py b/src/app.py\n+y.boom()\n",
                changed_files=["src/app.py"],
            )
            run_rep, comment_rep = eval_mod.evaluate_review_artifact(
                artifact=artifact,
                judge_model=judge_double,
                judge_model_label=eval_mod.DEFAULT_JUDGE_MODEL,
            )
            report = eval_mod.serialize_evaluation_report(
                artifact=artifact,
                run_report=run_rep,
                comment_report=comment_rep,
                judge_model_label=eval_mod.DEFAULT_JUDGE_MODEL,
            )
            payload = report.model_dump(mode="json")

            self.assertNotIn("schema_version", payload)
            self.assertNotIn("summary_metrics", payload)
            self.assertEqual(report.correlation.target_repo, "canonical/demo")
            self.assertEqual(report.correlation.pr_number, 42)
            self.assertEqual(report.correlation.base_sha, "base123")
            self.assertEqual(report.correlation.head_sha, "head456")
            self.assertEqual(
                report.run_evaluation.scores["progressive_disclosure_f1"].value, 1.0
            )
            self.assertNotIn("schema_read", payload["run_evaluation"]["assertions"])
            self.assertTrue(
                report.run_evaluation.assertions["review_schema_valid"].value
            )
            self.assertEqual(len(report.finding_evaluations), 2)
            self.assertNotIn("verified_actionable", payload["finding_evaluations"][0])
            self.assertEqual(
                report.finding_evaluations[0].scores["survives_disproof"].value, "pass"
            )
            self.assertEqual(
                report.finding_evaluations[0].scores["severity_calibration"].value,
                "calibrated",
            )
            self.assertEqual(
                report.finding_evaluations[1].scores["survives_disproof"].value, "fail"
            )
            self.assertEqual(
                report.finding_evaluations[1].scores["severity_calibration"].value,
                "under_severed",
            )

            # 2. Zero-finding clean run -> empty finding_evaluations, no summary_metrics.
            zero_art = eval_mod.normalize_review_artifact(
                run_meta=meta,
                run_context=ctx,
                review_output=_make_valid_review_output(findings=[]),
                repo_dir=repo_dir,
                pr_diff="",
                changed_files=["src/app.py"],
            )
            z_run_rep, z_comment_rep = eval_mod.evaluate_review_artifact(
                artifact=zero_art,
                judge_model=judge_double,
                judge_model_label=eval_mod.DEFAULT_JUDGE_MODEL,
            )
            zero_report = eval_mod.serialize_evaluation_report(
                artifact=zero_art,
                run_report=z_run_rep,
                comment_report=z_comment_rep,
                judge_model_label=eval_mod.DEFAULT_JUDGE_MODEL,
            )
            zero_payload = zero_report.model_dump(mode="json")
            self.assertNotIn("summary_metrics", zero_payload)
            self.assertEqual(
                zero_report.run_evaluation.scores["progressive_disclosure_f1"].value,
                1.0,
            )
            self.assertEqual(zero_report.finding_evaluations, [])

    def test_end_to_end_extract_to_evaluate_with_and_without_context(self) -> None:
        def _e2e_judge(
            _messages: list[ModelMessage], info: AgentInfo
        ) -> ModelResponse:
            tool_name = info.output_tools[0].name
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name=tool_name,
                        args={
                            "disproof_attempt": "Checked src/app.py; access is unguarded.",
                            "survives_disproof": "pass",
                            "disproof_reason": "Survives falsification.",
                            "is_material_defect": "pass",
                            "materiality_reason": "Valid runtime crash.",
                            "severity_calibration": "calibrated",
                            "severity_reason": "Runtime crash warrants BLOCKING.",
                        },
                    )
                ]
            )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_dir = tmp_path / "repo"
            (repo_dir / "src").mkdir(parents=True)
            (repo_dir / "src/app.py").write_text("x = 1\ny = x.bad()\n", encoding="utf-8")
            diff_file = tmp_path / "pr.diff"
            diff_file.write_text(
                "diff --git a/src/app.py b/src/app.py\n+y = x.bad()\n",
                encoding="utf-8",
            )
            changed_file = tmp_path / "changed.txt"
            changed_file.write_text("src/app.py\n", encoding="utf-8")

            trace_file = tmp_path / "trace.jsonl"
            art_dir = tmp_path / "artifacts"
            art_dir.mkdir()
            report_out = tmp_path / "eval-report.json"

            raw_review = f"```json\n{_make_valid_review_output().model_dump_json()}\n```"
            events = [
                {
                    "type": "step_start",
                    "sessionID": "ses_e2e",
                    "part": {"messageID": "m1"},
                },
                {
                    "type": "tool_use",
                    "sessionID": "ses_e2e",
                    "part": {
                        "tool": "skill",
                        "state": {
                            "status": "completed",
                            "input": {"name": "code-review"},
                            "time": {"start": 10, "end": 20},
                        },
                    },
                },
                {
                    "type": "tool_use",
                    "sessionID": "ses_e2e",
                    "part": {
                        "tool": "read",
                        "state": {
                            "status": "completed",
                            "input": {
                                "filePath": "/opt/skills/code-review/assets/review-schema.json"
                            },
                            "time": {"start": 20, "end": 30},
                        },
                    },
                },
                {
                    "type": "tool_use",
                    "sessionID": "ses_e2e",
                    "part": {
                        "tool": "read",
                        "state": {
                            "status": "completed",
                            "input": {
                                "filePath": "/opt/skills/code-review/references/python.md"
                            },
                            "time": {"start": 30, "end": 40},
                        },
                    },
                },
                {
                    "type": "tool_use",
                    "sessionID": "ses_e2e",
                    "part": {
                        "tool": "shell",
                        "state": {
                            "status": "error",
                            "input": {"command": "git status"},
                            "error": "Permission denied by policy",
                            "time": {"start": 40, "end": 45},
                        },
                    },
                },
                {
                    "type": "text",
                    "sessionID": "ses_e2e",
                    "part": {"messageID": "m2", "text": raw_review},
                },
            ]
            trace_file.write_text(
                "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8"
            )

            with contextlib.redirect_stdout(io.StringIO()):
                rc_ext = extract_mod.main(
                    [
                        "--trace",
                        str(trace_file),
                        "--review-out",
                        str(art_dir / "review.json"),
                        "--meta-out",
                        str(art_dir / "run-meta.json"),
                    ]
                )
            self.assertEqual(rc_ext, 0)

            env_with_key = {"OPENROUTER_API_KEY": "sk-or-test"}
            # Works cleanly without run-context.json (local replay case).
            with (
                mock.patch.dict(os.environ, env_with_key, clear=True),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc_no_ctx = eval_mod.main(
                    [
                        "--artifact-dir",
                        str(art_dir),
                        "--repo-dir",
                        str(repo_dir),
                        "--diff-file",
                        str(diff_file),
                        "--changed-files",
                        str(changed_file),
                        "--report-out",
                        str(report_out),
                    ],
                    judge_override=FunctionModel(_e2e_judge),
                )
            self.assertEqual(rc_no_ctx, 0)
            no_ctx_payload = json.loads(report_out.read_text(encoding="utf-8"))
            self.assertEqual(no_ctx_payload["correlation"]["case_id"], "ses_e2e")
            self.assertEqual(
                no_ctx_payload["run_evaluation"]["attributes"]["agent_name"],
                "unknown",
            )

            # Enriches correlation and summary when run-context.json is present.
            (art_dir / "run-context.json").write_text(
                _make_run_context(
                    target_repo="wood-push-melon/demo",
                    pr_number=7,
                    model="openrouter/anthropic/claude-sonnet-4.6",
                    agent_name="opencode",
                    agent_version="2.1.0",
                ).model_dump_json(indent=2),
                encoding="utf-8",
            )
            stdout_buf = io.StringIO()
            with (
                mock.patch.dict(os.environ, env_with_key, clear=True),
                contextlib.redirect_stdout(stdout_buf),
            ):
                rc_eval = eval_mod.main(
                    [
                        "--artifact-dir",
                        str(art_dir),
                        "--repo-dir",
                        str(repo_dir),
                        "--diff-file",
                        str(diff_file),
                        "--changed-files",
                        str(changed_file),
                        "--report-out",
                        str(report_out),
                    ],
                    judge_override=FunctionModel(_e2e_judge),
                )

            self.assertEqual(rc_eval, 0)
            payload = json.loads(report_out.read_text(encoding="utf-8"))
            self.assertNotIn("schema_version", payload)
            self.assertNotIn("summary_metrics", payload)
            validated = eval_mod.EvalReport.model_validate(payload)
            self.assertEqual(validated.correlation.case_id, "wood-push-melon/demo#7")
            # Same-family review and judge models are allowed; defaults to DEFAULT_JUDGE_MODEL.
            self.assertEqual(validated.judge_model, eval_mod.DEFAULT_JUDGE_MODEL)
            self.assertEqual(
                validated.run_evaluation.scores["progressive_disclosure_f1"].value,
                1.0,
            )
            self.assertNotIn("schema_read", validated.run_evaluation.assertions)
            self.assertTrue(
                validated.run_evaluation.assertions["review_schema_valid"].value
            )
            self.assertFalse(
                validated.run_evaluation.assertions["no_policy_denials"].value
            )
            self.assertTrue(
                validated.run_evaluation.assertions["no_tool_error_loops"].value
            )
            status_line = json.loads(stdout_buf.getvalue())
            self.assertNotIn("schema_version", status_line)
            self.assertNotIn("summary_metrics", status_line)
            self.assertNotIn("verdict_counts", status_line)
            self.assertEqual(status_line["finding_count"], 1)

            # Invalid review.json fails review_schema_valid while still running RunDataset.
            (art_dir / "review.json").write_text("{broken json", encoding="utf-8")
            with (
                mock.patch.dict(os.environ, env_with_key, clear=True),
                contextlib.redirect_stdout(io.StringIO()),
                self.assertLogs("evaluate_review", level="WARNING"),
            ):
                rc_fallback = eval_mod.main(
                    [
                        "--artifact-dir",
                        str(art_dir),
                        "--repo-dir",
                        str(repo_dir),
                        "--diff-file",
                        str(diff_file),
                        "--changed-files",
                        str(changed_file),
                        "--report-out",
                        str(report_out),
                    ],
                    judge_override=FunctionModel(_e2e_judge),
                )
            self.assertEqual(rc_fallback, 0)
            fb_payload = json.loads(report_out.read_text(encoding="utf-8"))
            self.assertEqual(fb_payload["verdict"], "UNKNOWN")
            self.assertEqual(fb_payload["finding_evaluations"], [])
            self.assertFalse(
                fb_payload["run_evaluation"]["assertions"]["review_schema_valid"][
                    "value"
                ]
            )
            self.assertEqual(
                fb_payload["run_evaluation"]["scores"]["progressive_disclosure_f1"][
                    "value"
                ],
                1.0,
            )
            self.assertNotIn("summary_metrics", fb_payload)

            # Empty and missing review.json both fail review_schema_valid.
            for setup_action, expected_prefix in (
                (lambda p: p.write_text("  \n", encoding="utf-8"), "Empty review.json"),
                (lambda p: p.unlink(), "Missing review.json"),
            ):
                setup_action(art_dir / "review.json")
                with (
                    mock.patch.dict(os.environ, env_with_key, clear=True),
                    contextlib.redirect_stdout(io.StringIO()),
                    self.assertLogs("evaluate_review", level="WARNING"),
                ):
                    rc_bad = eval_mod.main(
                        [
                            "--artifact-dir",
                            str(art_dir),
                            "--report-out",
                            str(report_out),
                        ],
                        judge_override=FunctionModel(_e2e_judge),
                    )
                self.assertEqual(rc_bad, 0)
                bad_payload = json.loads(report_out.read_text(encoding="utf-8"))
                schema_assertion = bad_payload["run_evaluation"]["assertions"][
                    "review_schema_valid"
                ]
                self.assertFalse(schema_assertion["value"])
                self.assertTrue(schema_assertion["reason"].startswith(expected_prefix))

    def test_cli_rejects_invalid_run_meta_or_context_schema(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test"}, clear=True),
        ):
            art_dir = Path(tmp) / "artifacts"
            art_dir.mkdir()
            (art_dir / "review.json").write_text(
                _make_valid_review_output().model_dump_json(), encoding="utf-8"
            )
            (art_dir / "run-meta.json").write_text(
                json.dumps({"unexpected": True}),
                encoding="utf-8",
            )
            with self.assertLogs("evaluate_review", level="ERROR"):
                rc = eval_mod.main(["--artifact-dir", str(art_dir)])
            self.assertEqual(rc, 1)

            (art_dir / "run-meta.json").write_text(
                _make_run_meta().model_dump_json(),
                encoding="utf-8",
            )
            (art_dir / "run-context.json").write_text(
                json.dumps({"pr_number": 0}),
                encoding="utf-8",
            )
            with self.assertLogs("evaluate_review", level="ERROR"):
                rc_ctx = eval_mod.main(["--artifact-dir", str(art_dir)])
            self.assertEqual(rc_ctx, 1)


if __name__ == "__main__":
    unittest.main()
