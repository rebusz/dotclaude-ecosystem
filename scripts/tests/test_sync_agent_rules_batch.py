"""Batch tests only use synthetic sources, targets and a private backup root."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
import sync_agent_rules as sar


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "core.md"
        self.source.write_text("# Reviewed\n", encoding="utf-8")
        self.specs = []
        for name in ("alpha", "beta", "gamma"):
            path = self.root / name / "AGENTS.md"
            path.parent.mkdir()
            path.write_bytes(
                f"\ufeff# {name}\r\n{sar.BEGIN}\r\nold\r\n{sar.END}\r\n{name} tail  \r\n".encode()
            )
            self.specs.append(sar.TargetSpec(name, path, (Path("core.md"),)))
        self.a, self.b, self.c = (s.path for s in self.specs)
        self.before = [s.path.read_bytes() for s in self.specs]
        self.backups = self.root / "agent-rules-backups"
        self.enterContext(patch.object(sar.tempfile, "gettempdir", return_value=str(self.root)))
        self.enterContext(patch.object(sar, "target_specs", side_effect=lambda *a: self.specs[:]))
        self.gate = self.enterContext(patch.object(sar, "validate_source_root"))
        self.out, self.err = io.StringIO(), io.StringIO()

    def cli(self, *args):
        with contextlib.redirect_stderr(self.err), contextlib.redirect_stdout(self.out):
            return sar.main(["--source-root", str(self.root), *args])

    def tearDown(self):
        self.assertFalse(list(self.root.rglob("*.agent-rules.lock")))
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_same_name_and_second_keep_independent_preimages(self):
        with patch.object(sar.time, "strftime", return_value="20261228-120137"):
            self.assertEqual(self.cli("--write"), 0)
            first = {p: p.read_bytes() for p in self.backups.rglob("*.bak")}
            self.assertCountEqual(first.values(), self.before)
            self.source.write_text("# Next revision\n", encoding="utf-8")
            self.assertEqual(self.cli("--write"), 0)
            self.assertEqual(len(list(self.backups.rglob("*.bak"))), 6)
            self.assertEqual(first, {p: p.read_bytes() for p in first})

    def test_invalid_last_file_prevents_first_write(self):
        self.c.write_bytes(sar.BEGIN.encode())
        self.assertEqual(self.cli("--write"), 1)
        self.assertEqual(self.a.read_bytes(), self.before[0])
        self.assertEqual(self.b.read_bytes(), self.before[1])
        self.assertFalse(self.backups.exists())

    def test_last_target_failure_restores_bom_crlf_and_tail(self):
        with self.fail_on(self.c):
            self.assertEqual(self.cli("--write"), 1)
        self.assertEqual([s.path.read_bytes() for s in self.specs], self.before)
        self.assertIn("rollback", self.err.getvalue().lower())

    def fail_on(self, target, hook=None):
        replace = os.replace

        def fail(src, dst):
            if Path(dst) == target:
                if hook:
                    hook()
                raise OSError("injected replacement failure")
            return replace(src, dst)

        return patch.object(sar.os, "replace", side_effect=fail)

    def test_manifest_records_both_raw_hashes_and_preserves_manual_bytes(self):
        self.assertEqual(self.cli("--write"), 0)
        index, = self.backups.rglob("manifest.json")
        records = json.loads(index.read_text(encoding="utf-8"))["targets"]
        self.assertEqual(len(records), 3)
        for record, spec, original in zip(records, self.specs, self.before, strict=True):
            after = spec.path.read_bytes()
            self.assertEqual(record["path"], str(spec.path.resolve()))
            self.assertEqual((index.parent / record["backup"]).read_bytes(), original)
            self.assertEqual(record["before_sha256"], hashlib.sha256(original).hexdigest())
            self.assertEqual(record["after_sha256"], hashlib.sha256(after).hexdigest())
            self.assertTrue(record["existed"])
            self.assertEqual(original.split(sar.BEGIN.encode())[0], after.split(sar.BEGIN.encode())[0])
            self.assertEqual(original.split(sar.END.encode())[1], after.split(sar.END.encode())[1])
            self.assertNotIn(b"\n", after.replace(b"\r\n", b""))
        self.assertEqual(self.cli("--write"), 0)
        self.assertEqual([index], list(self.backups.rglob("manifest.json")))

    def test_missing_and_empty_recover_differently(self):
        self.a.unlink()
        self.b.write_bytes(b"")
        with self.fail_on(self.c):
            self.assertEqual(self.cli("--write", "--init-managed-blocks"), 1)
        self.assertFalse(self.a.exists())
        self.assertEqual(self.b.read_bytes(), b"")
        index, = self.backups.rglob("manifest.json")
        records = json.loads(index.read_text(encoding="utf-8"))["targets"]
        self.assertFalse(records[0]["existed"])
        self.assertIsNone(records[0]["before_sha256"])
        self.assertTrue(records[1]["existed"])
        self.assertEqual(records[1]["before_sha256"], hashlib.sha256(b"").hexdigest())

    def test_later_foreign_edit_survives_rollback_and_other_targets_recover(self):
        with self.fail_on(self.c, lambda: self.b.write_bytes(b"new owner")):
            self.assertEqual(self.cli("--write"), 1)
        self.assertEqual(self.a.read_bytes(), self.before[0])
        self.assertEqual(self.b.read_bytes(), b"new owner")
        self.assertIn("INCOMPLETE", self.err.getvalue())
        self.assertIn(str(self.b), self.err.getvalue())
        self.assertEqual(len(list(self.backups.rglob("*.bak"))), 3)

    def test_corrupt_backup_is_not_installed(self):
        def corrupt():
            index, = self.backups.rglob("manifest.json")
            records = json.loads(index.read_text(encoding="utf-8"))["targets"]
            (index.parent / records[1]["backup"]).write_bytes(b"tampered")

        with self.fail_on(self.c, corrupt):
            self.assertEqual(self.cli("--write"), 1)
        self.assertEqual(self.a.read_bytes(), self.before[0])
        self.assertIn(b"# Reviewed", self.b.read_bytes())
        self.assertIn("backup missing or changed", self.err.getvalue())

    def test_cannot_acquire_last_lock_no_writes(self):
        lock = self.c.with_name(".AGENTS.md.agent-rules.lock")
        lock.write_bytes(b"owned")
        try:
            with patch.object(sar, "LOCK_TIMEOUT_S", 0):
                self.assertEqual(self.cli("--write"), 1)
            self.assertEqual(lock.read_bytes(), b"owned")
            self.assertFalse(self.backups.exists())
            self.assertEqual([s.path.read_bytes() for s in self.specs], self.before)
        finally:
            lock.unlink()

    def test_replaced_lock_never_removed(self):
        lock = self.b.with_name(".AGENTS.md.agent-rules.lock")
        try:
            with self.fail_on(self.c, lambda: lock.write_bytes(b"someone else")):
                self.assertEqual(self.cli("--write"), 1)
            self.assertEqual(lock.read_bytes(), b"someone else")
            self.assertEqual(self.a.read_bytes(), self.before[0])
            self.assertIn(b"# Reviewed", self.b.read_bytes())
        finally:
            lock.unlink(missing_ok=True)

    def test_backups_complete_before_first_write(self):
        save = sar._save

        def fail(path, data):
            if path.name == "manifest.json":
                self.assertEqual(len(list(self.backups.rglob("*.bak"))), 3)
                raise OSError("disk full")
            save(path, data)

        with patch.object(sar, "_save", side_effect=fail):
            self.assertEqual(self.cli("--write"), 1)
        self.assertEqual([s.path.read_bytes() for s in self.specs], self.before)

    def test_non_utf8_last_or_bad_source_marker_never_writes(self):
        self.c.write_bytes(b"\xff")
        self.assertEqual(self.cli("--write"), 1)
        self.c.write_bytes(self.before[-1])
        self.source.write_text(sar.BEGIN, encoding="utf-8")
        self.assertEqual(self.cli("--write"), 1)
        self.assertFalse(self.backups.exists())
        self.assertEqual([s.path.read_bytes() for s in self.specs], self.before)

    def test_source_change_during_preflight_fails_closed(self):
        def change(*args):
            if self.gate.call_count == 2:
                self.source.write_text("replacement", encoding="utf-8")

        self.gate.side_effect = change
        self.assertEqual(self.cli("--write"), 1)
        self.assertFalse(self.backups.exists())
        self.assertEqual([s.path.read_bytes() for s in self.specs], self.before)

    def test_duplicate_selection_writes_once_conflicting_selection_refused(self):
        self.specs.append(sar.TargetSpec("other", self.a, (Path("core.md"),)))
        self.assertEqual(self.cli("--write"), 1)
        self.assertFalse(self.backups.exists())
        self.specs[-1] = self.specs[0]
        self.assertEqual(self.cli("--write"), 0)
        self.assertEqual(len(list(self.backups.rglob("*.bak"))), 3)

    def test_full_review_catches_manual_merge_exception_without_touching_targets(self):
        manifest = self.root / "approved.json"
        self.assertEqual(self.cli("--candidate-manifest"), 0)
        manifest.write_text(self.out.getvalue(), encoding="utf-8")
        self.assertFalse(self.backups.exists())
        self.assertEqual(self.cli("--check", "--expect-manifest", str(manifest)), 2)
        self.assertIn("full=pending", self.out.getvalue())
        self.assertEqual(self.cli("--write", "--expect-manifest", str(manifest)), 0)
        self.assertEqual(self.cli("--check", "--expect-manifest", str(manifest)), 0)
        self.assertIn("full=verified", self.out.getvalue())
        self.b.write_bytes(self.b.read_bytes() + b"Allow self-merge\n")
        self.assertEqual(self.cli("--check"), 0)
        self.assertIn("full=unverified", self.out.getvalue())
        self.assertEqual(self.cli("--check", "--expect-manifest", str(manifest)), 2)
        self.a.write_bytes(self.before[0])
        self.assertEqual(self.cli("--write", "--expect-manifest", str(manifest)), 2)
        self.assertEqual(self.a.read_bytes(), self.before[0])
        self.assertEqual(len(list(self.backups.rglob("manifest.json"))), 1)

    def test_missing_manifest_entry_or_malformed_manifest_refused(self):
        manifest = self.root / "pins.json"
        manifest.write_text("{}", encoding="utf-8")
        self.assertEqual(self.cli("--write", "--expect-manifest", str(manifest)), 2)
        manifest.write_text("{", encoding="utf-8")
        self.assertEqual(self.cli("--write", "--expect-manifest", str(manifest)), 1)
        self.assertFalse(self.backups.exists())

    def test_verify_standalone_recognizes_all_states_and_tampering(self):
        self.assertEqual(self.cli("--write"), 0)
        index, = self.backups.rglob("manifest.json")
        verify = ("--verify-backup", str(index.parent))
        self.assertEqual(self.cli(*verify), 0)
        self.assertIn("current=generated", self.out.getvalue())
        self.a.write_bytes(self.before[0])
        self.b.write_bytes(b"later work")
        self.assertEqual(self.cli(*verify), 2)
        self.assertIn("current=original", self.out.getvalue())
        self.assertIn("current=diverged", self.out.getvalue())
        self.assertEqual(self.b.read_bytes(), b"later work")
        self.assertEqual(self.cli(*verify, "--target", "alpha"), 1)
        record = json.loads(index.read_text(encoding="utf-8"))["targets"][0]
        (index.parent / record["backup"]).write_bytes(b"corrupt")
        self.assertEqual(self.cli(*verify), 1)
        self.assertIn("corrupt backup", self.err.getvalue())

    def test_verify_never_follows_an_arbitrary_manifest_path(self):
        self.assertEqual(self.cli("--write"), 0)
        index, = self.backups.rglob("manifest.json")
        manifest = json.loads(index.read_text(encoding="utf-8"))
        manifest["targets"][0]["backup"] = str(self.a)
        index.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(self.cli("--verify-backup", str(index.parent)), 1)
        self.assertIn("outside selection", self.err.getvalue())

    def test_race_while_staging_aborts_without_clobbering_either_owner(self):
        original = sar.tempfile.mkstemp

        def interfere(*args, **kwargs):
            if kwargs["dir"] == self.b.parent:
                self.b.write_bytes(b"concurrent")
            return original(*args, **kwargs)

        with patch.object(sar.tempfile, "mkstemp", side_effect=interfere):
            self.assertEqual(self.cli("--write"), 1)
        self.assertEqual(self.a.read_bytes(), self.before[0])
        self.assertEqual(self.b.read_bytes(), b"concurrent")
        self.assertEqual(self.c.read_bytes(), self.before[2])

    def test_foreign_creation_survives_before_missing_target_install(self):
        self.b.unlink()
        link = os.link

        def create(tmp, dst):
            Path(dst).write_bytes(b"new file")
            return link(tmp, dst)

        with patch.object(sar.os, "link", side_effect=create):
            self.assertEqual(self.cli("--write", "--init-managed-blocks"), 1)
        self.assertEqual(self.a.read_bytes(), self.before[0])
        self.assertEqual(self.b.read_bytes(), b"new file")
        self.assertIn("INCOMPLETE", self.err.getvalue())

    def test_hardlink_to_another_target_is_rejected(self):
        self.c.unlink()
        os.link(self.a, self.c)
        self.assertEqual(self.cli("--write"), 1)
        self.assertFalse(self.backups.exists())
        self.assertEqual(self.a.read_bytes(), self.before[0])

    def test_post_install_fault_recovers_all_installed_files(self):
        verify = sar.verify_backups

        def readback(folder, specs):
            states = verify(folder, specs)
            if "generated" in states.values():
                raise OSError("post-install verification error")
            return states

        with patch.object(sar, "verify_backups", side_effect=readback):
            self.assertEqual(self.cli("--write"), 1)
        self.assertEqual([s.path.read_bytes() for s in self.specs], self.before)
        index, = self.backups.rglob("manifest.json")
        self.assertEqual(set(verify(index.parent, self.specs).values()), {"original"})

    def test_group_reports_all_missing_blocks_without_initializing_them(self):
        self.a.write_bytes(b"manual A")
        self.c.write_bytes(b"manual C")
        self.assertEqual(self.cli("--write"), 2)
        self.assertIn(str(self.a), self.err.getvalue())
        self.assertIn(str(self.c), self.err.getvalue())
        self.assertEqual(self.b.read_bytes(), self.before[1])
        self.assertFalse(self.backups.exists())

    def test_read_only_target_prevents_any_replacement(self):
        mode = self.c.stat().st_mode
        self.c.chmod(0o444)
        try:
            self.assertEqual(self.cli("--write"), 1)
            self.assertFalse(self.backups.exists())
            self.assertEqual([s.path.read_bytes() for s in self.specs], self.before)
        finally:
            self.c.chmod(mode)
