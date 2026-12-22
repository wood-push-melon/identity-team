# Copyright 2026 Canonical Ltd.
"""Unit tests for extract-review-trace.py."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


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
    """Verify OpenCode v2 NDJSON trace parsing, verdict extraction, and fallback logic."""

    def test_parses_opencode_v2_ndjson_events_and_verdict(self) -> None:
        review_text = (
            "<!-- OPENCODE_CODE_REVIEW -->\n"
            "## 🤖 Automated Code Review\n\n"
            "**Verdict:** `REQUEST_CHANGES` · **Stacks:** `Juju Charm, Python, Terraform`\n\n"
            "### Summary\n\nSeeded defect found.\n\n"
            "### Findings Summary\n\n"
            "| Severity | Count |\n| --- | --- |\n"
            "| 🔴 BLOCKING | `1` |\n"
            "| 🟠 IMPORTANT | `2` |\n"
            "| 🟡 SUGGESTION | `0` |\n"
        )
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
                        "input": {
                            "filePath": "/opt/opencode-central/skills/code-review/references/juju-charm.md"
                        },
                        "output": "...",
                        "time": {"start": 1250, "end": 1400},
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
                    "text": review_text,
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
        parsed = extract_mod.parse_ndjson_trace(ndjson)

        self.assertEqual(parsed["session_id"], "ses_test123")
        self.assertTrue(parsed["skill_loaded"])
        self.assertEqual(parsed["step_count"], 2)
        self.assertAlmostEqual(parsed["cost_usd"], 0.0035)
        self.assertEqual(parsed["tokens"]["input"], 3200)
        self.assertEqual(parsed["tokens"]["output"], 380)
        self.assertEqual(parsed["tokens"]["reasoning"], 140)
        self.assertEqual(parsed["tokens"]["cache_read"], 1500)
        self.assertEqual(len(parsed["references_read"]), 1)

        verdict, counts = extract_mod.parse_review_verdict_and_counts(parsed["final_text"])
        self.assertEqual(verdict, "REQUEST_CHANGES")
        self.assertEqual(counts, {"blocking": 1, "important": 2, "suggestion": 0})

    def test_cli_prepends_marker_when_non_compliant_and_records_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trace_file = tmp_path / "trace.jsonl"
            review_file = tmp_path / "review.md"
            meta_file = tmp_path / "run-meta.json"
            gh_out = tmp_path / "gh_out.txt"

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
                            "text": "## Review without HTML marker\n**Verdict:** `APPROVE`\n",
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            sys_argv_orig = sys.argv
            try:
                sys.argv = [
                    "extract-review-trace.py",
                    "--trace",
                    str(trace_file),
                    "--review-out",
                    str(review_file),
                    "--meta-out",
                    str(meta_file),
                    "--github-output",
                    str(gh_out),
                    "--skill-md",
                    str(REPO_ROOT / ".agents/skills/code-review/SKILL.md"),
                    "--agent-md",
                    str(REPO_ROOT / ".github/opencode/agents/code-reviewer.md"),
                ]
                rc = extract_mod.main()
            finally:
                sys.argv = sys_argv_orig

            self.assertEqual(rc, 0)
            review_out = review_file.read_text(encoding="utf-8")
            self.assertTrue(review_out.startswith("<!-- OPENCODE_CODE_REVIEW -->\n"))
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            self.assertFalse(meta["template_compliant"])
            self.assertEqual(meta["skill_version"], "1.0.0")
            self.assertEqual(meta["verdict"], "APPROVE")


if __name__ == "__main__":
    unittest.main()
