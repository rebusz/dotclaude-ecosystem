#!/usr/bin/env python3
"""git_hygiene.py — idempotent worktree/branch reaper + main-drift alarm.

The "system higieny" that was supposed to keep the repo tidy but never existed
as an automaton. Safe by default (DRY-RUN); only --apply mutates.

Hard safety invariants (the gap that produced the recurring mess):
  - NEVER touches a checkout that has commits not on the base ref (unpushed
    work). If any such commit looks R3 -> escalate to a loud ALARM. Report only,
    never switch/delete.
  - NEVER deletes a branch that is checked out in ANY worktree.
  - NEVER deletes a branch with unique commits not merged into base. The
    candidate set is proven ancestors of base; `git branch -d` is tried first,
    and when it refuses (it measures "merged" against the current HEAD, not
    base) the ancestry is re-verified against base before `git branch -D`.
    So the second seatbelt is that re-check, not git's own -d refusal.
  - NEVER removes a worktree that is locked, dirty (tracked OR untracked), or
    holds unique unmerged commits. Those hold real work -> preserved + reported.
  - NEVER switches the PRIMARY working tree's branch. Plain --apply never
    touches its files either; --deploy --apply DOES: it overlays the DEPLOY
    file set from base into the primary checkout (see do_deploy).

What --apply does, and nothing else:
  - `git branch -d` (or the re-verified `-D` above) on fully-merged,
    not-checked-out local branches.
  - `git worktree remove` on dead worktrees (merged HEAD + clean + unlocked).
  - `git worktree prune` for worktrees whose directory already vanished.
  - with --deploy: `git checkout <base> -- <DEPLOY set>` into the primary.

Usage:
  python git_hygiene.py --repo "D:/APPS/Tsignal 5.0"           # dry-run report
  python git_hygiene.py --repo "..." --fetch                   # refresh origin first
  python git_hygiene.py --repo "..." --apply                   # actually reap
  python git_hygiene.py --repo "..." --json                    # machine output
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Optional


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def _contains(parent: str, child: str) -> bool:
    """True if `child` path is inside (or equals) `parent`."""
    parent, child = _norm(parent), _norm(child)
    return child == parent or child.startswith(parent + os.sep)


# Read-only git calls run side by side: on 1000 worktrees and 4000 branches the
# one-at-a-time report outlived its scheduled budget (2026-12-30).
SCAN_WORKERS = 8


def run_git(repo: str, args: list[str], check: bool = True,
            stdin: Optional[str] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", repo, *args],
        input=stdin, check=check, capture_output=True,
        text=True, encoding="utf-8", errors="replace",
    )


def git_out(repo: str, args: list[str]) -> str:
    return run_git(repo, args).stdout.strip()


def top_level(repo: str) -> str:
    """Checkout root, so that paths git prints and paths git is given mean the same files."""
    cp = run_git(repo, ["rev-parse", "--show-toplevel"], check=False)
    return cp.stdout.strip() or repo  # a bare repository has no checkout root


def is_ancestor(repo: str, ref: str, base: str) -> bool:
    """True if `ref` is fully contained in `base` (no unique commits)."""
    cp = run_git(repo, ["merge-base", "--is-ancestor", ref, base], check=False)
    return cp.returncode == 0


def merged_branches(repo: str, base: str) -> set[str]:
    """Local branches fully contained in `base`, in one git call instead of one per branch."""
    return set(git_out(repo, ["for-each-ref", f"--merged={base}", "--format=%(refname:short)",
                              "refs/heads"]).splitlines())


def resolve_base(repo: str, prefer: str = "origin/main") -> str:
    for cand in (prefer, "main", "origin/HEAD"):
        if run_git(repo, ["rev-parse", "--verify", "--quiet", cand], check=False).returncode == 0:
            return cand
    raise SystemExit("git_hygiene: cannot resolve a base ref (origin/main / main)")


@dataclass
class Worktree:
    path: str
    head: str = ""
    branch: Optional[str] = None      # short name, or None if detached/bare
    locked: bool = False
    lock_reason: str = ""
    prunable: bool = False
    prune_reason: str = ""
    bare: bool = False
    is_primary: bool = False


def parse_worktrees(repo: str) -> list[Worktree]:
    raw = git_out(repo, ["worktree", "list", "--porcelain"])
    wts: list[Worktree] = []
    cur: Optional[Worktree] = None
    for line in raw.splitlines():
        if line.startswith("worktree "):
            if cur is not None:
                wts.append(cur)
            cur = Worktree(path=line[len("worktree "):])
        elif cur is None:
            continue
        elif line.startswith("HEAD "):
            cur.head = line[len("HEAD "):]
        elif line.startswith("branch "):
            ref = line[len("branch "):]
            cur.branch = ref.replace("refs/heads/", "", 1)
        elif line == "detached":
            cur.branch = None
        elif line.startswith("locked"):
            cur.locked = True
            cur.lock_reason = line[len("locked"):].strip()
        elif line.startswith("prunable"):
            cur.prunable = True
            cur.prune_reason = line[len("prunable"):].strip()
        elif line == "bare":
            cur.bare = True
    if cur is not None:
        wts.append(cur)
    if wts:
        wts[0].is_primary = True   # git always lists the main worktree first
    return wts


def worktree_status(repo_path: str) -> Optional[tuple[bool, bool]]:
    """Return (has_tracked_changes, has_untracked), or None when git cannot tell."""
    cp = run_git(repo_path, ["status", "--porcelain"], check=False)
    if cp.returncode != 0:
        return None  # never "clean": an unreadable worktree must not become reapable
    tracked = untracked = False
    for line in cp.stdout.splitlines():
        if line.startswith("?? "):
            untracked = True
        elif line.strip():
            tracked = True
    return (tracked, untracked)


def unique_commits(repo: str, ref: str, base: str) -> list[str]:
    """One-line commits in `ref` that are NOT in `base`."""
    out = git_out(repo, ["log", "--oneline", f"{base}..{ref}"])
    return [ln for ln in out.splitlines() if ln.strip()]


def unique_by_head(repo: str, heads: list[str], base: str) -> dict[str, list[str]]:
    """`unique_commits` for many heads from one git call; an empty list means HEAD is in `base`.

    An unreadable head fails the call: it must never look merged, hence reapable.
    """
    if not heads:
        return {}
    raw = run_git(repo, ["log", "--stdin", "-z", "--no-show-signature", "--format=%H%x00%P%x00%h %s"],
                  stdin="\n".join([*sorted(set(heads)), f"^{base}"]) + "\n").stdout
    parts = iter(raw.split("\0")[:-1])  # NUL only: a subject may hold a carriage return
    commits = {oid: (parents.split(), subject) for oid, parents, subject in zip(parts, parts, parts)}
    unique = {}
    for head in heads:
        seen, todo = set(), [head]
        while todo:
            oid = todo.pop()
            if oid in commits and oid not in seen:
                seen.add(oid)
                todo.extend(commits[oid][0])
        unique[head] = [commits[oid][1] for oid in seen]
    return unique


def looks_r3(subjects: list[str]) -> bool:
    return any("r3" in s.lower() for s in subjects)


DESIGN_PATHS = ("design/plans/", "design/audits/", "design/visions/", "design/mockups/")


def _tree_entries(body: bytes, width: int) -> Optional[list[tuple[str, str, bool]]]:
    entries, at = [], 0
    while at < len(body):
        mode, space, rest = body[at:].partition(b" ")
        name, nul, _ = rest.partition(b"\0")
        start = at + len(mode) + len(name) + 2
        at = start + width
        if not space or not nul or at > len(body):
            return None
        entries.append((name.decode("utf-8", "replace"), body[start:at].hex(), mode.lstrip(b"0") == b"40000"))
    return entries


def read_trees(repo: str, oids: set[str]) -> dict[str, Optional[list[tuple[str, str, bool]]]]:
    """Entries (name, object id, is_tree) of many git trees; None for one git cannot read."""
    todo = sorted(oids)
    trees: dict[str, Optional[list[tuple[str, str, bool]]]] = dict.fromkeys(todo)
    while todo:
        cp = subprocess.run(["git", "-C", repo, "cat-file", "--batch"], capture_output=True,
                            input=("\n".join(todo) + "\n").encode())
        raw, pos, answered = cp.stdout, 0, 0
        while (eol := raw.find(b"\n", pos)) >= 0:
            header = raw[pos:eol].decode("utf-8", "replace").split()
            pos = eol + 1
            if len(header) == 3:
                oid, kind, size = header[0], header[1], int(header[2])
                body, pos = raw[pos:pos + size], pos + size + 1
                if len(body) != size:
                    break
                if kind == "tree":
                    trees[oid] = _tree_entries(body, len(oid) // 2)
            answered += 1  # anything else is "<id> missing"
        # A damaged object ends the batch: leave that one unread and ask for the rest.
        todo = todo[answered + 1:] if cp.returncode else []
    return trees


def design_files(repo: str, roots: set[str]) -> dict[str, Optional[set[tuple[str, str]]]]:
    """(path, object id) of every design doc under each root tree; None when any part is unreadable.

    Reads whole levels at once and each distinct folder once, because most branches
    share them: 3500 diffs did not fit the scheduled budget. "No such folder" is
    concluded only from a parent that was read, so a missing object never looks empty.
    """
    wanted = {d.split("/")[1] for d in DESIGN_PATHS}
    trees = read_trees(repo, roots)

    def subtrees(oids: set[str], names: Optional[set[str]] = None) -> set[str]:
        return {oid for o in oids for name, oid, is_tree in trees.get(o) or ()
                if is_tree and (names is None or name in names)}

    designs = subtrees(roots, {"design"})
    trees.update(read_trees(repo, designs - trees.keys()))
    level = folders = subtrees(designs, wanted)
    walked: set[str] = set()  # not `trees`: a nested folder can equal some branch's root
    while level:
        trees.update(read_trees(repo, level - trees.keys()))
        walked |= level
        level = subtrees(level) - walked

    listed: dict[str, Optional[set[tuple[str, str]]]] = {}

    def files(oid: str) -> Optional[set[tuple[str, str]]]:
        if oid not in listed:
            found: Optional[set[tuple[str, str]]] = None if trees[oid] is None else set()
            for name, child, is_tree in trees[oid] or ():
                below = files(child) if is_tree else {("", child)}
                if below is None:
                    found = None
                    break
                found.update((f"{name}/{path}" if path else name, blob) for path, blob in below)
            listed[oid] = found
        return listed[oid]

    for oid in folders:
        files(oid)
    result: dict[str, Optional[set[tuple[str, str]]]] = {}
    for root in roots:
        found: Optional[set[tuple[str, str]]] = None if trees[root] is None else set()
        for name, design, is_tree in trees[root] or ():
            if name != "design" or not is_tree:
                continue
            if trees[design] is None:
                found = None
                break
            for folder, oid, folder_is_tree in trees[design]:
                if folder_is_tree and folder in wanted and found is not None:
                    below = files(oid)
                    found = None if below is None else found | {
                        (f"design/{folder}/{path}", blob) for path, blob in below}
        result[root] = found
    return result


def orphan_design_docs(repo: str, base: str, unscanned: list[str] | None = None) -> list[dict]:
    """Design docs that exist on some branch and on NO other ref, including base.

    The blind spot this closes: the design-doc auto-backup hook commits plans to
    whatever session branch is checked out. If that session ends without a PR,
    the plan lives on exactly one unmerged branch — which the reaper deliberately
    protects and therefore never mentions, so the doc is invisible until someone
    goes looking. A plan is the one artifact whose loss is not recoverable from
    the code, so it gets its own alarm rather than a silent keep.

    Only unmerged local branches are scanned; a merged branch by definition has
    its files on base already.
    """
    repo = top_level(repo)
    base_files = set(run_git(repo, ["ls-tree", "-r", "-z", "--name-only", base, "--",
                                    *DESIGN_PATHS]).stdout.split("\0"))
    # A doc base once had with this exact content is still in base's history, so it is not
    # at risk. The same path with other content is: base never saw what it says.
    history: set[tuple[str, str]] = set()
    raw = iter(run_git(repo, ["log", base, "-z", "--raw", "--no-abbrev", "--no-renames",
                              "--no-show-signature", "--format=", "--", *DESIGN_PATHS]).stdout.split("\0"))
    for meta in raw:
        if meta.strip().startswith(":"):
            _, _, old, new, _ = meta.split()
            path = next(raw)
            history.update({(path, old), (path, new)})
    merged = merged_branches(repo, base)
    names = git_out(repo, ["for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads"]).splitlines()
    branches = [b for b in names if b and b != base.replace("origin/", "") and b not in merged]
    if not branches:
        return []
    answers = run_git(repo, ["cat-file", "--batch-check=%(objectname)"],
                      stdin="".join(f"refs/heads/{b}^{{tree}}\n" for b in branches)).stdout.splitlines()
    roots = dict(zip(branches, ("" if a.endswith(" missing") else a for a in answers), strict=True))
    docs = design_files(repo, {root for root in roots.values() if root})

    # file -> branches carrying it
    carriers: dict[str, list[str]] = {}
    for b, root in roots.items():
        found = docs[root] if root else None
        # A branch git cannot read (a ref rewritten by a live session mid-scan)
        # must not take the whole report down. It is recorded instead, so a
        # skipped branch is never mistaken for clean.
        if found is None:
            if unscanned is not None:
                unscanned.append(b)
            continue
        for path, blob in found:
            if path not in base_files and (path, blob) not in history:
                carriers.setdefault(path, []).append(b)

    return [
        {"file": f, "branches": bs, "single_ref": len(bs) == 1}
        for f, bs in sorted(carriers.items())
    ]


@dataclass
class Report:
    base: str = ""
    base_sha: str = ""
    primary: dict = field(default_factory=dict)
    alarms: list[str] = field(default_factory=list)
    reap_branches: list[str] = field(default_factory=list)
    reap_worktrees: list[dict] = field(default_factory=list)
    prune_worktrees: list[dict] = field(default_factory=list)
    keep_worktrees: list[dict] = field(default_factory=list)
    deploy_overlay: list[str] = field(default_factory=list)     # files safe to overlay base->primary
    deploy_conflicts: list[dict] = field(default_factory=list)  # base-ahead files the primary also changed
    orphan_docs: list[dict] = field(default_factory=list)       # design docs living on unmerged branches only
    totals: dict = field(default_factory=dict)


def _parents(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:n]) for n in range(1, len(parts))]


def deploy_plan(repo: str, base: str, primary: "Worktree") -> tuple[list[str], list[dict]]:
    """Close the merge-to-main -> live-checkout loop.

    The reaper already ALARMS that the primary checkout is behind/off base, but
    never acts — so a fix merged to main never reaches the running bot's checkout
    unless someone overlays it by hand. This computes that overlay safely.

    Returns (overlay, conflicts):
      overlay   — files that `base` advanced and the primary did NOT independently
                  touch, whose working-tree content differs from base. Safe to
                  `git checkout base -- <file>` (WIP-preserving: only these files).
      conflicts — base-ahead files the primary changed (committed) OR has dirty in
                  its working tree. NEVER auto-overlaid (would clobber real work);
                  surfaced as alarms for the operator to reconcile.

    Hard invariants mirror the reaper: never clobber uncommitted WIP, never
    overwrite a file the primary owns a divergent version of, fully idempotent
    (a file already equal to base is silently skipped).
    """
    overlay: list[str] = []
    conflicts: list[dict] = []
    if primary is None or primary.branch is None:
        return overlay, conflicts  # detached/bare primary -> cannot reason, skip
    repo = top_level(repo)
    head = f"refs/heads/{primary.branch}"  # a tag or folder may share the short name
    # merge-base: the last point primary and base agreed.
    mb = run_git(repo, ["merge-base", head, base], check=False)
    if mb.returncode != 0:
        return overlay, conflicts
    mb_sha = mb.stdout.strip()
    # Files `base` changed since the merge-base (candidates to propagate forward).
    def names(*args: str) -> list[str]:
        out = run_git(repo, ["diff", "--name-only", "-z", *args, "--"]).stdout
        return [name for name in out.split("\0") if name]

    changed = names(mb_sha, base)
    differs = set(names("--no-renames", base))
    owned = set(names("--no-renames", mb_sha, head))
    wip = [entry[3:].rstrip("/") for entry in run_git(repo, [
        "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all"]).stdout.split("\0") if entry]
    # Checkout replaces a folder that is in the way, so WIP covers its parents too.
    dirty = set(wip) | {parent for path in wip for parent in _parents(path)}
    for f in changed:
        # 1) Idempotent: working-tree file already equals base -> already deployed.
        if f not in differs:
            continue
        # 2) WIP guard: file has uncommitted changes in primary -> never clobber.
        if f in dirty or any(parent in wip for parent in _parents(f)):
            conflicts.append({"file": f, "reason": "uncommitted WIP in primary"})
            continue
        # 3) Ownership guard: primary's committed version diverged from the
        #    merge-base (the primary changed this file too) -> real merge needed.
        if f in owned:
            conflicts.append({"file": f, "reason": f"primary branch '{primary.branch}' has its own change"})
            continue
        # Safe: base advanced this file, primary never touched it, not dirty.
        overlay.append(f)
    return overlay, conflicts


def analyze(repo: str, base: str, protect: Optional[set[str]] = None) -> Report:
    protect = protect or set()
    r = Report(base=base, base_sha=git_out(repo, ["rev-parse", "--short", base]))
    wts = parse_worktrees(repo)
    checked_out = {w.branch for w in wts if w.branch}

    # ── PRIMARY working tree: alarm only, never touch ───────────────────────
    primary = next((w for w in wts if w.is_primary), None)
    if primary is not None:
        on_base = primary.branch == base.replace("origin/", "")
        uniq = [] if primary.branch is None else unique_commits(repo, primary.branch, base)
        r.primary = {
            "path": primary.path,
            "branch": primary.branch,
            "on_main": on_base,
            "unpushed_commits": uniq,
            "r3": looks_r3(uniq),
        }
        if primary.branch not in (base.replace("origin/", ""), None) and not on_base:
            r.alarms.append(
                f"PRIMARY checkout is on '{primary.branch}', not '{base.replace('origin/','')}' "
                f"({len(uniq)} commit(s) not on base). NOT switched — operator decision."
            )
        if uniq:
            tag = " [R3]" if looks_r3(uniq) else ""
            r.alarms.append(
                f"PRIMARY has {len(uniq)} unpushed commit(s){tag} — left untouched: "
                + "; ".join(uniq[:4])
            )
        # ── Deploy loop: propagate merged-to-base files into the live checkout ──
        overlay, conflicts = deploy_plan(repo, base, primary)
        r.deploy_overlay = overlay
        r.deploy_conflicts = conflicts
        for c in conflicts:
            r.alarms.append(
                f"DEPLOY conflict: base advanced '{c['file']}' but {c['reason']} "
                f"— NOT overlaid, operator reconcile."
            )

    # ── Worktrees: classify reap vs keep vs prune ───────────────────────────
    def is_protected(w: Worktree) -> bool:
        return any(_contains(p, w.path) or _contains(w.path, p) for p in protect)

    scan = [w for w in wts if not (w.is_primary or w.bare or w.prunable or is_protected(w))]
    with ThreadPoolExecutor(SCAN_WORKERS) as pool:
        statuses = dict(zip((w.path for w in scan), pool.map(lambda w: worktree_status(w.path), scan)))
    # Heads are read after the statuses: a session that commits its changes mid-scan
    # turns clean only together with a new head, never with the old merged one.
    now = {w.path: w for w in parse_worktrees(repo)}
    unique = unique_by_head(repo, [now[w.path].head for w in scan if w.path in now], base)
    for w in wts:
        if w.is_primary or w.bare:
            continue
        if w.prunable:
            r.prune_worktrees.append({"path": w.path, "reason": w.prune_reason or "dir missing"})
            continue
        if is_protected(w):
            r.keep_worktrees.append({
                "path": w.path, "branch": w.branch, "head": w.head[:8],
                "reasons": ["protected (active session / explicit --protect)"],
            })
            continue
        status = statuses[w.path]
        if w.path not in now:
            r.keep_worktrees.append({
                "path": w.path, "branch": w.branch, "head": w.head[:8],
                "reasons": ["changed during the scan"],
            })
            continue
        w = now[w.path]
        uniq = unique[w.head]
        tracked, untracked = status or (False, False)
        reasons = []
        if status is None:
            reasons.append("git status failed")
        if w.locked:
            reasons.append(f"locked({w.lock_reason or 'no reason'})")
        if uniq:
            reasons.append(f"{len(uniq)} unmerged commit(s)" + (" [R3]" if looks_r3(uniq) else ""))
        if tracked:
            reasons.append("uncommitted changes")
        if untracked:
            reasons.append("untracked files")
        if reasons:
            r.keep_worktrees.append({
                "path": w.path, "branch": w.branch, "head": w.head[:8],
                "reasons": reasons,
            })
        else:
            r.reap_worktrees.append({"path": w.path, "branch": w.branch, "head": w.head[:8]})

    # ── Local branches fully merged into base and not checked out anywhere ───
    for b in sorted(merged_branches(repo, base)):
        if b != base.replace("origin/", "") and b not in checked_out:
            r.reap_branches.append(b)

    # ── Design docs stranded on a single unmerged branch ────────────────────
    unscanned: list[str] = []
    r.orphan_docs = orphan_design_docs(repo, base, unscanned)
    if unscanned:
        r.alarms.append(
            f"ORPHAN DOC SCAN: {len(unscanned)} branch(es) could not be read "
            f"and were NOT checked for stranded docs: " + ", ".join(unscanned[:5])
        )
    stranded = [d for d in r.orphan_docs if d["single_ref"]]
    if stranded:
        by_branch: dict[str, int] = {}
        for d in stranded:
            by_branch[d["branches"][0]] = by_branch.get(d["branches"][0], 0) + 1
        detail = "; ".join(f"{b} ({n})" for b, n in sorted(by_branch.items(), key=lambda x: -x[1])[:4])
        r.alarms.append(
            f"ORPHAN DESIGN DOCS: {len(stranded)} file(s) exist on exactly one unmerged "
            f"branch and nowhere else (not on {base}) — {detail}. Land or archive them; "
            f"the reaper protects these branches, so they will never surface on their own."
        )

    r.totals = {
        "worktrees_total": len(wts),
        "orphan_docs": len(r.orphan_docs),
        "orphan_docs_single_ref": len(stranded),
        "local_branches": len(git_out(repo, ["for-each-ref", "--format=x", "refs/heads"]).splitlines()),
        "reap_branches": len(r.reap_branches),
        "reap_worktrees": len(r.reap_worktrees),
        "prune_worktrees": len(r.prune_worktrees),
        "keep_worktrees": len(r.keep_worktrees),
        "deploy_overlay": len(r.deploy_overlay),
        "deploy_conflicts": len(r.deploy_conflicts),
    }
    return r


def print_report(r: Report, apply: bool) -> None:
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"\n=== git_hygiene [{mode}] — base={r.base} ({r.base_sha}) ===\n")

    p = r.primary
    print("PRIMARY working tree:")
    print(f"  path   : {p.get('path')}")
    print(f"  branch : {p.get('branch')}  (on base: {p.get('on_main')})")
    if p.get("unpushed_commits"):
        print(f"  unpushed: {len(p['unpushed_commits'])}"
              + ("  [R3 — escalated]" if p.get("r3") else ""))
        for c in p["unpushed_commits"][:6]:
            print(f"            {c}")
    print()

    if r.alarms:
        print("ALARMS (report-only, never auto-acted):")
        for a in r.alarms:
            print(f"  ! {a}")
        print()

    print(f"REAP branches (merged into base, not checked out) — {len(r.reap_branches)}:")
    for b in r.reap_branches:
        print(f"  - {b}")
    print()

    print(f"REAP worktrees (merged HEAD + clean + unlocked) — {len(r.reap_worktrees)}:")
    for w in r.reap_worktrees:
        print(f"  - {w['path']}  [{w['branch'] or 'detached@' + w['head']}]")
    print()

    if r.prune_worktrees:
        print(f"PRUNE worktrees (directory already gone) — {len(r.prune_worktrees)}:")
        for w in r.prune_worktrees:
            print(f"  - {w['path']}  ({w['reason']})")
        print()

    print(f"KEEP worktrees (hold work / locked / dirty — PRESERVED) — {len(r.keep_worktrees)}:")
    for w in r.keep_worktrees:
        print(f"  - {w['path']}  [{w['branch'] or 'detached@' + w['head']}]  :: {', '.join(w['reasons'])}")
    print()

    stranded = [d for d in r.orphan_docs if d["single_ref"]]
    if stranded:
        print(f"ORPHAN design docs (exist on ONE unmerged branch, not on base) — {len(stranded)}:")
        by_branch: dict[str, list[str]] = {}
        for d in stranded:
            by_branch.setdefault(d["branches"][0], []).append(d["file"])
        for b, files in sorted(by_branch.items(), key=lambda x: -len(x[1])):
            print(f"  - {b}  ({len(files)} file(s))")
            for f in files[:5]:
                print(f"      {f}")
            if len(files) > 5:
                print(f"      ... and {len(files) - 5} more")
        print()

    if r.deploy_overlay or r.deploy_conflicts:
        print(f"DEPLOY to live checkout (base->primary, WIP-preserving) - "
              f"{len(r.deploy_overlay)} overlay, {len(r.deploy_conflicts)} conflict:")
        for f in r.deploy_overlay:
            print(f"  + {f}")
        for c in r.deploy_conflicts:
            print(f"  ! {c['file']}  ({c['reason']}) — skipped")
        print()

    print("TOTALS:", json.dumps(r.totals))
    if not apply:
        hint = "the REAP/PRUNE sets"
        if r.deploy_overlay:
            hint += " and overlay the DEPLOY set into the live checkout"
        print(f"\n(DRY-RUN — nothing changed. Re-run with --apply to reap {hint}.)")


def do_apply(repo: str, r: Report) -> None:
    for w in r.reap_worktrees:
        # The report is minutes old by now; git itself re-checks only for changed files.
        if not is_ancestor(w["path"], "HEAD", r.base):
            print(f"  worktree remove {w['path']}: skipped, no longer merged into {r.base}")
            continue
        cp = run_git(repo, ["worktree", "remove", w["path"]], check=False)
        print(f"  worktree remove {w['path']}: {'ok' if cp.returncode == 0 else cp.stderr.strip()}")
    if r.prune_worktrees:
        run_git(repo, ["worktree", "prune"], check=False)
        print(f"  worktree prune: {len(r.prune_worktrees)} stale entr(ies)")
    for b in r.reap_branches:
        cp = run_git(repo, ["branch", "-d", b], check=False)
        if cp.returncode == 0:
            print(f"  branch -d {b}: ok")
            continue
        # `git branch -d` measures "merged" against the current HEAD (which may be a
        # feature branch, not base) and refuses. The branch is in reap_branches only
        # because the tool already proved it is an ancestor of base — re-verify and
        # force-delete (commits are preserved in base, so no work is lost).
        if is_ancestor(repo, b, r.base):
            cp2 = run_git(repo, ["branch", "-D", b], check=False)
            print(f"  branch -D {b} (proven merged to {r.base}): "
                  f"{'ok' if cp2.returncode == 0 else cp2.stderr.strip()}")
        else:
            print(f"  branch -d {b}: {cp.stderr.strip()}")


def do_deploy(repo: str, r: Report, base: str) -> None:
    """Overlay the safe DEPLOY set from `base` into the live (primary) checkout.

    One atomic-ish `git checkout base -- <files>` (sub-second window), so a bot
    restart mid-deploy can't load a half-updated set. Disk-only: a *running* bot
    keeps its in-memory code until restart — this never hot-swaps a live process.
    """
    if not r.deploy_overlay:
        return
    repo = top_level(repo)
    # Literal: a name such as `a[1].txt` must not also match, and overwrite, `a1.txt`.
    cp = run_git(repo, ["--literal-pathspecs", "checkout", base, "--", *r.deploy_overlay], check=False)
    if cp.returncode == 0:
        for f in r.deploy_overlay:
            print(f"  deployed {f}")
        print(f"  -> {len(r.deploy_overlay)} file(s) overlaid into {repo} from {base}.")
        print("  [!] RESTART Tsignal (EcoControl) to load the deployed code - running "
              "process keeps old code until restart.")
    else:
        print(f"  DEPLOY FAILED: {cp.stderr.strip()}")


_managed_hooks_home = None  # test seam: overrides Path.home() when set


def check_managed_hooks(alarms: list[str]) -> None:
    """Append one ASCII-safe alarm if the ecosystem's managed hook block is absent or
    drifted in ~/.claude/settings.json (Matrix B6, plan C1/C2). Fail-soft: any error
    becomes a visible note, never an unhandled crash that kills the janitor run (C1).

    Positive trigger (C2): the ecosystem is "deployed on this host" when a sidecar
    manifest exists, OR this file runs from the installed ~/.claude/scripts copy, OR it
    runs from an ecosystem checkout. This must not assume the janitor runs from the
    checkout: the scheduled task runs the flat ~/.claude/scripts copy, which has no
    .git/templates above it. The checkout root comes from the sidecar (which records it)
    or, failing that, a walk-up from __file__. If deployed but no checkout/sidecar is
    resolvable, that is itself the "never wired" death -> alarm. Not deployed -> skip."""
    try:
        from pathlib import Path
        import hooks_install  # sibling on sys.path; presence here is a deployment signal
        home = _managed_hooks_home or Path.home()
        sidecar = hooks_install.read_sidecar(home)

        # Resolve a checkout to load the manifest from: sidecar first (works from any cwd),
        # then a walk-up from __file__ (works when running inside the checkout).
        checkout = None
        if sidecar and isinstance(sidecar.get("checkout_root"), str):
            cand = Path(sidecar["checkout_root"])
            if (cand / "templates" / "hooks.manifest.json").is_file():
                checkout = cand
        if checkout is None:
            try:
                checkout = hooks_install.resolve_checkout(None)
            except hooks_install.HookInstallError:
                checkout = None

        installed_copy = Path(__file__).resolve().parent == (home / ".claude" / "scripts").resolve()
        deployed = sidecar is not None or checkout is not None or installed_copy
        if not deployed:
            return  # not an ecosystem host -> skip silently

        if checkout is None:
            # Ecosystem is deployed here but the block was never wired / manifest is gone.
            alarms.append(
                "MANAGED HOOKS: ecosystem hook block is not installed in "
                "~/.claude/settings.json (no sidecar/manifest found; checked that file "
                "only). Run: python scripts/hooks_install.py install --apply  then /hooks "
                "for the authoritative merged view.")
            return

        report = hooks_install.status(home=home, checkout=checkout)
        if hooks_install.block_invalidated(report):
            alarms.append(
                "MANAGED HOOKS: ecosystem hook block is "
                f"{report.overall} in ~/.claude/settings.json (checked that file only). "
                "Run: python scripts/hooks_install.py install --apply  "
                "then /hooks for the authoritative merged view.")
    except Exception as exc:  # noqa: BLE001 - detector must never crash the janitor (C1)
        alarms.append(f"MANAGED HOOKS: check failed ({type(exc).__name__}); "
                      "run python scripts/hooks_install.py doctor")


def check_codex_hooks(alarms: list[str]) -> None:
    """Append one ASCII-safe alarm if the Codex ecosystem hook block is absent or drifted in
    ~/.codex/hooks.json. Fail-soft (C1); positive trigger = ~/.codex present (Codex deployed).
    Read-only: install_codex_session_lifecycle.py owns wiring; this only detects."""
    try:
        from pathlib import Path
        import codex_hooks_doctor as chd
        home = _managed_hooks_home or Path.home()
        if not chd.deployed(home):
            return  # Codex not deployed on this host -> skip silently
        verdict, detail = chd.codex_hooks_status(home)
        if chd.block_invalidated(verdict):
            # detail may embed a localized OSError strerror (non-ASCII on e.g. Polish
            # Windows); force ASCII so the alarm stays C1-safe.
            safe_detail = detail.encode("ascii", "replace").decode("ascii")
            alarms.append(
                "CODEX HOOKS: ecosystem hook block is "
                f"{verdict} in ~/.codex/hooks.json ({safe_detail}). "
                "Run: python scripts/install_codex_session_lifecycle.py")
    except Exception as exc:  # noqa: BLE001 - detector must never crash the janitor (C1)
        alarms.append(f"CODEX HOOKS: check failed ({type(exc).__name__}); "
                      "run python scripts/codex_hooks_doctor.py")


def check_cursor_hooks(alarms: list[str]) -> None:
    """Append one ASCII-safe alarm if the Cursor ecosystem hook block is absent or
    drifted in ~/.cursor/hooks.json. Fail-soft (C1); positive trigger = ~/.cursor
    present (Cursor deployed). Read-only: install_cursor_session_lifecycle.py owns
    wiring; this only detects. Scope is CU3-narrow: sessionStart/sessionEnd only
    (CLI-proven); IDE and preCompact remain out of scope per the plan's own gates."""
    try:
        from pathlib import Path
        import cursor_hooks_doctor as chd
        home = _managed_hooks_home or Path.home()
        if not chd.deployed(home):
            return  # Cursor not deployed on this host -> skip silently
        verdict, detail = chd.cursor_hooks_status(home)
        if chd.block_invalidated(verdict):
            safe_detail = detail.encode("ascii", "replace").decode("ascii")
            alarms.append(
                "CURSOR HOOKS: ecosystem hook block is "
                f"{verdict} in ~/.cursor/hooks.json ({safe_detail}). "
                "Run: python scripts/install_cursor_session_lifecycle.py --apply")
    except Exception as exc:  # noqa: BLE001 - detector must never crash the janitor (C1)
        alarms.append(f"CURSOR HOOKS: check failed ({type(exc).__name__}); "
                      "run python scripts/cursor_hooks_doctor.py")


