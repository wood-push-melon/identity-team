#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "markdown-it-py>=3.0.0,<5",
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
    FindingSeverity,
    FindingVerdict,
    ReviewArtifact,
    ReviewFinding,
    RunContext,
    RunMeta,
    SummaryMetrics,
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


def _make_valid_review(
    *,
    verdict: str = "REQUEST_CHANGES",
    blocking: int = 1,
    important: int = 0,
    suggestion: int = 0,
    findings_body: str = (
        "#### 🔴 BLOCKING\n\n"
        "1. **`src/app.py:2` — Missing guard**\n"
        "   - **What:** Unchecked access.\n"
        "   - **Why:** Crashes at runtime.\n"
        "   - **Fix:** Guard before use.\n"
    ),
    marker_prefix: str = "<!-- OPENCODE_CODE_REVIEW -->\n",
) -> str:
    return (
        f"{marker_prefix}"
        "## 🤖 Automated Code Review\n\n"
        f"**Verdict:** `{verdict}` · **Stacks:** `Python`\n\n"
        "### Summary\n\nConcise review summary.\n\n"
        "### Findings Summary\n\n"
        "| Severity | Count |\n"
        "| --- | --- |\n"
        f"| 🔴 BLOCKING | `{blocking}` |\n"
        f"| 🟠 IMPORTANT | `{important}` |\n"
        f"| 🟡 SUGGESTION | `{suggestion}` |\n\n"
        "### Findings\n\n"
        f"{findings_body}\n"
        "<details>\n"
        "<summary>Review Scope & Checklist</summary>\n\n"
        "- **Base → Head:** `main` → `abc1234`\n"
        "- **Files Reviewed:** `1` changed (`0` vendored/generated skipped)\n"
        "- **Checklists Applied:** `references/python.md`\n\n"
        "</details>\n"
    )


