#!/usr/bin/env python3
"""Synchronize managed Claude/Codex instruction blocks from agent-rules sources.

The script is intentionally conservative:
- source files are read from a git-tracked source tree
- only versioned AGENT-RULES managed blocks are edited
- malformed markers fail closed
- writes are lock-protected and atomic

Default source root:
    D:/dotclaude/dotclaude-ecosystem/agent-rules
"""
from __future__ import annotations

import argparse
import codecs
from contextlib import ExitStack, contextmanager
import difflib
import hashlib
import json
import os
import platform
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

BEGIN = "<!-- BEGIN AGENT-RULES:shared:v1 -->"
END = "<!-- END AGENT-RULES:shared:v1 -->"
DEFAULT_SOURCE_ROOT = Path("D:/dotclaude/dotclaude-ecosystem/agent-rules")
TSIGNAL_REPO = Path("D:/APPS/Tsignal 5.0")
LOCK_TIMEOUT_S = 10.0
# Read at import, so the record names the copy that runs, not a later edit of it.
SCRIPT = {
    "path": str(Path(__file__).resolve()),
    "sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    "python": platform.python_version(),
}
RESOLVED = {"committed", "rolled_back"}


class SyncError(RuntimeError):
    """Fatal sync error."""


class DriftError(SyncError):
    """Target has drift or is missing a managed block."""


@dataclass(frozen=True)
class TargetSpec:
    name: str
    path: Path
    sources: tuple[Path, ...]
    line_limit: int | None = None
    byte_limit: int | None = None
    default_title: str | None = None


@dataclass
class TargetResult:
    spec: TargetSpec
    changed: bool
    backup_path: Path | None = None
    checksum: str = ""
    message: str = ""
    file_sha256: str = ""


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SyncError(f"{path}: not valid UTF-8") from exc
    except OSError as exc:
        raise SyncError(f"{path}: cannot read ({exc})") from exc


@dataclass(frozen=True)
class Image:
    data: bytes | None
    mode: int = 0
    identity: tuple[int, int, int] | None = None

    @property
    def digest(self) -> str | None:
        return None if self.data is None else hashlib.sha256(self.data).hexdigest()


@dataclass
class Plan:
    result: TargetResult
    before: Image
    payload: bytes
    installed: Image | None = None
    op_id: str = ""

    @property
    def path(self) -> Path:
        return self.result.spec.path


def _snapshot(path: Path) -> Image:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return Image(None)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise SyncError(f"{path}: expected an unlinked regular file")
    data = path.read_bytes()
    final = path.lstat()
    if (not os.path.samestat(info, final) or info.st_size != len(data)
            or info.st_mtime_ns != final.st_mtime_ns or info.st_mode != final.st_mode):
        raise SyncError(f"{path}: changed during read")
    return Image(data, stat.S_IMODE(info.st_mode), (info.st_dev, info.st_ino, info.st_mtime_ns))


def _expect(path: Path, expected: Image) -> None:
    if _snapshot(path) != expected:
        raise SyncError(f"{path}: concurrent edit or replacement, refusing to overwrite")


def _save(path: Path, data: bytes) -> None:
    handle = path.open("xb")
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        path.unlink(missing_ok=True)  # Ours: "xb" just created it. An empty lock would look foreign.
        raise
    if path.read_bytes() != data:
        raise SyncError(f"{path}: readback mismatch")


def _lock_state(path: Path, op_id: str) -> tuple[Path, bytes, str]:
    """The lock names its operation, so a leftover one can be attributed."""
    lock = path.parent / f".{path.name}.agent-rules.lock"
    token = f"agent-rules operation {op_id}\n".encode()
    try:
        data = _snapshot(lock).data
    except (SyncError, OSError):
        return lock, token, "foreign"
    return lock, token, "absent" if data is None else "own" if data == token else "foreign"


