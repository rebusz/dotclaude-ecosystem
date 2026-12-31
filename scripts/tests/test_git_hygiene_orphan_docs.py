"""The stranded-design-doc scan reads every unmerged branch, and one unreadable
branch cannot abort the hygiene report (2026-10-17: a single failed git call on
Tsignal killed the whole dry-run)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import git_hygiene  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        check=True, capture_output=True,
    )


def _doc(repo: Path, name: str) -> None:
    path = repo / "design" / "plans" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {name}\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", name)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _doc(repo, "kept.md")
    _doc(repo, "retired.md")
    return repo


def test_only_docs_that_base_never_had_are_reported(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "one")
    _doc(repo, "plan żółty.md")
    _git(repo, "checkout", "-q", "-b", "two")  # same folder content as "one"
    _git(repo, "commit", "-q", "--allow-empty", "-m", "more")
    _git(repo, "checkout", "-q", "--orphan", "unrelated")  # no merge base with main
    _git(repo, "rm", "-rqf", ".")
    _doc(repo, "lonely.md")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "rm", "-q", "design/plans/retired.md")  # still on both branches, and in main's history
    _git(repo, "commit", "-q", "-m", "retire")

    unscanned: list[str] = []
    docs = git_hygiene.orphan_design_docs(str(repo), "main", unscanned)

    assert unscanned == []
    assert docs == [
        {"file": "design/plans/lonely.md", "branches": ["unrelated"], "single_ref": True},
        {"file": "design/plans/plan żółty.md", "branches": ["one", "two"], "single_ref": False},
    ]


def test_an_unreadable_branch_is_reported_unscanned_and_the_rest_still_scanned(
        tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    for branch in ("bad", "good"):
        _git(repo, "checkout", "-q", "-b", branch, "main")
        _doc(repo, f"{branch}.md")
    _git(repo, "checkout", "-q", "main")
    bad_tree = subprocess.run(["git", "-C", str(repo), "rev-parse", "bad:design/plans"],
                              check=True, capture_output=True, text=True).stdout.strip()
    lost = repo / ".git" / "objects" / bad_tree[:2] / bad_tree[2:]
    lost.chmod(0o666)
    lost.unlink()
    report = git_hygiene.analyze(str(repo), "main")

    assert [d["file"] for d in report.orphan_docs] == ["design/plans/good.md"]
    assert any("ORPHAN DOC SCAN" in a and "bad" in a for a in report.alarms)


def test_deploy_plan_overlays_only_files_the_primary_left_alone(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    for name in ("free", "owned", "dirty", "same"):
        (repo / name).write_text("0", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "files")
    _git(repo, "branch", "live")
    for name in ("free", "owned", "dirty", "same"):
        (repo / name).write_text("base", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "advance")
    _git(repo, "checkout", "-q", "live")
    (repo / "owned").write_text("mine", encoding="utf-8")
    (repo / "same").write_text("base", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "own change")
    (repo / "dirty").write_text("wip", encoding="utf-8")

    report = git_hygiene.analyze(str(repo), "main")

    assert report.deploy_overlay == ["free"]
    assert {c["file"]: c["reason"] for c in report.deploy_conflicts} == {
        "dirty": "uncommitted WIP in primary",
        "owned": "primary branch 'live' has its own change",
    }


def test_a_doc_rewritten_after_base_dropped_it_is_reported_from_any_folder(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "sub").mkdir()
    (repo / "sub" / "x").write_text("x", encoding="utf-8")
    _git(repo, "rm", "-q", "design/plans/retired.md")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "retire")
    _git(repo, "checkout", "-q", "-b", "again")
    (repo / "design" / "plans" / "retired.md").write_text("new words", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "rewrite")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "tag", "again", "main")

    unscanned: list[str] = []
    docs = git_hygiene.orphan_design_docs(str(repo / "sub"), "main", unscanned)

    assert unscanned == []
    assert [d["file"] for d in docs] == ["design/plans/retired.md"]


def test_deploy_never_overwrites_work_it_was_not_asked_about(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "sub").mkdir()
    for name in ("a[1].txt", "a1.txt", "a.txt", "sub/a.txt"):
        (repo / name).write_text("old", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "files")
    _git(repo, "branch", "sub")  # a branch named like a folder
    for name in ("a[1].txt", "a.txt", "folder"):
        (repo / name).write_text("base", encoding="utf-8")
    (repo / "nested").mkdir()
    (repo / "nested" / "f").write_text("base", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "advance")
    _git(repo, "checkout", "-q", "sub", "--")
    work = [repo / "a1.txt", repo / "sub" / "a.txt", repo / "folder" / "notes", repo / "nested" / "f"]
    (repo / "nested").mkdir(exist_ok=True)
    _git(repo / "nested", "init", "-q")
    for path in work:
        path.parent.mkdir(exist_ok=True)
        path.write_text("wip", encoding="utf-8")

    report = git_hygiene.analyze(str(repo / "sub"), "main")
    git_hygiene.do_deploy(str(repo / "sub"), report, "main")

    assert report.deploy_overlay == ["a.txt", "a[1].txt"]
    assert {c["file"] for c in report.deploy_conflicts} == {"folder", "nested/f"}
    assert [path.read_text(encoding="utf-8") for path in work] == ["wip"] * 4
    assert [(repo / name).read_text(encoding="utf-8") for name in report.deploy_overlay] == ["base"] * 2


def test_a_nested_folder_equal_to_another_branch_root_is_still_walked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feat")
    site = repo / "design" / "mockups" / "site"
    (site / "css").mkdir(parents=True)
    (site / "index.html").write_text("page", encoding="utf-8")
    (site / "css" / "a.css").write_text("style", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "site")
    pages = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@example.com", "-c", "user.name=t",
         "commit-tree", "-m", "pages", "feat:design/mockups/site"],
        check=True, capture_output=True, text=True).stdout.strip()
    _git(repo, "branch", "gh-pages", pages)
    _git(repo, "checkout", "-q", "main")

    unscanned: list[str] = []
    docs = git_hygiene.orphan_design_docs(str(repo), "main", unscanned)

    assert unscanned == []
    assert [d["file"] for d in docs] == ["design/mockups/site/css/a.css", "design/mockups/site/index.html"]


def test_damaged_folders_hide_only_their_own_branches(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    folders = {}
    for branch in ("b1", "b2", "b3", "b4", "b5", "b6"):
        _git(repo, "checkout", "-q", "-b", branch, "main")
        _doc(repo, f"{branch}.md")
        oid = subprocess.run(["git", "-C", str(repo), "rev-parse", f"{branch}:design/plans"],
                             check=True, capture_output=True, text=True).stdout.strip()
        folders[oid] = branch
    _git(repo, "checkout", "-q", "main")
    damaged = sorted(folders)[:3]  # asked for first, so the healthy ones come after
    for oid, keep in zip(damaged, (20, 0, 20), strict=True):
        loose = repo / ".git" / "objects" / oid[:2] / oid[2:]
        loose.chmod(0o666)
        loose.write_bytes(loose.read_bytes()[:keep])

    unscanned: list[str] = []
    docs = git_hygiene.orphan_design_docs(str(repo), "main", unscanned)

    lost = {folders[oid] for oid in damaged}
    assert set(unscanned) == lost
    assert {d["file"] for d in docs} == {f"design/plans/{b}.md" for b in folders.values() if b not in lost}


def test_a_malformed_tree_is_unreadable_not_empty() -> None:
    good = b"40000 plans\0" + b"\x01" * 20
    assert git_hygiene._tree_entries(good, 20) == [("plans", "01" * 20, True)]
    for bad in (good[:-1], b"garbage", b"40000 plans", good + b"x"):
        assert git_hygiene._tree_entries(bad, 20) is None
