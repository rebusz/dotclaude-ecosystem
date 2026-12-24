#!/usr/bin/env python3
"""Bounded cleanup for state owned by the session lifecycle hooks."""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from session_state import (
    append_hook_error,
    atomic_write_bytes,
    exception_detail,
    read_session_binding,
)


RETENTION_DAYS = 7
# Only `/curator` writes consumed_at (surfacing into a session is not the
# operator reading it -- design C4, kept). In practice nothing is ever curated:
# on 2026-10-17 the live box held 1632 verdicts, 0 consumed, so this bound was
# the only exit and every SessionStart read all of them to find 0 candidates
# (~100 ms). 30 days stays well past RETENTION_DAYS and caps that backlog at
# about a month (Slice F items 1-2).
VERDICT_OUTER_BOUND_DAYS = 30
MAX_VERDICT_BYTES = 64 * 1024
MAX_SCAN_FILES = 5000
MAX_CURSOR_BYTES = 1024
SCAN_CURSOR_SCHEMA = "session.reaper.cursor.v1"
SCAN_CURSOR_NAME = ".session_reaper_cursor.json"
OWNED_PREFIXES = (
    "turn_counter_",
    "session_plan_",
    "session_binding_",
    "session_verdict_",
    "session_verdict_lock_",
)


@dataclass(frozen=True)
class _Candidate:
    priority_timestamp: float
    name: str
    path: Path


@dataclass(frozen=True)
class _NewestFirst:
    candidate: _Candidate

    def __lt__(self, other: _NewestFirst) -> bool:
        mine = (self.candidate.priority_timestamp, self.candidate.name)
        theirs = (other.candidate.priority_timestamp, other.candidate.name)
        return mine > theirs


def _session_id(name: str) -> str | None:
    if name.startswith("turn_counter_"):
        return name.removeprefix("turn_counter_") or None
    if name.startswith("session_plan_") and name.endswith(".json"):
        return name.removeprefix("session_plan_").removesuffix(".json") or None
    if name.startswith("session_binding_") and name.endswith(".json"):
        return name.removeprefix("session_binding_").removesuffix(".json") or None
    if name.startswith("session_verdict_") and name.endswith(".json"):
        return name.removeprefix("session_verdict_").removesuffix(".json") or None
    if name.startswith("session_verdict_lock_"):
        return name.removeprefix("session_verdict_lock_") or None
    return None


