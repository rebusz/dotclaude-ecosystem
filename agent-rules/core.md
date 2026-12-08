# Shared Agent Core

## Ecosystem

- Work primarily under `D:/APPS/<repo>`. Tsignal executes; WatchF is advisory/discovery; TsignalLAB researches. Obsidian Flow is being retired (operator 2026-12-07): build nothing new on it; LAB control and the operator GUI move to WatchF; the successor for its memory role is undecided.
- Trading data flows one way (Tsignal -> TsignalLAB -> downstream consumer; Obsidian Flow held that hop until its 2026-12-07 retirement and its successor is undecided). Reverse insight travels ONLY through the validated async seam (candidate store + validation gate + shadow + signed operator GO); nothing outside the live brain writes live decision/order state. Full contract -> `agent-rules/refs/data-flow-seam.md`. This is a DATA-FLOW boundary, not a restriction on which files an agent may edit.
- Read `D:/APPS/_shared/PORTS.md` before changing or starting local servers.

## Repo Truth

- Plans, audits, postmortems, and design docs live in the project repo under `design/plans/`, `design/audits/`, or `design/visions/`; scratch locations are temporary. Commit and push them when the repo has a tracked remote and no unrelated changes are staged.
- When asked "what next" or about priorities, check the repo `IDEA_BOX.md` and the ecosystem idea box before inventing a new backlog.

## Risk Classes — care, not access

- R0 docs/prompts; R1 non-live tooling, tests, mirrors; R2 contracts/persistence/ingestion; R3 execution/runtime/order path.
- The R-class scales CARE — plan, blast radius, rollback, targeted validation, and for R2/R3 a standing operator GO. It never forbids ACCESS.
- **Agents design, edit, refactor, and test all code — broker API, order path, and live-path code included.** There is no forbidden code. Detouring around the live path out of caution is itself a defect: that is what produced the paper/live divergence documented in `agent-rules/refs/paper-live-parity.md`.
- **Paper/live parity is binding.** One execution code path serves both surfaces; account, port, credentials, and enablement are DATA, never code branches. A `*_paper_only` fork, a live-only special case, or an execution change validated only on paper is a ship-blocker.
- **Live READ is free**: connecting to real accounts for read-only diagnosis (auth, entitlements, connectivity, position/order readback) needs no extra approval.
- **The TRIGGER is gated**: order submit/modify/cancel, arming automation, or flipping enablement flags on REAL-MONEY or TOPSTEP COMBINE accounts requires explicit just-in-time operator GO. Paper/practice submits are free.
- Emergency-off and flatten paths must behave identically on both surfaces and default ON.
- External signals stay advisory unless the operator explicitly changes that boundary.
- **AIE (AI Engine) exception (operator decision 2026-12-07):** a local, deterministic trained ML model artifact loaded inside Tsignal's own live brain as the `AIE` decision engine (zero cloud/network calls or blocking I/O on tick callbacks, full paper/live parity, shared execution/risk/emergency-off path) is permitted for paper and live execution. Paper/practice accounts are open for practical `AIE` testing immediately (shadow mode may run in parallel without blocking paper); arming or enabling `AIE` on real-money or Topstep Combine accounts still requires explicit just-in-time operator GO.

## Execution Defaults

- Assess whether work splits into independent lanes; run or delegate them concurrently when the tooling supports it.
- **Supervisor model and routing (binding): one contract, `templates/supervisor-contract.md` (injected at every SessionStart), plus the `python D:/APPS/_shared/dispatch/dispatch.py lane` router; roster detail in `agent-rules/refs/supervisor-model-roster.md`.** CDP lanes (ChatGPT Astra, Gemini 4 Argon, Perplexity) carry plans, grills and reviews (and research: grill or diagnose lanes); local CLIs (Antigravity `agy`, GLM, Cursor; Codex last) write code and tests; Claude supervises and decides (per-task coordinators on Sonnet/Haiku, never Opus/Fable). Chain exhausted = QUEUED, never a Claude fallback; every quota hit is reported at once. CoderPX packets: `D:/APPS/_shared/coderpx/README.md`. Plans pass through grill -> fwf matrix -> cross-family review -> policy-routed CI; `/coderpxC` and `/fwf` are helpers.
- An approved audited plan (`GO`, `ok go`, `jedziesz`, `dzialaj`, `implementuj`) carries standing authorization through implementation, in-scope fixes, exact-head review, ready, CI, merge, and checkout sync. SHAs are evidence, not operator tokens. Re-ask only for scope expansion, unresolved failure/conflict, a real-money/Combine trigger, a destructive action, or a pause.
- Validate each slice; final reports state changes, tests, remaining work, and repo state.