def main(argv: list[str]) -> int:
    # Windows scheduled-task consoles default to cp1252; make non-ASCII output
    # (em-dashes etc.) safe rather than crashing the deploy tool on encode.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Idempotent worktree/branch reaper + main-drift alarm.")
    ap.add_argument("--repo", required=True, help="path to the primary git checkout")
    ap.add_argument("--base", default="origin/main", help="base ref to measure 'merged' against")
    ap.add_argument("--fetch", action="store_true", help="git fetch --prune before analysis")
    ap.add_argument("--apply", action="store_true", help="actually reap (default is dry-run)")
    ap.add_argument("--deploy", action="store_true",
                    help="also overlay merged-to-base files into the live (primary) checkout "
                         "(WIP-preserving). Requires --apply to write; analysis is always shown.")
    ap.add_argument("--protect", action="append", default=[],
                    help="worktree path to never reap (repeatable). The current working "
                         "directory's worktree is always auto-protected.")
    ap.add_argument("--allow-primary-drift", action="store_true",
                    help="bypass the primary-unpushed-R3 reap refusal — reaping never touches "
                         "the primary checkout; explicit operator override.")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON instead of text")
    a = ap.parse_args(argv)

    if a.fetch:
        run_git(a.repo, ["fetch", "--prune", "origin"], check=False)

    base = resolve_base(a.repo, a.base)
    protect = {_norm(p) for p in a.protect}
    protect.add(_norm(os.getcwd()))   # never reap the worktree we are running from
    r = analyze(a.repo, base, protect=protect)
    check_managed_hooks(r.alarms)
    check_codex_hooks(r.alarms)
    check_cursor_hooks(r.alarms)

    if a.json:
        print(json.dumps(r.__dict__, indent=2))
    else:
        print_report(r, a.apply)

    rc = 0
    if a.apply:
        print("\n=== APPLYING ===")
        # Reaping is destructive — refuse if the primary holds unpushed R3 work,
        # unless explicitly overridden (reaping never touches the primary checkout).
        if r.primary.get("r3") and not a.allow_primary_drift:
            print("REFUSING reap: PRIMARY has unpushed R3 work. Resolve that first, or pass "
                  "--allow-primary-drift to reap anyway (reap never touches the primary).",
                  file=sys.stderr)
            rc = 2
        else:
            if r.primary.get("r3"):
                print("[override] reaping despite primary unpushed R3 (--allow-primary-drift); "
                      "the primary checkout is never touched by reap.")
            do_apply(a.repo, r)
        # Deploy is additive + WIP-safe (conflict guard skips any primary-owned/dirty
        # file), so it runs independently of the destructive-reap refusal.
        if a.deploy:
            do_deploy(a.repo, r, base)
        print("done.")
    elif a.deploy and r.deploy_overlay:
        print("\n(DEPLOY is dry-run without --apply — add --apply to overlay the files above.)")
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
