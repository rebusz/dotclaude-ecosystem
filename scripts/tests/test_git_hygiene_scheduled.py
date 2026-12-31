"""A run without a usable report must be logged as ALARM (2026-12-26: Task Scheduler killed the
report at its time limit and the wrapper logged two empty reports as [ok])."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

WRAPPER = Path(__file__).parent.parent / "git_hygiene_scheduled.ps1"

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell wrapper")


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ("print('TOTALS: {}')", "[ok]", "TOTALS: {}"),
        ("print('  ! PRIMARY drift'); print('TOTALS: {}')", "[ALARM]", "TOTALS: {}"),
        ("pass", "[ALARM]", "report has no TOTALS line"),
        ("print('TOTALS: {}'); raise SystemExit(3)", "[ALARM]", "exit code 3"),
        ("import time; print('partial', flush=True); time.sleep(60)", "[ALARM]", "timed out after 5 s"),
    ],
)
def test_summary_status(tmp_path: Path, body: str, status: str, detail: str) -> None:
    script = tmp_path / "fake report.py"
    script.write_text(body + "\n", encoding="utf-8")
    repo = tmp_path / "some repo"
    repo.mkdir()
    state = tmp_path / "state"
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WRAPPER),
         "-Script", str(script), "-StateDir", str(state), "-Repos", str(repo),
         "-RepoTimeoutSeconds", "5"],
        check=True, capture_output=True, timeout=50,
        env={**os.environ, "USERPROFILE": str(tmp_path)},  # keeps the real idea_digest out of the test
    )
    line = next(ln for ln in (state / "summary.log").read_text(encoding="utf-8-sig").splitlines()
                if str(repo) in ln)
    assert status in line and detail in line
    report = next(state.glob("report-latest_*.txt")).read_text(encoding="utf-8-sig")
    assert ("REPORT FAILED" in report) == ("TOTALS: {}" not in line)
