"""Capacity-one host resource admission and the bounded pytest consumer.

This module is deliberately separate from Work Item leases.  A Work Item does
not own ``host:heavy``; only a named heavy consumer acquires that pool.  Child
process supervision keeps the retained ``Popen`` handle as the authority for
liveness and never polls WMI or a process table. The pytest child runs inside an
owned Job Object (Windows) or process group (POSIX), so the slot is released only
after the whole tree is proven gone.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import pathlib
import psutil
import re
import subprocess
import sys
import time
from typing import Any, Dict, Mapping, Optional, Sequence
import uuid

from scripts.conductor_model import (
    HostResourcePool,
    HostResourceRequest,
    HostResourceRequestState,
    Receipt,
    WorkItemState,
    current_utc_iso,
    parse_iso_or_expired,
)
from scripts.conductor_processes import ContainedProcess, ContainmentError
from scripts.conductor_store import ConductorStore


RESOURCE_KEY = "host:heavy"
LEASE_ENV = "TDCONDUCTOR_LEASE_ID"
DEFAULT_LEASE_TTL_SECONDS = 300
DEFAULT_STALE_SLOT_TTL_SECONDS = 900
STALE_SLOT_TTL_ENV = "TDCONDUCTOR_STALE_SLOT_TTL_S"
DEFAULT_CDP_MAX_HOLD_SECONDS = 900
CDP_MAX_HOLD_ENV = "TDCONDUCTOR_CDP_MAX_HOLD_S"
DEFAULT_STALE_QUEUED_UNRECORDED_TTL_SECONDS = 14400
STALE_QUEUED_UNRECORDED_TTL_ENV = "TDCONDUCTOR_STALE_QUEUED_UNRECORDED_TTL_S"


def get_stale_queued_unrecorded_ttl_seconds() -> int:
    """Cutoff for QUEUED requests that never recorded an owner (0 disables)."""
    env_val = os.environ.get(STALE_QUEUED_UNRECORDED_TTL_ENV)
    if env_val is not None:
        try:
            return max(0, int(env_val))
        except ValueError:
            pass
    return DEFAULT_STALE_QUEUED_UNRECORDED_TTL_SECONDS


def get_stale_slot_ttl_seconds() -> int:
    env_val = os.environ.get(STALE_SLOT_TTL_ENV)
    if env_val is not None:
        try:
            return max(0, int(env_val))
        except ValueError:
            pass
    return DEFAULT_STALE_SLOT_TTL_SECONDS


def get_cdp_max_hold_seconds() -> int:
    """Maximum admission age for ChatGPT and Perplexity CDP slots (0 disables)."""
    env_val = os.environ.get(CDP_MAX_HOLD_ENV)
    if env_val is not None:
        try:
            return max(0, int(env_val))
        except ValueError:
            pass
    return DEFAULT_CDP_MAX_HOLD_SECONDS


CDP_POOLS = frozenset({"cdp:perplexity", "cdp:chatgpt", "cdp:gemini", "cdp:tv"})
PROVIDER_SOURCES = frozenset({"chatgpt", "perplexity", "cursor", "antigravity", "zai", "claude"})
PROVIDER_POOLS = frozenset(f"provider:{source}" for source in PROVIDER_SOURCES)
PROVIDER_SOURCE_BY_POOL = {
    **{f"provider:{source}": source for source in PROVIDER_SOURCES},
    "cdp:chatgpt": "chatgpt", "cdp:perplexity": "perplexity", "cdp:gemini": "antigravity",
}
# Codex sessions have no source policy pool; callers retain platform admission.
PROVIDER_SOURCE_CAPACITY = 3
# The closed set of pools this host has. Anything else is a typo or an attempt
# to mint a private pool beside the capacity-one one (audit C1).
KNOWN_RESOURCE_KEYS = frozenset({RESOURCE_KEY}) | CDP_POOLS | PROVIDER_POOLS
DEFAULT_POOL_CAPACITIES = {
    **{key: PROVIDER_SOURCE_CAPACITY for key in PROVIDER_POOLS},
    "provider:antigravity": 5,
    "host:heavy": 1,
    "cdp:perplexity": 4,
    "cdp:chatgpt": 4,
    "cdp:gemini": 1,
    # chrome_tv is a dedicated, continuous TradingView capture lane (port 9225,
    # profile TV, not fleet-shared). One browser doing one capture, so capacity 1.
    "cdp:tv": 1,
}
ROLE_TO_RESOURCE_KEY = {
    "chrome_ppl": "cdp:perplexity",
    "chrome_gpt": "cdp:chatgpt",
    "chrome_gemini": "cdp:gemini",
    "chrome_tv": "cdp:tv",
}
PURPOSE_TO_RESOURCE_KEY = {
    **{f"provider_{source}": f"provider:{source}" for source in PROVIDER_SOURCES},
    "pytest_full": "host:heavy",
    "pytest_heavy": "host:heavy",
    "cdp_perplexity": "cdp:perplexity",
    "cdp_chatgpt": "cdp:chatgpt",
    "cdp_gemini": "cdp:gemini",
    "cdp_tv": "cdp:tv",
}
VALID_PURPOSES = frozenset(
    {
        *(f"provider_{source}" for source in PROVIDER_SOURCES),
        "pytest_full",
        "pytest_heavy",
        "pytest_focused",
        "playwright",
        "cdp_provider",
        "cdp_perplexity",
        "cdp_chatgpt",
        "cdp_gemini",
        "cdp_tv",
    }
)
CDP_PURPOSES = frozenset(
    purpose for purpose in VALID_PURPOSES if purpose == "cdp_provider" or purpose.startswith("cdp_")
)
CDP_ROUTING_ERROR = (
    "CDP purpose requires --role chrome_ppl|chrome_gpt|chrome_gemini|chrome_tv "
    "or --resource-key cdp:perplexity|cdp:chatgpt|cdp:gemini|cdp:tv; "
    "host:heavy is not a CDP pool"
)


def _is_cdp_purpose(purpose: Optional[str]) -> bool:
    return bool(purpose) and purpose in CDP_PURPOSES


def _request_owner_identity(req: Any) -> tuple[Optional[int], Optional[float], Optional[str]]:
    """Read the request-level owner identity columns, tolerating rows without them.

    The v7 schema carries the acquiring process's identity on the request row
    itself (owner_process_pid / owner_process_start_time / owner_last_seen_at_utc);
    a host lease may or may not repeat it in its own columns.
    """
    keys = req.keys()
    if "owner_process_pid" not in keys:
        return None, None, None
    pid = req["owner_process_pid"] if "owner_process_pid" in keys else None
    start_time = req["owner_process_start_time"] if "owner_process_start_time" in keys else None
    last_seen = req["owner_last_seen_at_utc"] if "owner_last_seen_at_utc" in keys else None
    return (
        int(pid) if pid is not None else None,
        float(start_time) if start_time is not None else None,
        str(last_seen) if last_seen else None,
    )


def resolve_resource_key(
    purpose: Optional[str] = None,
    role: Optional[str] = None,
    resource_key: Optional[str] = None,
) -> str:
    """Resolve target resource pool from explicit key, CDP role, or purpose.

    Generic ``cdp_provider`` is not a pool. Stale adapters still pass
    ``host:heavy`` with a CDP purpose; that pair is dropped so role or a named
    ``cdp:*`` key can route. A CDP purpose without a chrome_* role or ``cdp:*``
    key is refused rather than falling through to ``host:heavy``.
    """
    if purpose == "pytest_focused" and not resource_key and not role:
        raise ValueError("pytest_focused does not acquire a host resource")
    if resource_key == RESOURCE_KEY and _is_cdp_purpose(purpose):
        resource_key = None
    if resource_key:
        # A pool key names one of the pools this host actually has. Returning it
        # verbatim let `--resource-key host:heavy2` mint a private capacity-1
        # pool and run a second heavy pytest beside the real one -- the
        # capacity-one guarantee bypassed by spelling, not by force
        # (audit 2026-09-09, C1).
        if resource_key not in KNOWN_RESOURCE_KEYS:
            raise ValueError(
                f"unknown resource key '{resource_key}'; "
                f"expected one of {sorted(KNOWN_RESOURCE_KEYS)}"
            )
        return resource_key
    if role and role in ROLE_TO_RESOURCE_KEY:
        return ROLE_TO_RESOURCE_KEY[role]
    if purpose and purpose in PURPOSE_TO_RESOURCE_KEY:
        return PURPOSE_TO_RESOURCE_KEY[purpose]
    if _is_cdp_purpose(purpose):
        raise ValueError(CDP_ROUTING_ERROR)
    return RESOURCE_KEY


_PYTHON_EXECUTABLE_RE = re.compile(r"python(?:\d+(?:\.\d+)?)?(?:\.exe)?$", re.IGNORECASE)
_PYTEST_OPTION_VALUES = frozenset(
    {
        "-c",
        "--config-file",
        "--confcutdir",
        "--cov",
        "--cov-config",
        "--cov-report",
        "--cov-fail-under",
        "--basetemp",
        "--rootdir",
        "--junitxml",
        "--override-ini",
        "-k",
        "--keyword",
        "-m",
        "--markexpr",
        "--maxfail",
        "--tb",
        "--trace-config",
        "--log-cli-level",
        "--log-file",
        "--durations",
        "--timeout",
        "--timeout-method",
    }
)
_PYTEST_FLAG_OPTIONS = frozenset(
    {
        "-q",
        "--quiet",
        "-v",
        "--verbose",
        "-x",
        "--exitfirst",
        "--lf",
        "--last-failed",
        "--ff",
        "--failed-first",
        "--strict-markers",
        "--strict-config",
        "--collect-only",
        "--setup-show",
        "--no-header",
        "--no-summary",
        "--disable-warnings",
        "--capture=sys",
        "--capture=fd",
        "--capture=no",
    }
)
_CHILD_ENV_ALLOWLIST = frozenset(
    {
        "APPDATA",
        "COMSPEC",
        "HOMEDRIVE",
        "HOMEPATH",
        "HOME",
        "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PATH",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "PYTHONHOME",
        "PYTHONPATH",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "VIRTUAL_ENV",
        "WINDIR",
    }
)


class ResourceAdmissionError(RuntimeError):
    """Base error for fail-closed resource admission."""


class ResourceBusyError(ResourceAdmissionError):
    """Raised when a request cannot safely consume the capacity-one pool."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def classify_pytest_invocation(
    pytest_args: Sequence[str], cwd: str | pathlib.Path | None = None
) -> str:
    """Classify a pytest invocation conservatively before acquiring capacity."""
    if isinstance(pytest_args, (str, bytes)) or not isinstance(pytest_args, Sequence):
        return "pytest_heavy_unknown"
    args = [str(arg) for arg in pytest_args]
    if args and args[0] == "--":
        args = args[1:]
    lowered = [arg.lower() for arg in args]
    heavy_markers = ("integration", "stress", "benchmark", "xdist")
    if any(marker in arg for arg in lowered for marker in heavy_markers):
        return "pytest_heavy"
    if any(
        arg in {"-n", "--numprocesses", "--dist", "--maxprocesses", "--workers"}
        or arg.startswith("-n")
        for arg in lowered
    ):
        return "pytest_heavy"

    targets: list[str] = []
    skip_next = False
    unknown_option = False
    for arg in args:
        lower = arg.lower()
        if skip_next:
            skip_next = False
            continue
        if lower in _PYTEST_OPTION_VALUES:
            skip_next = True
            continue
        if lower.startswith(tuple(f"{option}=" for option in _PYTEST_OPTION_VALUES)):
            continue
        if lower in _PYTEST_FLAG_OPTIONS or lower == "--":
            continue
        if lower.startswith("-"):
            unknown_option = True
            continue
        targets.append(arg)

    if unknown_option:
        return "pytest_heavy_unknown"
    if not targets or len(targets) > 1:
        return "pytest_full"
    target = targets[0]
    if "::" in target:
        return "pytest_focused" if target.split("::", 1)[0].lower().endswith(".py") else "pytest_heavy_unknown"
    if target.lower().endswith(".py"):
        return "pytest_focused"
    if cwd is not None:
        try:
            if (pathlib.Path(cwd).resolve() / target).is_dir():
                return "pytest_full"
        except OSError:
            pass
    return "pytest_heavy_unknown"