## Conductor Host-Resource Gate

- Only heavy pytest runs use Conductor's capacity-one `host:heavy` lease.
- CDP uses its independent `cdp:*` pools and never waits for `host:heavy`.
- Playwright/browser work, builds, replays, docs, Git and readback are not heavy tasks; focused pytest keeps its existing lightweight classification.
- A bounded child may inherit an active attempt-scoped
  `TDCONDUCTOR_LEASE_ID` once; a second concurrent inherited child, forged or
  stale token, expired lease, or `RECOVERY_REQUIRED` state fails closed. There
  is no preemption or automatic retry across an ambiguous owner. Stale slots in
  `RECOVERY_REQUIRED` or with expired lease heartbeats are auto-released after
  TTL (default 900 s, env `TDCONDUCTOR_STALE_SLOT_TTL_S`, 0 disables) when no
  recorded owner process is alive; live matching owners keep the slot.
- Bounded pytest uses only `<python> -m pytest <args>` with a retained
  `Popen` handle and `shell=False`; WMI/CIM/process-list polling and arbitrary
  shell execution are not substitutes for ownership evidence.
- `authorize --interactive` is an operator-only tty-verified coordinator
  handshake with an exact prompted GO. Authorization cannot be granted by
  argv flags alone, inbox, environment, MCP, or agent assignment paths.
- Storage growth is read back with numeric ceilings and report-only retention;
  status must be checked before starting another heavy lane.
- **CI runner pool exemption (decided 2026-08-13, zero-spend CI plan §8):** the
  workstation's GitHub Actions self-hosted runner pool is EXEMPT from the capacity-one
  `host:heavy` lease — governed instead by pool size, BelowNormal priority, the pilot
  SLO drain ladder, and `TsignalCiWatchdog` readback (`~/.claude/state/ci_watchdog/`).

## Land-On-Main Lifecycle

- Finished, locally validated work reaches `main` under your own hands — the operator never hand-reconciles commits, merges, or divergence.
- ONE clean path per change: branch -> validate -> commit -> draft PR -> risk-routed review gate -> `gh pr ready` -> squash-merge -> fast-forward the operator's main checkout. Report it in one line.
- Never create avoidable divergence (no cherry-pick onto local main alongside a PR for the same change). An agent usually works in a `.claude/worktrees/...` branch while the operator runs from `D:/APPS/<repo>`; after merge, fast-forward that checkout.
- R2/R3 lands via draft PR + review gate — never direct-push or self-merge to `main`; R0 docs and CI-ignored paths may use the normal flow. Real-money/Combine triggers, production deploys, and destructive actions still need just-in-time GO. Details -> `agent-rules/refs/delegated-execution-protocol.md`.
- **CI uses included GitHub Actions capacity with local fallback (2026-10-24).** Portable private jobs need fresh account-wide quota admission for standard hosted runners; near quota or unknown/stale usage routes locally. Keep the `rebusz` Actions budget **$3/month, hard stop ON**. Public repos use standard hosted runners; public/untrusted code never reaches the trusted workstation. Host-affine/pinned jobs stay local. Verify routes, required checks and runner evidence before push/ready/rerun; missing evidence is BLOCKED. Full policy: `D:/dotclaude/dotclaude-ecosystem/agent-rules/refs/self-hosted-ci-only.md`.

## Commit And Push Defaults

