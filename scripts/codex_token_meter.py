#!/usr/bin/env python3
"""Measure observed Codex token usage from local, indexed rollout events."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from math import floor
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

METRICS = (
    "calls",
    "input_tokens",
    "cached_input_tokens",
    "uncached_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)
PERIODS = ("baseline", "post")


def utc_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("timestamp requires an explicit UTC offset")
    return timestamp.astimezone(timezone.utc)


def local_path(raw: str) -> Path:
    if not isinstance(raw, str) or not raw:
        raise ValueError("missing local path")
    normalized = raw.replace("\\", "/")
    # The Windows database uses both plain and extended drive-letter paths.
    if normalized.startswith("//?/"):
        normalized = normalized[4:]
        if not re.match(r"^[A-Za-z]:/", normalized):
            raise ValueError("unsupported extended path")
    if normalized.startswith("//"):
        raise ValueError("network and device paths are not supported")
    path = Path(normalized)
    parts = path.parts[1:] if path.anchor else path.parts
    is_reserved = getattr(os.path, "isreserved", lambda value: Path(value).is_reserved())
    if any(part.endswith((".", " ")) or ":" in part or is_reserved(part) for part in parts):
        raise ValueError("invalid local path component")
    return path


def check_unredirected(paths: list[Path]) -> None:
    for path in paths:
        metadata = path.lstat()
        attributes = getattr(metadata, "st_file_attributes", 0)
        if stat.S_ISLNK(metadata.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("redirected paths are not supported")


def rollout_file(codex_home: Path, raw_path: str) -> Path:
    path = codex_home / local_path(raw_path)
    relative = path.relative_to(codex_home)
    if path.suffix.lower() != ".jsonl" or not relative.parts:
        raise ValueError("invalid rollout path")
    parents = reversed(path.parents[:len(relative.parts) - 1])
    check_unredirected([*parents, path])
    if not path.is_file():
        raise ValueError("rollout path must identify a regular file")
    return path


def usage_counts(value: dict[str, Any]) -> Counter:
    fields = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")
    counts = {field: value.get(field) for field in fields}
    counts["reasoning_output_tokens"] = value.get("reasoning_output_tokens", 0)
    if any(type(count) is not int or count < 0 for count in counts.values()):
        raise ValueError("invalid token fields")
    counts["uncached_input_tokens"] = counts["input_tokens"] - counts["cached_input_tokens"]
    # Some producers log reasoning separately. Recorded total distinguishes that shape
    # from output that already includes reasoning.
    counts["output_tokens"] = counts["total_tokens"] - counts["input_tokens"]
    if (
        counts["uncached_input_tokens"] < 0
        or counts["output_tokens"] < counts["reasoning_output_tokens"]
        or counts["output_tokens"] not in (
            value["output_tokens"], value["output_tokens"] + counts["reasoning_output_tokens"]
        )
    ):
        raise ValueError("inconsistent token fields")
    return Counter(counts)


def read_rollout(
    path: Path, baseline_start: datetime, cutoff: datetime, as_of: datetime
) -> tuple[dict[str, Counter], dict[str, Counter], Counter, int]:
    usage = {period: Counter() for period in PERIODS}
    issues = {period: Counter() for period in PERIODS}
    unplaced = Counter()
    previous = Counter()
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            if '"token_count"' not in line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                unplaced["invalid_event"] += 1
                continue
            if not isinstance(item, dict):
                continue
            payload = item.get("payload")
            if item.get("type") != "event_msg" or not isinstance(payload, dict):
                continue
            if payload.get("type") != "token_count":
                continue
            try:
                timestamp = utc_timestamp(item["timestamp"])
            except (AttributeError, KeyError, TypeError, ValueError):
                timestamp = None
            if timestamp is None:
                event_issues = unplaced
            elif baseline_start <= timestamp < as_of:
                event_issues = issues["baseline" if timestamp < cutoff else "post"]
            else:
                event_issues = Counter()

            info = payload.get("info")
            if info is None:
                # Rate-limit notices can carry no usage and are separate from calls.
                event_issues["notifications_without_usage"] += 1
                continue
            try:
                current = usage_counts(info["total_token_usage"])
            except (AttributeError, KeyError, TypeError, ValueError):
                event_issues["invalid_usage"] += 1
                continue
            if current == previous:
                event_issues["repeated_snapshots"] += 1
                continue
            increment = Counter({key: current[key] - previous[key] for key in current})
            previous = current
            try:
                last_call = usage_counts(info["last_token_usage"])
            except (AttributeError, KeyError, TypeError, ValueError):
                event_issues["invalid_usage"] += 1
                continue
            if increment != last_call:
                event_issues["unverified_increment"] += 1
                continue
            if timestamp is None:
                unplaced["missing_timestamp"] += 1
            elif baseline_start <= timestamp < as_of:
                period = "baseline" if timestamp < cutoff else "post"
                usage[period].update(increment)
                usage[period]["calls"] += 1

    return usage, issues, unplaced, previous["total_tokens"]


def ratio(numerator: int, denominator: int | float) -> float | None:
    return numerator / denominator if denominator else None


def summarize(sessions: list[dict[str, Any]], start: datetime, end: datetime) -> dict[str, Any]:
    totals = Counter()
    coverage = Counter()
    measured = 0
    for session in sessions:
        coverage.update(session["coverage"])
        if session["totals"] is not None:
            measured += 1
            totals.update(session["totals"])
    days = (end - start).total_seconds() / 86400
    return {
        "start_inclusive": start.isoformat(),
        "end_exclusive": end.isoformat(),
        "duration_days": days,
        "observed_sessions": measured,
        "indexed_sessions_with_coverage_entries": len(sessions),
        "totals": {key: totals[key] for key in METRICS} if measured else None,
        "per_observed_session": {key: ratio(totals[key], measured) for key in METRICS},
        "per_call": {key: ratio(totals[key], totals["calls"]) for key in METRICS if key != "calls"},
        "per_day": {key: ratio(totals[key], days) if measured else None for key in METRICS},
        "cached_input_share": ratio(totals["cached_input_tokens"], totals["input_tokens"]),
        "sessions": sessions,
        "coverage": dict(coverage),
    }


def build_snapshot(
    codex_home: Path, baseline_days: int, cutoff: datetime, as_of: datetime
) -> dict[str, Any]:
    if baseline_days < 1:
        raise ValueError("baseline-days must be at least 1")
    if as_of < cutoff:
        raise ValueError("as-of must be at or after cutoff")
    baseline_start = cutoff - timedelta(days=baseline_days)
    codex_home = local_path(str(codex_home.absolute()))
    check_unredirected([*reversed(codex_home.parents), codex_home])
    db = codex_home / "state_5.sqlite"
    check_unredirected([db])
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=5)) as connection:
        rows = connection.execute(
            "SELECT id, rollout_path, created_at, updated_at, tokens_used FROM threads "
            "WHERE updated_at >= ? AND created_at <= ? ORDER BY id",
            (floor(baseline_start.timestamp()), floor(as_of.timestamp())),
        ).fetchall()

    sessions: dict[str, list[dict[str, Any]]] = {period: [] for period in PERIODS}
    for thread_id, rollout_path, created, updated, indexed_total in rows:
        try:
            path = rollout_file(codex_home, rollout_path)
            usage, issues, unplaced, rollout_total = read_rollout(path, baseline_start, cutoff, as_of)
        except (OSError, TypeError, ValueError) as exc:
            usage = {period: Counter() for period in PERIODS}
            issues = {period: Counter() for period in PERIODS}
            issue = "unreadable_rollout" if isinstance(exc, OSError) else "invalid_rollout_path"
            unplaced = Counter({issue: 1})
        else:
            if rollout_total < indexed_total:
                unplaced["index_ahead_of_rollout"] += 1
            elif not rollout_total:
                unplaced["threads_without_recorded_usage"] += 1
        session_id = hashlib.sha256(thread_id.encode("utf-8")).hexdigest()
        for period, start, end in (
            ("baseline", baseline_start, cutoff),
            ("post", cutoff, as_of),
        ):
            observed = usage[period]
            # Index timestamps are second-granularity. Apply whole-thread issues
            # to each period the thread could have overlapped.
            if end > start and created < end.timestamp() and updated + 1 > start.timestamp():
                issues[period].update(unplaced)
            if not observed and not issues[period]:
                continue
            sessions[period].append(
                {
                    "session_id": session_id,
                    "totals": {key: observed[key] for key in METRICS} if observed else None,
                    "per_call": {
                        key: ratio(observed[key], observed["calls"]) for key in METRICS if key != "calls"
                    },
                    "cached_input_share": ratio(observed["cached_input_tokens"], observed["input_tokens"]),
                    "coverage": dict(issues[period]),
                }
            )

    baseline = summarize(sessions["baseline"], baseline_start, cutoff)
    post = summarize(sessions["post"], cutoff, as_of)
    diagnostics = {"notifications_without_usage", "repeated_snapshots", "threads_without_recorded_usage"}
    has_gaps = any(summary["coverage"].keys() - diagnostics for summary in (baseline, post))
    if has_gaps:
        status = "partial"
    elif not baseline["observed_sessions"] or not post["observed_sessions"]:
        status = "insufficient_data"
    else:
        status = "observed"

    observed_delta = {}
    for basis in ("per_observed_session", "per_call", "per_day"):
        deltas = {}
        for name, before in baseline[basis].items():
            after = post[basis][name]
            deltas[name] = (
                None if before is None or after is None else {
                    "absolute": after - before,
                    "percent": (after - before) / before * 100 if before else None,
                }
            )
        observed_delta[basis] = deltas

    return {
        "schema_version": 1,
        "cutoff": cutoff.isoformat(),
        "as_of": as_of.isoformat(),
        "status": status,
        "scope": "Local indexed Codex rollouts. Session identifiers are SHA-256 digests.",
        "interpretation": (
            "Observed post-minus-baseline differences describe the available calls. "
            "Workload, model, cache and session mix may change, so differences do not establish causal savings. "
            "A call is an advancing token_count snapshot corroborated by its recorded last usage."
        ),
        "coverage": {"indexed_candidate_sessions": len(rows), "has_gaps": has_gaps},
        "baseline": baseline,
        "post": post,
        "observed_delta": observed_delta,
    }


def write_snapshot(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temp_path = Path(stream.name)
    try:
        with stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write("\n")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("snapshot", help="Measure two periods around a fixed UTC cutoff")
    snapshot.add_argument("--cutoff", required=True, help="ISO 8601 timestamp with UTC offset")
    snapshot.add_argument("--as-of", help="Exclusive end in ISO 8601, default now in UTC")
    snapshot.add_argument("--baseline-days", type=int, default=7)
    snapshot.add_argument("--codex-home", type=Path, default=Path.home() / ".codex")
    snapshot.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        output = local_path(args.output)
        if output.suffix.lower() != ".json":
            raise ValueError("output must be a .json file")
        cutoff = utc_timestamp(args.cutoff)
        as_of = utc_timestamp(args.as_of) if args.as_of else datetime.now(timezone.utc)
        report = build_snapshot(args.codex_home, args.baseline_days, cutoff, as_of)
        write_snapshot(output, report)
    except (OSError, OverflowError, sqlite3.Error, ValueError) as exc:
        print(f"snapshot failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
