#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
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

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = str(REPO_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from review_models import RunMeta  # noqa: E402


def _load_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


extract_mod = _load_module("extract_review_trace", "scripts/extract-review-trace.py")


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
            summary_file = tmp_path / "step-summary.md"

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
                        "--summary-out",
                        str(summary_file),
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

            summary_text = summary_file.read_text(encoding="utf-8")
            self.assertIn("Agent Trace Telemetry", summary_text)
            self.assertNotIn("Output Source", summary_text)
            self.assertNotIn("**Target PR**", summary_text)
            self.assertNotIn("**Verdict**", summary_text)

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
                            str(tmp_path / "review.md"),
                            "--meta-out",
                            str(tmp_path / "run-meta.json"),
                            *extra_flag,
                        ]
                    )
                self.assertEqual(exc_ctx.exception.code, 2)
                self.assertIn("unrecognized arguments", stderr_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