@contextmanager
def _lock(path: Path, op_id: str):
    """Take the target lock, or adopt the one this same operation left behind.

    It is released only once the operation has a recorded outcome. Without one the
    lock stays, as after process death, so recovery can still be run or repeated.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + LOCK_TIMEOUT_S
    while True:
        lock, token, state = _lock_state(path, op_id)
        if state == "own":
            break
        try:
            _save(lock, token)
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise SyncError(f"{path}: lock timeout at {lock}")
            time.sleep(0.1)
    owner = _snapshot(lock)
    if owner.data != token:
        raise SyncError(f"{lock}: lock ownership lost")
    try:
        yield lock, owner
    finally:
        previous = sys.exc_info()[1]
        try:
            _expect(lock, owner)
            if _outcome(_operations_root() / op_id) in RESOLVED | {"incomplete"}:
                lock.unlink()
        except (SyncError, OSError) as exc:
            detail = f"{previous}. " if previous else ""
            raise SyncError(f"{detail}Lock release failed: {exc}") from exc


def _staging_prefix(path: Path, op_id: str) -> str:
    return f".{path.name}.{op_id}."


def _install_new(tmp: Path, path: Path) -> None:
    """Install an absent target. An intervening creation fails, it is not overwritten."""
    if os.name == "nt":
        os.rename(tmp, path)  # Refuses an existing destination and never leaves two names.
    else:
        os.link(tmp, path)
        tmp.unlink()


def _write_atomic(plan: Plan, lock: tuple[Path, Image], *, undo: bool = False) -> None:
    path = plan.path
    expected = plan.installed if undo else plan.before
    assert expected is not None
    data = plan.before.data if undo else plan.payload
    if data is None:
        _expect(*lock)
        _expect(path, expected)
        path.unlink()
        _expect(path, Image(None))
        return

    fd, name = tempfile.mkstemp(prefix=_staging_prefix(path, plan.op_id), suffix=".tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if plan.before.data is not None:
            os.chmod(tmp, plan.before.mode)
        staged = _snapshot(tmp)
        if staged.data != data:
            raise SyncError(f"{tmp}: staged bytes differ")
        _expect(*lock)
        _expect(path, expected)
        if not undo:
            plan.installed = staged
        if expected.data is None:
            _install_new(tmp, path)
        else:
            os.replace(tmp, path)
        _expect(path, staged)
    finally:
        tmp.unlink(missing_ok=True)


def _source_digest(parts: list[tuple[Path, str]]) -> str:
    h = hashlib.sha256()
    for rel, text in parts:
        h.update(str(rel).replace("\\", "/").encode("utf-8"))
        h.update(b"\0")
        h.update(text.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:16]


def render_block(
    source_root: Path, sources: tuple[Path, ...], *, frozen: dict[Path, Image] | None = None
) -> tuple[str, str]:
    parts: list[tuple[Path, str]] = []
    for rel in sources:
        source_path = source_root / rel
        if frozen is None:
            if not source_path.exists():
                raise SyncError(f"missing source file: {source_path}")
            text = _read_text(source_path)
        else:
            data = frozen[source_path].data
            if data is None:
                raise SyncError(f"missing source file: {source_path}")
            try:
                text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            except UnicodeDecodeError as exc:
                raise SyncError(f"{source_path}: not valid UTF-8") from exc
        text = text.strip()
        if not text:
            raise SyncError(f"empty source file: {source_path}")
        parts.append((rel, text))

    checksum = _source_digest(parts)
    body: list[str] = [
        f"<!-- Managed by sync_agent_rules.py; checksum={checksum} -->",
        "",
    ]
    for rel, text in parts:
        body.append(f"<!-- Source: {str(rel).replace(chr(92), '/')} -->")
        body.append(text)
        body.append("")
    return "\n".join(body).rstrip() + "\n", checksum


def find_managed_block(text: str) -> tuple[int, int] | None:
    lines = text.splitlines()
    begin_indexes: list[int] = []
    end_indexes: list[int] = []
    in_fence = False

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        if stripped in {BEGIN, END} and in_fence:
            raise SyncError(f"managed marker appears inside code fence at line {idx + 1}")
        if stripped == BEGIN:
            begin_indexes.append(idx)
        elif stripped == END:
            end_indexes.append(idx)

    if not begin_indexes and not end_indexes:
        return None
    if len(begin_indexes) != 1 or len(end_indexes) != 1:
        raise SyncError(
            f"managed marker count invalid: begin={len(begin_indexes)} end={len(end_indexes)}"
        )
    begin = begin_indexes[0]
    end = end_indexes[0]
    if begin >= end:
        raise SyncError(f"managed marker order invalid: begin line {begin + 1}, end line {end + 1}")
    return begin, end


def replace_or_insert_block(
    existing: str,
    rendered: str,
    init: bool,
    *,
    default_title: str | None = None,
) -> str:
    lines = existing.splitlines(keepends=True)
    block = find_managed_block(existing)
    newline = "\r\n" if "\r\n" in existing else "\r" if "\r" in existing else "\n"
    body = rendered.rstrip("\n").replace("\n", newline) + newline
    if block is not None:
        begin, end = block
        result = "".join(lines[:begin + 1]) + body + "".join(lines[end:])
    else:
        if not init:
            raise DriftError("managed block missing; rerun with --init-managed-blocks")
        title = ""
        if lines and lines[0].startswith("#"):
            title = lines.pop(0).rstrip("\r\n")
        elif not lines and default_title:
            title = default_title
        prefix = title + newline * 2 if title else ""
        result = prefix + BEGIN + newline + body + END + newline
        if lines:
            result += newline + "".join(lines)
    # A source containing markers or a fence crossing the boundary is invalid.
    find_managed_block(result)
    return result


def validate_constraints(spec: TargetSpec, text: str) -> None:
    if spec.line_limit is not None:
        line_count = len(text.splitlines())
        if line_count > spec.line_limit:
            raise SyncError(f"{spec.path}: {line_count} lines exceeds limit {spec.line_limit}")
    if spec.byte_limit is not None:
        byte_count = len(text.encode("utf-8"))
        if byte_count > spec.byte_limit:
            raise SyncError(f"{spec.path}: {byte_count} bytes exceeds limit {spec.byte_limit}")


def target_specs(source_root: Path, repo: Path | None) -> list[TargetSpec]:
    home = Path.home()
    specs = [
        TargetSpec(
            name="claude-global",
            path=home / ".claude" / "CLAUDE.md",
            sources=(Path("core.md"), Path("overlays/claude-global.md")),
            # Slice 0 kernel-slim guard (2026-06-27): fail-closed on regrowth.
            # Rendered CLAUDE.md = 15,005 B / 153 lines after the slim; these bound
            # the WHOLE file (managed block + manual tail). Re-adding a stale ~1KB/
            # ~16-line section trips the sync -> forces a kernel-vs-ref decision.
            line_limit=162,
            byte_limit=16000,
        ),
        TargetSpec(
            name="codex-global",
            path=home / ".codex" / "AGENTS.md",
            sources=(Path("core.md"), Path("overlays/codex-global.md")),
            byte_limit=32 * 1024,
        ),
        TargetSpec(
            name="cline-global",
            path=home / ".clinerules" / "agent-rules.md",
            sources=(Path("core.md"), Path("overlays/cline-global.md")),
            line_limit=190,
            byte_limit=20000,
            default_title="# Cline global agent rules",
        ),
        TargetSpec(
            name="antigravity-global",
            path=home / ".gemini" / "GEMINI.md",
            sources=(Path("core.md"), Path("overlays/antigravity-global.md")),
            line_limit=190,
            byte_limit=20000,
            default_title="# Antigravity global agent rules",
        ),
    ]

    if repo is not None:
        resolved = repo.resolve()
        specs.extend(repo_target_specs(resolved))
    return specs


@dataclass(frozen=True)
class RepoRuleSet:
    slug: str
    path: Path
    source_dir: Path = Path("repos/generic")


REPO_RULESETS: tuple[RepoRuleSet, ...] = (
    RepoRuleSet("tsignal-5.0", TSIGNAL_REPO, Path("repos/tsignal-5.0")),
    RepoRuleSet("tsu", Path("D:/APPS/TSU"), Path("repos/tsu")),
    RepoRuleSet("watchf", Path("D:/APPS/WatchF"), Path("repos/watchf")),
    RepoRuleSet("tsignallab", Path("D:/APPS/TsignalLAB")),
    RepoRuleSet("h10-flow", Path("D:/APPS/H10 Flow")),
    RepoRuleSet("hue-flow", Path("D:/APPS/Hue Flow")),
    RepoRuleSet("vavo-os", Path("D:/APPS/Vavo OS")),
    RepoRuleSet("tsignal-remote", Path("D:/APPS/Tsignal Remote")),
    RepoRuleSet("bnt-map", Path("D:/APPS/BNT Map")),
    RepoRuleSet("vavo-website", Path("D:/APPS/VAVO website")),
    RepoRuleSet("modly-3d-print", Path("D:/APPS/Modly 3D print")),
    RepoRuleSet("yegmap", Path("D:/APPS/YEGmap")),
    RepoRuleSet("garmin-flow", Path("D:/APPS/Garmin Flow")),
    RepoRuleSet("ernie-ai", Path("D:/APPS/Ernie AI")),
    RepoRuleSet("betf", Path("D:/APPS/BetF")),
)

TIER1_REPO_SLUGS = {
    "tsu",
    "watchf",
    "tsignallab",
    "h10-flow",
    "hue-flow",
    "vavo-os",
    "tsignal-remote",
    "bnt-map",
    "vavo-website",
    "modly-3d-print",
    "yegmap",
}

TIER2_REPO_SLUGS = {
    "garmin-flow",
    "ernie-ai",
}


def _find_repo_ruleset(repo: Path) -> RepoRuleSet:
    resolved = repo.resolve()
    for rule_set in REPO_RULESETS:
        if resolved == rule_set.path.resolve():
            return rule_set
    allowed = ", ".join(str(rule_set.path) for rule_set in REPO_RULESETS)
    raise SyncError(f"repo is not allowlisted for agent-rules sync: {repo}; allowed: {allowed}")


def repo_target_specs(repo: Path) -> list[TargetSpec]:
    rule_set = _find_repo_ruleset(repo)
    source_dir = rule_set.source_dir
    label = rule_set.path.name
    return [
        TargetSpec(
            name=f"{rule_set.slug}-claude",
            path=rule_set.path / "CLAUDE.md",
            sources=(source_dir / "shared.md", source_dir / "claude.md"),
            default_title=f"# CLAUDE.md instructions for {label}",
        ),
        TargetSpec(
            name=f"{rule_set.slug}-codex",
            path=rule_set.path / "AGENTS.md",
            sources=(source_dir / "shared.md", source_dir / "codex.md"),
            byte_limit=32 * 1024,
            default_title=f"# AGENTS.md instructions for {label}",
        ),
    ]


def tier_target_specs(tier: str) -> list[TargetSpec]:
    if tier == "tier1":
        selected = TIER1_REPO_SLUGS
    elif tier == "tier2":
        selected = TIER2_REPO_SLUGS
    else:
        raise SyncError(f"unknown tier: {tier}")
    specs: list[TargetSpec] = []
    for rule_set in REPO_RULESETS:
        if rule_set.slug in selected:
            specs.extend(repo_target_specs(rule_set.path))
    return specs


def _plan(spec: TargetSpec, source_root: Path, init: bool, show_diff: bool,
          frozen: dict[Path, Image] | None) -> Plan:
    rendered, checksum = render_block(source_root, spec.sources, frozen=frozen)
    before = _snapshot(spec.path)
    raw = before.data or b""
    try:
        existing = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SyncError(f"{spec.path}: not valid UTF-8") from exc
    text = replace_or_insert_block(existing, rendered, init, default_title=spec.default_title)
    payload = text.encode("utf-8-sig" if raw.startswith(codecs.BOM_UTF8) else "utf-8")
    validate_constraints(spec, payload.decode("utf-8"))
    changed = raw != payload
    if show_diff and changed:
        print("\n".join(difflib.unified_diff(
            existing.splitlines(), text.splitlines(), fromfile=str(spec.path),
            tofile=f"{spec.path} (agent-rules)", lineterm="",
        )))
    result = TargetResult(spec, changed, checksum=checksum, message="changed" if changed else "clean",
                          file_sha256=hashlib.sha256(payload).hexdigest())
    return Plan(result, before, payload)


def _operations_root() -> Path:
    return Path.home().resolve() / ".claude" / "state" / "agent-rules-ops"


@contextmanager
def _owner_lock(folder: Path):
    """Held for a whole write or recovery. The OS drops it when the process dies."""
    with (folder / "owner.lock").open("rb") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SyncError(f"{folder.name}: the owner process is still active") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _sync_dir(path: Path) -> None:
    if os.name != "nt":  # Windows cannot fsync a directory.
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _save_json(path: Path, value: dict) -> None:
    """Appears under its final name only when complete."""
    part = path.with_name(f"{path.name}.{secrets.token_hex(4)}.part")
    _save(part, (json.dumps(value, indent=2) + "\n").encode("utf-8"))
    os.rename(part, path)
    _sync_dir(path.parent)


def _utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _begin_operation(stack: ExitStack, plans: list[Plan], sources: dict[Path, Image],
                     source_root: Path, approval: dict | None) -> Path:
    """Persist preimages and the full target list before any lock or replacement."""
    root = _operations_root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.resolve() != root.absolute():
        raise SyncError(f"{root}: refusing redirected operation directory")
    op_id = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(8)}"
    folder = root / op_id
    folder.mkdir(mode=0o700)
    (folder / "owner.lock").touch()
    stack.enter_context(_owner_lock(folder))
    targets = []
    for i, plan in enumerate(plans):
        backup = folder / f"{i:04d}.bak"
        _save(backup, plan.before.data or b"")
        plan.op_id = op_id
        if plan.result.changed:
            plan.result.backup_path = backup
        targets.append({
            "name": plan.result.spec.name, "path": str(plan.path.resolve()), "backup": backup.name,
            "existed": plan.before.data is not None, "mode": plan.before.mode,
            "before_sha256": plan.before.digest, "after_sha256": plan.result.file_sha256,
            "source_checksum": plan.result.checksum,
        })
    head = _git(source_root, "rev-parse", "HEAD")
    _save_json(folder / "operation.json", {
        "version": 2, "operation": op_id, "created_utc": _utc(),
        "owner": {"host": platform.node(), "pid": os.getpid(),
                  "user": os.environ.get("USERNAME") or os.environ.get("USER")},
        "script": SCRIPT,
        "source": {"root": str(source_root), "commit": head.stdout.strip() if head.returncode == 0 else None,
                   "sha256": {path.relative_to(source_root).as_posix(): image.digest
                              for path, image in sorted(sources.items())}},
        "approval": approval,
        "targets": targets,
    })
    _sync_dir(root)
    _sync_dir(root.parent)
    print(f"operation: {op_id} record={folder}", file=sys.stderr, flush=True)
    return folder


def _load_operation(folder: Path) -> dict:
    try:
        record = json.loads(_read_text(folder / "operation.json"))
        targets = record["targets"]
        valid = (record["version"] == 2 and record["operation"] == folder.name
                 and len({t["name"] for t in targets}) == len(targets) > 0
                 and all(isinstance(t["path"], str) and isinstance(t["mode"], int)
                         and t["existed"] is (t["before_sha256"] is not None)
                         and re.fullmatch("[0-9a-f]{64}", t["after_sha256"]) for t in targets)
                 and isinstance(record["owner"]["host"], str))
    except (KeyError, TypeError, ValueError) as exc:
        raise SyncError(f"{folder.name}: invalid operation record") from exc
    if not valid:
        raise SyncError(f"{folder.name}: invalid operation record")
    return record


def _outcome(folder: Path) -> str:
    """Latest recorded outcome. None at all means the process died before it finished."""
    files = sorted(folder.glob("outcome-*.json"))
    if not files:
        return "interrupted"
    try:
        state = json.loads(_read_text(files[-1]))["state"]
    except (SyncError, KeyError, TypeError, ValueError):
        return "unreadable"
    return state if state in RESOLVED | {"incomplete"} else "unreadable"


def _record_outcome(folder: Path, state: str, **evidence) -> None:
    number = len(list(folder.glob("outcome-*.json"))) + 1
    _save_json(folder / f"outcome-{number:04d}.json",
               {"state": state, "utc": _utc(), "script": SCRIPT, **evidence})


def _require_resolved(paths: set[Path], own: Path | None = None) -> None:
    # A folder without operation.json died while preparing, before any lock or replacement.
    for index in sorted(_operations_root().glob("*/operation.json")):
        folder = index.parent
        if folder == own or _outcome(folder) in RESOLVED:
            continue
        try:
            covered = {Path(t["path"]) for t in _load_operation(folder)["targets"]}
        except SyncError:
            covered = paths  # Unknown coverage blocks everything.
        if covered & paths:
            raise SyncError(f"unresolved operation {folder.name} covers selected targets; "
                            f"run --inspect-operation {folder.name}")


def _inspect_target(folder: Path, index: int, record: dict, allowed: dict[str, Path]) -> dict:
    """Read-only. The record never supplies a path: it must match the selection."""
    report = {"name": record["name"], "path": record["path"], "state": "undetermined"}
    path = allowed.get(record["name"])
    if path is None or str(path.resolve()) != record["path"]:
        return report | {"reason": "outside the selected targets", "selected": False}
    report |= {"selected": True, "lock": _lock_state(path, folder.name)[2]}
    before, after = record["before_sha256"], record["after_sha256"]
    try:
        saved = _snapshot(folder / f"{index:04d}.bak")
        if saved.data is None or (saved.data != b"" if before is None else saved.digest != before):
            return report | {"reason": "corrupt backup"}
        prefix = _staging_prefix(path, folder.name)
        siblings = list(path.parent.iterdir()) if path.parent.is_dir() else []
        report["staging"] = [str(p) for p in siblings if p.name.startswith(prefix)]
        info = path.lstat() if path.exists(follow_symlinks=False) else None
        if info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            names = [str(p) for p in siblings if os.path.samestat(p.lstat(), info)]
            origin = {n: "target" if Path(n).name == path.name else
                      "staging" if n in report["staging"] else "unknown" for n in names}
            report["links"] = {"device": info.st_dev, "inode": info.st_ino,
                               "count": info.st_nlink, "names": origin}
            if (before is None and info.st_nlink == 2 and sorted(origin.values()) == ["staging", "target"]
                    and hashlib.sha256(path.read_bytes()).hexdigest() == after):
                return report | {"state": "linked", "reason": "interrupted between link and unlink"}
            return report | {"reason": "additional names not explained by this operation"}
        current = _snapshot(path).digest
    except (SyncError, OSError) as exc:
        return report | {"reason": str(exc)}
    state = "diverged"
    if current in (before, after):
        state = "unchanged" if before == after else "original" if current == before else "generated"
    return report | {"state": state}


def _report(folder: Path, specs: list[TargetSpec]) -> dict:
    report = {"operation": folder.name, "state": "undetermined", "outcome": _outcome(folder),
              "full_coverage": False, "blocking": True, "inspected_by": SCRIPT, "targets": []}
    try:
        record = _load_operation(folder)
    except SyncError as exc:
        return report | {"error": str(exc)}
    allowed = {spec.name: spec.path for spec in specs}
    targets = [_inspect_target(folder, i, t, allowed) for i, t in enumerate(record["targets"])]
    states = {t["state"] for t in targets} - {"unchanged"}
    if not states or "undetermined" in states:
        state = "undetermined"
    elif "diverged" in states:
        state = "diverged"
    elif len(states) == 1 and "linked" not in states:
        state = f"all_{states.pop()}"
    else:
        state = "partial"
    covered = all(t["selected"] for t in targets)
    return report | {
        "state": state, "full_coverage": covered, "targets": targets,
        "blocking": not (state == "all_generated" and covered and report["outcome"] == "committed"),
        "record": {k: record.get(k) for k in ("created_utc", "owner", "script", "source", "approval")},
    }


def operation_folder(op_id: str) -> Path:
    folder = _operations_root() / op_id
    if not re.fullmatch("[0-9A-Za-z-]+", op_id) or not folder.is_dir():
        raise SyncError(f"unknown operation: {op_id}")
    return folder


def inspect_operation(op_id: str, specs: list[TargetSpec]) -> dict:
    """Diagnose without writing. Only a committed, complete, fully covered result is not blocking."""
    folder = operation_folder(op_id)
    try:
        with _owner_lock(folder):
            owner = "gone"
    except SyncError:
        owner = "active"
    except OSError:
        owner = "unknown"
    return _report(folder, specs) | {"owner_process": owner}


def _require_recoverable(report: dict) -> None:
    problems = [report["error"]] if "error" in report else []
    if not problems and report["record"]["owner"]["host"] != platform.node():
        problems.append("the operation belongs to another host")
    closed = report["outcome"] in RESOLVED
    for target in report["targets"]:
        state, lock = target["state"], target.get("lock")
        if not target["selected"] or (not closed and state in ("undetermined", "diverged")):
            problems.append(f"{target['name']}: {state} {target.get('reason', '')}".rstrip())
        elif lock == "foreign":
            problems.append(f"{target['name']}: lock belongs to someone else")
        elif not closed and lock == "absent" and state in ("generated", "linked") and report["outcome"] != "incomplete":
            # Only a recorded incomplete rollback releases locks over installed content.
            problems.append(f"{target['name']}: the operation's lock is missing")
    if problems:
        raise SyncError("recovery refused, nothing written: " + "; ".join(problems))


def _confirmed(report: dict) -> bool:
    """The targets hold exactly what the recorded outcome says."""
    return report["full_coverage"] and (report["outcome"], report["state"]) in {
        ("committed", "all_generated"), ("rolled_back", "all_original")}


def recover_operation(op_id: str, specs: list[TargetSpec]) -> dict:
    """Restore the originals of a dead operation, or refuse before the first write.

    A resolved operation keeps its content; only its own leftover locks are released.
    Staging names are reported and never removed.
    """
    folder = operation_folder(op_id)
    by_name = {spec.name: spec for spec in specs}
    with ExitStack() as stack:
        stack.enter_context(_owner_lock(folder))
        first = _report(folder, specs)
        _require_recoverable(first)
        closed = first["outcome"] in RESOLVED
        locks = {}
        for target in sorted(first["targets"], key=lambda t: t["path"]):
            path = by_name[target["name"]].path
            if not closed or target["lock"] == "own":
                locks[path] = stack.enter_context(_lock(path, op_id))
        if closed:
            return first | {"recovery": "locks released", "confirmed": _confirmed(first)}
        report = _report(folder, specs)
        _require_recoverable(report)
        plans, issues = [], []
        for i, (target, record) in enumerate(zip(report["targets"], _load_operation(folder)["targets"], strict=True)):
            spec, backup = by_name[target["name"]], folder / f"{i:04d}.bak"
            try:
                if target["state"] == "linked":
                    _expect(*locks[spec.path])
                    if _inspect_target(folder, i, record, {spec.name: spec.path}) != target:
                        raise SyncError("changed during recovery")
                    spec.path.unlink()  # The same file stays available under its staging name.
                elif target["state"] == "generated":
                    installed = _snapshot(spec.path)
                    if installed.digest != record["after_sha256"]:
                        raise SyncError("changed during recovery")
                    before = Image(_snapshot(backup).data if record["existed"] else None, record["mode"])
                    if before.digest != record["before_sha256"]:
                        raise SyncError("backup changed during recovery")
                    plans.append(Plan(TargetResult(spec, True, backup), before, b"", installed, op_id))
            except (OSError, SyncError) as exc:
                issues.append(f"{spec.path}: {exc}")
        issues += _rollback(plans, locks)
        final = _report(folder, specs)
        state = "rolled_back" if final["state"] == "all_original" and not issues else "incomplete"
        _record_outcome(folder, state, recovered_from=first, result=final["targets"], issues=issues)
        if state == "incomplete":
            raise SyncError(f"{op_id}: recovery INCOMPLETE, state={final['state']}: " + " | ".join(issues))
        return final | {"outcome": state, "recovery": "originals restored", "confirmed": True}


def _rollback(changes: list[Plan], locks: dict[Path, tuple[Path, Image]]) -> list[str]:
    issues = []
    for plan in reversed(changes):
        if plan.installed is None:
            continue
        try:
            if _snapshot(plan.path) == plan.before:
                continue  # Replacement itself failed.
            _expect(plan.path, plan.installed)
            backup = plan.result.backup_path
            if backup is None or _snapshot(backup).data != (plan.before.data or b""):
                raise SyncError("backup missing or changed")
            _write_atomic(plan, locks[plan.path], undo=True)
            if _snapshot(plan.path).data != plan.before.data:
                raise SyncError("recovery readback mismatch")
        except (OSError, SyncError) as exc:
            issues.append(f"{plan.path}: {exc}")
    return issues + _sync_parents(locks)


def _sync_parents(paths) -> list[str]:
    """Make replacements durable before an outcome claims them."""
    issues = []
    for parent in sorted({path.parent for path in paths}):
        try:
            _sync_dir(parent)
        except OSError as exc:
            issues.append(f"{parent}: {exc}")
    return issues


def _commit(plans: list[Plan], sources: dict[Path, Image], source_root: Path,
            approval: dict | None) -> None:
    paths = {p.path.resolve() for p in plans}
    _require_resolved(paths)
    changes = [p for p in plans if p.result.changed]
    if not changes:
        return
    specs = [p.result.spec for p in plans]
    with ExitStack() as stack:
        folder = _begin_operation(stack, plans, sources, source_root, approval)
        locks: dict[Path, tuple[Path, Image]] = {}
        try:
            for path in sorted(p.path for p in plans):
                locks[path] = stack.enter_context(_lock(path, folder.name))
            _require_resolved(paths, own=folder)
            for plan in plans:
                _expect(plan.path, plan.before)
            for path, expected in sources.items():
                _expect(path, expected)
            if _report(folder, specs)["state"] != "all_original":
                raise SyncError("targets changed before installation")
            for plan in changes:
                _write_atomic(plan, locks[plan.path])
            for plan in plans:
                _expect(*locks[plan.path])
                _expect(plan.path, plan.installed or plan.before)
            for path, expected in sources.items():
                _expect(path, expected)
            if _report(folder, specs)["state"] != "all_generated":
                raise SyncError("postimage verification failed")
            if issues := _sync_parents(locks):
                raise SyncError(" | ".join(issues))
            _record_outcome(folder, "committed")
        except BaseException as exc:
            if _outcome(folder) == "committed":  # Verified and recorded: undoing it now would contradict the record.
                raise SyncError(f"{exc}. The operation is committed: {folder}") from exc
            issues = _rollback(changes, locks)
            _record_outcome(folder, "incomplete" if issues else "rolled_back", error=str(exc), issues=issues)
            state = "INCOMPLETE: " + " | ".join(issues) if issues else "complete"
            raise SyncError(f"{exc}. Rollback {state}. Operation: {folder}") from exc


def _manifest(results: list[TargetResult]) -> dict:
    return {"version": 1, "sha256": {r.spec.name: r.file_sha256 for r in results}}


def _verify_manifest(path: Path, results: list[TargetResult]) -> dict:
    data = path.read_bytes()
    try:
        expected = json.loads(data.decode("utf-8-sig"))
    except ValueError as exc:
        raise SyncError(f"{path}: invalid JSON manifest") from exc
    if expected != _manifest(results):
        raise DriftError(f"{path}: full file content or selected targets differ from reviewed manifest")
    return {"manifest": str(path.resolve()), "sha256": hashlib.sha256(data).hexdigest()}


def sync_batch(
    specs: list[TargetSpec],
    source_root: Path,
    *,
    init: bool,
    write: bool,
    show_diff: bool,
    manifest: Path | None = None,
) -> list[TargetResult]:
    unique: dict[Path, TargetSpec] = {}
    for spec in specs:
        path = spec.path.parent.resolve() / spec.path.name
        if unique.setdefault(path, spec) != spec:
            raise SyncError(f"{path}: conflicting target specifications")
    rels = {rel for spec in unique.values() for rel in spec.sources}
    if len({spec.name for spec in unique.values()}) != len(unique):
        raise SyncError("duplicate target name")
    if write:
        validate_source_root(source_root, rels)
    sources = {source_root / rel: _snapshot(source_root / rel) for rel in rels} if write else {}
    plans = []
    problems = []
    fatal = False
    for spec in unique.values():
        try:
            plan = _plan(spec, source_root, init, show_diff, sources if write else None)
            if (write and plan.result.changed and plan.before.data is not None
                    and not plan.before.mode & stat.S_IWUSR):
                raise SyncError("read-only target")
            plans.append(plan)
        except (OSError, SyncError) as exc:
            problems.append(f"{spec.name} ({spec.path}): {exc}")
            fatal |= not isinstance(exc, DriftError)
    if problems:
        error = SyncError if fatal else DriftError
        raise error("\n".join(problems))
    results = [p.result for p in plans]
    approval = _verify_manifest(manifest, results) if manifest is not None else None
    if write:
        validate_source_root(source_root, rels)
        _commit(plans, sources, source_root, approval)
    return results


def sync_target(
    spec: TargetSpec,
    source_root: Path,
    *,
    init: bool,
    write: bool,
    show_diff: bool,
) -> TargetResult:
    """Single-target API with the same gates and backup format as the CLI."""
    return sync_batch([spec], source_root, init=init, write=write, show_diff=show_diff)[0]


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=15,
    )


def _common_dir(root: Path) -> Path | None:
    cp = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if cp.returncode != 0 or not cp.stdout.strip():
        return None
    return Path(cp.stdout.strip()).resolve()


def validate_source_root(source_root: Path, sources: set[Path]) -> None:
    """Refuse to write unless the sources come from a known clean checkout.

    --write rewrites the managed block in every runtime's global instruction
    file, and those are loaded into every later session. `--source-root <dir>`
    used to accept any directory, so one invocation could plant persistent
    instructions across all four runtimes (audit P2-17). The docstring already
    promised "a git-tracked source tree"; now it is enforced:

    * the root is a worktree of the canonical dotclaude-ecosystem repository
      (same git common dir as DEFAULT_SOURCE_ROOT's checkout), and
    * every source file is tracked and identical to HEAD -- what is written is
      what was committed, reviewed, and can be reverted.
    """
    canonical = _common_dir(DEFAULT_SOURCE_ROOT.parent)
    if canonical is None:
        raise SyncError(f"canonical checkout not found at {DEFAULT_SOURCE_ROOT.parent}; refusing to write")
    actual = _common_dir(source_root)
    if actual != canonical:
        raise SyncError(
            f"--source-root {source_root} is not a checkout of the canonical repository "
            f"({DEFAULT_SOURCE_ROOT.parent}); refusing to write"
        )
    top = _git(source_root, "rev-parse", "--show-toplevel")
    if top.returncode or source_root.resolve() != Path(top.stdout.strip()).resolve() / "agent-rules":
        raise SyncError("expected the canonical agent-rules directory inside its worktree")
    for rel in sources:
        source = source_root / rel
        if source.resolve() != source_root.resolve() / rel or ".." in rel.parts or rel.is_absolute():
            raise SyncError(f"redirected source: {rel}")
    rels = sorted(str(path) for path in sources)
    if _git(source_root, "ls-files", "--error-unmatch", "--", *rels).returncode != 0:
        raise SyncError("an agent-rules source file is not tracked by git; refusing to write")
    if _git(source_root, "diff", "--quiet", "HEAD", "--", *rels).returncode != 0:
        raise SyncError("agent-rules sources have uncommitted changes; commit them before --write")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sync managed Claude/Codex instruction blocks.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="Check drift without writing (default)")
    action.add_argument("--diff", action="store_true", help="Print unified diff without writing")
    action.add_argument("--write", action="store_true", help="Write managed blocks")
    action.add_argument("--candidate-manifest", action="store_true",
                        help="Print proposed complete-file hashes for review without writing")
    action.add_argument("--inspect-operation", metavar="ID",
                        help="Diagnose a recorded operation without writing; code 3 means blocking")
    action.add_argument("--recover-operation", metavar="ID",
                        help="Restore the originals of an interrupted operation or refuse")
    parser.add_argument("--edits-paused", action="store_true",
                        help="Confirm the agreed no-edit window that --recover-operation needs")
    parser.add_argument("--json", action="store_true", help="Machine-readable operation report")
    parser.add_argument("--expect-manifest", type=Path,
                        help="Require reviewed hashes for the exact set of complete outputs")
    parser.add_argument("--init-managed-blocks", action="store_true", help="Insert missing managed blocks")
    parser.add_argument("--repo", type=Path, default=None, help="Allowlisted repo path to include")
    parser.add_argument(
        "--tier",
        choices=["tier1", "tier2"],
        default=None,
        help="Include an allowlisted repo tier",
    )
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    parser.add_argument(
        "--target",
        action="append",
        default=[],
        help="Optional target name filter; can be repeated",
    )
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def _print_report(report: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, indent=2))
        return
    print(" ".join(f"{key}={report[key]}" for key in (
        "operation", "state", "outcome", "full_coverage", "blocking", "owner_process", "recovery",
        "confirmed", "error",
    ) if key in report))
    for target in report["targets"]:
        print(" ".join([f"{target['name']}:"] + [f"{key}={target[key]}" for key in (
            "state", "lock", "reason", "links", "staging") if target.get(key)]))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    source_root = args.source_root.resolve()
    write = bool(args.write)
    show_diff = bool(args.diff)
    if not args.quiet:
        print(f"script: {SCRIPT['path']} sha256={SCRIPT['sha256']}", file=sys.stderr)

    try:
        specs = target_specs(source_root, args.repo)
        if args.tier:
            specs.extend(tier_target_specs(args.tier))
        if args.target:
            wanted = set(args.target)
            specs = [spec for spec in specs if spec.name in wanted]
            missing = wanted - {spec.name for spec in specs}
            if missing:
                raise SyncError(f"unknown target filter(s): {', '.join(sorted(missing))}")
        if not specs:
            raise SyncError("no targets selected")
        op_id = args.inspect_operation or args.recover_operation
        if op_id:
            if args.expect_manifest or args.init_managed_blocks:
                raise SyncError("operation commands do not render targets")
            if args.recover_operation and not args.edits_paused:
                raise SyncError("agree a window without edits to the targets, then pass --edits-paused")
            action = recover_operation if args.recover_operation else inspect_operation
            report = action(op_id, specs)
            _print_report(report, args.json)
            done = report["confirmed"] if args.recover_operation else not report["blocking"]
            return 0 if done else 3
        results = sync_batch(specs, source_root, init=args.init_managed_blocks,
                             write=write, show_diff=show_diff, manifest=args.expect_manifest)

        if args.candidate_manifest:
            print(json.dumps(_manifest(results), indent=2, sort_keys=True))
            return 0

        if not args.quiet:
            for result in results:
                backup = f" backup={result.backup_path}" if result.backup_path else ""
                full = "unverified"
                if args.expect_manifest:
                    full = "verified" if write or not result.changed else "pending"
                print(f"{result.spec.name}: managed={result.message} full={full} "
                      f"checksum={result.checksum} path={result.spec.path}{backup}")

        changed = any(result.changed for result in results)
        return 0 if write or not changed else 2
    except DriftError as exc:
        print(f"DRIFT: {exc}", file=sys.stderr)
        return 2
    except (SyncError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