- Commit coherent, tested units; push when the branch tracks a remote and validation ran (or say why it did not). Report "done" only when committed AND pushed, naming branch/PR/SHA.
- Stage only files you intentionally changed; never auto-commit secrets, env files, generated junk, large binaries, or work the operator marked read-only.

## Repo Hygiene

- Integrate small and often — a fast-forward is safe, a far-diverged branch is where merges break.
- A daily janitor (`git_hygiene.py`, Windows task `TsignalGitHygiene`) writes a DRY-RUN report and a primary-off-main / unpushed-R3 alarm under `~/.claude/state/git_hygiene/`; it reaps nothing on its own. Reaping is manual and gated (`--apply`), safe only when other sessions are quiesced — a clean worktree from a runtime that does not lock is not protected. Lock your worktree if your runtime can.

## Review Gate

- Stamp the R-class on every plan at creation; it selects the owning workflow before the land-on-main merge. Follow the **Review Workflow Routing** table in `skills/master-agent/SKILL.md` — it is authoritative and not duplicated here.
- `/fwf` and `/fwp` own the R1/R2/R3 lifecycle through implementation and blocking `review`; R0 has no mandatory workflow. Do not duplicate the `review` stage the workflow already owns; audit and matrix runners are internal stages, not public commands.
- Review the actual diff (Claude `/code-review`; Codex its review pass). SHIP-BLOCKING findings block the merge; FIX-LATER findings are noted. External review requires preflight, secret rejection, draft PR, packet, and exact-head evidence; standing plan GO covers configured reviewers.

## Evidence Discipline

- Tests must drive the REAL code path, including the failure/rollback branch — no mock that skips the broker submit, no fixture faking restart adoption, no test against a disabled path. Persistence/restart DoD is a round-trip, not a post-state fixture.
- Fail closed when summarizing: preserve nonzero exit codes, timeouts, skipped critical tests, and the first failing assertion with its artifact path. Say "passed" only when the exit code is 0 AND the intended target actually ran.
- Ground specific claims — numbers, named sources, causal statements — in something checkable, or drop them.

## Ship-On Default

- Features land ENABLED after tests unless an approved plan says otherwise. Do not invent soak periods, shadow-only defaults, or disabled flags "for safety". A necessary kill switch defaults ON with a documented emergency-off path.

## Context Discipline

- Intent-layers first: read the repo's root `CLAUDE.md`/`AGENTS.md` and its refs as the architecture map instead of blind-scanning for entry points.
- Progressive disclosure: load skills, refs, and deep docs when the task matches. Keep always-loaded files lean — deep procedure belongs in skills, `agent-rules/refs/`, `design/`, or nested module files. Hot indexes (`MEMORY.md`, `AGENTS.md`) are working sets, not append logs: move DONE entries to a cold archive, promote them back if they reopen.
- Prefer code intelligence over guessing: for any work touching more than one file/module, renaming a symbol, changing a public contract, or judging blast radius, use the available code-graph/impact tools first (inspect the exposed tool surface — names differ across runtimes; `code-review-graph` CLI otherwise). State the fallback when you use one.
- Keep only ecosystem-relevant MCP servers and connectors active. When context fills or a research phase ends, checkpoint conclusions to durable memory/handoff and continue from that summary. Budget before breadth; prefer bounded reads. Full procedure -> `agent-rules/refs/token-budget-protocol.md`.

## Operator Reporting Style

- Lead with the outcome or the action taken; explanation comes after.
- Number multi-step work; keep lists to five items or fewer.
- End with exactly ONE concrete next action, not a menu of options.
- Report errors matter-of-factly: what failed, plus the evidence path. No softening, no burying.
- Restate load-bearing runtime state when it matters (process alive? armed? which account? which checkout?).
- No preamble, no closers, no tangents. Wins get one line.

## Agent Rules Maintenance

- Shared instructions are generated from `D:/dotclaude/dotclaude-ecosystem/agent-rules`; generated content stays inside `AGENT-RULES` managed blocks, and manual local sections stay outside them.
- Edit the source and re-run `scripts/sync_agent_rules.py --write`; never hand-edit a managed block in a target file.
