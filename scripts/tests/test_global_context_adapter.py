#!/usr/bin/env python3
"""Unit and end-to-end tests for the global context startup adapter."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_SCRIPTS = Path(__file__).parent.parent
sys.path.insert(0, str(_SCRIPTS))

import global_context_adapter as adapter  # noqa: E402
import session_router as router  # noqa: E402
import session_state as state  # noqa: E402

_APPS_SHARED_CONTEXT_SRC = Path(
    "D:/APPS/_worktrees/apps-shared-global-context-20261220/context"
)
_CONTRACT_SENTINEL = (
    "Supervisor contract (binding, enforced by hooks)\n"
    "Sentinel framing line for global context tests.\n"
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _norm_digest(path: Path) -> str:
    resolved = os.path.realpath(os.fspath(path))
    return _sha256(os.path.normcase(os.path.normpath(resolved)))


def _clean_git_env(base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    for key in list(env):
        if key.startswith("GIT_CONFIG_"):
            env.pop(key, None)
    return env


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=True,
        env=_clean_git_env(),
    )
    return result.stdout.strip()


def _init_git_repo(repo: Path, *, files: dict[str, str] | None = None) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Global Context Tests")
    _git(repo, "config", "user.email", "global-context-tests@example.invalid")
    payload = files if files is not None else {"README.md": "fixture\n"}
    for rel, content in payload.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "fixture commit")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/main", head)
    return head


def _copy_v1_compiler(dest_root: Path) -> Path:
    """Copy read-only v1 compiler modules into an isolated temp directory."""
    if not (_APPS_SHARED_CONTEXT_SRC / "cli.py").is_file():
        raise unittest.SkipTest("read-only v1 compiler source not available")
    target_pkg = dest_root / "context"
    target_pkg.mkdir(parents=True, exist_ok=True)
    for src in _APPS_SHARED_CONTEXT_SRC.glob("*.py"):
        shutil.copy2(src, target_pkg / src.name)
    return dest_root


def _write_fake_compiler(dest_root: Path, cli_source: str) -> Path:
    pkg = dest_root / "context"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_bytes(b"")
    (pkg / "cli.py").write_bytes(cli_source.encode("utf-8"))
    return dest_root


def _write_registry(
    path: Path,
    *,
    name: str,
    root: Path,
    plan_paths: list[str] | None = None,
    vision_paths: list[str] | None = None,
    idea_paths: list[str] | None = None,
) -> Path:
    registry = {
        "schema_version": state.SESSION_REGISTRY_SCHEMA,
        "repositories": [
            {
                "name": name,
                "root": str(root),
                "plan_paths": plan_paths or [],
                "vision_paths": vision_paths or [],
                "idea_paths": idea_paths or [],
            }
        ],
    }
    path.write_bytes(json.dumps(registry).encode("utf-8"))
    return path


def _write_contract(path: Path) -> Path:
    path.write_bytes(_CONTRACT_SENTINEL.encode("utf-8"))
    return path


def _run_hook(
    script_name: str,
    event: dict[str, object],
    *,
    env: dict[str, str],
    timeout_s: float = 5.0,
) -> tuple[subprocess.CompletedProcess[str], float]:
    full_env = _clean_git_env()
    full_env.update(env)
    started = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(_SCRIPTS / script_name)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
        env=full_env,
    )
    elapsed = time.perf_counter() - started
    return proc, elapsed


def _ready_payload(
    request: dict[str, object],
    *,
    safe_text: str = "CONTEXT_PACKET v1 | ok",
    override_binding: dict[str, object] | None = None,
    engine: str = "template",
    tamper_packet_digest: bool = False,
    tamper_manifest_digest: bool = False,
    status: str = "READY",
) -> dict[str, object]:
    wt = Path(str(request["worktree_root"]))
    repo = Path(str(request["repo_root"]))
    recipient = request["recipient"]
    policy = request["policy"]
    assert isinstance(recipient, dict) and isinstance(policy, dict)
    binding: dict[str, object] = {
        "repo_id": request["repo_id"],
        "repo_root_digest": _norm_digest(repo),
        "worktree_root_digest": _norm_digest(wt),
        "head_sha": request["head_sha"],
        "task_id": request["task_id"],
        "profile": request["profile"],
        "role": request["role"],
        "recipient_id": recipient["id"],
        "provider": recipient["provider"],
        "recipient_role": recipient["role"],
        "policy_revision": policy["policy_revision"],
        "language": request["language"],
        "local_file_state_digest": _sha256(_canonical_json(request["local_file_state"])),
    }
    if override_binding:
        binding.update(override_binding)
    manifest: dict[str, object] = {
        "schema": adapter.EXPECTED_MANIFEST_SCHEMA,
        "status": status,
        "safe_text_emitted": status == "READY",
        "hold_reasons": [] if status == "READY" else ["forced_hold"],
        "binding": binding,
        "engine": engine,
        "denied_count": 0,
        "packet_digest": "0" * 64 if tamper_packet_digest else _sha256(safe_text),
    }
    digest = _sha256(_canonical_json(manifest))
    manifest["manifest_digest"] = "f" * 64 if tamper_manifest_digest else digest
    return {
        "status": status,
        "hold_reasons": [] if status == "READY" else ["forced_hold"],
        "manifest": manifest,
        "safe_text": safe_text if status == "READY" else None,
    }


def _event(
    *,
    session_id: str = "sess-gc-1",
    source: str = "startup",
    cwd: Path,
    transcript_path: str,
) -> dict[str, object]:
    return {
        "hook_event_name": "SessionStart",
        "session_id": session_id,
        "source": source,
        "cwd": str(cwd),
        "transcript_path": transcript_path,
        "model": "claude-opus-5",
    }


class TestGlobalContextAdapterUnit(unittest.TestCase):
    def test_default_compiler_root_is_apps_shared(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(adapter.COMPILER_ROOT_ENV, None)
            root, explicit = adapter.resolve_compiler_root(None)
        self.assertEqual(root, Path("D:/APPS/_shared"))
        self.assertFalse(explicit)

        with tempfile.TemporaryDirectory() as tmp:
            injected = Path(tmp) / "comp"
            root2, explicit2 = adapter.resolve_compiler_root(injected)
            self.assertEqual(root2, injected)
            self.assertTrue(explicit2)

            with mock.patch.dict(os.environ, {adapter.COMPILER_ROOT_ENV: str(injected)}):
                root3, explicit3 = adapter.resolve_compiler_root(None)
            self.assertEqual(root3, injected)
            self.assertTrue(explicit3)

    def test_bounds_on_invalid_registration_head_source_and_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            valid_reg = state.RepositoryRegistration(
                name="demo",
                canonical_root=root,
                worktree_root=root,
                plan_paths=(),
                vision_paths=(),
                idea_paths=(),
            )
            missing_reg = state.RepositoryRegistration(
                name="demo",
                canonical_root=root,
                worktree_root=Path(tmp) / "missing",
                plan_paths=(),
                vision_paths=(),
                idea_paths=(),
            )
            compiler_dir = _write_fake_compiler(Path(tmp) / "comp", "raise SystemExit(99)\n")

            cases = [
                ("missing_registration", None, "sess-1", "startup", "a" * 40),
                ("missing_worktree", missing_reg, "sess-1", "startup", "a" * 40),
                ("invalid_head", valid_reg, "sess-1", "startup", ""),
                ("bad_source", valid_reg, "sess-1", "compact", "a" * 40),
                ("bad_session", valid_reg, "../bad", "startup", "a" * 40),
            ]
            for label, reg, sid, src, head in cases:
                with self.subTest(label=label):
                    res = adapter.compile_startup_context(
                        registration=reg,
                        session_id=sid,
                        source=src,
                        head_sha=head,
                        compiler_root=compiler_dir,
                    )
                    self.assertEqual(res.status, "SKIPPED")
                    self.assertIsNone(res.safe_text)

    def test_build_request_enforces_minimal_local_profile_and_no_handoffs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp) / "wt"
            wt.mkdir()
            main_repo = Path(tmp) / "main"
            main_repo.mkdir()
            (wt / "design" / "plans").mkdir(parents=True)
            (wt / "design" / "plans" / "a.md").write_bytes(b"# plan\n")
            reg = state.RepositoryRegistration(
                name="fixture",
                canonical_root=main_repo,
                worktree_root=wt,
                plan_paths=("design/plans",),
                vision_paths=(),
                idea_paths=("IDEA_BOX.md",),
            )
            req = adapter.build_startup_request(
                registration=reg,
                session_id="sess-1",
                source="startup",
                head_sha="b" * 40,
                owner_runtime="codex",
            )
            self.assertEqual(req["profile"], "search")
            self.assertEqual(req["engine"], "template")
            self.assertFalse(req["require_cigar_sdk"])
            self.assertEqual(req["recipient"]["provider"], "local")
            self.assertEqual(req["recipient"]["id"], "host:codex:session-start")
            self.assertEqual(req["policy"]["allowed_roots"], [os.path.realpath(wt)])
            self.assertIn("design/handoffs/*", req["policy"]["denied_globs"])
            paths = [s["path"] for s in req["policy"]["sources"]]
            self.assertEqual(paths, ["IDEA_BOX.md", "design/plans/a.md"])
            self.assertTrue(all(not s["allow_outside_worktree"] for s in req["policy"]["sources"]))

    def test_missing_compiler_and_exhausted_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            reg = state.RepositoryRegistration(
                name="fixture",
                canonical_root=repo,
                worktree_root=repo,
                plan_paths=(),
                vision_paths=(),
                idea_paths=(),
            )
            missing = Path(tmp) / "no-compiler"
            res = adapter.compile_startup_context(
                registration=reg,
                session_id="sess-1",
                source="startup",
                head_sha="a" * 40,
                compiler_root=missing,
            )
            self.assertEqual(res.status, "UNAVAILABLE")
            self.assertEqual(res.reason, "compiler_missing")
            self.assertTrue(res.explicit_compiler)
            self.assertIsNone(res.safe_text)

            comp = _write_fake_compiler(Path(tmp) / "comp", "raise SystemExit(0)\n")
            res_dl = adapter.compile_startup_context(
                registration=reg,
                session_id="sess-1",
                source="startup",
                head_sha="a" * 40,
                compiler_root=comp,
                timeout_s=0.01,
            )
            self.assertEqual(res_dl.status, "UNAVAILABLE")
            self.assertEqual(res_dl.reason, "deadline_exhausted")
            self.assertIsNone(res_dl.safe_text)

    def test_rejects_broken_hold_tampered_cross_worktree_and_sdk_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            reg = state.RepositoryRegistration(
                name="fixture",
                canonical_root=repo,
                worktree_root=repo,
                plan_paths=(),
                vision_paths=(),
                idea_paths=(),
            )
            req = adapter.build_startup_request(
                registration=reg,
                session_id="sess-1",
                source="startup",
                head_sha="c" * 40,
            )

            # Verify valid payload passes first.
            ok_text, _, ok_reason, ok_status = adapter._verify_response(
                _ready_payload(req), request=req, registration=reg, max_chars=1400
            )
            self.assertEqual(ok_status, "READY")
            self.assertIsNone(ok_reason)
            self.assertEqual(ok_text, "CONTEXT_PACKET v1 | ok")

            # HOLD, cross-worktree, tampered digests, unexpected SDK engine all fail closed.
            bad_cases = [
                ("hold", _ready_payload(req, status="HOLD"), "forced_hold"),
                (
                    "wrong_local_state",
                    _ready_payload(req, override_binding={"local_file_state_digest": "f" * 64}),
                    "binding_mismatch:local_file_state_digest",
                ),
                (
                    "other_worktree",
                    _ready_payload(req, override_binding={"worktree_root_digest": "1" * 64}),
                    "binding_mismatch:worktree_root_digest",
                ),
                (
                    "other_head",
                    _ready_payload(req, override_binding={"head_sha": "d" * 40}),
                    "binding_mismatch:head_sha",
                ),
                (
                    "tampered_packet",
                    _ready_payload(req, tamper_packet_digest=True),
                    "packet_digest_mismatch",
                ),
                (
                    "tampered_manifest",
                    _ready_payload(req, tamper_manifest_digest=True),
                    "manifest_digest_mismatch",
                ),
                (
                    "sdk_engine",
                    _ready_payload(req, engine="cigar"),
                    "unexpected_engine",
                ),
            ]
            for label, payload, expected_reason in bad_cases:
                with self.subTest(label=label):
                    text, _, reason, status = adapter._verify_response(
                        payload, request=req, registration=reg, max_chars=1400
                    )
                    self.assertEqual(status, "HOLD")
                    self.assertIsNone(text)
                    self.assertEqual(reason, expected_reason)

    def test_broken_compiler_exit_invalid_json_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            reg = state.RepositoryRegistration(
                name="fixture",
                canonical_root=repo,
                worktree_root=repo,
                plan_paths=(),
                vision_paths=(),
                idea_paths=(),
            )
            cases = [
                ("exit_1", "import sys; sys.stderr.write('secret boom'); raise SystemExit(1)\n", "compiler_exit_1", 0.5),
                ("bad_json", "print('not json')\n", "invalid_json", 0.5),
                ("timeout", "import time; time.sleep(2)\n", "timeout", 0.15),
                ("hold_exit_2", "import json; print(json.dumps({'status':'HOLD','hold_reasons':['worktree_dirty']})); raise SystemExit(2)\n", "worktree_dirty", 0.5),
            ]
            for label, code, expected_reason, timeout_s in cases:
                with self.subTest(label=label):
                    comp = _write_fake_compiler(Path(tmp) / f"comp_{label}", code)
                    res = adapter.compile_startup_context(
                        registration=reg,
                        session_id="sess-1",
                        source="startup",
                        head_sha="e" * 40,
                        compiler_root=comp,
                        timeout_s=timeout_s,
                    )
                    self.assertIsNone(res.safe_text)
                    self.assertEqual(res.reason, expected_reason)


class TestGlobalContextAdapterE2E(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.compiler_root = _copy_v1_compiler(self.tmp / "compiler_root")
        self.state_dir = self.tmp / "state"
        self.contract = _write_contract(self.tmp / "supervisor-contract.md")
        self.env_file = self.tmp / "claude-env.sh"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _base_env(self, registry: Path, compiler_root: Path | None = None) -> dict[str, str]:
        return {
            "CLAUDE_SESSION_REGISTRY": str(registry),
            "CLAUDE_SESSION_STATE_DIR": str(self.state_dir),
            "CLAUDE_ENV_FILE": str(self.env_file),
            "SUPERVISOR_CONTRACT_PATH": str(self.contract),
            "GLOBAL_CONTEXT_COMPILER_ROOT": str(
                compiler_root if compiler_root is not None else self.compiler_root
            ),
            "SESSION_ROUTER_NO_PROBE": "1",
        }

    def test_startup_and_resume_through_session_router_cli(self) -> None:
        repo = self.tmp / "proj"
        _init_git_repo(
            repo,
            files={
                "IDEA_BOX.md": "- [P2] Startup fixture idea\n",
                "design/handoffs/latest.md": "LEGACY_HANDOFF_MUST_NOT_APPEAR\n",
            },
        )
        registry = _write_registry(
            self.tmp / "registry.json",
            name="proj",
            root=repo,
            idea_paths=["IDEA_BOX.md"],
        )
        transcript = str((self.tmp / "sess.jsonl").resolve())

        # Startup
        proc, elapsed = _run_hook(
            "session_router.py",
            _event(session_id="sess-e2e", source="startup", cwd=repo, transcript_path=transcript),
            env=self._base_env(registry),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertLess(elapsed, 2.5)
        out = json.loads(proc.stdout)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(ctx.startswith(_CONTRACT_SENTINEL))
        self.assertIn("CONTEXT_PACKET v1", ctx)
        self.assertIn("Startup fixture idea", ctx)
        self.assertNotIn("LEGACY_HANDOFF_MUST_NOT_APPEAR", ctx)
        self.assertNotIn("Recent handoff candidate", ctx)
        self.assertIn(":startup", ctx)
        body = ctx[len(_CONTRACT_SENTINEL) :]
        self.assertLessEqual(len(body), router.FULL_CONTEXT_MAX_CHARS)

        # Resume preserves existing session plan and compiles resume task_id.
        plan_path = self.state_dir / "session_plan_sess-e2e.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["goal"] = "Keep existing goal"
        state.write_session_plan("sess-e2e", plan, state_dir=self.state_dir)
        before_bytes = plan_path.read_bytes()

        proc2, _ = _run_hook(
            "session_router.py",
            _event(session_id="sess-e2e", source="resume", cwd=repo, transcript_path=transcript),
            env=self._base_env(registry),
        )
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        out2 = json.loads(proc2.stdout)
        ctx2 = out2["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(ctx2.startswith(_CONTRACT_SENTINEL))
        self.assertIn("CONTEXT_PACKET v1", ctx2)
        self.assertIn(":resume", ctx2)
        self.assertIn("Keep existing goal", ctx2)
        self.assertNotIn("LEGACY_HANDOFF_MUST_NOT_APPEAR", ctx2)
        self.assertEqual(plan_path.read_bytes(), before_bytes)

    def test_codex_adapter_delegates_session_start_to_compiler_router(self) -> None:
        repo = self.tmp / "codex_proj"
        _init_git_repo(repo, files={"IDEA_BOX.md": "- Codex startup ok\n"})
        registry = _write_registry(
            self.tmp / "registry.json",
            name="codex_proj",
            root=repo,
            idea_paths=["IDEA_BOX.md"],
        )
        transcript = str((self.tmp / "codex.jsonl").resolve())
        proc, _ = _run_hook(
            "codex_session_adapter.py",
            _event(session_id="codex-1", source="startup", cwd=repo, transcript_path=transcript),
            env=self._base_env(registry),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        specific = out["hookSpecificOutput"]
        self.assertNotIn("sessionTitle", specific)
        ctx = specific["additionalContext"]
        self.assertTrue(ctx.startswith(_CONTRACT_SENTINEL))
        self.assertIn("CONTEXT_PACKET v1", ctx)
        self.assertIn("recipient=host:codex:session-start", ctx)
        self.assertIn("Codex startup ok", ctx)

    def test_unregistered_cwd_skips_compiler_and_writes_nothing(self) -> None:
        unreg = self.tmp / "unregistered"
        unreg.mkdir()
        registry = _write_registry(
            self.tmp / "registry.json",
            name="other",
            root=self.tmp / "other_repo",
        )
        sentinel_comp = _write_fake_compiler(
            self.tmp / "sentinel_comp",
            "from pathlib import Path\nPath(r'"
            + str(self.tmp / "compiler_ran.marker")
            + "').write_text('ran')\n",
        )
        proc, _ = _run_hook(
            "session_router.py",
            _event(
                session_id="sess-unreg",
                source="startup",
                cwd=unreg,
                transcript_path=str((self.tmp / "unreg.jsonl").resolve()),
            ),
            env=self._base_env(registry, compiler_root=sentinel_comp),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(ctx.startswith(_CONTRACT_SENTINEL))
        self.assertIn("Repository not registered", ctx)
        self.assertFalse((self.tmp / "compiler_ran.marker").exists())
        self.assertFalse(self.state_dir.exists())

    def test_denied_sources_never_leak_into_additional_context(self) -> None:
        repo = self.tmp / "denied_proj"
        secret_token = "sk-LIVEFAKEKEY0123456789ABCDEF"
        env_secret = "SUPER_SECRET_ENV_VALUE_987654"
        handoff_secret = "HANDOFF_SECRET_PAYLOAD_111111"
        _init_git_repo(
            repo,
            files={
                "IDEA_BOX.md": f"- Safe line\n- api_key={secret_token}\n",
                ".env": f"API_KEY={env_secret}\n",
                "design/handoffs/latest.md": handoff_secret + "\n",
            },
        )
        registry = _write_registry(
            self.tmp / "registry.json",
            name="denied_proj",
            root=repo,
            idea_paths=["IDEA_BOX.md", ".env", "design/handoffs/latest.md"],
        )
        proc, _ = _run_hook(
            "session_router.py",
            _event(
                session_id="sess-denied",
                source="startup",
                cwd=repo,
                transcript_path=str((self.tmp / "denied.jsonl").resolve()),
            ),
            env=self._base_env(registry),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(ctx.startswith(_CONTRACT_SENTINEL))
        self.assertIn("CONTEXT_PACKET v1", ctx)
        self.assertIn("denied=3", ctx)
        self.assertNotIn(secret_token, ctx)
        self.assertNotIn(env_secret, ctx)
        self.assertNotIn(handoff_secret, ctx)
        self.assertNotIn(".env", ctx)
        self.assertNotIn("IDEA_BOX.md", ctx)
        self.assertNotIn("latest.md", ctx)

    def test_separate_linked_worktree_scopes_only_to_worktree(self) -> None:
        main_repo = self.tmp / "main_repo"
        _init_git_repo(
            main_repo,
            files={"IDEA_BOX.md": "- MAIN_CHECKOUT_ONLY_MARKER\n"},
        )
        wt_path = self.tmp / "linked_wt"
        _git(main_repo, "worktree", "add", "-b", "feat/gc-wt", str(wt_path))
        (wt_path / "IDEA_BOX.md").write_bytes(b"- LINKED_WORKTREE_ONLY_MARKER\n")
        _git(wt_path, "add", "IDEA_BOX.md")
        _git(wt_path, "commit", "-m", "worktree marker")
        wt_head = _git(wt_path, "rev-parse", "HEAD")

        registry = _write_registry(
            self.tmp / "registry.json",
            name="main_repo",
            root=main_repo,
            idea_paths=["IDEA_BOX.md"],
        )
        proc, _ = _run_hook(
            "session_router.py",
            _event(
                session_id="sess-wt",
                source="startup",
                cwd=wt_path,
                transcript_path=str((self.tmp / "wt.jsonl").resolve()),
            ),
            env=self._base_env(registry),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(ctx.startswith(_CONTRACT_SENTINEL))
        self.assertIn("CONTEXT_PACKET v1", ctx)
        self.assertIn(f"head={wt_head}", ctx)
        self.assertIn("LINKED_WORKTREE_ONLY_MARKER", ctx)
        self.assertNotIn("MAIN_CHECKOUT_ONLY_MARKER", ctx)

    def test_configured_compiler_failure_uses_only_git_facts_inside_deadline(self) -> None:
        repo = self.tmp / "fallback_proj"
        _init_git_repo(repo, files={"IDEA_BOX.md": "- Fallback idea visible\n"})
        registry = _write_registry(
            self.tmp / "registry.json",
            name="fallback_proj",
            root=repo,
            idea_paths=["IDEA_BOX.md"],
        )

        cases = [
            ("missing", self.tmp / "does_not_exist", "compiler_missing"),
            (
                "hold",
                _write_fake_compiler(
                    self.tmp / "hold_comp",
                    "import json; print(json.dumps({'status':'HOLD','hold_reasons':['required_unavailable']})); raise SystemExit(2)\n",
                ),
                "required_unavailable",
            ),
            (
                "broken",
                _write_fake_compiler(self.tmp / "broken_comp", "raise RuntimeError('boom')\n"),
                "compiler_exit_1",
            ),
            (
                "slow",
                _write_fake_compiler(self.tmp / "slow_comp", "import time; time.sleep(5)\n"),
                "timeout",
            ),
        ]
        for label, comp_root, expected_reason in cases:
            with self.subTest(label=label):
                err_log = self.state_dir / "hook_errors.log"
                if err_log.exists():
                    err_log.unlink()
                proc, elapsed = _run_hook(
                    "session_router.py",
                    _event(
                        session_id=f"sess-fb-{label}",
                        source="startup",
                        cwd=repo,
                        transcript_path=str((self.tmp / f"{label}.jsonl").resolve()),
                    ),
                    env=self._base_env(registry, compiler_root=comp_root),
                    timeout_s=3.5,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertLess(elapsed, 2.5)
                out = json.loads(proc.stdout)
                ctx = out["hookSpecificOutput"]["additionalContext"]
                self.assertTrue(ctx.startswith(_CONTRACT_SENTINEL))
                self.assertNotIn("CONTEXT_PACKET v1", ctx)
                self.assertNotIn("Fallback idea visible", ctx)
                self.assertIn("global context unavailable", ctx)
                log_text = err_log.read_text(encoding="utf-8")
                self.assertIn("GLOBAL_CONTEXT_ADAPTER", log_text)
                self.assertIn(expected_reason, log_text)


if __name__ == "__main__":
    unittest.main()