def _read_verdict(path: Path) -> dict[str, Any] | None:
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_VERDICT_BYTES:
            return None
        value = json.loads(raw)
        return value if isinstance(value, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def _should_delete_verdict(
    path: Path,
    *,
    modified: datetime,
    retention_cutoff: datetime,
    outer_cutoff: datetime,
) -> bool:
    verdict = _read_verdict(path)
    created = _verdict_created_at(verdict, modified=modified)
    if created < outer_cutoff:
        return True
    return (
        verdict is not None
        and bool(verdict.get("consumed_at"))
        and modified < retention_cutoff
    )


def _verdict_created_at(
    verdict: dict[str, Any] | None,
    *,
    modified: datetime,
) -> datetime:
    if verdict is None:
        return modified
    raw_created = verdict.get("created_at")
    if isinstance(raw_created, str):
        try:
            created = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
            return created if created.tzinfo is not None else created.replace(tzinfo=UTC)
        except ValueError:
            pass
    return modified


def _verdict_past_outer_bound(
    path: Path,
    *,
    modified: datetime,
    outer_cutoff: datetime,
) -> bool:
    return _verdict_created_at(
        _read_verdict(path),
        modified=modified,
    ) < outer_cutoff


def _binding_transcript_is_fresh(
    session_id: str,
    *,
    state_dir: Path,
    retention_cutoff: datetime,
) -> bool:
    binding = read_session_binding(session_id, state_dir=state_dir)
    if binding is None:
        return False
    try:
        transcript_modified = datetime.fromtimestamp(
            Path(binding["transcript_path"]).stat().st_mtime,
            tz=UTC,
        )
    except (KeyError, OSError, TypeError, ValueError):
        return False
    return transcript_modified >= retention_cutoff


def _retain_oldest(
    heap: list[_NewestFirst],
    candidate: _Candidate,
    *,
    limit: int,
) -> None:
    import heapq

    item = _NewestFirst(candidate)
    if len(heap) < limit:
        heapq.heappush(heap, item)
        return
    newest_retained = heap[0].candidate
    if (candidate.priority_timestamp, candidate.name) < (
        newest_retained.priority_timestamp,
        newest_retained.name,
    ):
        heapq.heapreplace(heap, item)


def _candidate_window(
    state_dir: Path,
    *,
    limit: int,
    after_key: tuple[float, str] | None,
    live_session_ids: set[str],
    retention_cutoff: datetime,
    outer_cutoff: datetime,
) -> tuple[list[_Candidate], bool, int]:
    """Return a fair bounded window of currently deletable candidates."""

    limit = max(1, limit)
    after_heap: list[_NewestFirst] = []
    wrap_heap: list[_NewestFirst] = []
    eligible_count = 0
    skipped_live = 0
    live = set(live_session_ids)
    binding_liveness: dict[str, bool] = {}
    with os.scandir(state_dir) as iterator:
        for entry in iterator:
            if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                continue
            if not entry.name.startswith(OWNED_PREFIXES):
                continue
            try:
                modified_timestamp = entry.stat(follow_symlinks=False).st_mtime
            except FileNotFoundError:
                continue
            path = Path(entry.path)
            session_id = _session_id(entry.name)
            if session_id is None:
                continue
            modified = datetime.fromtimestamp(modified_timestamp, tz=UTC)
            is_verdict = entry.name.startswith("session_verdict_") and entry.name.endswith(
                ".json"
            )
            verdict = _read_verdict(path) if is_verdict else None
            verdict_created = (
                _verdict_created_at(verdict, modified=modified)
                if is_verdict
                else modified
            )
            verdict_hard_expired = is_verdict and verdict_created < outer_cutoff
            delete = (
                entry.name.startswith(
                    (
                        "turn_counter_",
                        "session_plan_",
                        "session_binding_",
                        "session_verdict_lock_",
                    )
                )
                and modified < retention_cutoff
            )
            if is_verdict:
                delete = verdict_hard_expired or (
                    verdict is not None
                    and bool(verdict.get("consumed_at"))
                    and modified < retention_cutoff
                )
            if not delete:
                continue
            if session_id not in live and not verdict_hard_expired:
                is_fresh = binding_liveness.get(session_id)
                if is_fresh is None:
                    is_fresh = _binding_transcript_is_fresh(
                        session_id,
                        state_dir=state_dir,
                        retention_cutoff=retention_cutoff,
                    )
                    binding_liveness[session_id] = is_fresh
                if is_fresh:
                    live.add(session_id)
            if session_id in live and not verdict_hard_expired:
                skipped_live += 1
                continue
            candidate = _Candidate(
                priority_timestamp=verdict_created.timestamp(),
                name=entry.name,
                path=path,
            )
            eligible_count += 1
            _retain_oldest(wrap_heap, candidate, limit=limit)
            candidate_key = (candidate.priority_timestamp, candidate.name)
            if after_key is None or candidate_key > after_key:
                _retain_oldest(after_heap, candidate, limit=limit)
    after_candidates = sorted(
        (item.candidate for item in after_heap),
        key=lambda item: (item.priority_timestamp, item.name),
    )
    if len(after_candidates) < limit:
        selected_names = {item.name for item in after_candidates}
        wrap_candidates = sorted(
            (item.candidate for item in wrap_heap),
            key=lambda item: (item.priority_timestamp, item.name),
        )
        after_candidates.extend(
            item
            for item in wrap_candidates
            if item.name not in selected_names
        )
    return after_candidates[:limit], eligible_count > limit, skipped_live


def _scan_cursor_path(state_dir: Path) -> Path:
    return state_dir / SCAN_CURSOR_NAME


def _read_scan_cursor(state_dir: Path) -> tuple[float, str] | None:
    path = _scan_cursor_path(state_dir)
    try:
        if path.is_symlink():
            return None
        raw = path.read_bytes()
        if len(raw) > MAX_CURSOR_BYTES:
            return None
        value = json.loads(raw)
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return None
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != SCAN_CURSOR_SCHEMA
        or not isinstance(value.get("after_priority"), (int, float))
        or not isinstance(value.get("after_name"), str)
    ):
        return None
    priority = float(value["after_priority"])
    if not math.isfinite(priority):
        return None
    return priority, value["after_name"]


