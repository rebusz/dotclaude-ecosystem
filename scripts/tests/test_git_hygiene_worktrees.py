"""Worktree classification: what may be reaped and what must be kept."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import git_hygiene


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True, capture_output=True,
    )


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    for name in ("clean", "dirty", "ahead", "broken"):
        _git(repo, "worktree", "add", "-q", "-b", name, str(tmp_path / name))
    (tmp_path / "dirty" / "note.txt").write_text("x")
    _git(tmp_path / "ahead", "commit", "-q", "--allow-empty", "-m", "work")
    return repo


def test_each_worktree_is_classified_on_its_own_facts(tmp_path: Path, monkeypatch) -> None:
    repo = _repo(tmp_path)
    real = git_hygiene.run_git

    def run_git(path, args, check=True, stdin=None):
        if args[0] == "status" and Path(path).name == "broken":
            return subprocess.CompletedProcess(args, 128, "", "fatal: unreadable")
        return real(path, args, check, stdin)

    monkeypatch.setattr(git_hygiene, "run_git", run_git)
    report = git_hygiene.analyze(str(repo), "main")

    assert [Path(w["path"]).name for w in report.reap_worktrees] == ["clean"]
    assert {Path(w["path"]).name: w["reasons"] for w in report.keep_worktrees} == {
        "dirty": ["untracked files"],
        "ahead": ["1 unmerged commit(s)"],
        "broken": ["git status failed"],
    }


def test_a_session_committing_during_the_scan_keeps_its_worktree(tmp_path: Path, monkeypatch) -> None:
    repo = _repo(tmp_path)
    real = git_hygiene.worktree_status

    def commit_then_status(path):
        if Path(path).name == "dirty":
            _git(tmp_path / "dirty", "add", "-A")
            _git(tmp_path / "dirty", "commit", "-q", "-m", "finished")
        return real(path)

    monkeypatch.setattr(git_hygiene, "worktree_status", commit_then_status)
    report = git_hygiene.analyze(str(repo), "main")
    kept = {Path(w["path"]).name: w["reasons"] for w in report.keep_worktrees}
    assert kept["dirty"] == ["1 unmerged commit(s)"]


def test_apply_skips_a_worktree_that_gained_a_commit_after_the_report(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    report = git_hygiene.analyze(str(repo), "main")
    assert [Path(w["path"]).name for w in report.reap_worktrees] == ["broken", "clean"]
    _git(tmp_path / "clean", "commit", "-q", "--allow-empty", "-m", "late")
    git_hygiene.do_apply(str(repo), report)
    assert (tmp_path / "clean").is_dir()
    assert not (tmp_path / "broken").exists()


def test_a_carriage_return_in_a_subject_does_not_break_the_report(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    message = tmp_path / "message"
    message.write_bytes(b"a\rb\n")
    _git(tmp_path / "ahead", "commit", "-q", "--allow-empty", "--cleanup=verbatim", "-F", str(message))
    heads = [w.head for w in git_hygiene.parse_worktrees(str(repo)) if w.branch == "ahead"]
    assert len(git_hygiene.unique_by_head(str(repo), heads, "main")[heads[0]]) == 2


def test_unique_commits_are_counted_per_head_across_merges(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    ahead = tmp_path / "ahead"
    _git(tmp_path / "clean", "commit", "-q", "--allow-empty", "-m", "side [R3]")
    _git(ahead, "merge", "-q", "--no-ff", "-m", "join", "clean")
    heads = {w.branch: w.head for w in git_hygiene.parse_worktrees(str(repo))}
    unique = git_hygiene.unique_by_head(str(repo), list(heads.values()), "main")
    for branch, head in heads.items():
        assert sorted(unique[head]) == sorted(git_hygiene.unique_commits(str(repo), branch, "main"))
    assert len(unique[heads["ahead"]]) == 3
    with pytest.raises(subprocess.CalledProcessError):
        git_hygiene.unique_by_head(str(repo), ["1" * 40], "main")


def test_deploy_overlay_never_covers_work_in_the_primary(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    names = ("safe.txt", "zażółć.txt", "owned.txt", "same.txt")

    def write(text: str, *files: str) -> None:
        for name in files:
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", text)

    write("old", *names)
    _git(repo, "branch", "live")
    write("new", *names, "added.txt")
    _git(repo, "checkout", "-q", "live")
    write("mine", "owned.txt")
    write("new", "same.txt")
    (repo / "zażółć.txt").write_text("wip")
    (repo / "added.txt").write_text("wip")

    report = git_hygiene.analyze(str(repo), "main")
    assert report.deploy_overlay == ["safe.txt"]
    assert {c["file"]: c["reason"].split()[0] for c in report.deploy_conflicts} == {
        "zażółć.txt": "uncommitted", "added.txt": "uncommitted", "owned.txt": "primary"}
