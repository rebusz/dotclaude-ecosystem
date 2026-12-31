"""Real process death, diagnosis and recovery on synthetic targets in a disposable home."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
import sync_agent_rules as sar
from test_sync_agent_rules_batch import disposable

ALPHA = f"\ufeff# alpha\r\n{sar.BEGIN}\r\nold\r\n{sar.END}\r\nmanual tail  \r\n".encode()


def specs_for(root: Path) -> list[sar.TargetSpec]:
    return [sar.TargetSpec(name, root / name / "AGENTS.md", (Path("core.md"),), default_title=f"# {name}")
            for name in ("alpha", "empty", "missing")]


@contextlib.contextmanager
def environment(root: Path):
    with (disposable(root), patch.object(sar, "target_specs", side_effect=lambda *a: specs_for(root)),
          patch.object(sar, "validate_source_root")):
        yield


def die(mode: str, root: Path, args: list[str]) -> int:
    """Child process: run the CLI and exit without any cleanup at the chosen point."""
    if not Path.home().resolve().is_relative_to(root.resolve()):
        raise SystemExit("child home is not disposable")
    replace, link, record, calls = os.replace, os.link, sar._record_outcome, []

    def between_files(src, dst):  # 72: one replacement done, the next one never happens.
        if calls:
            os._exit(72)
        calls.append(dst)
        replace(src, dst)

    def after_link(src, dst):  # 73: the target and its staging name are the same file.
        link(src, dst)
        os._exit(73)

    def before_outcome(*a, **k):
        os._exit(74)

    def after_outcome(*a, **k):
        record(*a, **k)
        os._exit(75)

    fault = {
        "72": patch.object(sar.os, "replace", between_files),
        # Windows installs by rename, so there the two-name state is produced directly.
        "73": patch.object(sar, "_install_new", after_link) if os.name == "nt"
        else patch.object(sar.os, "link", after_link),
        "74": patch.object(sar, "_record_outcome", before_outcome),
        "75": patch.object(sar, "_record_outcome", after_outcome),
    }[mode]
    with environment(root), fault:
        return sar.main(["--source-root", str(root), *args])


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "home").mkdir()
        (self.root / "core.md").write_text("# Reviewed\n", encoding="utf-8")
        self.alpha, self.empty, self.missing = (s.path for s in specs_for(self.root))
        for path in (self.alpha, self.empty, self.missing):
            path.parent.mkdir()
        self.alpha.write_bytes(ALPHA)
        self.empty.write_bytes(b"")
        self.enterContext(environment(self.root))
        self.ops = self.root / "home/.claude/state/agent-rules-ops"

    def crash(self, mode, *args):
        known = set(self.ops.glob("*/operation.json"))
        env = os.environ | {"HOME": str(self.root / "home"), "USERPROFILE": str(self.root / "home")}
        done = subprocess.run(
            [sys.executable, "-B", __file__, mode, str(self.root),
             *(args or ("--write", "--init-managed-blocks"))],
            env=env, capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(done.returncode, int(mode), done.stderr)
        # Ids from the same second do not sort by age, so return the one that is new.
        return next((p.parent.name for p in self.ops.glob("*/operation.json") if p not in known), None)

    def cli(self, *args):
        self.out, self.err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err):
            return sar.main(["--source-root", str(self.root), *args])

    def inspect(self, op, *args, code=3):
        before = self.tree()
        self.assertEqual(self.cli("--inspect-operation", op, "--json", *args), code, self.err.getvalue())
        self.assertEqual(self.tree(), before)
        report = json.loads(self.out.getvalue())
        self.assertEqual(report["blocking"], code == 3)
        return report, {t["name"]: t["state"] for t in report["targets"]}

    def recover(self, op, *args):
        return self.cli("--recover-operation", op, "--edits-paused", *args)

    def tree(self):
        return {str(p.relative_to(self.root)): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.root.rglob("*") if p.is_file() and p.name != "owner.lock"}

    def locks(self):
        return list(self.root.rglob("*.agent-rules.lock"))

    def assert_refused(self, op, text, *args):
        before = self.tree()
        self.assertEqual(self.recover(op, *args), 1)
        self.assertIn("nothing written", self.err.getvalue())
        self.assertIn(text, self.err.getvalue())
        self.assertEqual(self.tree(), before)

    def assert_originals(self, op):
        self.assertEqual(self.alpha.read_bytes(), ALPHA)
        self.assertEqual(self.empty.read_bytes(), b"")
        self.assertFalse(self.missing.exists())
        self.assertFalse(self.locks())
        report, _ = self.inspect(op)
        self.assertEqual((report["state"], report["outcome"]), ("all_original", "rolled_back"))

    def test_72_death_between_files(self):
        op = self.crash("72")
        record = json.loads((self.ops / op / "operation.json").read_text(encoding="utf-8"))
        self.assertEqual([t["name"] for t in record["targets"]], ["alpha", "empty", "missing"])
        self.assertEqual([t["existed"] for t in record["targets"]], [True, True, False])
        self.assertEqual(record["script"]["path"], str(Path(sar.__file__).resolve()))
        self.assertEqual(record["script"]["sha256"], sar.SCRIPT["sha256"])
        report, states = self.inspect(op)
        self.assertEqual(states, {"alpha": "generated", "empty": "original", "missing": "original"})
        self.assertEqual((report["state"], report["outcome"], report["owner_process"]),
                         ("partial", "interrupted", "gone"))
        self.assertEqual(self.recover(op), 0, self.err.getvalue())
        self.assert_originals(op)
        self.assertEqual(self.cli("--write", "--init-managed-blocks"), 0, self.err.getvalue())

    def test_73_death_with_two_names(self):
        op = self.crash("73")
        report, states = self.inspect(op)
        self.assertEqual(states, {"alpha": "generated", "empty": "generated", "missing": "linked"})
        self.assertEqual(report["state"], "partial")
        links = report["targets"][2]["links"]
        info = self.missing.stat()
        self.assertEqual((links["device"], links["inode"], links["count"]), (info.st_dev, info.st_ino, 2))
        staging, = report["targets"][2]["staging"]
        self.assertEqual(links["names"], {str(self.missing): "target", staging: "staging"})
        generated = self.missing.read_bytes()
        with self.assertRaisesRegex(sar.SyncError, "unlinked regular file"):
            sar._snapshot(self.missing)
        self.assertEqual(self.recover(op), 0, self.err.getvalue())
        self.assert_originals(op)
        self.assertEqual(Path(staging).read_bytes(), generated)

    def test_unexplained_extra_name_is_undetermined(self):
        op = self.crash("73")
        os.link(self.missing, self.missing.with_name("someone.md"))
        report, _ = self.inspect(op)
        self.assertEqual(report["state"], "undetermined")
        self.assertEqual(report["targets"][2]["links"]["names"][str(self.missing.with_name("someone.md"))], "unknown")
        self.assert_refused(op, "not explained")

    @unittest.skipUnless(os.name == "nt", "POSIX keeps link and unlink")
    def test_windows_install_never_creates_two_names(self):
        with patch.object(sar.os, "link", side_effect=AssertionError("link used")):
            self.assertEqual(self.cli("--write", "--init-managed-blocks"), 0, self.err.getvalue())

    def test_matching_bytes_without_outcome_do_not_confirm_deployment(self):
        op = self.crash("74")
        report, _ = self.inspect(op)
        self.assertEqual((report["state"], report["outcome"]), ("all_generated", "interrupted"))
        self.assertEqual(self.recover(op), 0, self.err.getvalue())
        self.assert_originals(op)

    def test_death_after_commit_only_releases_own_locks(self):
        op = self.crash("75")
        report, _ = self.inspect(op, code=0)
        self.assertEqual(report["outcome"], "committed")
        self.assert_refused(op, "outside the selected targets", "--target", "alpha")
        installed = [p.read_bytes() for p in (self.alpha, self.empty, self.missing)]
        foreign = self.locks()[0]
        token = foreign.read_bytes()
        foreign.write_bytes(b"someone else")
        self.assert_refused(op, "belongs to someone else")
        foreign.write_bytes(token)
        self.assertEqual(self.recover(op), 0, self.err.getvalue())
        self.assertFalse(self.locks())
        self.assertEqual([p.read_bytes() for p in (self.alpha, self.empty, self.missing)], installed)
        self.inspect(op, code=0)

    def test_death_during_recovery_can_be_resumed(self):
        op = self.crash("74")
        self.crash("72", "--recover-operation", op, "--edits-paused")
        report, _ = self.inspect(op)
        self.assertEqual((report["state"], report["outcome"]), ("partial", "interrupted"))
        self.assertEqual(self.recover(op), 0, self.err.getvalue())
        self.assert_originals(op)

    def full_disk(self, after):
        """Every durable write fails once `after` replacements are done."""
        real, done = os.fsync, []
        replace = os.replace

        def fsync(fd):
            if len(done) >= after:
                raise OSError(28, "No space left on device")
            real(fd)

        def counted(src, dst):
            replace(src, dst)
            done.append(dst)

        return patch.multiple(sar.os, fsync=fsync, replace=counted)

    def test_full_disk_during_write_can_be_recovered_later(self):
        with self.full_disk(1):
            self.assertEqual(self.cli("--write", "--init-managed-blocks"), 1)
        op, = (p.name for p in self.ops.iterdir())
        report, states = self.inspect(op)
        self.assertEqual((report["outcome"], states["alpha"]), ("interrupted", "generated"))
        self.assertEqual({t["lock"] for t in report["targets"]}, {"own"})
        self.assertEqual(self.cli("--write", "--init-managed-blocks"), 1)
        self.assertEqual(self.recover(op), 0, self.err.getvalue())
        self.assert_originals(op)

    def test_caught_failure_during_recovery_can_be_repeated(self):
        for name, fault in (
            ("full disk", self.full_disk(0)),
            ("ctrl-c", patch.object(sar, "_rollback", side_effect=KeyboardInterrupt)),
        ):
            with self.subTest(name):
                op = self.crash("74")
                with fault, contextlib.suppress(KeyboardInterrupt):
                    self.assertEqual(self.recover(op), 1)
                self.assertEqual(self.inspect(op)[0]["outcome"], "interrupted")
                self.assertEqual(self.recover(op), 0, self.err.getvalue())
                self.assert_originals(op)

    def test_edit_between_recovery_checks_keeps_the_locks(self):
        op = self.crash("74")
        installed, real, calls = self.alpha.read_bytes(), sar._report, []

        def edited(*args):
            calls.append(args)
            if len(calls) == 2:
                self.alpha.write_bytes(b"concurrent")
            return real(*args)

        with patch.object(sar, "_report", side_effect=edited):
            self.assertEqual(self.recover(op), 1)
        self.assertIn("alpha: diverged", self.err.getvalue())
        self.assertEqual(len(self.locks()), 3)
        self.alpha.write_bytes(installed)
        self.assertEqual(self.recover(op), 0, self.err.getvalue())
        self.assert_originals(op)

    def test_full_disk_never_leaves_an_empty_lock(self):
        with (patch.object(sar.os, "fsync", side_effect=OSError(28, "No space left on device")),
              self.assertRaises(OSError)):
            with sar._lock(self.alpha, "op"):
                pass
        self.assertFalse(self.locks())

    def test_recovery_is_not_confirmed_when_content_contradicts_the_outcome(self):
        for name, content in (("original", ALPHA), ("diverged", b"foreign edit")):
            with self.subTest(name):
                self.alpha.write_bytes(ALPHA)
                self.empty.write_bytes(b"")
                self.missing.unlink(missing_ok=True)
                op = self.crash("75")
                self.alpha.write_bytes(content)
                self.assertEqual(self.recover(op, "--json"), 3, self.err.getvalue())
                self.assertFalse(json.loads(self.out.getvalue())["confirmed"])
                self.assertEqual(self.alpha.read_bytes(), content)
                self.assertFalse(self.locks())
        (self.ops / op / "0000.bak").write_bytes(b"tampered")
        self.assertEqual(self.recover(op), 3)

    def test_interrupt_after_the_commit_record_keeps_the_commit(self):
        record = sar._record_outcome

        def interrupted(*args, **kwargs):
            record(*args, **kwargs)
            raise KeyboardInterrupt

        with patch.object(sar, "_record_outcome", side_effect=interrupted):
            self.assertEqual(self.cli("--write", "--init-managed-blocks"), 1)
        self.assertIn("is committed", self.err.getvalue())
        op, = (p.name for p in self.ops.iterdir())
        self.inspect(op, code=0)
        self.assertFalse(self.locks())

    def test_later_foreign_edit_blocks_recovery(self):
        op = self.crash("72")
        self.alpha.write_bytes(self.alpha.read_bytes() + b"later work\r\n")
        report, states = self.inspect(op)
        self.assertEqual((report["state"], states["alpha"]), ("diverged", "diverged"))
        self.assert_refused(op, "alpha: diverged")

    def test_edit_during_recovery_survives_and_leaves_evidence(self):
        op = self.crash("74")
        original = tempfile.mkstemp

        def interfere(*args, **kwargs):
            if kwargs["dir"] == self.alpha.parent:
                self.alpha.write_bytes(b"concurrent")
            return original(*args, **kwargs)

        with patch.object(sar.tempfile, "mkstemp", side_effect=interfere):
            self.assertEqual(self.recover(op), 1)
        self.assertIn("INCOMPLETE", self.err.getvalue())
        self.assertEqual(self.alpha.read_bytes(), b"concurrent")
        self.assertEqual(self.empty.read_bytes(), b"")
        self.assertFalse(self.missing.exists())
        report, _ = self.inspect(op)
        self.assertEqual((report["state"], report["outcome"]), ("diverged", "incomplete"))
        self.assertEqual((self.ops / op / "0000.bak").read_bytes(), ALPHA)
        self.assertEqual(self.cli("--write", "--init-managed-blocks", "--target", "empty"), 1)

    def test_foreign_or_missing_lock_blocks_recovery(self):
        op = self.crash("72")
        lock = self.alpha.with_name(".AGENTS.md.agent-rules.lock")
        lock.write_bytes(b"pid=1 nonce=other\n")
        self.assert_refused(op, "alpha: lock belongs to someone else")
        lock.unlink()
        self.assert_refused(op, "alpha: the operation's lock is missing")

    def test_active_owner_blocks_recovery(self):
        op = self.crash("72")
        before = self.tree()
        with sar._owner_lock(self.ops / op):
            report, _ = self.inspect(op)
            self.assertEqual(report["owner_process"], "active")
            self.assertEqual(self.recover(op), 1)
        self.assertIn("still active", self.err.getvalue())
        self.assertEqual(self.tree(), before)

    def test_corrupt_evidence_is_undetermined(self):
        op = self.crash("72")
        backup, index = self.ops / op / "0000.bak", self.ops / op / "operation.json"
        backup.write_bytes(b"tampered")
        self.assertEqual(self.inspect(op)[0]["state"], "undetermined")
        self.assert_refused(op, "corrupt backup")
        backup.write_bytes(ALPHA)
        record = index.read_text(encoding="utf-8")
        redirected = json.loads(record)
        redirected["targets"][0]["path"] = str(self.root / "core.md")
        index.write_text(json.dumps(redirected), encoding="utf-8")
        self.assertEqual(self.inspect(op)[0]["state"], "undetermined")
        self.assert_refused(op, "outside the selected targets")
        index.write_text("{", encoding="utf-8")
        self.assertEqual(self.inspect(op)[0]["state"], "undetermined")
        self.assert_refused(op, "invalid operation record")
        self.assertEqual(self.cli("--write", "--init-managed-blocks"), 1)
        self.assertIn("unresolved operation", self.err.getvalue())

    def test_subset_never_closes_an_operation(self):
        self.assertEqual(self.cli("--write", "--init-managed-blocks"), 0)
        op, = (p.name for p in self.ops.iterdir())
        self.inspect(op, code=0)
        report, _ = self.inspect(op, "--target", "alpha")
        self.assertFalse(report["full_coverage"])
        self.assertEqual(report["state"], "undetermined")
        self.alpha.write_bytes(ALPHA)
        self.assertEqual(self.inspect(op)[0]["state"], "partial")
        self.assertEqual(self.cli("--inspect-operation", op), 3)
        self.assertIn("state=partial", self.out.getvalue())

    def test_subset_recovery_is_refused(self):
        op = self.crash("72")
        self.assert_refused(op, "outside the selected targets", "--target", "alpha")

    def test_unresolved_operation_blocks_writes_to_its_targets_only(self):
        op = self.crash("72", "--write", "--init-managed-blocks", "--target", "alpha", "--target", "empty")
        before = self.tree()
        for args in ((), ("--target", "empty")):
            self.assertEqual(self.cli("--write", "--init-managed-blocks", *args), 1)
            self.assertIn(f"unresolved operation {op}", self.err.getvalue())
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.cli("--write", "--init-managed-blocks", "--target", "missing"), 0)

    def test_recovery_needs_the_no_edit_window(self):
        op = self.crash("72")
        before = self.tree()
        self.assertEqual(self.cli("--recover-operation", op), 1)
        self.assertIn("--edits-paused", self.err.getvalue())
        self.assertEqual(self.tree(), before)

    def test_unknown_operation_is_an_error(self):
        for op in ("nothing", "..", "../x"):
            self.assertEqual(self.cli("--inspect-operation", op), 1)

    def test_guard_fails_loudly_outside_the_disposable_root(self):
        inner = self.root / "inner"
        inner.mkdir()
        with self.assertRaisesRegex(AssertionError, "outside the disposable root"):
            with disposable(inner):
                self.cli("--write", "--init-managed-blocks")
        self.assertEqual(self.alpha.read_bytes(), ALPHA)
        self.assertFalse(self.locks())


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[1] in ("72", "73", "74", "75"):
        raise SystemExit(die(sys.argv[1], Path(sys.argv[2]), sys.argv[3:]))
    unittest.main()
