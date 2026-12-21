from __future__ import annotations

import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import codex_token_report as reporting  # noqa: E402


class CodexTokenReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.start = datetime(2026, 12, 21, 15, 30, tzinfo=timezone.utc)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.windows = []

    def meter(self, arguments: list[str], *, check: bool) -> None:
        self.assertTrue(check)
        self.assertEqual(arguments[:4], [sys.executable, "-I", str(reporting.METER), "snapshot"])
        options = dict(zip(arguments[4::2], arguments[5::2]))
        self.assertEqual(options["--baseline-days"], "7")
        cutoff = datetime.fromisoformat(options["--cutoff"])
        as_of = datetime.fromisoformat(options["--as-of"])
        self.windows.append((cutoff, as_of))

        def period(start: datetime, end: datetime) -> dict:
            return {
                "start_inclusive": start.isoformat(),
                "end_exclusive": end.isoformat(),
                "totals": None,
                "per_call": {},
                "per_observed_session": {},
            }

        snapshot = {
            "cutoff": cutoff.isoformat(),
            "as_of": as_of.isoformat(),
            "status": "insufficient_data",
            "baseline": period(cutoff - reporting.WEEK, cutoff),
            "post": period(cutoff, as_of),
            "observed_delta": {},
        }
        Path(options["--output"]).write_text(json.dumps(snapshot), encoding="utf-8")

    def read_latest(self) -> dict:
        return json.loads((self.directory / "latest.json").read_text(encoding="utf-8"))

    def test_interim_then_exact_first_boundary(self) -> None:
        interim_end = self.start + timedelta(days=4, hours=2)
        first_end = self.start + reporting.WEEK
        archive = self.directory / "week-1.json"
        with patch.object(reporting.subprocess, "run", side_effect=self.meter):
            reporting.refresh(self.start, interim_end, self.directory)
            self.assertEqual(self.windows, [(self.start, interim_end)])
            self.assertFalse(archive.exists())
            report = self.read_latest()
            baseline = report["interim"]["baseline"]
            self.assertEqual(baseline["start_inclusive"], (self.start - reporting.WEEK).isoformat())
            self.assertEqual(baseline["end_exclusive"], self.start.isoformat())
            summary = (self.directory / "report.md").read_text(encoding="utf-8")
            self.assertIn("Wynik wstępny", summary)
            self.assertIn("Za mało danych", summary)

            reporting.refresh(self.start, first_end, self.directory)

        self.assertEqual(self.windows, [(self.start, interim_end), (self.start, first_end)])
        report = self.read_latest()
        self.assertNotIn("interim", report)
        self.assertEqual(report["completed_week_number"], 1)
        self.assertEqual(report["completed_week"], report["rolling"])
        self.assertEqual(report["completed_week"], json.loads(archive.read_text(encoding="utf-8")))

    def test_missed_first_week_preserves_archive_and_keeps_windows_bounded(self) -> None:
        first_end = self.start + reporting.WEEK
        second_end = first_end + reporting.WEEK
        now = second_end + timedelta(days=2)
        archive = self.directory / "week-1.json"
        with patch.object(reporting.subprocess, "run", side_effect=self.meter):
            reporting.refresh(self.start, now, self.directory)
            self.assertEqual(self.windows, [
                (self.start, first_end),
                (first_end, second_end),
                (now - reporting.WEEK, now),
            ])
            saved = archive.read_bytes()
            self.assertEqual(self.read_latest()["completed_week_number"], 2)
            self.windows.clear()
            next_now = now + timedelta(days=1)
            reporting.refresh(self.start, next_now, self.directory)

        self.assertEqual(self.windows, [(first_end, second_end), (next_now - reporting.WEEK, next_now)])
        self.assertEqual(archive.read_bytes(), saved)

    def test_meter_failure_returns_exit_status_and_preserves_latest(self) -> None:
        latest = self.directory / "latest.json"
        latest.write_text("prior report", encoding="utf-8")
        args = ["--start", self.start.isoformat(), "--directory", str(self.directory)]
        with patch.object(reporting, "datetime", wraps=datetime) as clock:
            clock.now.return_value = self.start + timedelta(days=2)
            with patch.object(reporting.subprocess, "run", side_effect=subprocess.CalledProcessError(19, [])):
                self.assertEqual(reporting.main(args), 19)
        self.assertEqual(latest.read_text(encoding="utf-8"), "prior report")