def _write_scan_cursor(state_dir: Path, candidate: _Candidate) -> None:
    payload = (
        json.dumps(
            {
                "schema_version": SCAN_CURSOR_SCHEMA,
                "after_priority": candidate.priority_timestamp,
                "after_name": candidate.name,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")
    if len(payload) > MAX_CURSOR_BYTES:
        raise ValueError("reaper cursor exceeds size bound")
    atomic_write_bytes(_scan_cursor_path(state_dir), payload)


def reap_state(
    *,
    state_dir: Path,
    current_session_id: str,
    live_session_ids: set[str] | None,
    now: datetime | None = None,
    retention_days: int = RETENTION_DAYS,
    verdict_outer_bound_days: int = VERDICT_OUTER_BOUND_DAYS,
    max_files: int = 200,
    time_budget_s: float = 0.15,
) -> dict[str, int | bool]:
    """Delete only old owned state, respecting liveness and verdict delivery.

    Candidate selection is a complete bounded-memory pass so directory order
    cannot starve old files. ``time_budget_s`` bounds the subsequent evidence
    and deletion phase; the caller separately bounds the full hook wall time.
    """

    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    retention_cutoff = current - timedelta(days=max(1, retention_days))
    outer_cutoff = current - timedelta(days=max(retention_days + 1, verdict_outer_bound_days))
    live = set(live_session_ids or ())
    live.add(current_session_id)
    summary: dict[str, int | bool] = {
        "scanned": 0,
        "deleted": 0,
        "skipped_live": 0,
        "errors": 0,
        "time_budget_hit": False,
        "file_limit_hit": False,
    }

    try:
        entries, candidate_limit_hit, scan_skipped_live = _candidate_window(
            state_dir,
            limit=MAX_SCAN_FILES,
            after_key=_read_scan_cursor(state_dir),
            live_session_ids=live,
            retention_cutoff=retention_cutoff,
            outer_cutoff=outer_cutoff,
        )
        summary["file_limit_hit"] = candidate_limit_hit
        summary["skipped_live"] = scan_skipped_live
    except FileNotFoundError:
        return summary
    except OSError as exc:
        append_hook_error("REAPER_SCAN_FAILED", exception_detail(exc), state_dir=state_dir)
        summary["errors"] = 1
        return summary

    # Start the clock after the scan. Its cost grows with the backlog, so charging
    # it here left one deletion per run and the backlog could only grow.
    deadline = time.perf_counter() + max(0.001, time_budget_s)
    binding_liveness: dict[str, bool] = {}
    last_scanned: _Candidate | None = None
    for candidate in entries:
        if int(summary["scanned"]) > 0 and time.perf_counter() >= deadline:
            summary["time_budget_hit"] = True
            break
        if int(summary["deleted"]) >= max(0, max_files):
            summary["file_limit_hit"] = True
            break
        summary["scanned"] = int(summary["scanned"]) + 1
        last_scanned = candidate
        path = candidate.path
        session_id = _session_id(path.name)
        if session_id is None:
            continue
        # The scan can take seconds; a session may have rewritten its file since.
        try:
            modified_timestamp = path.stat(follow_symlinks=False).st_mtime
        except FileNotFoundError:
            continue
        except OSError as exc:
            summary["errors"] = int(summary["errors"]) + 1
            append_hook_error(
                "REAPER_STAT_FAILED",
                f"{path.name}:{type(exc).__name__}",
                state_dir=state_dir,
            )
            continue
        if session_id not in live:
            is_fresh = binding_liveness.get(session_id)
            if is_fresh is None:
                is_fresh = _binding_transcript_is_fresh(
                    session_id,
                    state_dir=state_dir,
                    retention_cutoff=retention_cutoff,
                )
                binding_liveness[session_id] = is_fresh
            if is_fresh:
                live.add(session_id)
        modified = datetime.fromtimestamp(modified_timestamp, tz=UTC)
        is_verdict = path.name.startswith("session_verdict_") and path.name.endswith(".json")
        verdict_hard_expired = is_verdict and _verdict_past_outer_bound(
            path,
            modified=modified,
            outer_cutoff=outer_cutoff,
        )
        if session_id in live and not verdict_hard_expired:
            summary["skipped_live"] = int(summary["skipped_live"]) + 1
            continue
        delete = (
            path.name.startswith(
                (
                    "turn_counter_",
                    "session_plan_",
                    "session_binding_",
                    "session_verdict_lock_",
                )
            )
            and modified < retention_cutoff
        )
        if is_verdict:
            delete = _should_delete_verdict(
                path,
                modified=modified,
                retention_cutoff=retention_cutoff,
                outer_cutoff=outer_cutoff,
            )
        if not delete:
            continue
        try:
            path.unlink()
            summary["deleted"] = int(summary["deleted"]) + 1
        except FileNotFoundError:
            continue
        except OSError as exc:
            summary["errors"] = int(summary["errors"]) + 1
            append_hook_error(
                "REAPER_DELETE_FAILED",
                f"{path.name}:{type(exc).__name__}",
                state_dir=state_dir,
            )
    if last_scanned is not None:
        try:
            _write_scan_cursor(state_dir, last_scanned)
        except (OSError, ValueError) as exc:
            summary["errors"] = int(summary["errors"]) + 1
            append_hook_error("REAPER_CURSOR_WRITE_FAILED", exception_detail(exc), state_dir=state_dir)
    return summary
