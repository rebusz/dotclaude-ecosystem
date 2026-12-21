#!/usr/bin/env python3
"""End-to-end fixtures for the local Codex token meter."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import codex_token_meter as meter  # noqa: E402


def usage(input_tokens, cached, output, reasoning=0, *, separate_reasoning=False):
    return {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached,
        "output_tokens": output,
        "reasoning_output_tokens": reasoning,
        "total_tokens": input_tokens + output + (reasoning if separate_reasoning else 0),
    }


def token_event(timestamp, total, last):
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {"total_token_usage": total, "last_token_usage": last},
            "rate_limits": {"unrelated_secret": "secret-rate-limit-field"},
        },
    }


class TestCodexTokenMeter(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.database = self.home / "state_5.sqlite"
        self.cutoff = meter.utc_timestamp("2026-12-20T12:00:00Z")
        self.as_of = meter.utc_timestamp("2026-12-21T12:00:00Z")
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                "CREATE TABLE threads(id TEXT PRIMARY KEY, rollout_path TEXT, created_at INTEGER, "
                "updated_at INTEGER, tokens_used INTEGER, title TEXT)"
            )

    def add_thread(self, name, created, updated, used, events=None):
        path = self.home / f"{name}.jsonl"
        if events is not None:
            path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?)",
                (
                    name,
                    str(path),
                    int(meter.utc_timestamp(created).timestamp()),
                    int(meter.utc_timestamp(updated).timestamp()),
                    used,
                    "secret-thread-title",
                ),
            )

    def snapshot(self):
        return meter.build_snapshot(self.home, 2, self.cutoff, self.as_of)

    def test_fences_count_calls_from_same_session_and_drop_repeated_notifications(self):
        old = usage(80, 20, 10)
        baseline_total = usage(180, 80, 30, 5)
        first_post = usage(200, 110, 20, 10, separate_reasoning=True)
        post_total = usage(380, 190, 60, 15)
        excluded_as_of = usage(430, 190, 70, 15)
        self.add_thread(
            "secret-session-id",
            "2026-12-17T12:00:00Z",
            "2026-12-21T12:00:00Z",
            excluded_as_of["total_tokens"],
            [
                token_event("2026-12-17T12:00:00Z", old, old),
                token_event("2026-12-18T12:00:00Z", baseline_total, usage(100, 60, 20, 5)),
                token_event("2026-12-20T12:00:00Z", post_total, first_post),
                token_event("2026-12-20T12:01:00Z", post_total, first_post),
                {"type": "response_item", "payload": {"text": "secret-prompt-content"}},
                token_event("2026-12-21T12:00:00Z", excluded_as_of, usage(50, 0, 10)),
            ],
        )
        result = self.snapshot()
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["baseline"]["totals"]["total_tokens"], 120)
        self.assertEqual(result["baseline"]["per_day"]["total_tokens"], 60)
        self.assertEqual(
            result["post"]["totals"],
            dict(
                calls=1,
                input_tokens=200,
                cached_input_tokens=110,
                uncached_input_tokens=90,
                output_tokens=30,
                reasoning_output_tokens=10,
                total_tokens=230,
            ),
        )
        self.assertEqual(result["post"]["coverage"], {"repeated_snapshots": 1})
        before, after = result["baseline"]["sessions"][0], result["post"]["sessions"][0]
        self.assertEqual(before["session_id"], after["session_id"])
        self.assertEqual(after["per_call"]["uncached_input_tokens"], 90)
        self.assertEqual(after["cached_input_share"], 0.55)
        self.assertEqual(
            result["observed_delta"]["per_call"]["uncached_input_tokens"], {"absolute": 50, "percent": 125}
        )
        self.assertNotIn("secret", json.dumps(result))

    def test_missing_and_unverified_usage_are_reported_without_imputed_calls(self):
        self.add_thread("missing", "2026-12-19T01:00:00Z", "2026-12-19T02:00:00Z", 100)
        self.add_thread(
            "partial",
            "2026-12-20T13:00:00Z",
            "2026-12-20T14:00:00Z",
            300,
            [
                token_event("2026-12-20T13:00:00Z", usage(80, 0, 20), usage(40, 0, 20)),
                token_event("2026-12-20T13:01:00Z", usage(150, 0, 50), usage(70, 0, 30)),
            ],
        )
        result = self.snapshot()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["baseline"]["coverage"], {"unreadable_rollout": 1})
        self.assertIsNone(result["baseline"]["totals"])
        self.assertEqual(
            result["post"]["coverage"], {"unverified_increment": 1, "index_ahead_of_rollout": 1}
        )
        self.assertEqual(result["post"]["totals"]["calls"], 1)
        self.assertEqual(result["post"]["totals"]["total_tokens"], 100)
        self.assertIsNone(result["observed_delta"]["per_call"]["total_tokens"])

    def test_untrusted_rollout_paths_never_reach_open(self):
        paths = [
            str(self.home.parent / "another-dir" / "outside.jsonl"),
            "sessions/../../outside.jsonl",
            r"\\server\share\rollout.jsonl",
            r"\\?\UNC\server\share\rollout.jsonl",
            "rollout.jsonl:stream",
        ]
        for index, path in enumerate(paths):
            name = f"outside-{index}"
            self.add_thread(name, "2026-12-19T01:00:00Z", "2026-12-19T02:00:00Z", 100)
            with closing(sqlite3.connect(self.database)) as connection, connection:
                connection.execute("UPDATE threads SET rollout_path=? WHERE id=?", (path, name))
        with patch.object(meter, "read_rollout") as read_rollout:
            result = self.snapshot()
        read_rollout.assert_not_called()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["baseline"]["coverage"], {"invalid_rollout_path": len(paths)})

    def test_reparse_rollout_is_rejected_before_open(self):
        self.add_thread("redirected", "2026-12-19T01:00:00Z", "2026-12-19T02:00:00Z", 100)
        lstat = Path.lstat

        def fake_redirect(path):
            if path.name == "redirected.jsonl":
                return SimpleNamespace(
                    st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
                )
            return lstat(path)

        with patch.object(Path, "lstat", fake_redirect), patch.object(meter, "read_rollout") as read_rollout:
            result = self.snapshot()
        read_rollout.assert_not_called()
        self.assertEqual(result["baseline"]["coverage"], {"invalid_rollout_path": 1})

    @unittest.skipUnless(os.name == "nt", "Windows extended drive path")
    def test_windows_extended_local_drive_rollout_is_supported(self):
        self.add_thread("extended", "2026-12-19T01:00:00Z", "2026-12-19T02:00:00Z", 100)
        path = self.home / "extended.jsonl"
        path.touch()
        self.assertEqual(meter.rollout_file(self.home, "\\\\?\\" + str(path)), path)

    def test_cli_atomically_replaces_json_and_fatal_evidence_error_preserves_it(self):
        output = self.home / "reports" / "latest.json"
        args = [
            "snapshot", "--cutoff", "2026-12-20T12:00:00Z", "--as-of", "2026-12-20T12:00:00Z",
            "--codex-home", str(self.home), "--output", str(output),
        ]
        self.assertEqual(meter.main(args), 0)
        first = output.read_bytes()
        self.assertEqual(json.loads(first)["status"], "insufficient_data")
        output.write_text("previous contents", encoding="utf-8")
        self.assertEqual(meter.main(args), 0)
        self.assertEqual(output.read_bytes(), first)
        self.assertEqual(list(output.parent.iterdir()), [output])
        non_json_output = self.home / "protected.txt"
        non_json_output.write_text("keep me", encoding="utf-8")
        with redirect_stderr(StringIO()):
            self.assertEqual(meter.main([*args[:-1], str(non_json_output)]), 1)
        self.assertEqual(non_json_output.read_text(encoding="utf-8"), "keep me")
        self.database.unlink()
        with redirect_stderr(StringIO()):
            self.assertEqual(meter.main(args), 1)
        self.assertEqual(output.read_bytes(), first)
        self.assertFalse(self.database.exists())


if __name__ == "__main__":
    unittest.main()
