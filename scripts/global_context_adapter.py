#!/usr/bin/env python3
"""Narrow host adapter for the Stage 2 local context compiler v1 CLI.

Invokes ``python -m context.cli compile --request <host-json> --format json``
under strict local scope, without SDK startup, external sends, account data,
provider calls, or permission changes. Only verified READY text bound to the
exact same repository/worktree/HEAD/request is returned.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from session_state import RepositoryRegistration

DEFAULT_COMPILER_ROOT = Path("D:/APPS/_shared")
COMPILER_ROOT_ENV = "GLOBAL_CONTEXT_COMPILER_ROOT"

STARTUP_POLICY_REVISION = "session-start.v1"
STARTUP_PROFILE = "search"
STARTUP_ROLE = "session_start"
STARTUP_ENGINE = "template"
STARTUP_ALLOWED_TAGS: tuple[str, ...] = ("startup", "metadata")
VALID_STARTUP_SOURCES: frozenset[str] = frozenset({"startup", "resume", "clear"})

EXPECTED_MANIFEST_SCHEMA = "apps-shared.context-manifest.v1"
DEFAULT_TIMEOUT_S = 1.10
MIN_TIMEOUT_S = 0.05
MAX_TIMEOUT_S = 1.5
MAX_STARTUP_SOURCES = 4
MAX_PLAN_SCAN = 200
MAX_COMPILED_TEXT_CHARS = 1400
MAX_RESPONSE_BYTES = 128 * 1024
DEFAULT_MAX_TOKENS = 384
DEFAULT_RESERVE_TOKENS = 64

DEFAULT_DENIED_GLOBS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.sqlite",
    "*.sqlite3",
    "credentials*",
    "secrets*",
    "design/handoffs/*",
)

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_RUNTIME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_REASON_RE = re.compile(r"[^a-zA-Z0-9_:.-]+")
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


@dataclass(frozen=True)
class AdapterResult:
    """Result from attempting one local startup context compilation."""

    status: str  # "READY" | "HOLD" | "UNAVAILABLE" | "SKIPPED"
    safe_text: str | None = None
    reason: str | None = None
    explicit_compiler: bool = False
    denied_count: int = 0
    elapsed_ms: float = 0.0


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _norm_root_digest(path: Path) -> str:
    resolved = os.path.realpath(os.fspath(path))
    return _sha256_text(os.path.normcase(os.path.normpath(resolved)))


def _safe_reason(value: object, default: str = "invalid_output") -> str:
    if isinstance(value, str):
        cleaned = _REASON_RE.sub("_", value.strip())[:80].strip("_")
        if cleaned:
            return cleaned
    return default


def _is_unc_or_nul(raw: str) -> bool:
    return "\x00" in raw or raw.startswith("\\\\") or raw.startswith("//")


def _is_reparse_or_symlink(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def _safe_runtime(owner_runtime: str) -> str:
    value = (owner_runtime or "").strip().lower()
    return value if _RUNTIME_RE.fullmatch(value) else "unknown"


def _validate_registration(registration: object) -> str | None:
    if not isinstance(registration, RepositoryRegistration):
        return "invalid_registration"
    if not isinstance(registration.name, str) or not registration.name.strip():
        return "invalid_registration_name"
    for root in (registration.canonical_root, registration.worktree_root):
        if not isinstance(root, Path):
            return "invalid_registration_root"
        raw = os.fspath(root)
        if not raw or _is_unc_or_nul(raw) or not root.is_absolute():
            return "invalid_registration_root"
        try:
            if not os.path.isdir(os.path.realpath(raw)):
                return "missing_registration_root"
        except OSError:
            return "missing_registration_root"
    return None


def resolve_compiler_root(compiler_root: Path | None = None) -> tuple[Path, bool]:
    """Return ``(root, explicitly_configured)`` for the local compiler CLI."""

    if compiler_root is not None:
        return Path(compiler_root), True
    env_override = os.environ.get(COMPILER_ROOT_ENV, "").strip()
    if env_override:
        return Path(env_override).expanduser(), True
    return DEFAULT_COMPILER_ROOT, False


def _candidate_source_paths(registration: RepositoryRegistration) -> list[str]:
    """Collect bounded candidate relative paths without reading source contents.

    The compiler remains the sole reader and security gate for source files.
    """

    selected: list[str] = []
    seen: set[str] = set()

    def add(rel: str) -> None:
        if len(selected) >= MAX_STARTUP_SOURCES:
            return
        normalized = rel.replace("\\", "/").strip()
        if not normalized or normalized in seen:
            return
        seen.add(normalized)
        selected.append(normalized)

    for rel in registration.idea_paths:
        add(rel)
    for rel in registration.vision_paths:
        add(rel)

    if len(selected) >= MAX_STARTUP_SOURCES:
        return selected

    wt_root = os.path.realpath(os.fspath(registration.worktree_root))
    for rel in registration.plan_paths:
        if len(selected) >= MAX_STARTUP_SOURCES:
            break
        normalized = rel.replace("\\", "/").strip()
        if not normalized:
            continue
        if _is_unc_or_nul(normalized) or normalized.startswith("/") or ".." in normalized.split("/"):
            add(normalized)
            continue
        target = os.path.normpath(os.path.join(wt_root, normalized))
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            continue
        except OSError:
            add(normalized)
            continue
        if _is_reparse_or_symlink(st) or not stat.S_ISDIR(st.st_mode):
            add(normalized)
            continue
        try:
            with os.scandir(target) as it:
                names = sorted(
                    entry.name
                    for entry in it
                    if entry.name.lower().endswith(".md")
                )[:MAX_PLAN_SCAN]
        except OSError:
            continue
        for name in names:
            add(f"{normalized.rstrip('/')}/{name}")
            if len(selected) >= MAX_STARTUP_SOURCES:
                break

    return selected


def build_startup_request(
    *,
    registration: RepositoryRegistration,
    session_id: str,
    source: str,
    head_sha: str,
    branch: str = "unknown",
    dirty_count: int = 0,
    ahead: int = 0,
    behind: int = 0,
    owner_runtime: str = "claude",
    max_tokens: int = DEFAULT_MAX_TOKENS,
    reserve_tokens: int = DEFAULT_RESERVE_TOKENS,
) -> dict[str, Any]:
    """Build a host-owned v1 compile request for the minimum startup profile."""

    safe_runtime = _safe_runtime(owner_runtime)
    recipient_id = f"host:{safe_runtime}:session-start"
    task_id = f"session-start:{safe_runtime}:{session_id}:{source}"
    canon_repo = os.path.realpath(os.fspath(registration.canonical_root))
    canon_wt = os.path.realpath(os.fspath(registration.worktree_root))

    source_paths = _candidate_source_paths(registration)
    source_specs = [
        {
            "id": f"startup-{idx}",
            "path": rel_path,
            "kind": "text",
            "role": "startup_reference",
            "required": False,
            "priority": 100 - idx,
            "tags": list(STARTUP_ALLOWED_TAGS),
            "allow_outside_worktree": False,
            "authoritative": False,
            "is_live_or_secret": False,
        }
        for idx, rel_path in enumerate(source_paths)
    ]

    return {
        "repo_id": registration.name.strip(),
        "repo_root": canon_repo,
        "worktree_root": canon_wt,
        "head_sha": head_sha,
        "task_id": task_id,
        "profile": STARTUP_PROFILE,
        "role": STARTUP_ROLE,
        "language": "en",
        "engine": STARTUP_ENGINE,
        "require_cigar_sdk": False,
        "verify_git": True,
        "recipient": {
            "id": recipient_id,
            "provider": "local",
            "role": STARTUP_ROLE,
            "allowed_tags": list(STARTUP_ALLOWED_TAGS),
        },
        "policy": {
            "policy_revision": STARTUP_POLICY_REVISION,
            "allowed_roots": [canon_wt],
            "sources": source_specs,
            "denied_roots": [],
            "denied_globs": list(DEFAULT_DENIED_GLOBS),
            "require_clean_worktree": False,
            "require_current_review": False,
            "authoritative_identity": {
                "repo_id": registration.name.strip(),
                "head_sha": head_sha,
                "policy_revision": STARTUP_POLICY_REVISION,
                "provider": "local",
                "recipient": recipient_id,
            },
        },
        "budget": {
            "max_tokens": max_tokens,
            "reserve_tokens": reserve_tokens,
        },
        "local_file_state": {
            "source": source,
            "branch": branch,
            "dirty_count": max(0, int(dirty_count)),
            "ahead": max(0, int(ahead)),
            "behind": max(0, int(behind)),
            "owner_runtime": safe_runtime,
        },
    }


def _verify_response(
    payload: object,
    *,
    request: dict[str, Any],
    registration: RepositoryRegistration,
    max_chars: int,
) -> tuple[str | None, int, str | None, str]:
    """Validate CLI JSON output and return ``(safe_text, denied_count, reason, status)``."""

    if not isinstance(payload, dict):
        return None, 0, "invalid_json_root", "UNAVAILABLE"

    status = payload.get("status")
    manifest = payload.get("manifest")
    denied_raw = manifest.get("denied_count", 0) if isinstance(manifest, dict) else 0
    denied_count = (
        denied_raw
        if isinstance(denied_raw, int) and not isinstance(denied_raw, bool) and denied_raw >= 0
        else 0
    )

    if status != "READY":
        hold_reasons = payload.get("hold_reasons")
        first = (
            hold_reasons[0]
            if isinstance(hold_reasons, list) and hold_reasons
            else status
        )
        return None, denied_count, _safe_reason(first, "compiler_hold"), "HOLD"

    safe_text = payload.get("safe_text")
    if not isinstance(safe_text, str) or not safe_text:
        return None, denied_count, "missing_safe_text", "HOLD"
    if len(safe_text) > max_chars:
        return None, denied_count, "output_exceeds_max_chars", "HOLD"

    if not isinstance(manifest, dict):
        return None, denied_count, "missing_manifest", "HOLD"
    if manifest.get("schema") != EXPECTED_MANIFEST_SCHEMA:
        return None, denied_count, "manifest_schema_mismatch", "HOLD"
    if manifest.get("status") != "READY" or manifest.get("safe_text_emitted") is not True:
        return None, denied_count, "manifest_not_ready", "HOLD"
    if manifest.get("engine") != STARTUP_ENGINE:
        return None, denied_count, "unexpected_engine", "HOLD"

    recorded_packet_digest = manifest.get("packet_digest")
    if not isinstance(recorded_packet_digest, str) or recorded_packet_digest != _sha256_text(safe_text):
        return None, denied_count, "packet_digest_mismatch", "HOLD"

    recorded_manifest_digest = manifest.get("manifest_digest")
    manifest_body = {k: v for k, v in manifest.items() if k != "manifest_digest"}
    expected_manifest_digest = _sha256_text(_canonical_json(manifest_body))
    if not isinstance(recorded_manifest_digest, str) or recorded_manifest_digest != expected_manifest_digest:
        return None, denied_count, "manifest_digest_mismatch", "HOLD"

    binding = manifest.get("binding")
    if not isinstance(binding, dict):
        return None, denied_count, "missing_binding", "HOLD"

    expected_binding = {
        "repo_id": request["repo_id"],
        "repo_root_digest": _norm_root_digest(registration.canonical_root),
        "worktree_root_digest": _norm_root_digest(registration.worktree_root),
        "head_sha": request["head_sha"],
        "task_id": request["task_id"],
        "profile": request["profile"],
        "role": request["role"],
        "recipient_id": request["recipient"]["id"],
        "provider": request["recipient"]["provider"],
        "recipient_role": request["recipient"]["role"],
        "policy_revision": request["policy"]["policy_revision"],
        "language": request["language"],
        "local_file_state_digest": _sha256_text(_canonical_json(request["local_file_state"])),
    }
    for key, expected_val in expected_binding.items():
        if binding.get(key) != expected_val:
            return None, denied_count, f"binding_mismatch:{key}", "HOLD"

    return safe_text, denied_count, None, "READY"


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def compile_startup_context(
    *,
    registration: RepositoryRegistration | None,
    session_id: str,
    source: str,
    head_sha: str,
    branch: str = "unknown",
    dirty_count: int = 0,
    ahead: int = 0,
    behind: int = 0,
    owner_runtime: str = "claude",
    compiler_root: Path | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_chars: int = MAX_COMPILED_TEXT_CHARS,
) -> AdapterResult:
    """Compile the minimal startup context packet for one registered session.

    Returns ``AdapterResult(status="READY", safe_text=...)`` only when the v1
    compiler succeeds, returns READY, and passes digest and same-worktree
    binding verification. All other outcomes carry ``safe_text=None``.
    """

    started = time.perf_counter()

    def elapsed() -> float:
        return round((time.perf_counter() - started) * 1000, 3)

    if source not in VALID_STARTUP_SOURCES:
        return AdapterResult(status="SKIPPED", reason="unsupported_source", elapsed_ms=elapsed())
    if not isinstance(session_id, str) or not _SESSION_ID_RE.fullmatch(session_id):
        return AdapterResult(status="SKIPPED", reason="invalid_session_id", elapsed_ms=elapsed())

    reg_err = _validate_registration(registration)
    if reg_err is not None or registration is None:
        return AdapterResult(status="SKIPPED", reason=reg_err or "invalid_registration", elapsed_ms=elapsed())

    if not isinstance(head_sha, str) or not _SHA40_RE.fullmatch(head_sha):
        return AdapterResult(status="SKIPPED", reason="invalid_head_sha", elapsed_ms=elapsed())

    root, explicit = resolve_compiler_root(compiler_root)
    raw_root = os.fspath(root)
    if not raw_root or _is_unc_or_nul(raw_root):
        return AdapterResult(
            status="UNAVAILABLE",
            reason="compiler_invalid",
            explicit_compiler=explicit,
            elapsed_ms=elapsed(),
        )
    cli_path = root / "context" / "cli.py"
    if not root.is_dir() or not cli_path.is_file():
        return AdapterResult(
            status="UNAVAILABLE",
            reason="compiler_missing",
            explicit_compiler=explicit,
            elapsed_ms=elapsed(),
        )

    effective_timeout = min(MAX_TIMEOUT_S, float(timeout_s))
    if effective_timeout < MIN_TIMEOUT_S:
        return AdapterResult(
            status="UNAVAILABLE",
            reason="deadline_exhausted",
            explicit_compiler=explicit,
            elapsed_ms=elapsed(),
        )

    request = build_startup_request(
        registration=registration,
        session_id=session_id,
        source=source,
        head_sha=head_sha,
        branch=branch,
        dirty_count=dirty_count,
        ahead=ahead,
        behind=behind,
        owner_runtime=owner_runtime,
    )

    with tempfile.TemporaryDirectory(prefix="gc_ctx_") as tmp_dir:
        req_path = Path(tmp_dir) / "request.json"
        req_path.write_bytes((_canonical_json(request) + "\n").encode("utf-8"))

        kwargs: dict[str, Any] = {
            "cwd": os.fspath(root),
            "env": _subprocess_env(),
            "stdin": subprocess.DEVNULL,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": effective_timeout,
            "check": False,
            "shell": False,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "context.cli",
                    "compile",
                    "--request",
                    os.fspath(req_path),
                    "--format",
                    "json",
                ],
                **kwargs,
            )
        except subprocess.TimeoutExpired:
            return AdapterResult(
                status="UNAVAILABLE",
                reason="timeout",
                explicit_compiler=explicit,
                elapsed_ms=elapsed(),
            )
        except OSError:
            return AdapterResult(
                status="UNAVAILABLE",
                reason="spawn_failed",
                explicit_compiler=explicit,
                elapsed_ms=elapsed(),
            )

    raw_stdout = proc.stdout or ""
    if len(raw_stdout.encode("utf-8", errors="replace")) > MAX_RESPONSE_BYTES:
        return AdapterResult(
            status="UNAVAILABLE",
            reason="response_too_large",
            explicit_compiler=explicit,
            elapsed_ms=elapsed(),
        )

    if proc.returncode not in (0, 2):
        return AdapterResult(
            status="UNAVAILABLE",
            reason=f"compiler_exit_{proc.returncode}",
            explicit_compiler=explicit,
            elapsed_ms=elapsed(),
        )

    try:
        payload = json.loads(raw_stdout)
    except json.JSONDecodeError:
        return AdapterResult(
            status="UNAVAILABLE",
            reason="invalid_json",
            explicit_compiler=explicit,
            elapsed_ms=elapsed(),
        )

    if proc.returncode == 2:
        hold_reasons = payload.get("hold_reasons") if isinstance(payload, dict) else None
        first = (
            hold_reasons[0]
            if isinstance(hold_reasons, list) and hold_reasons
            else "compiler_hold"
        )
        manifest = payload.get("manifest") if isinstance(payload, dict) else None
        denied_raw = manifest.get("denied_count", 0) if isinstance(manifest, dict) else 0
        denied_count = (
            denied_raw
            if isinstance(denied_raw, int) and not isinstance(denied_raw, bool) and denied_raw >= 0
            else 0
        )
        return AdapterResult(
            status="HOLD",
            reason=_safe_reason(first, "compiler_hold"),
            explicit_compiler=explicit,
            denied_count=denied_count,
            elapsed_ms=elapsed(),
        )

    safe_text, denied_count, reason, status = _verify_response(
        payload,
        request=request,
        registration=registration,
        max_chars=max_chars,
    )
    return AdapterResult(
        status=status,
        safe_text=safe_text,
        reason=reason,
        explicit_compiler=explicit,
        denied_count=denied_count,
        elapsed_ms=elapsed(),
    )
