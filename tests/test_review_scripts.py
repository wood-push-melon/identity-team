#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "jinja2>=3.1,<4",
#   "pydantic>=2,<3",
# ]
# ///
"""Unit tests for scripts/extract-review-trace.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = str(REPO_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from review_models import (  # noqa: E402
    FindingFix,
    FindingSeverity,
    ReviewArtifact,
    ReviewFindingItem,
    ReviewOutput,
    RunMeta,
    EvalCorrelation,
)


def _load_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


extract_mod = _load_module("extract_review_trace", "scripts/extract-review-trace.py")
render_mod = _load_module("render_review_comment", "scripts/render-review-comment.py")


class ExtractReviewTraceTests(unittest.TestCase):
    """Verify OpenCode v2 NDJSON trace extraction, fallback, and RunMeta v2 contract."""

    def test_parses_opencode_v2_ndjson_events_facts_only(self) -> None:
        long_ref_path = (
            "/opt/opencode-central/"
            + "nested/" * 25
            + "skills/code-review/references/juju-charm.md"
        )
        self.assertGreater(len(long_ref_path), 160)

        events = [
            {
                "type": "step_start",
                "timestamp": 1000,
                "sessionID": "ses_test123",
                "part": {"id": "p1", "messageID": "msg_1", "type": "step-start"},
            },
            {
                "type": "tool_use",
                "timestamp": 1200,
                "sessionID": "ses_test123",
                "part": {
                    "partID": "p2",
                    "messageID": "msg_1",
                    "type": "tool",
                    "id": "call_1",
                    "tool": "skill",
                    "state": {
                        "status": "completed",
                        "input": {"name": "code-review"},
                        "output": "loaded",
                        "time": {"start": 1050, "end": 1200},
                    },
                },
            },
            {
                "type": "tool_use",
                "timestamp": 1400,
                "sessionID": "ses_test123",
                "part": {
                    "partID": "p3",
                    "messageID": "msg_1",
                    "type": "tool",
                    "id": "call_2",
                    "tool": "read",
                    "state": {
                        "status": "completed",
                        "input": {"filePath": long_ref_path},
                        "output": "...",
                        "time": {"start": 1250, "end": 1400},
                    },
                },
            },
            {
                "type": "tool_use",
                "timestamp": 1450,
                "sessionID": "ses_test123",
                "part": {
                    "partID": "p3b",
                    "messageID": "msg_1",
                    "type": "tool",
                    "id": "call_3",
                    "tool": "shell",
                    "state": {
                        "status": "error",
                        "input": {"command": "cd /repo && git show HEAD"},
                        "error": "Permission denied: shell",
                        "time": {"start": 1410, "end": 1450},
                    },
                },
            },
            {
                "type": "step_finish",
                "timestamp": 1500,
                "sessionID": "ses_test123",
                "part": {
                    "id": "p4",
                    "messageID": "msg_1",
                    "type": "step-finish",
                    "reason": "tool-calls",
                    "cost": 0.0012,
                    "tokens": {
                        "input": 1200,
                        "output": 80,
                        "reasoning": 40,
                        "cache": {"read": 500, "write": 0},
                    },
                },
            },
            {
                "type": "step_start",
                "timestamp": 1600,
                "sessionID": "ses_test123",
                "part": {"id": "p5", "messageID": "msg_2", "type": "step-start"},
            },
            {
                "type": "text",
                "timestamp": 2000,
                "sessionID": "ses_test123",
                "part": {
                    "id": "p6",
                    "messageID": "msg_2",
                    "type": "text",
                    "text": "Preamble before review\n\n<!-- OPENCODE_CODE_REVIEW -->\n## 🤖 Automated Code Review\n",
                },
            },
            {
                "type": "step_finish",
                "timestamp": 2100,
                "sessionID": "ses_test123",
                "part": {
                    "id": "p7",
                    "messageID": "msg_2",
                    "type": "step-finish",
                    "reason": "stop",
                    "cost": 0.0023,
                    "tokens": {
                        "input": 2000,
                        "output": 300,
                        "reasoning": 100,
                        "cache": {"read": 1000, "write": 0},
                    },
                },
            },
        ]
        ndjson = "\n".join(json.dumps(e) for e in events) + "\n"
        summary = extract_mod.parse_ndjson_trace(ndjson)

        self.assertEqual(summary.session_id, "ses_test123")
        self.assertEqual(summary.step_count, 2)
        self.assertAlmostEqual(summary.cost_usd, 0.0035)
        self.assertEqual(summary.tokens.input, 3200)
        self.assertEqual(summary.tokens.output, 380)
        self.assertEqual(summary.tokens.reasoning, 140)
        self.assertEqual(summary.tokens.cache_read, 1500)
        self.assertEqual(summary.tool_calls[0].duration_ms, 150)
        self.assertEqual(summary.tool_calls[0].target, "code-review")
        self.assertIsNone(summary.tool_calls[0].error)
        # Untruncated target preserved even when args_summary is capped at 160 chars.
        self.assertEqual(summary.tool_calls[1].target, long_ref_path)
        self.assertTrue(summary.tool_calls[1].args_summary.endswith("…"))
        # Shell call keeps bounded summary + error, with no raw target.
        self.assertIsNone(summary.tool_calls[2].target)
        self.assertEqual(summary.tool_calls[2].error, "Permission denied: shell")

    def test_apply_session_fallback_backfills_missing_fields(self) -> None:
        summary = extract_mod.TraceSummary()
        session_export = {
            "info": {
                "id": "ses_fallback",
                "cost": 0.0123456,
                "tokens": {"input": 500, "output": 50, "reasoning": 0, "cache": {"read": 100}},
            },
            "messages": [
                {
                    "type": "assistant",
                    "content": [
                        {"type": "text", "text": "[redacted: tool output]"},
                        {"type": "text", "text": "Preamble\n<!-- OPENCODE_CODE_REVIEW -->\n**Verdict:** `APPROVE`"},
                    ],
                }
            ],
        }
        extract_mod.apply_session_fallback(summary, session_export)

        self.assertEqual(summary.session_id, "ses_fallback")
        self.assertAlmostEqual(summary.cost_usd, 0.012346)
        self.assertEqual(summary.tokens.input, 500)
        self.assertEqual(summary.tokens.cache_read, 100)
        self.assertTrue(summary.review_text.startswith("Preamble\n"))

    def test_cli_preserves_raw_review_and_emits_validated_run_meta_v2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trace_file = tmp_path / "trace.jsonl"
            session_file = tmp_path / "session.json"
            review_file = tmp_path / "review.md"
            meta_file = tmp_path / "run-meta.json"

            raw_text = "## Review without HTML marker\n**Verdict:** `APPROVE`"
            trace_file.write_text(
                json.dumps(
                    {
                        "type": "text",
                        "timestamp": 100,
                        "sessionID": "ses_abc",
                        "part": {
                            "id": "p1",
                            "messageID": "m1",
                            "type": "text",
                            "text": raw_text,
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            session_file.write_text("{not valid json", encoding="utf-8")

            stdout_buf = io.StringIO()
            with (
                contextlib.redirect_stdout(stdout_buf),
                self.assertLogs("extract_review_trace", level="WARNING") as log_ctx,
            ):
                rc = extract_mod.main(
                    [
                        "--trace",
                        str(trace_file),
                        "--session-json",
                        str(session_file),
                        "--review-out",
                        str(review_file),
                        "--meta-out",
                        str(meta_file),
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertTrue(any("Ignoring unreadable session export" in msg for msg in log_ctx.output))

            # Raw assistant text is preserved without injecting <!-- OPENCODE_CODE_REVIEW -->.
            self.assertEqual(review_file.read_text(encoding="utf-8"), f"{raw_text}\n")

            meta = RunMeta.model_validate_json(meta_file.read_text(encoding="utf-8"))
            self.assertEqual(meta.session_id, "ses_abc")

            status = json.loads(stdout_buf.getvalue())
            self.assertEqual(status["session_id"], "ses_abc")
            self.assertNotIn("schema_version", status)
            self.assertNotIn("has_review_output", status)
            self.assertNotIn("final_text_source", status)
            self.assertNotIn("verdict", status)
            self.assertNotIn("template_compliant", status)
            self.assertNotIn("skill_loaded", status)

    def test_extracts_skill_target_from_id_key_without_affecting_other_tools(
        self,
    ) -> None:
        events = [
            {
                "type": "tool_use",
                "timestamp": 1000,
                "sessionID": "ses_skill_id",
                "part": {
                    "type": "tool",
                    "tool": "skill",
                    "state": {
                        "status": "completed",
                        "input": {"id": "code-review"},
                        "time": {"start": 100, "end": 118},
                    },
                },
            },
            {
                "type": "tool_use",
                "timestamp": 1100,
                "sessionID": "ses_skill_id",
                "part": {
                    "type": "tool",
                    "tool": "read",
                    "state": {
                        "status": "completed",
                        "input": {"id": "not-a-path"},
                        "time": {"start": 120, "end": 130},
                    },
                },
            },
        ]
        ndjson = "\n".join(json.dumps(e) for e in events) + "\n"
        summary = extract_mod.parse_ndjson_trace(ndjson)
        self.assertEqual(len(summary.tool_calls), 2)

        skill_call, read_call = summary.tool_calls
        self.assertEqual(skill_call.tool, "skill")
        self.assertEqual(skill_call.target, "code-review")
        self.assertEqual(skill_call.args_summary, "code-review")

        self.assertEqual(read_call.tool, "read")
        self.assertIsNone(read_call.target)
        self.assertEqual(read_call.args_summary, "keys=id")

    def test_cli_rejects_removed_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for extra_flag in (["--pr-number", "1"], ["--github-output", str(tmp_path / "out")]):
                stderr_buf = io.StringIO()
                with (
                    contextlib.redirect_stderr(stderr_buf),
                    self.assertRaises(SystemExit) as exc_ctx,
                ):
                    extract_mod.main(
                        [
                            "--trace",
                            str(tmp_path / "trace.jsonl"),
                            "--review-out",
                            str(tmp_path / "review.json"),
                            "--meta-out",
                            str(tmp_path / "run-meta.json"),
                            *extra_flag,
                        ]
                    )
                self.assertEqual(exc_ctx.exception.code, 2)
                self.assertIn("unrecognized arguments", stderr_buf.getvalue())

    def test_strip_json_fence_handles_fenced_raw_and_empty_outputs(self) -> None:
        payload = '{"summary": "Clean change.", "stacks": ["Python"], "findings": []}'
        self.assertEqual(extract_mod.strip_json_fence(f"```json\n{payload}\n```"), payload)
        self.assertEqual(extract_mod.strip_json_fence(f"```\n{payload}\n```"), payload)
        self.assertEqual(extract_mod.strip_json_fence(f"  {payload}\n"), payload)
        self.assertEqual(extract_mod.strip_json_fence(""), "")
        self.assertEqual(extract_mod.strip_json_fence("```json\n{bad json\n```"), "{bad json")

        with self.assertLogs("extract_review_trace", level="WARNING"):
            extracted = extract_mod.strip_json_fence(
                f"I already have the diff. Let me finalize the review.\n\n```json\n{payload}\n```"
            )
        self.assertEqual(extracted, payload)

        with self.assertLogs("extract_review_trace", level="WARNING"):
            extracted_trailing = extract_mod.strip_json_fence(
                f"Note:\n\n```json\n{{\"example\": 1}}\n```\n\n```json\n{payload}\n```\n\nDone."
            )
        self.assertEqual(extracted_trailing, payload)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trace_file = tmp_path / "trace.jsonl"
            review_file = tmp_path / "review.json"
            meta_file = tmp_path / "run-meta.json"
            trace_file.write_text(
                json.dumps(
                    {
                        "type": "text",
                        "sessionID": "ses_fenced",
                        "part": {
                            "messageID": "m1",
                            "text": f"```json\n{payload}\n```",
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with contextlib.redirect_stdout(io.StringIO()):
                rc = extract_mod.main(
                    [
                        "--trace",
                        str(trace_file),
                        "--review-out",
                        str(review_file),
                        "--meta-out",
                        str(meta_file),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(review_file.read_text(encoding="utf-8"), f"{payload}\n")
            parsed = ReviewOutput.model_validate_json(review_file.read_text(encoding="utf-8"))
            self.assertEqual(parsed.verdict(), "APPROVE")


class ReviewSchemaAndRendererTests(unittest.TestCase):
    """Verify ReviewOutput model contract, schema asset alignment, and Jinja2 renderer."""

    def test_skill_schema_matches_review_output_model_json_schema(self) -> None:
        schema_path = REPO_ROOT / ".agents/skills/code-review/assets/review-schema.json"
        self.assertTrue(schema_path.is_file())
        self.assertFalse(
            (REPO_ROOT / ".agents/skills/code-review/assets/review-template.md").exists()
        )
        committed = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(committed, ReviewOutput.model_json_schema())

    def test_review_output_computes_verdict_counts_and_normalizes_findings(self) -> None:
        review = ReviewOutput(
            summary="Found one crash risk and one minor cleanup.",
            stacks=["Python"],
            findings=[
                ReviewFindingItem(
                    severity=FindingSeverity.BLOCKING,
                    file_path="src/charm.py",
                    line_start=84,
                    line_end=89,
                    title="Missing relation guard",
                    what="Assumes peers relation exists.",
                    why="Raises AttributeError on startup.",
                    fix=FindingFix(
                        instruction="Guard on relation presence.",
                        code_snippet="if not rel:\n    return",
                        code_language="python",
                    ),
                ),
                ReviewFindingItem(
                    severity=FindingSeverity.SUGGESTION,
                    file_path="tests/test_charm.py",
                    line_start=12,
                    title="Extract helper",
                    what="Fixture setup repeated.",
                    why="Minor readability improvement.",
                    fix=FindingFix(instruction="Add a shared test helper function."),
                ),
            ],
        )
        counts = review.summary_counts()
        self.assertEqual(counts[FindingSeverity.BLOCKING], 1)
        self.assertEqual(counts[FindingSeverity.IMPORTANT], 0)
        self.assertEqual(counts[FindingSeverity.SUGGESTION], 1)
        self.assertEqual(review.verdict(), "REQUEST_CHANGES")

        normalized = review.to_review_findings()
        self.assertEqual(normalized[0].finding_id, "blocking-1:src/charm.py:84")
        self.assertEqual(normalized[0].citation, "src/charm.py:84-89")
        self.assertIn("```python\nif not rel:\n    return\n```", normalized[0].fix)
        self.assertEqual(normalized[1].finding_id, "suggestion-1:tests/test_charm.py:12")
        self.assertEqual(normalized[1].citation, "tests/test_charm.py:12")
        self.assertEqual(normalized[1].fix, "Add a shared test helper function.")

        artifact = ReviewArtifact(
            correlation=EvalCorrelation(case_id="owner/repo#1"),
            run_meta=RunMeta(timestamp_utc="2026-01-01T00:00:00+00:00"),
            verdict=review.verdict(),
            summary_counts=counts,
            findings=normalized,
        )
        self.assertFalse(hasattr(artifact, "review_markdown"))
        self.assertFalse(hasattr(artifact, "template_parseable"))

        # Extra/computed fields, missing required keys, bad code_language, and inverted line spans are rejected.
        with self.assertRaises(ValidationError):
            ReviewOutput.model_validate(
                {
                    "summary": "Bad",
                    "stacks": ["Python"],
                    "verdict": "APPROVE",
                    "findings": [],
                }
            )
        with self.assertRaises(ValidationError) as missing_findings_ctx:
            ReviewOutput.model_validate({"summary": "Looks good."})
        self.assertIn("findings", str(missing_findings_ctx.exception))
        self.assertIn("stacks", str(missing_findings_ctx.exception))
        with self.assertRaises(ValidationError):
            FindingFix(instruction="Fix.", code_language="python\nnot-a-lang")
        with self.assertRaises(ValidationError):
            ReviewFindingItem(
                severity=FindingSeverity.IMPORTANT,
                file_path="a.py",
                line_start=10,
                line_end=5,
                title="Inverted",
                what="w",
                why="y",
                fix=FindingFix(instruction="Fix."),
            )

    def test_render_review_comment_mixed_zero_and_invalid_json(self) -> None:
        mixed = ReviewOutput(
            summary="One blocking defect and two suggestions.",
            stacks=["Juju Charm", "Python"],
            findings=[
                ReviewFindingItem(
                    severity=FindingSeverity.BLOCKING,
                    file_path="src/charm.py",
                    line_start=10,
                    line_end=12,
                    title="Crash on None",
                    what="Dereferences None.",
                    why="Stops hook execution.",
                    fix=FindingFix(
                        instruction="Check for None before access.",
                        code_snippet="# guard\nif x is None:\n    return",
                        code_language="python",
                    ),
                ),
                ReviewFindingItem(
                    severity=FindingSeverity.SUGGESTION,
                    file_path="src/a.py",
                    line_start=4,
                    title="Clarify name",
                    what="Short variable name.",
                    why="Readability.",
                    fix=FindingFix(instruction="Rename variable."),
                ),
                ReviewFindingItem(
                    severity=FindingSeverity.SUGGESTION,
                    file_path="src/b.py",
                    line_start=8,
                    title="Simplify branch",
                    what="Nested if.",
                    why="Clarity.",
                    fix=FindingFix(instruction="Use early return."),
                ),
            ],
        )
        rendered = render_mod.render_review_comment(mixed)
        self.assertTrue(rendered.startswith("<!-- OPENCODE_CODE_REVIEW -->\n"))
        self.assertIn("**Verdict:** `REQUEST_CHANGES` · **Stacks:** `Juju Charm, Python`", rendered)
        self.assertIn("| 🔴 BLOCKING | `1` |", rendered)
        self.assertIn("| 🟠 IMPORTANT | `0` |", rendered)
        self.assertIn("| 🟡 SUGGESTION | `2` |", rendered)
        self.assertIn("#### 🔴 BLOCKING", rendered)
        self.assertNotIn("#### 🟠 IMPORTANT", rendered)
        self.assertIn("#### 🟡 SUGGESTION", rendered)
        self.assertIn("```python\n     # guard\n     if x is None:\n         return\n     ```", rendered)
        self.assertNotIn("<details>", rendered)

        clean = ReviewOutput(
            summary="Clean pull request with no defects.",
            stacks=["Python"],
            findings=[],
        )
        clean_md = render_mod.render_review_comment(clean)
        self.assertIn("**Verdict:** `APPROVE`", clean_md)
        self.assertIn("| 🔴 BLOCKING | `0` |", clean_md)
        self.assertIn("No issues found.", clean_md)
        self.assertNotIn("#### 🔴 BLOCKING", clean_md)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            valid_json = tmp_path / "review.json"
            out_md = tmp_path / "review.md"
            valid_json.write_text(mixed.model_dump_json(), encoding="utf-8")

            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                self.assertEqual(
                    render_mod.main(
                        ["--review-json", str(valid_json), "--output", str(out_md)]
                    ),
                    0,
                )
            self.assertEqual(out_md.read_text(encoding="utf-8"), rendered)
            status = json.loads(stdout_buf.getvalue())
            self.assertEqual(status["verdict"], "REQUEST_CHANGES")
            self.assertEqual(status["finding_count"], 3)

            for bad_content in (
                "",
                "{not json",
                '{"summary": "Looks good."}',
                '{"summary": "x", "stacks": [], "verdict": "APPROVE", "findings": []}',
            ):
                bad_json = tmp_path / "bad.json"
                bad_out = tmp_path / "bad.md"
                bad_json.write_text(bad_content, encoding="utf-8")
                with self.assertLogs("render_review_comment", level="ERROR"):
                    rc = render_mod.main(
                        ["--review-json", str(bad_json), "--output", str(bad_out)]
                    )
                self.assertEqual(rc, 1)
                self.assertFalse(bad_out.exists())

            with self.assertLogs("render_review_comment", level="ERROR"):
                self.assertEqual(
                    render_mod.main(
                        [
                            "--review-json",
                            str(tmp_path / "missing.json"),
                            "--output",
                            str(tmp_path / "missing.md"),
                        ]
                    ),
                    1,
                )

    def test_render_multiline_prose_and_backtick_fences(self) -> None:
        snippet = 'doc = """\n```python\nprint("hi")\n```\n"""\n'
        review = ReviewOutput(
            summary="Multiline prose and embedded triple backticks.",
            stacks=["Python"],
            findings=[
                ReviewFindingItem(
                    severity=FindingSeverity.IMPORTANT,
                    file_path="src/doc.py",
                    line_start=10,
                    title="Docstring example",
                    what="First paragraph.\n\nSecond paragraph.",
                    why="Line one.\n- detail A\n- detail B",
                    fix=FindingFix(
                        instruction="Replace example:\n- keep indentation\n- close fence",
                        code_snippet=snippet,
                        code_language="python",
                    ),
                ),
            ],
        )
        rendered = render_mod.render_review_comment(review)
        self.assertIn("**Verdict:** `COMMENT`", rendered)
        self.assertIn("#### 🟠 IMPORTANT", rendered)
        self.assertIn("   - **What:** First paragraph.\n\n     Second paragraph.\n", rendered)
        self.assertIn("   - **Why:** Line one.\n     - detail A\n     - detail B\n", rendered)
        self.assertIn(
            "   - **Fix:** Replace example:\n     - keep indentation\n     - close fence\n",
            rendered,
        )
        # Dynamic 4-backtick fence wraps embedded 3-backtick content without trailing blank line.
        self.assertIn(
            '     ````python\n     doc = """\n     ```python\n     print("hi")\n     ```\n     """\n     ````',
            rendered,
        )
        normalized = review.to_review_findings()[0]
        self.assertIn(f"````python\n{snippet.rstrip()}\n````", normalized.fix)


if __name__ == "__main__":
    unittest.main()