def _make_run_eval_ctx(
    *,
    output: str = "",
    run_meta: RunMeta | None = None,
    run_context: RunContext | None = None,
    changed_files: list[str] | None = None,
    has_charmcraft_yaml: bool = False,
    skill_loaded: bool | None = None,
    references_read: list[str] | None = None,
    denied_tool_calls: list[str] | None = None,
) -> EvaluatorContext:
    meta = run_meta if run_meta is not None else _make_run_meta()
    context = run_context if run_context is not None else _make_run_context()
    parsed = eval_mod.parse_review_markdown(output) if output else None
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
            verdict=parsed.verdict if parsed else "UNKNOWN",
            summary_counts=parsed.summary_counts if parsed else {},
            findings=parsed.findings if parsed else [],
            empty_severity_headings=(
                sorted(parsed.empty_severity_headings) if parsed else []
            ),
            has_no_issues_statement=(
                parsed.has_no_issues_statement if parsed else False
            ),
            template_parseable=parsed.template_parseable if parsed else False,
            template_parse_error=parsed.parse_error if parsed else "Empty review.",
        ),
        expected_output=None,
        output=output,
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
                is_actionable_defect=True,
                actionable_reason="Valid.",
                survives_disproof=True,
                disproof_reason="Holds.",
                unexpected_field=True,  # type: ignore[call-arg]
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
            review_markdown="<!-- OPENCODE_CODE_REVIEW -->",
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
                review_markdown="raw",
                findings=[single_line],
                evidence={"orphan-id": FindingEvidence()},
            )

        metrics = SummaryMetrics(verified_actionable_rate=None, progressive_disclosure_f1=1.0)
        self.assertIsNone(metrics.verified_actionable_rate)
        with self.assertRaises(ValidationError):
            SummaryMetrics(verified_actionable_rate=1.5)

    def test_markdown_ast_extraction_handles_fences_clean_reviews_and_malformed_inputs(
        self,
    ) -> None:
        complex_findings = (
            "#### 🔴 BLOCKING\n\n"
            "1. **`src/charm.py:42-46` — Unguarded secret read**\n"
            "   - **What:** Reads `secret['token']` without checking presence.\n"
            "   - **Why:** Raises `KeyError` during relation-changed hook.\n"
            "   - **Fix:**\n\n"
            "     ```python\n"
            "     # #### 🔴 BLOCKING fake heading inside fence\n"
            "     # 1. Numbered comment inside fence\n"
            "     1. token = secret.get('token')\n"
            "     if token is None:\n"
            "         return\n"
            "     ```\n\n"
            "2. **src/charm.py:80 - Missing timeout**\n"
            "  - **What:** `requests.get(url)` omits timeout.\n"
            "  - **Why:** Hangs unit indefinitely.\n"
            "  - **Fix:** Pass `timeout=10`.\n\n"
            "#### 🟡 SUGGESTION\n\n"
            "1. **Unanchored style observation**\n"
            "   - **What:** Helper could be private.\n"
            "   - **Why:** Reduces public surface.\n"
            "   - **Fix:** Prefix with `_`.\n"
        )
        review_md = _make_valid_review(
            verdict="REQUEST_CHANGES",
            blocking=2,
            important=0,
            suggestion=1,
            findings_body=complex_findings,
        )
        parsed = eval_mod.parse_review_markdown(review_md)
        self.assertTrue(parsed.template_parseable)
        self.assertEqual(len(parsed.findings), 3)

        first, second, third = parsed.findings
        self.assertEqual(first.severity, FindingSeverity.BLOCKING)
        self.assertEqual(first.file_path, "src/charm.py")
        self.assertEqual(first.line_start, 42)
        self.assertEqual(first.line_end, 46)
        self.assertEqual(first.title, "Unguarded secret read")
        self.assertIn("KeyError", first.why)
        self.assertIn("```python", first.fix)
        self.assertIn("1. token = secret.get('token')", first.fix)

        self.assertEqual(second.file_path, "src/charm.py")
        self.assertEqual(second.line_start, 80)
        self.assertEqual(second.line_end, 80)
        self.assertEqual(second.what, "`requests.get(url)` omits timeout.")
        self.assertEqual(second.fix, "Pass `timeout=10`.")

        self.assertEqual(third.severity, FindingSeverity.SUGGESTION)
        self.assertIsNone(third.file_path)
        self.assertIsNone(third.line_start)
        self.assertEqual(third.title, "Unanchored style observation")

        clean_review = _make_valid_review(
            verdict="APPROVE",
            blocking=0,
            important=0,
            suggestion=0,
            findings_body="No issues found.\n",
        )
        clean_parsed = eval_mod.parse_review_markdown(clean_review)
        self.assertTrue(clean_parsed.template_parseable)
        self.assertTrue(clean_parsed.has_no_issues_statement)
        self.assertEqual(clean_parsed.findings, [])

        for malformed in (
            "## Random text without required sections\n",
            _make_valid_review(findings_body="1. **`src/app.py:1` — No severity heading**\n"),
            _make_valid_review(findings_body="#### 🔵 UNKNOWN\n\n1. **`a.py:1` — Bad**\n"),
            _make_valid_review(
                findings_body="No issues found.\n\n#### 🔴 BLOCKING\n\n1. **`a.py:1` — Mixed**\n"
            ),
        ):
            bad_parsed = eval_mod.parse_review_markdown(malformed)
            self.assertFalse(bad_parsed.template_parseable)
            self.assertEqual(bad_parsed.findings, [])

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
        long_template = (
            "/opt/skills/" + "nested/" * 30 + "code-review/assets/review-template.md"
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
                    "target": long_template,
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

        # 1. Exact stack match -> F1 = 1.0
        exact = evaluator.evaluate(
            _make_run_eval_ctx(
                run_meta=meta_loaded,
                changed_files=["charmcraft.yaml", "src/charm.py"],
                has_charmcraft_yaml=True,
            )
        )
        self.assertTrue(exact["skill_loaded"].value)
        self.assertTrue(exact["template_read"].value)
        self.assertTrue(exact["expected_refs_loaded"].value)
        self.assertTrue(exact["no_irrelevant_refs"].value)
        self.assertEqual(exact["progressive_disclosure_f1"].value, 1.0)

        # 2. Partial load (expected juju-charm + python, only read python) -> F1 = 0.6667
        partial = evaluator.evaluate(
            _make_run_eval_ctx(
                skill_loaded=True,
                references_read=[long_template, "/opt/skills/references/python.md"],
                changed_files=["charmcraft.yaml", "src/charm.py"],
                has_charmcraft_yaml=True,
            )
        )
        self.assertFalse(partial["expected_refs_loaded"].value)
        self.assertTrue(partial["no_irrelevant_refs"].value)
        self.assertEqual(partial["progressive_disclosure_f1"].value, 0.6667)

        # 3. Extra irrelevant load (expected python only, read all 4) -> F1 = 0.4
        overloaded = evaluator.evaluate(
            _make_run_eval_ctx(
                skill_loaded=False,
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
        self.assertFalse(overloaded["template_read"].value)
        self.assertTrue(overloaded["expected_refs_loaded"].value)
        self.assertFalse(overloaded["no_irrelevant_refs"].value)
        self.assertEqual(overloaded["progressive_disclosure_f1"].value, 0.4)

        # 4. Zero-reference cross-cutting change -> F1 = 1.0
        zero_ref = evaluator.evaluate(
            _make_run_eval_ctx(
                skill_loaded=True,
                references_read=[long_template],
                changed_files=["docs/architecture.md", "Makefile"],
                has_charmcraft_yaml=False,
            )
        )
        self.assertTrue(zero_ref["expected_refs_loaded"].value)
        self.assertTrue(zero_ref["no_irrelevant_refs"].value)
        self.assertEqual(zero_ref["progressive_disclosure_f1"].value, 1.0)

    def test_template_contract_evaluator_verifies_ast_counts_verdict_and_preamble(
        self,
    ) -> None:
        evaluator = eval_mod.TemplateContractEvaluator()

        valid_res = evaluator.evaluate(_make_run_eval_ctx(output=_make_valid_review()))
        for name in (
            "single_review_marker",
            "no_leaked_preamble",
            "template_parseable",
            "verdict_matches_severity",
            "counts_match_findings",
        ):
            self.assertTrue(valid_res[name].value, msg=name)

        # Table reports 0 blocking + APPROVE, while 1 BLOCKING finding is extracted.
        mismatch_md = _make_valid_review(verdict="APPROVE", blocking=0)
        mismatch_res = evaluator.evaluate(_make_run_eval_ctx(output=mismatch_md))
        self.assertTrue(mismatch_res["template_parseable"].value)
        self.assertFalse(mismatch_res["verdict_matches_severity"].value)
        self.assertFalse(mismatch_res["counts_match_findings"].value)
        self.assertIn("summary_table=0, extracted=1", mismatch_res["counts_match_findings"].reason)

        # Leaked preamble + duplicate marker + empty severity heading.
        empty_heading_md = (
            "Let me summarize:\n\n"
            "<!-- OPENCODE_CODE_REVIEW -->\n"
            + _make_valid_review(
                verdict="APPROVE",
                blocking=0,
                findings_body="#### 🔴 BLOCKING\n\nNo issues found.\n",
            )
        )
        empty_res = evaluator.evaluate(_make_run_eval_ctx(output=empty_heading_md))
        self.assertFalse(empty_res["single_review_marker"].value)
        self.assertFalse(empty_res["no_leaked_preamble"].value)
        self.assertTrue(empty_res["template_parseable"].value)
        self.assertFalse(empty_res["counts_match_findings"].value)

        malformed_res = evaluator.evaluate(_make_run_eval_ctx(output="## Broken output\n"))
        self.assertFalse(malformed_res["template_parseable"].value)
        self.assertFalse(malformed_res["verdict_matches_severity"].value)
        self.assertFalse(malformed_res["counts_match_findings"].value)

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
        ctx = _make_run_eval_ctx(output=_make_valid_review(), run_meta=healthy_meta)
        healthy_res = evaluator.evaluate(ctx)
        self.assertTrue(healthy_res["clean_exit"].value)
        self.assertTrue(healthy_res["no_tool_error_loops"].value)
        self.assertEqual(ctx.metrics["step_count"], 6)
        self.assertEqual(ctx.metrics["tool_call_count"], 3)
        self.assertEqual(ctx.metrics["tool_error_count"], 1)
        self.assertEqual(ctx.metrics["total_tokens"], 750)
        self.assertEqual(ctx.metrics["tool_duration_ms"], 40)

        # Sandbox policy denial fails no_tool_error_loops.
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
        self.assertFalse(denial_res["no_tool_error_loops"].value)
        self.assertIn("policy denial", denial_res["no_tool_error_loops"].reason)

        # 3 consecutive errors fail no_tool_error_loops.
        streak_meta = _make_run_meta(
            tool_calls=[
                {"tool": "read", "status": "error", "target": "a.py", "error": "ENOENT"},
                {"tool": "read", "status": "error", "target": "b.py", "error": "ENOENT"},
                {"tool": "grep", "status": "error", "args_summary": "x", "error": "bad regex"},
            ]
        )
        streak_res = evaluator.evaluate(_make_run_eval_ctx(run_meta=streak_meta))
        self.assertFalse(streak_res["no_tool_error_loops"].value)
        self.assertIn("3 consecutive failing tool calls", streak_res["no_tool_error_loops"].reason)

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
        self.assertIn("repeated identical failing tool call", repeat_res["no_tool_error_loops"].reason)

    def test_required_api_key_and_cross_family_judge_routing(self) -> None:
        with self.assertRaises(eval_mod.JudgeConfigError):
            eval_mod.require_openrouter_api_key({})
        with self.assertRaises(eval_mod.JudgeConfigError):
            eval_mod.require_openrouter_api_key({"OPENROUTER_API_KEY": "   "})
        self.assertEqual(
            eval_mod.require_openrouter_api_key({"OPENROUTER_API_KEY": "sk-or-test"}),
            "sk-or-test",
        )

        # Distinct family uses configured default judge.
        selected_default = eval_mod.resolve_judge_model(
            review_model="openrouter/deepseek/deepseek-v4-flash",
            env={},
        )
        self.assertEqual(selected_default, eval_mod.DEFAULT_JUDGE_MODEL)

        # Reviewer matching default judge family ('anthropic') automatically falls back to 'google'.
        selected_fallback = eval_mod.resolve_judge_model(
            review_model="openrouter/anthropic/claude-sonnet-4.6",
            env={"EVAL_JUDGE_MODEL": "openrouter:anthropic/claude-sonnet-4.6"},
        )
        self.assertEqual(selected_fallback, eval_mod.FALLBACK_JUDGE_MODEL)
        self.assertNotEqual(
            eval_mod.extract_model_family(selected_fallback),
            "anthropic",
        )

        # Explicit cross-family override succeeds and normalizes openrouter/ prefix.
        explicit_ok = eval_mod.resolve_judge_model(
            review_model="openrouter/anthropic/claude-sonnet-4.6",
            explicit_judge_model="openrouter/openai/gpt-5.2",
            env={},
        )
        self.assertEqual(explicit_ok, "openrouter:openai/gpt-5.2")

        # Explicit same-family override fails fast.
        with self.assertRaises(eval_mod.JudgeConfigError):
            eval_mod.resolve_judge_model(
                review_model="openrouter/anthropic/claude-sonnet-4.6",
                explicit_judge_model="openrouter/anthropic/claude-opus-4.6",
                env={},
            )

        # CLI fails fast when OPENROUTER_API_KEY is missing or explicit same-family judge is passed.
        with tempfile.TemporaryDirectory() as tmp:
            art_dir = Path(tmp)
            (art_dir / "review.md").write_text(_make_valid_review(), encoding="utf-8")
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

            with (
                mock.patch.dict(
                    os.environ, {"OPENROUTER_API_KEY": "sk-or-test"}, clear=True
                ),
                self.assertLogs("evaluate_review", level="ERROR") as family_logs,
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
                    1,
                )
            self.assertTrue(
                any("shares provider family" in msg for msg in family_logs.output)
            )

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
                    "is_actionable_defect": True,
                    "actionable_reason": "Concrete AttributeError with direct guard fix.",
                    "survives_disproof": True,
                    "disproof_reason": "No upstream guard exists in file window.",
                }
            elif "Already guarded" in prompt_text:
                payload = {
                    "disproof_attempt": "Line 1 explicitly validates `if token is None: return`.",
                    "is_actionable_defect": True,
                    "actionable_reason": "Claims null dereference.",
                    "survives_disproof": False,
                    "disproof_reason": "Falsified by upstream guard at line 1.",
                }
            else:
                payload = {
                    "disproof_attempt": "Variable naming works identically at runtime.",
                    "is_actionable_defect": False,
                    "actionable_reason": "Purely subjective naming nitpick.",
                    "survives_disproof": True,
                    "disproof_reason": "Code indeed uses `val`, though harmless.",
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
            clean_md = _make_valid_review(
                verdict="APPROVE",
                blocking=0,
                findings_body="No issues found.\n",
            )
            clean_artifact, clean_parsed = eval_mod.normalize_review_artifact(
                run_meta=_make_run_meta(),
                run_context=_make_run_context(),
                review_md=clean_md,
                repo_dir=repo_dir,
                pr_diff="",
                changed_files=["src/app.py"],
            )
            run_rep_zero, comment_rep_zero = eval_mod.evaluate_review_artifact(
                artifact=clean_artifact,
                parsed=clean_parsed,
                judge_model=judge_double,
                judge_model_label="openrouter:google/gemini-2.5-pro",
            )
            self.assertEqual(len(run_rep_zero.cases), 1)
            self.assertIsNone(comment_rep_zero)
            self.assertEqual(len(call_prompts), 0)

            # 2. Four findings: 1 ungrounded (missing file -> short-circuits) + 3 grounded -> exactly 3 LLM calls.
            four_findings_body = (
                "#### 🔴 BLOCKING\n\n"
                "1. **`src/missing.py:9` — Hallucinated file**\n"
                "   - **What:** Invented module.\n"
                "   - **Why:** None.\n"
                "   - **Fix:** None.\n\n"
                "2. **`src/app.py:3` — Real crash**\n"
                "   - **What:** `raw` can be None.\n"
                "   - **Why:** Raises AttributeError.\n"
                "   - **Fix:** Guard `if raw is None:`.\n\n"
                "#### 🟠 IMPORTANT\n\n"
                "1. **`src/app.py:2` — Already guarded**\n"
                "   - **What:** Claims `token` is unchecked.\n"
                "   - **Why:** Crash risk.\n"
                "   - **Fix:** Check `token`.\n\n"
                "#### 🟡 SUGGESTION\n\n"
                "1. **`src/app.py:4` — Rename variable**\n"
                "   - **What:** `val` is terse.\n"
                "   - **Why:** Style preference.\n"
                "   - **Fix:** Rename to `value`.\n"
            )
            multi_md = _make_valid_review(
                verdict="REQUEST_CHANGES",
                blocking=2,
                important=1,
                suggestion=1,
                findings_body=four_findings_body,
            )
            artifact, parsed = eval_mod.normalize_review_artifact(
                run_meta=_make_run_meta(),
                run_context=_make_run_context(),
                review_md=multi_md,
                repo_dir=repo_dir,
                pr_diff="diff --git a/src/app.py b/src/app.py\n+x = raw.split()\n",
                changed_files=["src/app.py"],
            )
            run_rep, comment_rep = eval_mod.evaluate_review_artifact(
                artifact=artifact,
                parsed=parsed,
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
            self.assertFalse(ungrounded_case.assertions["is_actionable_defect"].value)
            self.assertFalse(ungrounded_case.assertions["survives_disproof"].value)
            self.assertIn(
                "Short-circuited",
                ungrounded_case.assertions["survives_disproof"].reason or "",
            )

            valid_case = by_name["blocking-2:src/app.py:3"]
            self.assertTrue(valid_case.assertions["target_exists"].value)
            self.assertTrue(valid_case.assertions["is_actionable_defect"].value)
            self.assertTrue(valid_case.assertions["survives_disproof"].value)
            self.assertIn("no None guard", valid_case.attributes["disproof_attempt"])

            disproved_case = by_name["important-1:src/app.py:2"]
            self.assertTrue(disproved_case.assertions["target_exists"].value)
            self.assertTrue(disproved_case.assertions["is_actionable_defect"].value)
            self.assertFalse(disproved_case.assertions["survives_disproof"].value)

            nitpick_case = by_name["suggestion-1:src/app.py:4"]
            self.assertTrue(nitpick_case.assertions["target_exists"].value)
            self.assertFalse(nitpick_case.assertions["is_actionable_defect"].value)
            self.assertTrue(nitpick_case.assertions["survives_disproof"].value)

    def test_summary_metrics_and_v2_serialization_for_multi_and_zero_findings(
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
                    "is_actionable_defect": True,
                    "actionable_reason": "Concrete crash.",
                    "survives_disproof": True,
                    "disproof_reason": "Holds against file window.",
                }
            else:
                args = {
                    "disproof_attempt": "Line 1 already guards `x`.",
                    "is_actionable_defect": True,
                    "actionable_reason": "Claims missing check.",
                    "survives_disproof": False,
                    "disproof_reason": "Disproved at line 1.",
                }
            return ModelResponse(parts=[ToolCallPart(tool_name=tool_name, args=args)])

        judge_double = FunctionModel(_two_finding_judge)

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            app_py = repo_dir / "src/app.py"
            app_py.parent.mkdir(parents=True)
            app_py.write_text("if x is None:\n    return\ny.boom()\n", encoding="utf-8")

            # 1. Multi-finding run (1 verified actionable, 1 disproved -> 0.5 / 0.5 / 0.0)
            two_findings_md = _make_valid_review(
                verdict="REQUEST_CHANGES",
                blocking=1,
                important=1,
                suggestion=0,
                findings_body=(
                    "#### 🔴 BLOCKING\n\n"
                    "1. **`src/app.py:3` — Valid bug**\n"
                    "   - **What:** `y` unguarded.\n"
                    "   - **Why:** Crashes.\n"
                    "   - **Fix:** Guard `y`.\n\n"
                    "#### 🟠 IMPORTANT\n\n"
                    "1. **`src/app.py:2` — False alarm**\n"
                    "   - **What:** Claims `x` unguarded.\n"
                    "   - **Why:** Crash.\n"
                    "   - **Fix:** Guard `x`.\n"
                ),
            )
            meta = _make_run_meta(
                session_id="ses_multi",
                tool_calls=[
                    {"tool": "skill", "status": "completed", "target": "code-review"},
                    {
                        "tool": "read",
                        "status": "completed",
                        "target": "/opt/skills/code-review/assets/review-template.md",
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
            artifact, parsed = eval_mod.normalize_review_artifact(
                run_meta=meta,
                run_context=ctx,
                review_md=two_findings_md,
                repo_dir=repo_dir,
                pr_diff="diff --git a/src/app.py b/src/app.py\n+y.boom()\n",
                changed_files=["src/app.py"],
            )
            run_rep, comment_rep = eval_mod.evaluate_review_artifact(
                artifact=artifact,
                parsed=parsed,
                judge_model=judge_double,
                judge_model_label=eval_mod.DEFAULT_JUDGE_MODEL,
            )
            payload = eval_mod.serialize_evaluation_report(
                artifact=artifact,
                run_report=run_rep,
                comment_report=comment_rep,
                judge_model_label=eval_mod.DEFAULT_JUDGE_MODEL,
            )

            self.assertEqual(payload["schema_version"], "2.0")
            self.assertEqual(payload["correlation"]["target_repo"], "canonical/demo")
            self.assertEqual(payload["correlation"]["pr_number"], 42)
            self.assertEqual(payload["correlation"]["base_sha"], "base123")
            self.assertEqual(payload["correlation"]["head_sha"], "head456")
            self.assertEqual(payload["summary_metrics"]["verified_actionable_rate"], 0.5)
            self.assertEqual(payload["summary_metrics"]["false_positive_rate"], 0.5)
            self.assertEqual(payload["summary_metrics"]["nitpick_rate"], 0.0)
            self.assertEqual(payload["summary_metrics"]["progressive_disclosure_f1"], 1.0)
            self.assertEqual(len(payload["finding_evaluations"]), 2)
            self.assertTrue(payload["finding_evaluations"][0]["verified_actionable"])
            self.assertFalse(payload["finding_evaluations"][1]["verified_actionable"])

            md_summary = eval_mod.format_eval_summary(payload)
            self.assertIn("`50.0%` (`0.5000`)", md_summary)
            self.assertIn("`blocking-1:src/app.py:3`", md_summary)
            self.assertIn("`important-1:src/app.py:2`", md_summary)

            # 2. Zero-finding clean run -> null in JSON, "not applicable" in Markdown.
            zero_md = _make_valid_review(
                verdict="APPROVE",
                blocking=0,
                findings_body="No issues found.\n",
            )
            zero_art, zero_parsed = eval_mod.normalize_review_artifact(
                run_meta=meta,
                run_context=ctx,
                review_md=zero_md,
                repo_dir=repo_dir,
                pr_diff="",
                changed_files=["src/app.py"],
            )
            z_run_rep, z_comment_rep = eval_mod.evaluate_review_artifact(
                artifact=zero_art,
                parsed=zero_parsed,
                judge_model=judge_double,
                judge_model_label=eval_mod.DEFAULT_JUDGE_MODEL,
            )
            zero_payload = eval_mod.serialize_evaluation_report(
                artifact=zero_art,
                run_report=z_run_rep,
                comment_report=z_comment_rep,
                judge_model_label=eval_mod.DEFAULT_JUDGE_MODEL,
            )
            self.assertIsNone(zero_payload["summary_metrics"]["verified_actionable_rate"])
            self.assertIsNone(zero_payload["summary_metrics"]["false_positive_rate"])
            self.assertIsNone(zero_payload["summary_metrics"]["nitpick_rate"])
            self.assertEqual(
                zero_payload["summary_metrics"]["progressive_disclosure_f1"], 1.0
            )
            self.assertEqual(zero_payload["finding_evaluations"], [])

            zero_summary = eval_mod.format_eval_summary(zero_payload)
            self.assertIn("| Verified Actionable Rate | not applicable |", zero_summary)
            self.assertIn("| False-Positive / Disproved Rate | not applicable |", zero_summary)
            self.assertIn("| Nitpick / Noise Rate | not applicable |", zero_summary)
            self.assertNotIn("N/A", zero_summary)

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
                            "is_actionable_defect": True,
                            "actionable_reason": "Valid runtime crash.",
                            "survives_disproof": True,
                            "disproof_reason": "Survives falsification.",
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
            summary_out = tmp_path / "eval-summary.md"

            raw_review = "Closing note before review.\n\n" + _make_valid_review()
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
                                "filePath": "/opt/skills/code-review/assets/review-template.md"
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
                        str(art_dir / "review.md"),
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

            # Enriches correlation, cross-family fallback, and summary when run-context.json is present.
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
                        "--summary-out",
                        str(summary_out),
                    ],
                    judge_override=FunctionModel(_e2e_judge),
                )

            self.assertEqual(rc_eval, 0)
            payload = json.loads(report_out.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], "2.0")
            self.assertEqual(payload["correlation"]["case_id"], "wood-push-melon/demo#7")
            # Reviewer used anthropic -> automatic fallback to google family.
            self.assertEqual(payload["judge_model"], eval_mod.FALLBACK_JUDGE_MODEL)
            self.assertEqual(payload["summary_metrics"]["verified_actionable_rate"], 1.0)
            self.assertEqual(payload["summary_metrics"]["progressive_disclosure_f1"], 1.0)
            self.assertFalse(payload["run_evaluation"]["template_compliant"])
            self.assertFalse(
                payload["run_evaluation"]["assertions"]["no_leaked_preamble"]["value"]
            )
            self.assertFalse(
                payload["run_evaluation"]["assertions"]["no_tool_error_loops"]["value"]
            )
            self.assertTrue(summary_out.is_file())
            status_line = json.loads(stdout_buf.getvalue())
            self.assertEqual(status_line["finding_count"], 1)

    def test_cli_rejects_invalid_run_meta_or_context_schema(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test"}, clear=True),
        ):
            art_dir = Path(tmp) / "artifacts"
            art_dir.mkdir()
            (art_dir / "review.md").write_text(_make_valid_review(), encoding="utf-8")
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
