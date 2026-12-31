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
    with path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    if path.read_bytes() != data:
        raise SyncError(f"{path}: readback mismatch")


@contextmanager
def _lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.parent / f".{path.name}.agent-rules.lock"
    token = f"pid={os.getpid()} nonce={secrets.token_hex(16)}\n".encode()
    deadline = time.monotonic() + LOCK_TIMEOUT_S
    while True:
        try:
            handle = lock.open("xb")
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise SyncError(f"{path}: lock timeout at {lock}")
            time.sleep(0.1)
    with handle:
        handle.write(token)
    owner = _snapshot(lock)
    if owner.data != token:
        raise SyncError(f"{lock}: lock ownership lost")
    try:
        yield lock, owner
    finally:
        previous = sys.exc_info()[1]
        try:
            _expect(lock, owner)
            lock.unlink()
        except (SyncError, OSError) as exc:
            detail = f"{previous}. " if previous else ""
            raise SyncError(f"{detail}Lock release failed: {exc}") from exc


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

    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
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
            # An intervening creation fails instead of being overwritten.
            os.link(tmp, path)
            tmp.unlink()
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


def _backup_batch(changes: list[Plan]) -> Path:
    root = Path(tempfile.gettempdir()).resolve() / "agent-rules-backups"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.resolve() != root.absolute():
        raise SyncError(f"{root}: refusing redirected backup directory")
    folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=root))
    records = []
    for i, plan in enumerate(changes):
        key = hashlib.sha256(os.fsencode(plan.path.resolve())).hexdigest()[:16]
        path = folder / f"{i:04d}-{key}-{plan.path.name}.bak"
        _save(path, plan.before.data or b"")
        plan.result.backup_path = path
        records.append({
            "name": plan.result.spec.name, "path": str(plan.path.resolve()),
            "backup": path.name, "existed": plan.before.data is not None,
            "mode": plan.before.mode, "before_sha256": plan.before.digest,
            "after_sha256": plan.result.file_sha256,
            "source_checksum": plan.result.checksum,
        })
    manifest = json.dumps({"version": 1, "targets": records}, indent=2) + "\n"
    _save(folder / "manifest.json", manifest.encode("utf-8"))
    return folder


def verify_backups(folder: Path, specs: list[TargetSpec]) -> dict[str, str]:
    """Read-only consistency check. A manifest can never supply a write destination."""
    try:
        manifest = json.loads(_read_text(folder / "manifest.json"))
    except ValueError as exc:
        raise SyncError("invalid recovery manifest") from exc
    if (not isinstance(manifest, dict) or manifest.get("version") != 1
            or not isinstance(manifest.get("targets"), list) or not manifest["targets"]):
        raise SyncError("unsupported or empty recovery manifest")
    allowed = {spec.name: spec.path for spec in specs}
    files = {p.name: p for p in folder.glob("*.bak")}
    states = {}
    for record in manifest["targets"]:
        if not isinstance(record, dict):
            raise SyncError("invalid backup record")
        name, file = record.get("name"), record.get("backup")
        if (not isinstance(name, str) or name in states or name not in allowed
                or not isinstance(file, str) or file not in files
                or record.get("path") != str(allowed[name].resolve())):
            raise SyncError("backup target unknown, repeated or outside selection")
        saved = _snapshot(files.pop(file))
        before = record.get("before_sha256")
        if (saved.data is None or "before_sha256" not in record
                or record.get("existed") is not (before is not None)
                or (before is not None and saved.digest != before)
                or (before is None and saved.data != b"")):
            raise SyncError(f"{name}: corrupt backup or invalid existence flag")
        current = _snapshot(allowed[name]).digest
        after = record.get("after_sha256")
        if not isinstance(after, str) or len(after) != 64 or any(c not in "0123456789abcdef" for c in after):
            raise SyncError(f"{name}: invalid postimage digest")
        states[name] = "original" if current == before else "generated" if current == after else "diverged"
    if files:
        raise SyncError("unlisted backup files")
    return states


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
    return issues


def _commit(plans: list[Plan], sources: dict[Path, Image]) -> None:
    changes = [p for p in plans if p.result.changed]
    if not changes:
        return
    with ExitStack() as stack:
        locks = {path: stack.enter_context(_lock(path)) for path in sorted(p.path for p in plans)}
        for plan in plans:
            _expect(plan.path, plan.before)
        for path, expected in sources.items():
            _expect(path, expected)
        folder = _backup_batch(changes)
        selected = [p.result.spec for p in changes]
        if set(verify_backups(folder, selected).values()) != {"original"}:
            raise SyncError(f"{folder}: targets changed before installation")
        try:
            for plan in changes:
                _write_atomic(plan, locks[plan.path])
            for plan in plans:
                _expect(*locks[plan.path])
                _expect(plan.path, plan.installed or plan.before)
            for path, expected in sources.items():
                _expect(path, expected)
            if set(verify_backups(folder, selected).values()) != {"generated"}:
                raise SyncError("postimage verification failed")
        except BaseException as exc:
            issues = _rollback(changes, locks)
            state = "INCOMPLETE: " + " | ".join(issues) if issues else "complete"
            raise SyncError(f"{exc}. Rollback {state}. Recovery files: {folder}") from exc


def _manifest(results: list[TargetResult]) -> dict:
    return {"version": 1, "sha256": {r.spec.name: r.file_sha256 for r in results}}


def _verify_manifest(path: Path, results: list[TargetResult]) -> None:
    try:
        expected = json.loads(_read_text(path))
    except ValueError as exc:
        raise SyncError(f"{path}: invalid JSON manifest") from exc
    if expected != _manifest(results):
        raise DriftError(f"{path}: full file content or selected targets differ from reviewed manifest")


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
    if manifest is not None:
        _verify_manifest(manifest, results)
    if write:
        validate_source_root(source_root, rels)
        _commit(plans, sources)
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
    action.add_argument("--verify-backup", type=Path,
                        help="Verify a backup directory and classify current targets without writing")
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


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    source_root = args.source_root.resolve()
    write = bool(args.write)
    show_diff = bool(args.diff)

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
        if args.verify_backup:
            if args.expect_manifest or args.init_managed_blocks:
                raise SyncError("backup verification does not render targets")
            states = verify_backups(args.verify_backup, specs)
            if not args.quiet:
                for name, state in states.items():
                    print(f"{name}: backup=verified current={state}")
            return 2 if "diverged" in states.values() else 0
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
