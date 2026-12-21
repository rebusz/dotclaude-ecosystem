"""Refresh Codex token comparisons and preserve the first completed week."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

WEEK = timedelta(days=7)
METER = Path(__file__).resolve().with_name("codex_token_meter.py")


def utc_start(value: str) -> datetime:
    try:
        start = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected an ISO 8601 timestamp in UTC") from exc
    if start.utcoffset() != timedelta(0):
        raise argparse.ArgumentTypeError("expected an ISO 8601 timestamp in UTC")
    return start


def snapshot(cutoff: datetime, as_of: datetime, output: Path) -> dict:
    subprocess.run(
        [
            sys.executable, "-I", str(METER), "snapshot",
            "--cutoff", cutoff.isoformat(), "--baseline-days", "7",
            "--as-of", as_of.isoformat(), "--output", str(output),
        ],
        check=True,
    )
    return json.loads(output.read_text(encoding="utf-8"))


def publish(path: Path, content: str, staging: Path) -> None:
    pending = staging / path.name
    pending.write_text(content, encoding="utf-8")
    pending.replace(path)


def json_text(report: dict) -> str:
    return json.dumps(report, indent=2, allow_nan=False) + "\n"


def number(value: int | float | None) -> str:
    if value is None:
        return "—"
    pattern = ",d" if isinstance(value, int) else ",.2f"
    return format(value, pattern).replace(",", " ").replace(".", ",")


def markdown(report: dict) -> str:
    sections = (
        ("interim", "Wynik wstępny od uruchomienia"),
        ("completed_week", f"Zakończony tydzień {report.get('completed_week_number')}"),
        ("rolling", "Ostatnie 7 dni względem wcześniejszych 7 dni"),
    )
    status_labels = {
        "observed": "Dostępne obserwacje",
        "partial": "Niepełne dane z lokalnych sesji",
        "insufficient_data": "Za mało danych do porównania",
    }
    metrics = (
        ("calls", "Wywołania"),
        ("uncached_input_tokens", "Tokeny wejściowe spoza pamięci podręcznej"),
        ("output_tokens", "Tokeny wyjściowe"),
    )
    lines = [
        "# Zużycie tokenów Codex",
        "",
        "Dane obejmują obserwowane lokalne sesje Codex. Różnice mogą wynikać ze zmiany zadań, "
        "modeli lub użycia pamięci podręcznej, więc nie mierzą wpływu samych reguł.",
    ]
    for key, title in sections:
        if key not in report:
            continue
        comparison = report[key]
        before, after = comparison["baseline"], comparison["post"]
        lines.extend(["", f"## {title}", "", status_labels[comparison["status"]], ""])
        for label, period in (("Przed", before), ("Po", after)):
            start = period["start_inclusive"].replace("+00:00", "Z")
            end = period["end_exclusive"].replace("+00:00", "Z")
            lines.append(f"- {label} od `{start}` do `{end}` (koniec wyłączny)")
        if key == "interim":
            lines.extend(["", "Okres po uruchomieniu jest jeszcze krótszy niż okres odniesienia."])
        lines.extend([
            "",
            "| Miara | Przed | Po | Zmiana |",
            "| --- | ---: | ---: | ---: |",
        ])
        for basis, suffix in (("totals", ""), ("per_call", " / wywołanie"), ("per_observed_session", " / sesja")):
            for metric, name in metrics:
                if basis == "per_call" and metric == "calls":
                    continue
                initial, final = ((period[basis] or {}).get(metric) for period in (before, after))
                delta = comparison["observed_delta"].get(basis, {}).get(metric) or {}
                absolute = delta.get("absolute")
                percent = delta.get("percent")
                change = number(absolute)
                if percent is not None:
                    change += f" ({number(percent)}%)"
                lines.append(f"| {name}{suffix} | {number(initial)} | {number(final)} | {change} |")
    return "\n".join(lines) + "\n"


def refresh(start: datetime, now: datetime, directory: Path) -> None:
    if now < start:
        raise ValueError("start is later than the current UTC time")
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / "week-1.json"
    latest = directory / "latest.json"
    week = (now - start) // WEEK

    with tempfile.TemporaryDirectory(prefix=".token-report-", dir=directory) as temporary:
        staging = Path(temporary)
        cache = {}

        def measure(cutoff: datetime, as_of: datetime) -> dict:
            window = (cutoff, as_of)
            if window not in cache:
                cache[window] = snapshot(cutoff, as_of, staging / "snapshot.json")
            return cache[window]

        report = {"schema_version": 1, "start": start.isoformat(), "as_of": now.isoformat()}
        if week == 0:
            report["interim"] = measure(start, now)
        else:
            first_window = (start, start + WEEK)
            if archive.exists():
                first_week = json.loads(archive.read_text(encoding="utf-8"))
                if (first_week.get("cutoff"), first_week.get("as_of")) != tuple(
                    boundary.isoformat() for boundary in first_window
                ):
                    raise ValueError(f"{archive} does not match the first installed week")
                cache[first_window] = first_week
            else:
                publish(archive, json_text(measure(*first_window)), staging)

            completed_end = start + week * WEEK
            report["completed_week_number"] = week
            report["completed_week"] = measure(completed_end - WEEK, completed_end)
            report["rolling"] = measure(now - WEEK, now)

        summary = markdown(report)
        publish(latest, json_text(report), staging)
        publish(directory / "report.md", summary, staging)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=utc_start, help="Install time in ISO 8601 UTC")
    parser.add_argument("--directory", required=True, type=Path, help="JSON report directory")
    args = parser.parse_args(argv)
    try:
        refresh(args.start, datetime.now(timezone.utc), args.directory)
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except (OSError, OverflowError, ValueError) as exc:
        print(f"token report failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