class HostResourceManager:
    """Single-writer resource admission over :class:`ConductorStore`."""

    def __init__(self, store: Optional[ConductorStore] = None, resource_key: str = RESOURCE_KEY):
        self.store = store
        self.resource_key = resource_key
        if resource_key not in KNOWN_RESOURCE_KEYS:
            raise ValueError(
                f"unknown resource key '{resource_key}'; "
                f"expected one of {sorted(KNOWN_RESOURCE_KEYS)}"
            )
        if self.store is not None:
            pool = self.store.get_resource_pool(resource_key)
            if resource_key == "provider:antigravity" and (pool is None or pool.capacity == 3):
                default = HostResourcePool(resource_key=resource_key, capacity=DEFAULT_POOL_CAPACITIES[resource_key])
                # Migrate only the old default. Other settings and custody rows
                # survive, including changes made since the read above.
                with self.store._connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO host_resource_pools (resource_key, capacity, enabled, schema_version)
                        VALUES (?, ?, 1, ?)
                        ON CONFLICT(resource_key) DO UPDATE SET capacity = excluded.capacity
                        WHERE host_resource_pools.capacity = 3
                        """,
                        (default.resource_key, default.capacity, default.schema_version),
                    )
            elif pool is None:
                default_capacity = DEFAULT_POOL_CAPACITIES.get(resource_key, 1)
                # HRL-R2 intentionally has no environment-configurable capacity.
                self.store.save_resource_pool(
                    HostResourcePool(resource_key=resource_key, capacity=default_capacity, enabled=True)
                )
            elif resource_key in {"cdp:chatgpt", "cdp:perplexity"} and pool.capacity == PROVIDER_SOURCE_CAPACITY:
                default_capacity = DEFAULT_POOL_CAPACITIES[resource_key]
                if pool.capacity != default_capacity:
                    self.store.save_resource_pool(
                        HostResourcePool(
                            resource_key=resource_key,
                            capacity=default_capacity,
                            enabled=pool.enabled,
                        )
                    )

    @staticmethod
    def _attempt_is_revoked_locked(conn, attempt_id: str) -> bool:
        att_row = conn.execute(
            "SELECT status, reason_code FROM attempts WHERE attempt_id = ?", (attempt_id,)
        ).fetchone()
        if att_row and (
            att_row["status"] == "UNKNOWN"
            or att_row["reason_code"] in {"STALE_SLOT_AUTO_RELEASED", "CDP_MAX_HOLD_EXCEEDED"}
        ):
            return True
        revoked_req = conn.execute(
            """
            SELECT 1 FROM host_resource_requests
            WHERE attempt_id = ? AND reason_code IN ('STALE_SLOT_AUTO_RELEASED', 'CDP_MAX_HOLD_EXCEEDED')
            """,
            (attempt_id,),
        ).fetchone()
        return revoked_req is not None

    def _persist_stale_slot_sweep_on_isolated_connection(
        self,
        *,
        now: Optional[datetime] = None,
        actor: str = "resource-adapter",
    ) -> None:
        """Commit revocation/receipt side effects outside the caller's rolled-back transaction."""
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._sweep_stale_slots_locked(
                conn, now=now or _now(), actor=actor, include_active=True
            )

    def request(
        self,
        *,
        purpose: str,
        attempt_id: str,
        agent_instance: str,
        slot_key: str = "",
        idempotency_key: Optional[str] = None,
        command_sha256: str = "",
        priority: int = 50,
        parent_lease_id: Optional[str] = None,
        environment: Optional[Mapping[str, str]] = None,
        lease_ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
        actor: str = "resource-adapter",
        owner_pid: Optional[int] = None,
        owner_start_time: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Admit a named consumer, queue it, or inherit its ancestor lease.

        The entire decision and lease creation occurs under ``BEGIN IMMEDIATE``
        so two independent callers cannot both observe capacity as available.
        """
        self._validate_request(purpose, attempt_id, agent_instance, lease_ttl_seconds, priority, self.resource_key)
        idempotency_key = idempotency_key or f"resource_{uuid.uuid4().hex}"
        slot_key = str(slot_key or "").strip()
        inherited_id = parent_lease_id or (environment or {}).get(LEASE_ENV)
        inherited_rejection: Optional[str] = None
        now = _now()
        now_iso = _iso(now)

        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM host_resource_requests WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                request = self.store._row_to_resource_request(existing)
                if (request.resource_key, request.purpose, request.attempt_id,
                    request.agent_instance, request.slot_key, request.command_sha256) != (
                        self.resource_key, purpose, attempt_id, agent_instance, slot_key, command_sha256):
                    raise ResourceAdmissionError("RESOURCE_IDEMPOTENCY_CONFLICT")
                return self._request_result(conn, request, replayed=True)

            pool = conn.execute(
                "SELECT * FROM host_resource_pools WHERE resource_key = ?", (self.resource_key,)
            ).fetchone()
            if not pool or not bool(pool["enabled"]):
                raise ResourceAdmissionError("HOST_RESOURCE_DISABLED")
            capacity = int(pool["capacity"])
            if capacity < 1 or (self.resource_key == "host:heavy" and capacity != 1):
                raise ResourceAdmissionError("HOST_RESOURCE_CAPACITY_INVALID")

            # Sweep stale slots across pools before deciding capacity
            self._sweep_stale_slots_locked(conn, now=now, actor=actor, include_active=True)

            if self._attempt_is_revoked_locked(conn, attempt_id):
                conn.rollback()
                self._persist_stale_slot_sweep_on_isolated_connection(now=now, actor=actor)
                raise ResourceAdmissionError("ATTEMPT_REVOKED")

            request_id = f"rr_{uuid.uuid4().hex[:12]}"

            if inherited_id:
                if self._source_full_locked(conn, self.resource_key):
                    raise ResourceBusyError("PROVIDER_SOURCE_BUSY")
                parent = conn.execute(
                    """
                    SELECT l.*, r.state AS request_state
                    FROM host_resource_leases l
                    JOIN host_resource_requests r ON r.request_id = l.request_id
                    WHERE l.lease_id = ? AND l.resource_key = ?
                    """,
                    (inherited_id, self.resource_key),
                ).fetchone()
                if not parent or parent["request_state"] != HostResourceRequestState.ACTIVE.value:
                    inherited_rejection = "INHERITED_LEASE_INVALID"
                    inherited_id = None
                elif parent["expires_at_utc"] <= now_iso:
                    inherited_rejection = "INHERITED_LEASE_EXPIRED"
                    inherited_id = None
                else:
                    child_count = conn.execute(
                        """
                        SELECT COUNT(*) FROM host_resource_requests
                        WHERE parent_lease_id = ? AND state = ?
                        """,
                        (inherited_id, HostResourceRequestState.INHERITED.value),
                    ).fetchone()[0]
                    if child_count:
                        self._insert_request(
                            conn,
                            HostResourceRequest(
                                request_id=request_id,
                                idempotency_key=idempotency_key,
                                resource_key=self.resource_key,
                                purpose=purpose,
                                attempt_id=attempt_id,
                                agent_instance=agent_instance,
                                state=HostResourceRequestState.QUARANTINED,
                                priority=priority,
                                parent_lease_id=inherited_id,
                                command_sha256=command_sha256,
                                reason_code="INHERITED_CHILD_BUSY",
                                slot_key=slot_key,
                            ),
                        )
                        self._record_explicit_owner_locked(
                            conn,
                            request_id,
                            owner_pid=owner_pid,
                            owner_start_time=owner_start_time,
                            now_iso=now_iso,
                        )
                        self._event(conn, request_id, None, None, HostResourceRequestState.QUARANTINED.value, actor, "INHERITED_CHILD_BUSY")
                        # Commit the refusal ledger before surfacing the
                        # exception; otherwise the connection context would
                        # roll the quarantine row back with the failed call.
                        conn.commit()
                        self.store.flush_pending_receipts(conn)
                        raise ResourceBusyError("INHERITED_CHILD_BUSY")

                    request = HostResourceRequest(
                        request_id=request_id,
                        idempotency_key=idempotency_key,
                        resource_key=self.resource_key,
                        purpose=purpose,
                        attempt_id=attempt_id,
                        agent_instance=agent_instance,
                        state=HostResourceRequestState.INHERITED,
                        priority=priority,
                        parent_lease_id=inherited_id,
                        command_sha256=command_sha256,
                        slot_key=slot_key,
                    )
                    self._insert_request(conn, request)
                    self._record_explicit_owner_locked(
                        conn,
                        request_id,
                        owner_pid=owner_pid,
                        owner_start_time=owner_start_time,
                        now_iso=now_iso,
                    )
                    self._event(conn, request_id, inherited_id, None, request.state.value, actor, "LEASE_INHERITED")
                    return self._request_result(conn, request, lease_id=inherited_id)

            active_or_fenced = conn.execute(
                """
                SELECT r.state, r.slot_key FROM host_resource_requests r
                WHERE r.resource_key = ? AND r.state IN (?, ?)
                """,
                (
                    self.resource_key,
                    HostResourceRequestState.ACTIVE.value,
                    HostResourceRequestState.RECOVERY_REQUIRED.value,
                ),
            ).fetchall()

            active_or_fenced_count = len(active_or_fenced)
            active_slot_keys = {
                row["slot_key"] for row in active_or_fenced
                if row["slot_key"]
            }

            capacity_full = (active_or_fenced_count >= capacity)
            slot_busy = bool(slot_key and slot_key in active_slot_keys)

            if capacity_full:
                state = HostResourceRequestState.QUEUED
                reason = inherited_rejection or "HOST_RESOURCE_BUSY"
            elif self._source_full_locked(conn, self.resource_key):
                state = HostResourceRequestState.QUEUED
                reason = "PROVIDER_SOURCE_BUSY"
            elif slot_busy:
                state = HostResourceRequestState.QUEUED
                reason = inherited_rejection or "SLOT_KEY_BUSY"
            else:
                state = HostResourceRequestState.ACTIVE
                reason = inherited_rejection or "HOST_RESOURCE_ADMITTED"

            request = HostResourceRequest(
                request_id=request_id,
                idempotency_key=idempotency_key,
                resource_key=self.resource_key,
                purpose=purpose,
                attempt_id=attempt_id,
                agent_instance=agent_instance,
                state=state,
                priority=priority,
                command_sha256=command_sha256,
                reason_code=reason,
                slot_key=slot_key,
            )
            self._insert_request(conn, request)
            owner_identity = self._record_explicit_owner_locked(
                conn,
                request_id,
                owner_pid=owner_pid,
                owner_start_time=owner_start_time,
                now_iso=now_iso,
            )
            lease_id: Optional[str] = None
            if state == HostResourceRequestState.ACTIVE:
                lease_id = self._create_lease_locked(
                    conn,
                    request,
                    lease_ttl_seconds=lease_ttl_seconds,
                    now=now,
                    process_pid=owner_identity[0] if owner_identity else None,
                    process_start_time=owner_identity[1] if owner_identity else None,
                )
            self._event(conn, request_id, lease_id, None, state.value, actor, reason)
            return self._request_result(conn, request, lease_id=lease_id)

    def heartbeat(
        self, lease_id: str, sequence: int, *, lease_ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS
    ) -> Dict[str, Any]:
        if sequence < 1 or lease_ttl_seconds < 1:
            raise ValueError("heartbeat sequence and TTL must be positive")
        now = _now()
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT l.*, r.state AS request_state FROM host_resource_leases l
                JOIN host_resource_requests r ON r.request_id = l.request_id
                WHERE l.lease_id = ?
                """,
                (lease_id,),
            ).fetchone()
            if not row or row["request_state"] != HostResourceRequestState.ACTIVE.value:
                raise ResourceAdmissionError("RESOURCE_LEASE_NOT_ACTIVE")
            if sequence <= int(row["heartbeat_sequence"]):
                raise ValueError("HEARTBEAT_OUT_OF_ORDER")
            # An expired lease is not a lease. `request()` already refuses to
            # inherit one, but heartbeat gated only on ACTIVE and then wrote a
            # fresh expiry, so a lease that had already lapsed could be
            # resurrected indefinitely and the fence never formed (audit C5).
            # The asymmetry was the bug: two paths, one boundary.
            if row["expires_at_utc"] and parse_iso_or_expired(row["expires_at_utc"]) <= now:
                raise ResourceAdmissionError("RESOURCE_LEASE_EXPIRED")
            expires = _iso(now + timedelta(seconds=lease_ttl_seconds))
            conn.execute(
                """
                UPDATE host_resource_leases
                SET heartbeat_sequence = ?, expires_at_utc = ?, last_heartbeat_utc = ?
                WHERE lease_id = ?
                """,
                (sequence, expires, _iso(now), lease_id),
            )
            return {"lease_id": lease_id, "heartbeat_sequence": sequence, "expires_at_utc": expires}

    def release(self, request_id: str, *, actor: str = "resource-adapter", reason: str = "RESOURCE_RELEASED") -> Dict[str, Any]:
        """Release a request and promote the oldest queued request if safe."""
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM host_resource_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
            if not row:
                raise ResourceAdmissionError("RESOURCE_REQUEST_NOT_FOUND")
            old_state = row["state"]
            if old_state in {
                HostResourceRequestState.RELEASED.value,
                HostResourceRequestState.QUARANTINED.value,
            }:
                return {"request_id": request_id, "status": "ALREADY_RELEASED", "state": old_state}
            if old_state == HostResourceRequestState.RECOVERY_REQUIRED.value:
                # Expiry is an ambiguity boundary.  A caller must prove the
                # owner is gone and explicitly reconcile it before capacity
                # can be released; releasing here would create a split-brain
                # overlap with an unknown child.
                raise ResourceAdmissionError("RECOVERY_REQUIRED_RELEASE_REFUSED")
            if old_state == HostResourceRequestState.ACTIVE.value:
                active_lease = conn.execute(
                    "SELECT lease_id FROM host_resource_leases WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                inherited_children = conn.execute(
                    """
                    SELECT COUNT(*) FROM host_resource_requests
                    WHERE parent_lease_id = ? AND state = ?
                    """,
                    (
                        active_lease["lease_id"] if active_lease else "",
                        HostResourceRequestState.INHERITED.value,
                    ),
                ).fetchone()[0]
                if inherited_children:
                    raise ResourceBusyError("INHERITED_CHILD_ACTIVE")
            now_iso = current_utc_iso()
            conn.execute(
                "UPDATE host_resource_requests SET state = ?, released_at_utc = ?, reason_code = ? WHERE request_id = ?",
                (HostResourceRequestState.RELEASED.value, now_iso, reason, request_id),
            )
            lease_row = conn.execute(
                "SELECT lease_id FROM host_resource_leases WHERE request_id = ?", (request_id,)
            ).fetchone()
            lease_id = lease_row["lease_id"] if lease_row else row["parent_lease_id"]
            self._event(conn, request_id, lease_id, old_state, HostResourceRequestState.RELEASED.value, actor, reason)
            promoted = self._promote_related_locked(conn, resource_key=row["resource_key"], actor=actor)
            return {"request_id": request_id, "status": "RELEASED", "promoted": promoted}

    def _sweep_stale_slots_locked(
        self,
        conn: Any,
        *,
        now: Optional[datetime] = None,
        ttl_seconds: Optional[int] = None,
        dry_run: bool = False,
        actor: str = "stale-slot-sweeper",
        include_active: bool = True,
        resource_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Sweep stale slots: auto-RELEASE requests older than TTL with dead/unrecorded owners."""
        if ttl_seconds is None:
            ttl_seconds = get_stale_slot_ttl_seconds()
        cdp_max_hold_seconds = get_cdp_max_hold_seconds()
        if ttl_seconds <= 0 and cdp_max_hold_seconds <= 0:
            return {"swept_count": 0, "swept_request_ids": [], "receipts": [], "dry_run": dry_run}

        now = now or _now()
        now_iso = _iso(now)

        state_filter = (
            "('QUEUED', 'RECOVERY_REQUIRED', 'INHERITED')"
            if not include_active
            else "('QUEUED', 'RECOVERY_REQUIRED', 'ACTIVE', 'INHERITED')"
        )
        queued_unrecorded_ttl = get_stale_queued_unrecorded_ttl_seconds()
        rk_filter = "AND resource_key = ?" if resource_key else ""
        params: list[Any] = [resource_key] if resource_key else []

        swept_ids: list[str] = []
        receipts: list[Receipt] = []

        while True:
            newly_swept: list[str] = []
            candidates = conn.execute(
                f"""
                SELECT * FROM host_resource_requests
                WHERE state IN {state_filter} {rk_filter}
                ORDER BY created_at_utc, request_id
                """,
                params,
            ).fetchall()

            for req in candidates:
                req_id = req["request_id"]
                state = req["state"]
                if req_id in swept_ids:
                    continue

                cdp_max_hold_exceeded = False
                if (
                    state == HostResourceRequestState.ACTIVE.value
                    and req["resource_key"] in {"cdp:chatgpt", "cdp:perplexity"}
                    and cdp_max_hold_seconds > 0
                ):
                    promoted = conn.execute(
                        "SELECT recorded_at_utc FROM host_resource_events "
                        "WHERE request_id = ? AND reason_code = 'HOST_RESOURCE_PROMOTED' "
                        "ORDER BY recorded_at_utc DESC LIMIT 1",
                        (req_id,),
                    ).fetchone()
                    activation = promoted["recorded_at_utc"] if promoted else None
                    if activation is None:
                        lease_event = conn.execute(
                            "SELECT recorded_at_utc FROM host_resource_events "
                            "WHERE request_id = ? AND lease_id IS NOT NULL "
                            "ORDER BY recorded_at_utc LIMIT 1",
                            (req_id,),
                        ).fetchone()
                        activation = lease_event["recorded_at_utc"] if lease_event else None
                    activation = activation or req["created_at_utc"]
                    cdp_max_hold_exceeded = (
                        now - parse_iso_or_expired(activation)
                    ).total_seconds() >= cdp_max_hold_seconds
                lease_row = conn.execute(
                    "SELECT * FROM host_resource_leases WHERE request_id = ?", (req_id,)
                ).fetchone()
                if not lease_row and req["parent_lease_id"]:
                    lease_row = conn.execute(
                        "SELECT * FROM host_resource_leases WHERE lease_id = ?", (req["parent_lease_id"],)
                    ).fetchone()

                if state in {HostResourceRequestState.ACTIVE.value, HostResourceRequestState.INHERITED.value}:
                    if not lease_row:
                        heartbeat_expired = True
                    else:
                        exp_str = lease_row["expires_at_utc"]
                        heartbeat_expired = bool(exp_str and parse_iso_or_expired(exp_str) <= now)
                    if not heartbeat_expired and not cdp_max_hold_exceeded:
                        continue

                # (a) Check age relative to TTL:
                # "measured from the later of created/last-seen/last-state-change"
                # Exclude fence events (LEASE_EXPIRED) and auto-release events so
                # fencing an already-dead lease does not reset its staleness timer (M2).
                owner_pid, owner_start_time, owner_last_seen = _request_owner_identity(req)
                timestamps: list[datetime] = [parse_iso_or_expired(req["created_at_utc"])]
                if lease_row and lease_row["last_heartbeat_utc"]:
                    timestamps.append(parse_iso_or_expired(lease_row["last_heartbeat_utc"]))
                if owner_last_seen:
                    # The request's owner-identity record is authoritative
                    # last-seen evidence for that owner and counts toward the
                    # age, not just toward the liveness veto (finding 2).
                    timestamps.append(parse_iso_or_expired(owner_last_seen))

                max_ev = conn.execute(
                    """
                    SELECT MAX(recorded_at_utc) AS max_ev FROM host_resource_events
                    WHERE request_id = ? AND reason_code NOT IN ('LEASE_EXPIRED', 'STALE_SLOT_AUTO_RELEASED', 'CDP_MAX_HOLD_EXCEEDED')
                    """,
                    (req_id,),
                ).fetchone()
                if max_ev and max_ev["max_ev"]:
                    timestamps.append(parse_iso_or_expired(max_ev["max_ev"]))

                latest_activity = max(timestamps)
                age_seconds = (now - latest_activity).total_seconds()
                if not cdp_max_hold_exceeded and (ttl_seconds <= 0 or age_seconds < ttl_seconds):
                    continue

                # (b) Owner liveness resolves EVERY recorded identity, on the
                # lease and on the request (finding 2). One live -- or
                # unprovable -- owner keeps the hold; elapsed TTL alone never
                # establishes process death.
                if state == HostResourceRequestState.INHERITED.value:
                    child_lease = conn.execute(
                        "SELECT * FROM host_resource_leases WHERE request_id = ?", (req_id,)
                    ).fetchone()
                    identities: list[tuple[Optional[int], Optional[float]]] = []
                    if child_lease and child_lease["process_pid"] is not None:
                        identities.append((child_lease["process_pid"], child_lease["process_start_time"]))
                    if owner_pid is not None:
                        identities.append((owner_pid, owner_start_time))
                    if not identities:
                        # No identity of the child's own was ever recorded, and
                        # the parent's liveness proves nothing about a surviving
                        # child: keep the hold until the child's termination is
                        # established or an operator clears it explicitly
                        # (finding 3).
                        continue
                    is_gone, evidence = self._all_recorded_owners_gone(identities)
                    if not is_gone:
                        continue
                    evidence = "OWNER_DEAD"
                elif state == HostResourceRequestState.QUEUED.value:
                    # A waiter holds no capacity. Only a recorded owner that is
                    # provably gone (short TTL), or a never-recorded owner past
                    # the long cutoff, makes it a ghost. A live or unprovable
                    # recorded owner keeps it at any age.
                    if owner_pid is not None:
                        is_gone, evidence = self._all_recorded_owners_gone([(owner_pid, owner_start_time)])
                        if not is_gone:
                            continue
                        evidence = "OWNER_DEAD"
                    else:
                        # The effective cutoff is max(TDCONDUCTOR_STALE_SLOT_TTL_S, this
                        # value): the general age check above runs first by design.
                        if queued_unrecorded_ttl <= 0 or age_seconds < queued_unrecorded_ttl:
                            continue
                        evidence = "OWNER_UNRECORDED"
                else:
                    identities = []
                    if lease_row and lease_row["process_pid"] is not None:
                        identities.append((lease_row["process_pid"], lease_row["process_start_time"]))
                    if owner_pid is not None:
                        identities.append((owner_pid, owner_start_time))
                    if not identities:
                        # A max-hold deadline is not proof that an unrecorded
                        # owner is gone. Preserve the ordinary stale-slot TTL.
                        if cdp_max_hold_exceeded and (ttl_seconds <= 0 or age_seconds < ttl_seconds):
                            continue
                        is_gone, evidence = True, "OWNER_UNRECORDED"
                    else:
                        is_gone, evidence = self._all_recorded_owners_gone(identities)
                        if not is_gone:
                            continue
                        evidence = "OWNER_DEAD"

                # Never auto-release any parent that still has surviving INHERITED children.
                lease_id = lease_row["lease_id"] if lease_row else req["parent_lease_id"]
                if lease_id:
                    child_rows = conn.execute(
                        "SELECT request_id FROM host_resource_requests WHERE parent_lease_id = ? AND state = ?",
                        (lease_id, HostResourceRequestState.INHERITED.value),
                    ).fetchall()
                    active_child_count = sum(
                        1
                        for c in child_rows
                        if c["request_id"] not in swept_ids and c["request_id"] != req_id
                    )
                    if active_child_count > 0:
                        continue

                newly_swept.append(req_id)
                swept_ids.append(req_id)

                if not dry_run:
                    old_state = req["state"]
                    old_reason = req["reason_code"]
                    release_reason = "CDP_MAX_HOLD_EXCEEDED" if cdp_max_hold_exceeded else "STALE_SLOT_AUTO_RELEASED"
                    event_details = {
                        "previous_state": old_state,
                        "previous_reason_code": old_reason,
                        "evidence": evidence,
                        "stale_reason": release_reason,
                        "ttl_seconds": ttl_seconds,
                        "age_seconds": age_seconds,
                    }
                    receipt_result = {
                        "request_id": req_id,
                        "status": "RELEASED",
                        "reason": release_reason,
                        "previous_state": old_state,
                        "previous_reason_code": old_reason,
                        "resource_key": req["resource_key"],
                        "evidence": evidence,
                        "age_seconds": age_seconds,
                    }
                    if evidence == "OWNER_UNRECORDED":
                        event_details["warning"] = "OWNER_UNRECORDED_RECLAIM"
                        receipt_result["warning"] = "OWNER_UNRECORDED_RECLAIM"

                    conn.execute(
                        "UPDATE host_resource_requests SET state = ?, released_at_utc = ?, reason_code = ? WHERE request_id = ?",
                        (HostResourceRequestState.RELEASED.value, now_iso, release_reason, req_id),
                    )

                    # (H2) Revoke the lease row this request owns. A row reached
                    # only through parent_lease_id belongs to the parent and
                    # must stay while that parent may still be running.
                    conn.execute(
                        "DELETE FROM host_resource_leases WHERE request_id = ?", (req_id,)
                    )
                    owns_lease = lease_row is not None and lease_row["request_id"] == req_id
                    if owns_lease and state != HostResourceRequestState.INHERITED.value:
                        conn.execute(
                            "DELETE FROM host_resource_leases WHERE lease_id = ?",
                            (lease_row["lease_id"],),
                        )

                    # (H2) Mark associated attempt outcome as UNKNOWN and revoke lease in leases:
                    attempt_id = req["attempt_id"]
                    if attempt_id:
                        conn.execute(
                            """
                            UPDATE host_resource_requests
                            SET state = ?, released_at_utc = ?, reason_code = ?
                            WHERE attempt_id = ? AND state = ?
                            """,
                            (
                                HostResourceRequestState.RELEASED.value,
                                now_iso,
                                release_reason,
                                attempt_id,
                                HostResourceRequestState.QUEUED.value,
                            ),
                        )
                        conn.execute(
                            "DELETE FROM leases WHERE attempt_id = ?", (attempt_id,)
                        )
                        conn.execute(
                            """
                            UPDATE attempts
                            SET status = 'UNKNOWN', reason_code = ?, ended_at_utc = ?
                            WHERE attempt_id = ?
                            """,
                            (release_reason, now_iso, attempt_id),
                        )
                        att_row = conn.execute(
                            "SELECT work_item_id FROM attempts WHERE attempt_id = ?", (attempt_id,)
                        ).fetchone()
                        if att_row and att_row["work_item_id"]:
                            wi_id = att_row["work_item_id"]
                            # The fence follows the store's claim authority
                            # (current_claim_attempt_id/current_claim_generation),
                            # never wall-clock ordering: after a replacement
                            # claim -- even one with an earlier claimed_at_utc
                            # after clock rollback -- the running work item
                            # belongs to the replacement and must not be fenced
                            # (finding 4). The update is conditional in this
                            # same transaction, and the event is written only
                            # when the update actually fenced something.
                            wi_row = conn.execute(
                                "SELECT state FROM work_items WHERE work_item_id = ?", (wi_id,)
                            ).fetchone()
                            if wi_row and wi_row["state"] in (
                                WorkItemState.CLAIMED.value,
                                WorkItemState.DISPATCHING.value,
                                WorkItemState.RUNNING.value,
                                WorkItemState.WAITING_EXTERNAL.value,
                                WorkItemState.REVIEW.value,
                                WorkItemState.RECOVERY_REQUIRED.value,
                            ):
                                target_wi_st = WorkItemState.RECOVERY_REQUIRED.value
                                fenced = conn.execute(
                                    """
                                    UPDATE work_items SET state = ?
                                    WHERE work_item_id = ?
                                      AND current_claim_attempt_id = ?
                                      AND current_claim_generation = COALESCE(
                                          (SELECT claim_generation FROM claims WHERE attempt_id = ?),
                                          -1
                                      )
                                    """,
                                    (target_wi_st, wi_id, attempt_id, attempt_id),
                                )
                                if fenced.rowcount == 1:
                                    old_wi_st = wi_row["state"]
                                    conn.execute(
                                        """
                                        INSERT INTO events (
                                            event_id, work_item_id, attempt_id, previous_state, next_state,
                                            actor_identity, reason_code, recorded_at_utc, details_json, schema_version
                                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                        """,
                                        (
                                            f"evt_{uuid.uuid4().hex[:12]}",
                                            wi_id,
                                            attempt_id,
                                            old_wi_st,
                                            target_wi_st,
                                            actor,
                                            release_reason,
                                            now_iso,
                                            json.dumps(
                                                {
                                                    "outcome": "UNKNOWN",
                                                    "stale_slot_auto_released": release_reason == "STALE_SLOT_AUTO_RELEASED",
                                                    "release_reason": release_reason,
                                                    "evidence": evidence,
                                                    "age_seconds": age_seconds,
                                                    **(
                                                        {"warning": "OWNER_UNRECORDED_RECLAIM"}
                                                        if evidence == "OWNER_UNRECORDED"
                                                        else {}
                                                    ),
                                                }
                                            ),
                                            "conductor.event.v1",
                                        ),
                                    )

                    self._event(
                        conn,
                        request_id=req_id,
                        lease_id=lease_id,
                        previous=old_state,
                        next_state=HostResourceRequestState.RELEASED.value,
                        actor=actor,
                        reason=release_reason,
                        details=event_details,
                        event_time=now,
                    )
                    receipt = Receipt(
                        receipt_id=f"rcp_{uuid.uuid4().hex[:12]}",
                        command_id=f"cmd_stale_slot_{req_id}_{uuid.uuid4().hex[:8]}",
                        idempotency_key=f"stale_slot_auto_release_{req_id}",
                        status="SUCCESS",
                        result=receipt_result,
                        processed_at_utc=now_iso,
                    )
                    self.store.save_receipt(receipt, conn=conn)
                    receipts.append(receipt)
                    self._promote_related_locked(conn, resource_key=req["resource_key"], actor=actor)

            if not newly_swept:
                break

        return {
            "swept_count": len(swept_ids),
            "swept_request_ids": swept_ids,
            "receipts": receipts,
            "dry_run": dry_run,
        }

    def sweep_stale_slots(
        self,
        *,
        now: Optional[datetime] = None,
        ttl_seconds: Optional[int] = None,
        dry_run: bool = False,
        actor: str = "stale-slot-sweeper",
    ) -> Dict[str, Any]:
        """Sweep stale slots explicitly."""
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return self._sweep_stale_slots_locked(
                conn,
                now=now,
                ttl_seconds=ttl_seconds,
                dry_run=dry_run,
                actor=actor,
                include_active=True,
            )

    def reconcile(
        self,
        *,
        dry_run: bool = False,
        now: Optional[datetime] = None,
        stale_slot_ttl_seconds: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Mark expired resource leases recovery-required; sweep stale slots."""
        if self.store is not None:
            # Maintenance drains the committed receipt outbox too: a separate
            # CLI writer that commits a receipt and dies before file delivery
            # leaves rows only a surviving store can deliver (finding 6).
            self.store.ensure_receipt_files_delivered()
        now = now or _now()
        now_iso = _iso(now)
        expired_query = """
                SELECT l.lease_id, l.request_id, r.state FROM host_resource_leases l
                JOIN host_resource_requests r ON r.request_id = l.request_id
                WHERE r.state = ? AND l.expires_at_utc < ?
                """
        # The daemon calls this every poll. Look first without the write lock:
        # taking BEGIN IMMEDIATE once a second when nothing has expired only
        # contends with claims and admissions on the live workstation.
        with self.store._connection() as conn:
            has_expired = conn.execute(
                expired_query, (HostResourceRequestState.ACTIVE.value, now_iso)
            ).fetchone() is not None
            has_sweepable = conn.execute(
                "SELECT 1 FROM host_resource_requests WHERE state IN ('RECOVERY_REQUIRED', 'INHERITED')"
            ).fetchone() is not None
            if not has_expired and not has_sweepable:
                return {
                    "expired_count": 0,
                    "request_ids": [],
                    "stale_released_count": 0,
                    "stale_request_ids": [],
                    "dry_run": dry_run,
                }
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")  # re-read under the lock: no TOCTOU
            sweep_result = self._sweep_stale_slots_locked(
                conn,
                now=now,
                ttl_seconds=stale_slot_ttl_seconds,
                dry_run=dry_run,
                actor="reconciler",
                include_active=True,
            )
            rows = conn.execute(
                expired_query, (HostResourceRequestState.ACTIVE.value, now_iso)
            ).fetchall()
            if not dry_run:
                for row in rows:
                    conn.execute(
                        "UPDATE host_resource_requests SET state = ?, reason_code = ? WHERE request_id = ?",
                        (HostResourceRequestState.RECOVERY_REQUIRED.value, "LEASE_EXPIRED", row["request_id"]),
                    )
                    self._event(
                        conn,
                        row["request_id"],
                        row["lease_id"],
                        row["state"],
                        HostResourceRequestState.RECOVERY_REQUIRED.value,
                        "reconciler",
                        "LEASE_EXPIRED",
                        event_time=now,
                    )
            return {
                "expired_count": len(rows),
                "request_ids": [row["request_id"] for row in rows],
                "stale_released_count": sweep_result["swept_count"],
                "stale_request_ids": sweep_result["swept_request_ids"],
                "dry_run": dry_run,
            }

    def recover(
        self,
        request_id: str,
        *,
        operator_attestation: bool = False,
        reason: str = "",
        actor: str = "resource-recovery",
    ) -> Dict[str, Any]:
        """Clear one RECOVERY_REQUIRED request once its owner is proven gone.

        ``release`` refuses this state on purpose: an expired lease is an
        ambiguity boundary, not a death certificate.  Recovery is the explicit
        crossing of that boundary and it demands evidence.

        A lease that recorded its bounded child yields that evidence on its own:
        the pid is gone, or the pid was reused and its start time no longer
        matches the one recorded at admission.  A lease that never recorded a
        child - a consumer that took capacity and died before attaching one -
        cannot be adjudicated by the harness at all, so an operator must attest
        the owner is gone and say why.  Attestation never overrides a process
        that is still running.  Both paths write their evidence into the event
        ledger, so a recovered slot always names who freed it and on what basis.
        """
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM host_resource_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
            if not row:
                raise ResourceAdmissionError("RESOURCE_REQUEST_NOT_FOUND")
            if row["state"] != HostResourceRequestState.RECOVERY_REQUIRED.value:
                raise ResourceAdmissionError("RESOURCE_REQUEST_NOT_RECOVERABLE")
            retained_provider = row["resource_key"] in PROVIDER_SOURCE_BY_POOL
            if retained_provider and not (operator_attestation and reason.strip()):
                # A dead local wrapper is not evidence that a remote provider
                # stopped. Every provider hold requires explicit native evidence.
                raise ResourceAdmissionError("RETAINED_PROVIDER_TERMINAL_UNPROVEN")

            lease_row = conn.execute(
                "SELECT * FROM host_resource_leases WHERE request_id = ?", (request_id,)
            ).fetchone()
            lease_id = lease_row["lease_id"] if lease_row else row["parent_lease_id"]

            inherited_children = conn.execute(
                """
                SELECT COUNT(*) FROM host_resource_requests
                WHERE parent_lease_id = ? AND state = ?
                """,
                (lease_id or "", HostResourceRequestState.INHERITED.value),
            ).fetchone()[0]
            if inherited_children:
                # The split-brain the release refusal exists to prevent: the
                # parent is gone but a child still believes it holds capacity.
                raise ResourceBusyError("INHERITED_CHILD_ACTIVE")

            owner_gone, evidence = self._owner_liveness(
                lease_row["process_pid"] if lease_row else None,
                lease_row["process_start_time"] if lease_row else None,
            )
            if not owner_gone:
                if evidence == "OWNER_PROCESS_ALIVE":
                    raise ResourceAdmissionError("OWNER_PROCESS_ALIVE")
                if not operator_attestation:
                    raise ResourceAdmissionError("OWNER_LIVENESS_UNPROVEN")
                if not reason.strip():
                    raise ValueError("operator attestation requires a reason")
                evidence = "OPERATOR_ATTESTED"

            if retained_provider:
                evidence = "OPERATOR_PROVIDER_TERMINAL_ATTESTED"
            attested = evidence in {"OPERATOR_ATTESTED", "OPERATOR_PROVIDER_TERMINAL_ATTESTED"}
            reason_code = "RECOVERY_ATTESTED" if attested else "RECOVERY_OWNER_GONE"
            conn.execute(
                "UPDATE host_resource_requests SET state = ?, released_at_utc = ?, reason_code = ? WHERE request_id = ?",
                (HostResourceRequestState.RELEASED.value, current_utc_iso(), reason_code, request_id),
            )
            self._event(
                conn,
                request_id,
                lease_id,
                HostResourceRequestState.RECOVERY_REQUIRED.value,
                HostResourceRequestState.RELEASED.value,
                actor,
                reason_code,
                details={
                    "evidence": evidence,
                    "operator_reason": reason.strip(),
                    "recovered_lease_id": lease_id,
                },
            )
            promoted = self._promote_related_locked(conn, resource_key=row["resource_key"], actor=actor)
            return {
                "request_id": request_id,
                "status": "RECOVERED",
                "evidence": evidence,
                "attested": attested,
                "promoted": promoted,
            }

    @staticmethod
    def _owner_liveness(pid: Optional[int], start_time: Optional[float]) -> tuple[bool, str]:
        """Adjudicate a recorded lease process as gone, alive, or unrecorded."""
        if pid is None:
            return False, "OWNER_UNRECORDED"
        try:
            observed_start = psutil.Process(int(pid)).create_time()
        except psutil.NoSuchProcess:
            return True, "OWNER_PROCESS_GONE"
        except (OSError, ValueError, psutil.Error):
            return False, "OWNER_LIVENESS_UNPROVEN"
        if start_time is None:
            return False, "OWNER_LIVENESS_UNPROVEN"
        if abs(observed_start - float(start_time)) > 1.0:
            # Same pid, different process: the owner died and the OS reused it.
            return True, "OWNER_PID_REUSED"
        return False, "OWNER_PROCESS_ALIVE"

    @classmethod
    def _all_recorded_owners_gone(
        cls, identities: Sequence[tuple[Optional[int], Optional[float]]]
    ) -> tuple[bool, str]:
        """Adjudicate every recorded owner identity together (finding 2).

        A single identity that is alive -- or whose liveness cannot be proven
        either way -- keeps the hold. Release requires every recorded identity
        to be proven dead; elapsed time alone never establishes that.
        """
        evidence = "OWNER_PROCESS_GONE"
        for pid, start_time in identities:
            owner_gone, owner_evidence = cls._owner_liveness(pid, start_time)
            if not owner_gone:
                return False, owner_evidence
            evidence = owner_evidence
        return True, evidence

    def status(self, *, now: Optional[datetime] = None) -> Dict[str, Any]:
        pool = self.store.get_resource_pool(self.resource_key)
        requests = self.store.list_resource_requests(resource_key=self.resource_key)
        leases = self.store.list_resource_leases(resource_key=self.resource_key)
        counts: Dict[str, int] = {}
        for request in requests:
            counts[request.state.value] = counts.get(request.state.value, 0) + 1

        with self.store._connection() as conn:
            sweepable = self._sweep_stale_slots_locked(
                conn,
                now=now,
                resource_key=self.resource_key,
                dry_run=True,
                include_active=True,
            )
            holders = self._holder_rows_locked(conn, self.resource_key)
        sweepable_count = sweepable["swept_count"]

        return {
            "resource_key": self.resource_key,
            "capacity": pool.capacity if pool else 0,
            "enabled": bool(pool and pool.enabled),
            "active_units": counts.get(HostResourceRequestState.ACTIVE.value, 0),
            "queued": counts.get(HostResourceRequestState.QUEUED.value, 0),
            "recovery_required": counts.get(HostResourceRequestState.RECOVERY_REQUIRED.value, 0),
            "sweepable_count": sweepable_count,
            "holders": holders,
            "state_counts": counts,
            "storage": self.store.storage_status(),
            "requests": [request.to_dict() for request in requests],
            "leases": [lease.to_dict() for lease in leases],
        }

    def child_environment(
        self, lease_id: str, base_environment: Optional[Mapping[str, str]] = None
    ) -> Dict[str, str]:
        lease = self.store.get_resource_lease(lease_id)
        if not lease:
            raise ResourceAdmissionError("RESOURCE_LEASE_NOT_FOUND")
        request = self.store.get_resource_request(lease.request_id)
        if not request or request.state != HostResourceRequestState.ACTIVE:
            raise ResourceAdmissionError("RESOURCE_LEASE_NOT_ACTIVE")
        env = dict(base_environment or os.environ)
        env[LEASE_ENV] = lease_id
        return env

    def run_bounded_pytest(
        self,
        *,
        python_executable: str,
        pytest_args: Sequence[str],
        cwd: str | pathlib.Path,
        attempt_id: str,
        agent_instance: str,
        idempotency_key: Optional[str] = None,
        parent_lease_id: Optional[str] = None,
        timeout_seconds: float = 7200.0,
        heartbeat_interval_seconds: float = 30.0,
        base_environment: Optional[Mapping[str, str]] = None,
        force_heavy: bool = False,
    ) -> Dict[str, Any]:
        """Run only ``<python> -m pytest`` through the real subprocess path."""
        if not python_executable or isinstance(pytest_args, (str, bytes)) or not isinstance(pytest_args, Sequence):
            raise ValueError("python executable and pytest args are required")
        if timeout_seconds <= 0 or heartbeat_interval_seconds <= 0:
            raise ValueError("timeouts must be positive")
        executable = self._validate_python_executable(python_executable)
        cwd_path = pathlib.Path(cwd).expanduser().resolve()
        if not cwd_path.is_dir():
            raise ValueError("pytest cwd must be an existing directory")
        normalized_args = [str(arg) for arg in pytest_args]
        if normalized_args and normalized_args[0] == "--":
            normalized_args = normalized_args[1:]
        classification = classify_pytest_invocation(normalized_args, cwd=cwd_path)
        if force_heavy and classification == "pytest_focused":
            classification = "pytest_full"
        command = [str(executable), "-m", "pytest", *normalized_args]
        command_sha256 = hashlib.sha256(json.dumps(command, separators=(",", ":")).encode("utf-8")).hexdigest()
        if classification == "pytest_focused":
            admission = self._log_focused_request(
                attempt_id=attempt_id,
                agent_instance=agent_instance,
                idempotency_key=idempotency_key,
                command_sha256=command_sha256,
            )
        else:
            admission = self.request(
                purpose="pytest_full" if classification == "pytest_full" else "pytest_heavy",
                attempt_id=attempt_id,
                agent_instance=agent_instance,
                idempotency_key=idempotency_key,
                command_sha256=command_sha256,
                parent_lease_id=parent_lease_id,
                environment=base_environment,
            )
        if admission.get("idempotent_replay"):
            replay_state = admission["state"]
            replay_status = "ALREADY_ACTIVE" if replay_state in {
                HostResourceRequestState.ACTIVE.value,
                HostResourceRequestState.INHERITED.value,
            } else "QUEUED" if replay_state == HostResourceRequestState.QUEUED.value else "ALREADY_TERMINAL"
            return {**admission, "classification": classification, "status": replay_status, "exit_code": None}
        if admission["state"] == HostResourceRequestState.QUEUED.value:
            return {**admission, "classification": classification, "status": "QUEUED", "exit_code": None}

        request_id = admission["request_id"]
        lease_id = admission["lease_id"]
        env_source = dict(os.environ)
        if base_environment is not None:
            env_source.update({str(key): str(value) for key, value in base_environment.items()})
        env = {
            str(key): str(value)
            for key, value in env_source.items()
            if str(key) in _CHILD_ENV_ALLOWLIST or str(key).startswith("TDCONDUCTOR_")
        }
        env.pop(LEASE_ENV, None)
        if lease_id:
            env[LEASE_ENV] = lease_id
        started = time.monotonic()
        contained: Optional[ContainedProcess] = None
        stdout = ""
        stderr = ""
        completed = False
        timed_out = False
        lease_lost = False

        def record_identity(process: subprocess.Popen[str]) -> None:
            # Runs before the suspended Windows child executes any payload.
            process_start_time: Optional[float]
            try:
                process_start_time = psutil.Process(process.pid).create_time()
            except (OSError, psutil.Error):
                process_start_time = None
            if admission["state"] == HostResourceRequestState.ACTIVE.value:
                with self.store._connection() as conn:
                    conn.execute(
                        "UPDATE host_resource_leases SET process_pid = ?, process_start_time = ? WHERE lease_id = ?",
                        (process.pid, process_start_time, lease_id),
                    )
            elif admission["state"] == HostResourceRequestState.INHERITED.value:
                # An inherited child shares the parent's lease row, so the
                # child's own identity has nowhere there to live. Record it on
                # the request itself: the sweep must adjudicate the child by
                # the child, never by the parent, and a child whose identity
                # went unrecorded keeps the hold (finding 3).
                with self.store._connection() as conn:
                    conn.execute(
                        """
                        UPDATE host_resource_requests
                        SET owner_process_pid = ?, owner_process_start_time = ?,
                            owner_identity_source = 'SPAWNED_CHILD', owner_last_seen_at_utc = ?
                        WHERE request_id = ?
                        """,
                        (process.pid, process_start_time, current_utc_iso(), request_id),
                    )

        try:
            try:
                contained = ContainedProcess(
                    command,
                    cwd=str(cwd_path),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    on_started=record_identity,
                )
            except ContainmentError as exc:
                # The constructor already cleaned up; keep its proof (or lack
                # of one) so the `finally` below decides on evidence.
                contained = exc.contained_process
                raise
            sequence = 1
            while True:
                try:
                    stdout, stderr = contained.communicate(timeout=heartbeat_interval_seconds)
                    break
                except subprocess.TimeoutExpired:
                    if os.name == "nt" and contained.poll() is not None:
                        # pytest itself has exited; only a leftover descendant
                        # still holds the output pipes. POSIX must not poll
                        # here: reaping the leader loses the group anchor.
                        contained.kill()
                        stdout, stderr = self._drain_killed(contained)
                        break
                    if time.monotonic() - started >= timeout_seconds:
                        timed_out = True
                        contained.terminate()
                        try:
                            stdout, stderr = contained.communicate(timeout=10)
                        except subprocess.TimeoutExpired:
                            contained.kill()
                            stdout, stderr = self._drain_killed(contained)
                        break
                    if lease_id:
                        sequence += 1
                        try:
                            self.heartbeat(lease_id, sequence)
                        except Exception:
                            # The lease was fenced or released while our child
                            # ran; left alone the pytest process kept running
                            # unattended on the host (audit C11). `close` below
                            # takes the whole tree down.
                            lease_lost = True
                            raise
            completed = True
            return {
                **admission,
                "classification": classification,
                "status": "TIMEOUT" if timed_out else ("PASSED" if contained.returncode == 0 else "FAILED"),
                "exit_code": contained.returncode,
                "stdout": stdout,
                "stderr": stderr,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        finally:
            # Capacity is released only once the whole tree is proven gone:
            # xdist workers and other descendants can outlive pytest itself.
            # `contained is None` means the launch failed before a child existed.
            if contained is not None and not contained.close():
                print(f"conductor: pytest tree not proven dead: {contained.cleanup_errors}", file=sys.stderr)
                self._mark_recovery(request_id, reason="PYTEST_TERMINATION_AMBIGUOUS")
            elif lease_id and lease_lost:
                # We killed the tree and proved its exit, but the request may
                # already be fenced -- and `release` refuses RECOVERY_REQUIRED by
                # design, which would raise from inside this `finally` and mask
                # the lease-lost error. Release only what is still ours.
                current = self.store.get_resource_request(request_id)
                if current is not None and current.state == HostResourceRequestState.ACTIVE:
                    self.release(request_id, reason="PYTEST_LEASE_LOST")
            elif lease_id:
                self.release(
                    request_id,
                    reason="PYTEST_TIMEOUT" if timed_out else "PYTEST_COMPLETED" if completed else "PYTEST_ABORTED",
                )

    @staticmethod
    def _drain_killed(contained: ContainedProcess) -> tuple[str, str]:
        """Collect output after a kill; `close` alone decides whether the tree died."""
        try:
            stdout, stderr = contained.communicate(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return "", "child termination could not be observed"
        return stdout or "", stderr or ""

    @staticmethod
    def _validate_python_executable(python_executable: str) -> pathlib.Path:
        candidate = pathlib.Path(python_executable).expanduser().resolve()
        if not candidate.is_file() or not _PYTHON_EXECUTABLE_RE.fullmatch(candidate.name):
            raise ValueError("pytest adapter requires an existing Python interpreter executable")
        return candidate

    def _log_focused_request(
        self,
        *,
        attempt_id: str,
        agent_instance: str,
        idempotency_key: Optional[str],
        command_sha256: str,
    ) -> Dict[str, Any]:
        idempotency_key = idempotency_key or f"resource_{uuid.uuid4().hex}"
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM host_resource_requests WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing:
                return self._request_result(conn, self.store._row_to_resource_request(existing), replayed=True)
            now = current_utc_iso()
            request = HostResourceRequest(
                request_id=f"rr_{uuid.uuid4().hex[:12]}",
                idempotency_key=idempotency_key,
                resource_key=self.resource_key,
                purpose="pytest_focused",
                attempt_id=attempt_id,
                agent_instance=agent_instance,
                state=HostResourceRequestState.RELEASED,
                released_at_utc=now,
                command_sha256=command_sha256,
                reason_code="PYTEST_FOCUSED_NO_HEAVY_LEASE",
            )
            self._insert_request(conn, request)
            self._event(
                conn,
                request.request_id,
                None,
                None,
                request.state.value,
                "resource-adapter",
                request.reason_code or "PYTEST_FOCUSED_NO_HEAVY_LEASE",
            )
            return self._request_result(conn, request)

    @staticmethod
    def _validate_request(
        purpose: str, attempt_id: str, agent_instance: str, ttl: int, priority: int, resource_key: str = RESOURCE_KEY
    ) -> None:
        if purpose not in VALID_PURPOSES:
            raise ValueError(f"unsupported resource purpose: {purpose}")
        if not attempt_id or not agent_instance:
            raise ValueError("attempt_id and agent_instance are required")
        if ttl < 1:
            raise ValueError("lease TTL must be positive")
        if not 0 <= priority <= 1000:
            raise ValueError("priority must be between 0 and 1000")
        if resource_key in PROVIDER_POOLS and purpose != "provider_" + resource_key.split(":", 1)[1]:
            raise ValueError("provider pool requires its actual source purpose")
        if purpose.startswith("provider_") and resource_key != PURPOSE_TO_RESOURCE_KEY[purpose]:
            raise ValueError("provider purpose must use its actual source pool")

        # Cross-contamination invariants
        # A pytest or playwright purpose must NEVER admit into a cdp:* pool
        if (purpose.startswith("pytest_") or purpose == "playwright") and resource_key.startswith("cdp:"):
            raise ValueError(f"pytest purpose '{purpose}' cannot consume CDP pool '{resource_key}'")

        # Only pytest may consume host:heavy; browser/provider work is independent.
        if not purpose.startswith("pytest_") and resource_key == "host:heavy":
            raise ValueError(f"non-pytest purpose '{purpose}' cannot consume '{resource_key}'")

        # Specific purpose to pool alignment, derived rather than hand-listed.
        # Three of these used to be written out by hand and `cdp_tv` was added
        # to every other table without one, so a TV capture could admit into
        # cdp:gemini and starve that lane (C6). A loop cannot skip a purpose.
        pinned = PURPOSE_TO_RESOURCE_KEY.get(purpose)
        if pinned is not None and pinned.startswith("cdp:") and resource_key != pinned:
            raise ValueError(f"purpose '{purpose}' cannot consume pool '{resource_key}'")

    def retain_observed_attempt(
        self, *, observation_key: str, original_owner: str, evidence_ref: str,
        evidence_sha256: str, actor: str, native_attempt_id: Optional[str] = None,
        existing_request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Import trusted uncertainty into the existing resource journal.

        This is a capacity hold, never a grant or a native submission. Unknown
        native identity stays unknown; the synthetic observation identity is
        explicitly labeled. An exact existing request is fenced in place,
        including a request incorrectly released by an older provider wrapper.
        The trusted caller must preserve a stable observation key and evidence.
        """
        source = PROVIDER_SOURCE_BY_POOL.get(self.resource_key)
        if self.resource_key not in PROVIDER_POOLS:
            raise ResourceAdmissionError("RETAINED_PROVIDER_SOURCE_REQUIRED")
        for value in (observation_key, original_owner, evidence_ref, actor):
            if not isinstance(value, str) or not value.strip() or len(value) > 4096:
                raise ValueError("retained observation needs bounded identity and evidence references")
        if not isinstance(evidence_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", evidence_sha256):
            raise ValueError("retained observation requires exact evidence SHA256")
        if native_attempt_id is not None and (not isinstance(native_attempt_id, str)
                or not native_attempt_id.strip() or len(native_attempt_id) > 4096
                or native_attempt_id.startswith("unbound-observation:")):
            raise ValueError("native attempt identity must be supplied only when verified")
        if existing_request_id is not None and not native_attempt_id:
            raise ValueError("binding an existing request requires its verified attempt identity")
        payload = {"source": source, "observation_key": observation_key,
                   "original_owner": original_owner, "evidence_ref": evidence_ref,
                   "evidence_sha256": evidence_sha256, "native_attempt_id": native_attempt_id,
                   "existing_request_id": existing_request_id}
        observation_id = hashlib.sha256((source + "\0" + observation_key).encode()).hexdigest()
        event_id = "hre_observed_" + observation_id
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = conn.execute("SELECT request_id,details_json FROM host_resource_events WHERE event_id=?",
                                    (event_id,)).fetchone()
            if previous is not None:
                if json.loads(previous["details_json"]) != payload:
                    raise ResourceAdmissionError("RETAINED_OBSERVATION_DRIFT")
                row = conn.execute("SELECT * FROM host_resource_requests WHERE request_id=?",
                                   (previous["request_id"],)).fetchone()
                return self._request_result(conn, self.store._row_to_resource_request(row), replayed=True)
            row = None
            if existing_request_id is not None:
                row = conn.execute("SELECT * FROM host_resource_requests WHERE request_id=?",
                                   (existing_request_id,)).fetchone()
                if (row is None or row["attempt_id"] != native_attempt_id
                        or row["agent_instance"] != original_owner
                        or PROVIDER_SOURCE_BY_POOL.get(row["resource_key"]) != source):
                    raise ResourceAdmissionError("RETAINED_REQUEST_IDENTITY_MISMATCH")
            elif native_attempt_id is not None:
                matches = [r for r in conn.execute(
                    "SELECT * FROM host_resource_requests WHERE attempt_id=? AND agent_instance=?",
                    (native_attempt_id, original_owner)).fetchall()
                    if PROVIDER_SOURCE_BY_POOL.get(r["resource_key"]) == source]
                if len(matches) > 1:
                    raise ResourceAdmissionError("RETAINED_ATTEMPT_AMBIGUOUS")
                row = matches[0] if matches else None
            if row is None:
                request = HostResourceRequest(
                    request_id="rr_" + uuid.uuid4().hex[:12],
                    idempotency_key="retained_observation:" + observation_id,
                    resource_key="provider:" + source, purpose="provider_" + source,
                    attempt_id=native_attempt_id or "unbound-observation:" + observation_id,
                    agent_instance=original_owner, state=HostResourceRequestState.RECOVERY_REQUIRED,
                    reason_code="PROVIDER_RETAINED_ATTEMPT", command_sha256=evidence_sha256)
                self._insert_request(conn, request)
                old_state = None
                lease_id = None  # Imported uncertainty grants no execution lease.
            else:
                if row["state"] not in {"ACTIVE", "INHERITED", "RELEASED", "RECOVERY_REQUIRED"}:
                    raise ResourceAdmissionError("RETAINED_REQUEST_STATE_UNQUALIFIED")
                request = self.store._row_to_resource_request(row)
                old_state = row["state"]
                conn.execute("UPDATE host_resource_requests SET state=?,reason_code=? WHERE request_id=?",
                             ("RECOVERY_REQUIRED", "PROVIDER_RETAINED_ATTEMPT", request.request_id))
                lease = conn.execute("SELECT lease_id FROM host_resource_leases WHERE request_id=?",
                                     (request.request_id,)).fetchone()
                lease_id = lease[0] if lease else row["parent_lease_id"]
                request.state = HostResourceRequestState.RECOVERY_REQUIRED
                request.reason_code = "PROVIDER_RETAINED_ATTEMPT"
            self._event(conn, request.request_id, lease_id, old_state, "RECOVERY_REQUIRED",
                        actor, "PROVIDER_RETAINED_ATTEMPT", details=payload, event_id=event_id)
            return self._request_result(conn, request)

    def mark_uncertain(self, request_id: str, *, attempt_id: str,
                       agent_instance: str, reason: str) -> Dict[str, Any]:
        """Fence the same provider attempt without release or replacement."""
        if not reason or len(reason) > 4096:
            raise ValueError("uncertain provider result needs a bounded reason")
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM host_resource_requests WHERE request_id=?",
                               (request_id,)).fetchone()
            if (row is None or (row["attempt_id"], row["agent_instance"]) != (attempt_id, agent_instance)
                    or row["resource_key"] not in PROVIDER_SOURCE_BY_POOL):
                raise ResourceAdmissionError("PROVIDER_ATTEMPT_IDENTITY_MISMATCH")
            if row["state"] not in {"ACTIVE", "INHERITED", "RECOVERY_REQUIRED"}:
                raise ResourceAdmissionError("PROVIDER_ATTEMPT_NOT_ACTIVE")
            if row["state"] != "RECOVERY_REQUIRED":
                conn.execute("UPDATE host_resource_requests SET state=?,reason_code=? WHERE request_id=?",
                             ("RECOVERY_REQUIRED", reason, request_id))
                lease = conn.execute("SELECT lease_id FROM host_resource_leases WHERE request_id=?",
                                     (request_id,)).fetchone()
                self._event(conn, request_id, lease[0] if lease else row["parent_lease_id"],
                            row["state"], "RECOVERY_REQUIRED", agent_instance, reason)
            return {"request_id": request_id, "state": "RECOVERY_REQUIRED"}

    def _mark_recovery(self, request_id: str, *, reason: str) -> None:
        """Persist an ambiguous child outcome without releasing capacity."""
        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT state FROM host_resource_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if not row or row["state"] not in {
                HostResourceRequestState.ACTIVE.value,
                HostResourceRequestState.INHERITED.value,
            }:
                return
            previous_state = row["state"]
            conn.execute(
                "UPDATE host_resource_requests SET state = ?, reason_code = ? WHERE request_id = ?",
                (HostResourceRequestState.RECOVERY_REQUIRED.value, reason, request_id),
            )
            lease_row = conn.execute(
                "SELECT lease_id FROM host_resource_leases WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            self._event(
                conn,
                request_id,
                lease_row["lease_id"] if lease_row else None,
                previous_state,
                HostResourceRequestState.RECOVERY_REQUIRED.value,
                "resource-adapter",
                reason,
            )

    @staticmethod
    def _insert_request(conn: Any, request: HostResourceRequest) -> None:
        conn.execute(
            """
            INSERT INTO host_resource_requests (
                request_id, idempotency_key, resource_key, purpose, attempt_id,
                agent_instance, state, priority, parent_lease_id, command_sha256,
                created_at_utc, released_at_utc, reason_code, slot_key, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                request.request_id,
                request.idempotency_key,
                request.resource_key,
                request.purpose,
                request.attempt_id,
                request.agent_instance,
                request.state.value,
                request.priority,
                request.parent_lease_id,
                request.command_sha256,
                request.created_at_utc,
                request.released_at_utc,
                request.reason_code,
                request.slot_key,
                request.schema_version,
            ),
        )

    @staticmethod
    def _create_lease_locked(
        conn: Any,
        request: HostResourceRequest,
        *,
        lease_ttl_seconds: int,
        now: datetime,
        process_pid: Optional[int] = None,
        process_start_time: Optional[float] = None,
    ) -> str:
        lease_id = f"hrl_{uuid.uuid4().hex[:12]}"
        columns = {row[1] for row in conn.execute("PRAGMA table_info(host_resource_leases)").fetchall()}
        values = {
            "lease_id": lease_id,
            "request_id": request.request_id,
            "resource_key": request.resource_key,
            "attempt_id": request.attempt_id,
            "agent_instance": request.agent_instance,
            "heartbeat_sequence": 1,
            "expires_at_utc": _iso(now + timedelta(seconds=lease_ttl_seconds)),
            "last_heartbeat_utc": _iso(now),
            "schema_version": "conductor.resource-lease.v1",
        }
        if "process_pid" in columns:
            values["process_pid"] = process_pid
        if "process_start_time" in columns:
            values["process_start_time"] = process_start_time
        ordered_columns = [
            "lease_id", "request_id", "resource_key", "attempt_id", "agent_instance",
            "heartbeat_sequence", "expires_at_utc", "last_heartbeat_utc",
        ]
        ordered_columns.extend(name for name in ("process_pid", "process_start_time") if name in columns)
        ordered_columns.append("schema_version")
        conn.execute(
            f"INSERT INTO host_resource_leases ({', '.join(ordered_columns)}) "
            f"VALUES ({', '.join('?' for _ in ordered_columns)})",
            tuple(values[name] for name in ordered_columns),
        )
        return lease_id

    @staticmethod
    def _record_explicit_owner_locked(
        conn: Any,
        request_id: str,
        *,
        owner_pid: Optional[int],
        owner_start_time: Optional[float],
        now_iso: str,
    ) -> Optional[tuple[int, Optional[float], str]]:
        """Persist the caller's owner claim without making it an admission gate."""
        if owner_pid is None:
            return None

        pid = int(owner_pid)
        claimed_start = float(owner_start_time) if owner_start_time is not None else None
        try:
            observed_start = psutil.Process(pid).create_time()
        except (OSError, ValueError, psutil.Error):
            # Dead (or unreadable) at request time: a claim nobody can verify is
            # NOT an identity. Record nothing so the sweep treats the owner as
            # unrecorded (with its warning) instead of trusting a bare pid.
            return None
        validated = claimed_start is None or abs(observed_start - claimed_start) <= 2.0

        # The pid is alive, so the identity that counts is the OBSERVED one. A
        # mismatching claimed start time (wrong units, drift) is kept out of the
        # row: persisting it would make the sweep read a live owner as a reused
        # pid and reclaim it as OWNER_DEAD.
        source = "EXPLICIT_VALIDATED" if validated else "EXPLICIT_UNVERIFIED"
        recorded_start = observed_start
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(host_resource_requests)").fetchall()
        }
        identity_values = {
            "owner_process_pid": pid,
            "owner_process_start_time": recorded_start,
            "owner_identity_source": source,
            "owner_last_seen_at_utc": now_iso,
        }
        updates = [(name, value) for name, value in identity_values.items() if name in columns]
        if updates:
            conn.execute(
                "UPDATE host_resource_requests SET "
                + ", ".join(f"{name} = ?" for name, _ in updates)
                + " WHERE request_id = ?",
                tuple(value for _, value in updates) + (request_id,),
            )
        return pid, recorded_start, source

    @staticmethod
    def _source_full_locked(conn: Any, resource_key: str) -> bool:
        source = PROVIDER_SOURCE_BY_POOL.get(resource_key)
        if source is None:
            return False
        keys = [key for key, provider in PROVIDER_SOURCE_BY_POOL.items() if provider == source]
        count = conn.execute(
            f"SELECT COUNT(*) FROM host_resource_requests WHERE resource_key IN ({','.join('?' for _ in keys)}) "
            "AND state IN ('ACTIVE','INHERITED','RECOVERY_REQUIRED')", keys).fetchone()[0]
        # Missing PID/heartbeat, expiry and uncertain results never create space.
        capacity = max(DEFAULT_POOL_CAPACITIES[f"provider:{source}"], DEFAULT_POOL_CAPACITIES.get(f"cdp:{source}", 0))
        return count >= capacity

    def _promote_related_locked(self, conn: Any, *, resource_key: str, actor: str) -> Optional[Dict[str, Any]]:
        source = PROVIDER_SOURCE_BY_POOL.get(resource_key)
        if source is None:
            return self._promote_locked(conn, resource_key=resource_key, actor=actor)
        keys = [key for key, provider in PROVIDER_SOURCE_BY_POOL.items() if provider == source]
        waiting = conn.execute(
            f"SELECT resource_key FROM host_resource_requests WHERE resource_key IN ({','.join('?' for _ in keys)}) "
            "AND state='QUEUED' ORDER BY priority DESC,created_at_utc,request_id", keys).fetchall()
        for row in waiting:
            promoted = self._promote_locked(conn, resource_key=row["resource_key"], actor=actor)
            if promoted is not None:
                return promoted
        return None

    def _promote_locked(
        self, conn: Any, *, resource_key: Optional[str] = None, actor: str
    ) -> Optional[Dict[str, Any]]:
        target_resource_key = resource_key or self.resource_key
        if self._source_full_locked(conn, target_resource_key):
            return None
        pool = conn.execute(
            "SELECT * FROM host_resource_pools WHERE resource_key = ?", (target_resource_key,)
        ).fetchone()
        if not pool or not bool(pool["enabled"]):
            return None
        capacity = int(pool["capacity"])
        if capacity < 1:
            return None

        active_rows = conn.execute(
            """
            SELECT state, slot_key FROM host_resource_requests
            WHERE resource_key = ? AND state IN (?, ?)
            """,
            (target_resource_key, HostResourceRequestState.ACTIVE.value, HostResourceRequestState.RECOVERY_REQUIRED.value),
        ).fetchall()
        if len(active_rows) >= capacity:
            return None

        active_slot_keys = {
            row["slot_key"] for row in active_rows
            if row["slot_key"]
        }

        queued_rows = conn.execute(
            """
            SELECT * FROM host_resource_requests
            WHERE resource_key = ? AND state = ?
            ORDER BY priority DESC, created_at_utc, request_id
            """,
            (target_resource_key, HostResourceRequestState.QUEUED.value),
        ).fetchall()

        eligible_row = None
        for qrow in queued_rows:
            req_slot = qrow["slot_key"] if "slot_key" in qrow.keys() and qrow["slot_key"] else ""
            if req_slot and req_slot in active_slot_keys:
                # Documented choice: When the head of the queue is blocked only by slot exclusivity,
                # promotion skips it and takes the next eligible request (non-strict FIFO for slot exclusivity).
                continue
            q_attempt = qrow["attempt_id"]
            if q_attempt:
                q_att = conn.execute(
                    "SELECT status, reason_code FROM attempts WHERE attempt_id = ?", (q_attempt,)
                ).fetchone()
                if q_att and (
                    q_att["status"] == "UNKNOWN"
                    or q_att["reason_code"] in {"STALE_SLOT_AUTO_RELEASED", "CDP_MAX_HOLD_EXCEEDED"}
                ):
                    continue
            eligible_row = qrow
            break

        if eligible_row is None:
            return None

        request = self.store._row_to_resource_request(eligible_row)
        owner_pid, owner_start_time, _ = _request_owner_identity(eligible_row)
        now = _now()
        conn.execute(
            "UPDATE host_resource_requests SET state = ?, reason_code = ? WHERE request_id = ?",
            (HostResourceRequestState.ACTIVE.value, "HOST_RESOURCE_PROMOTED", request.request_id),
        )
        lease_id = self._create_lease_locked(
            conn,
            request,
            lease_ttl_seconds=DEFAULT_LEASE_TTL_SECONDS,
            now=now,
            process_pid=owner_pid,
            process_start_time=owner_start_time,
        )
        self._event(conn, request.request_id, lease_id, request.state.value, HostResourceRequestState.ACTIVE.value, actor, "HOST_RESOURCE_PROMOTED")
        return {"request_id": request.request_id, "lease_id": lease_id, "state": HostResourceRequestState.ACTIVE.value}

    @staticmethod
    def _event(
        conn: Any,
        request_id: str,
        lease_id: Optional[str],
        previous: Optional[str],
        next_state: str,
        actor: str,
        reason: str,
        details: Optional[Mapping[str, Any]] = None,
        event_id: Optional[str] = None,
        event_time: Optional[datetime] = None,
    ) -> None:
        recorded_at = _iso(event_time) if event_time is not None else current_utc_iso()
        conn.execute(
            """
            INSERT INTO host_resource_events (
                event_id, request_id, lease_id, previous_state, next_state,
                actor_identity, reason_code, recorded_at_utc, details_json, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id or f"hre_{uuid.uuid4().hex[:12]}",
                request_id,
                lease_id,
                previous,
                next_state,
                actor,
                reason,
                recorded_at,
                json.dumps(dict(details or {}), sort_keys=True),
                "conductor.resource-event.v1",
            ),
        )

    def _holder_entry_locked(self, conn: Any, row: Any, now: datetime) -> Dict[str, Any]:
        """Describe one capacity-holding row the way a refusal must name it.

        Liveness is adjudicated by the sweep's own rule (_all_recorded_owners_gone
        over every recorded identity, lease and request alike); there is no second
        liveness rule just for reporting.
        """
        lease_row = conn.execute(
            "SELECT * FROM host_resource_leases WHERE request_id = ?", (row["request_id"],)
        ).fetchone()
        if not lease_row and row["parent_lease_id"]:
            lease_row = conn.execute(
                "SELECT * FROM host_resource_leases WHERE lease_id = ?", (row["parent_lease_id"],)
            ).fetchone()
        owner_pid, owner_start_time, owner_last_seen = _request_owner_identity(row)
        lease_pid = lease_row["process_pid"] if lease_row else None
        lease_start = lease_row["process_start_time"] if lease_row else None
        identities: list[tuple[Optional[int], Optional[float]]] = []
        # The identity this result REPORTS (owner_pid, else lease_pid) is judged first.
        if owner_pid is not None:
            identities.append((owner_pid, owner_start_time))
        if lease_pid is not None:
            identities.append((lease_pid, lease_start))
        owner_alive: Optional[bool]
        if not identities:
            owner_alive = None  # unrecorded: the exact shape that hid the holder all night
        else:
            all_gone, evidence = self._all_recorded_owners_gone(identities)
            if all_gone:
                owner_alive = False
            else:
                # A veto that is merely unproven reports unknown, not alive.
                owner_alive = True if evidence == "OWNER_PROCESS_ALIVE" else None
        timestamps = [parse_iso_or_expired(row["created_at_utc"])]
        if owner_last_seen:
            timestamps.append(parse_iso_or_expired(owner_last_seen))
        keys = row.keys()
        return {
            "request_id": row["request_id"],
            "state": row["state"],
            "slot_key": row["slot_key"] if "slot_key" in keys and row["slot_key"] is not None else "",
            "agent_instance": row["agent_instance"],
            "owner_pid": owner_pid if owner_pid is not None else lease_pid,
            "owner_start_time": owner_start_time if owner_pid is not None else lease_start,
            "owner_identity_source": (
                row["owner_identity_source"] if "owner_identity_source" in keys else None
            ),
            "age_seconds": round(max(0.0, (now - max(timestamps)).total_seconds()), 3),
            "lease_id": lease_row["lease_id"] if lease_row else row["parent_lease_id"],
            "lease_expires_at_utc": lease_row["expires_at_utc"] if lease_row else None,
            "owner_alive": owner_alive,
        }

    def _holder_rows_locked(
        self,
        conn: Any,
        resource_key: str,
        *,
        slot_key: str = "",
        across_source: bool = False,
        limit: int = 10,
    ) -> list[Dict[str, Any]]:
        """List the rows holding capacity, oldest first, for refusals and views."""
        if across_source:
            source = PROVIDER_SOURCE_BY_POOL.get(resource_key)
            keys = [key for key, provider in PROVIDER_SOURCE_BY_POOL.items() if provider == source]
            if not keys:
                keys = [resource_key]
            # _source_full_locked counts INHERITED children toward the source.
            state_filter = "('ACTIVE', 'INHERITED', 'RECOVERY_REQUIRED')"
        else:
            keys = [resource_key]
            # The same rows request() counts toward active_or_fenced.
            state_filter = "('ACTIVE', 'RECOVERY_REQUIRED')"
        rows = conn.execute(
            f"""
            SELECT * FROM host_resource_requests
            WHERE resource_key IN ({','.join('?' for _ in keys)}) AND state IN {state_filter}
            ORDER BY created_at_utc, request_id
            """,
            keys,
        ).fetchall()
        if slot_key:
            rows = [row for row in rows if row["slot_key"] == slot_key]
        now = _now()
        return [self._holder_entry_locked(conn, row, now) for row in rows[:limit]]

    def _queued_blocking_holders_locked(
        self, conn: Any, *, resource_key: str, slot_key: str
    ) -> list[Dict[str, Any]]:
        """Name who keeps a QUEUED request waiting, mirroring request()'s decision order.

        Computed fresh from current rows, so an idempotent replay reports the
        holders holding now, not those recorded when the request first queued.
        """
        pool = conn.execute(
            "SELECT capacity FROM host_resource_pools WHERE resource_key = ?", (resource_key,)
        ).fetchone()
        capacity = int(pool["capacity"]) if pool else 0
        active_or_fenced = conn.execute(
            """
            SELECT slot_key FROM host_resource_requests
            WHERE resource_key = ? AND state IN (?, ?)
            """,
            (
                resource_key,
                HostResourceRequestState.ACTIVE.value,
                HostResourceRequestState.RECOVERY_REQUIRED.value,
            ),
        ).fetchall()
        if len(active_or_fenced) >= capacity:
            return self._holder_rows_locked(conn, resource_key)
        if self._source_full_locked(conn, resource_key):
            return self._holder_rows_locked(conn, resource_key, across_source=True)
        if slot_key and slot_key in {row["slot_key"] for row in active_or_fenced if row["slot_key"]}:
            return self._holder_rows_locked(conn, resource_key, slot_key=slot_key)
        return []

    def _request_result(
        self,
        conn: Any,
        request: HostResourceRequest,
        lease_id: Optional[str] = None,
        replayed: bool = False,
    ) -> Dict[str, Any]:
        if lease_id is None:
            row = conn.execute(
                "SELECT lease_id FROM host_resource_leases WHERE request_id = ?", (request.request_id,)
            ).fetchone()
            lease_id = row["lease_id"] if row else None
        blocking_holders: list[Dict[str, Any]] = []
        if request.state == HostResourceRequestState.QUEUED:
            # A refusal names its holders instead of leaving "unavailable from
            # dry-run" in the log; the reason_code text itself is unchanged.
            blocking_holders = self._queued_blocking_holders_locked(
                conn, resource_key=request.resource_key, slot_key=request.slot_key
            )
        return {
            "request_id": request.request_id,
            "resource_key": request.resource_key,
            "purpose": request.purpose,
            "state": request.state.value,
            "lease_id": lease_id,
            "parent_lease_id": request.parent_lease_id,
            "reason_code": request.reason_code,
            "slot_key": request.slot_key,
            "priority": request.priority,
            "idempotent_replay": replayed,
            "blocking_holders": blocking_holders,
        }
