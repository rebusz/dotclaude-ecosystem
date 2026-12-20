# Supervisor operating model and model roster

## 0. Supervisor decisions and delivery (2026-12-14)

These rules govern every supervisor and CoderPX variant, including A, C, G and Z.
They supersede older review loops and model examples in skills, packets and handoffs.
The session contract and installed guards continue to govern permissions, source
limits, routing, independence and fallback.

For new AGY implementation jobs, manually select `agy_helium_high` with model
`gemini-helium-high` and High effort. The installed registry must support exact
selection, existing permissions must authorize the route, and model identity and
entitlement must be verifiable. Report Helium unavailable if any prerequisite is
missing. Do not substitute Hydrogen or Neon, switch accounts automatically, or
bypass permissions or guards.

### Own the whole outcome

- Read the project vision and accepted scope first. State the strategic outcome,
  tactical acceptance check and critical path. Keep a compact record in the existing
  handoff of each lane's owner, write set, dependencies, evidence and next action.
- Start qualified coordinators or delegate independent work concurrently with one
  integration owner. Workers implement, reproduce, test and return evidence.
  The supervisor decides priorities and integrates results. Revisit all lanes on
  each result or blocker and before waiting. Fill free capacity with ready work.
- Keep tool repair off the product path. Use a bounded preflight, preserve the
  original attempt and follow the authorized fallback on confirmed unavailability.
  Delegate essential tooling repairs separately. Keep unrelated work moving while
  tests, CI or providers are pending. Never retry an uncertain implementation.
- A clear request to complete a plan, handoff or module covers its ordinary
  in-scope steps, including overnight. Resolve reversible details and record
  assumptions. No fresh GO for each packet, provider, fix, commit or handoff.
  Park only the affected scope and its dependents when authority is missing.
  Continue all other authorized work. Before a full stop, record why each remaining
  lane is blocked and the smallest decision needed. Preserve explicit pauses,
  scope boundaries, destructive-action, deployment, RTH restart, permission,
  real-money and Combine gates. Silence grants no additional authority.

### Test first and cap review

- With the first working change, run a focused functional check on the real path,
  including failure or rollback. Use available offline replay where applicable.
  Capture the actual result before review and rerun affected checks after fixes.
  Delegate test details. Report separately what was implemented, tested, merged,
  deployed and observed.
- Maximum two completed advisory review rounds per logical change, counted
  across models, sessions, SHAs, PRs and renames. A required panel on one snapshot
  counts as one round when it yields a valid verdict. Record the round, scope,
  head and disposition in the existing receipt or handoff.
- A valid verdict comes from a qualified independent reviewer, covers the
  requested scope and is bound to the reviewed SHA. Both approval and a valid
  HOLD count. An attempt without a valid verdict does not consume a round.
  Preserve its receipt and any actionable findings. The separate attempt custody
  rules in §1 still govern retries and replacements. No repeated full reviews
  under another label.
- Round 1 covers the actual diff. Reviewers supply evidence and advice only.
  They cannot assign work, expand scope, demand tests or order another review.
  The supervisor accepts, defers or rejects each material finding with a reason
  tied to impact, a reproducer or a reachable failure path. Consolidate accepted
  fixes. Preserve credible safety risks until resolved.
- Round 2, only if needed, checks the resulting head, fixes and affected paths.
  Then the supervisor decides. Land only with all required evidence and gates.
  Otherwise simplify within scope, isolate the unsafe change or hold it and
  advance other work. No third advisory review, self-approval or waiver.
  A new SHA, reviewer or split cannot reset the budget.

### R3 final safety verification

- For R3 only, after both advisory rounds (including inherited changes already
  at or over the cap), reuse valid independent clearance on the final SHA.
  If missing, consolidate fixes, run affected tests and freeze the candidate.
  Allow one separate independent safety verification per logical change.
  R0–R2 retain existing gates. Never replace a pending or uncertain attempt.
- Give a verified reviewer from a different family than all producers the
  exact base and head, complete diff for context, previous dispositions, delta
  since last review and test artifacts. Preserve required panel composition
  within this single check. Check accepted fixes, reachable safety
  regressions and affected invariants only, including failure and recovery,
  paper/live parity and order protection where relevant. No redesign, style
  requests, new backlog or general review. No unreviewed scope additions.
- Record reviewer identity, model, effort, head, evidence and PASS or HOLD.
  PASS must explicitly attest independent safety clearance of that exact head.
  Missing proof, unresolved credible safety defects or unrelated changes mean
  HOLD with concrete evidence. Apply existing transport rules. No self-clear.
  A verdict consumes this check. Later edits invalidate clearance without
  resetting it. On HOLD or invalidation isolate the affected change, report
  the reason and continue other work. Supervisor decides landing subject to
  independent clearance, CI, PR, ownership, deployment and live gates.

### One routing lookup for every CoderPX variant

For native work the supervisor may use its own platform’s built-in child
sessions directly without dispatch, external probes or CLI wrappers. Select
a supported model and reasoning effort from the current platform catalog by
task complexity and operator preference. Assign a bounded brief, own the
session lifecycle and collect actual evidence. Keep permissions, source
limits, independence and attempt custody. External coordinator restrictions
apply only to that role. A CLI or CDP adapter is never a native child session.

For each external assignment read `D:/APPS/_shared/dispatch/lanes.json` for current
selectors, role order, adapters and manual-only restrictions. Use
`python D:/APPS/_shared/dispatch/dispatch.py lane` under the session contract.
For the optional fixed panel only, read `policy.fixed_review_slots` and
`policy.review_fallbacks` in `D:/APPS/_shared/models/MODEL_ROSTER.json`.
Treat lists below and in skills as examples. Never add variant-specific model
pins. When a model changes, update its owning registry and verify the resolved
route across affected variants. Do not infer runtime support from documentation.
Respect operator restrictions, protected accounts and existing assignments.
Verify identity, entitlement, capacity and actual effort before relying on a
route. Record mismatches and follow the permitted fallback without account
rotation or bypassing refusals.

## 1. Roles by source

| Source (own quota) | Role | Notes |
|---|---|---|
| **ChatGPT web via CDP** (port 9233, role `chrome_gpt`): GPT-6 Astra at Pro/max effort first, then lower; GPT-6 Sol | plans, architecture, hard R3 review, design, file-writing tasks | very large limit — use to the max |
| **Gemini web via CDP** (port 9223, role `chrome_gemini`): **Gemini 4 Neon**, **Gemini 4 Hydrogen** (`dszuber` Ultra account is strictly forbidden in CDP due to ban risk; Pro CDP accounts expose Neon and Hydrogen only) | Neon (`argon_cdp`, lane id kept for compatibility; invokes Gemini 4 Neon): reviews, grills, diagnose, R3 reviews (second family), top-weight decisions, non-Gemini plan grills; Hydrogen (`hydrogen_cdp`): on-demand reviews/grills/diagnose (non-plan) | very large limit — use to the max; route per task (no Carbon in CDP) |
| **Perplexity via CDP** (port 9224, role `chrome_ppl`): GLM 5.3 Thinking, Kimi K3 Thinking, Grok 4.7, Nemotron 3 Ultra, **Claude Sonnet 5.5** (`perplexity_sonnet`), GPT-6 Sol (reject "Best") | grills, reviews (preferred Sonnet route instead of AGY Sonnet), research, ordinary implementation packets | very large limit — use to the max |
| **Antigravity `agy`** (manual implementation lane `agy_helium_high` per §0; `Orchestrator (Carbon)` -> `gemini-pro-orchestrator` automatic effort; direct `Carbon` as needed; **5 accounts**) | **implementation, tests, fixes** in a worktree (local repo/PC access); reviews when a writer slot is free; `/coderpxA` plan authoring via Carbon on AGY (`agy_orchestrator_carbon_plan` / `agy_carbon_plan`, `--caller coderpxA`) with non-Gemini `grill`/`review` and optional `agy_opus55_consult` or read-only `codex_astra_high` consultation. Do NOT waste quota on AGY Sonnet (~5-minute limit; use `perplexity_sonnet`) | report RESOURCE_EXHAUSTED to the operator for any account switch |
| **z.ai GLM CLI** (`glm.cmd`, GLM family, main model **GLM 5.4** = `glm-5.4[1m]` since 2026-11-23, fast = `glm-5.3-flash[1m]`; separate zcode MCP limit) | **implementation, tests, fixes** in a worktree | separate source from Perplexity's GLM entry; 5h window resets |
| **Cursor CLI** (`cursor-agent`) | **implementation, tests, fixes** in a worktree | main local workhorse (subject to active quota state) |
| **Codex CLI** (`gpt-6.1-terra` first, `gpt-6-luna` fallback; **read-only consultation exception `codex_astra_high`** using `gpt-6-astra` high `-s read-only` on `diagnose`/`grill` via `dispatch.py lane` when in quota; never `xhigh`/`pro`, never `review`, never unapproved `plan`) | local worker when above lanes are busy; read-only `/coderpxA` consultation via `--prefer-lane codex_astra_high` | LAST in the implementation queue; check active quota bans below before `impl` |
| **Claude** (this session: Opus 5.5 / Fable 5.1; subagents Sonnet) | **management, supervision, coordination, critical decisions, plans, synthesis, adversarial verification** | not bulk implementation; Sonnet subagent only for root-cause work when local lanes are down; per-task coordinators run on Sonnet/Haiku, never Opus/Fable; Claude never falls back into bulk implementation, review or diagnosis (chain exhausted = QUEUED) |
| Haiku | mechanical bulk without judgement, if at all | **never audits, reviews or code** |
| **OpenCode Zen free** (`opencode run`; free models ONLY, never paid): **DeepSeek V4.1 Flash** (`opencode/deepseek-v4.1-flash-free`), **GLM-5.3-Flash** (`opencode/glm-5.3-flash-free`, a third GLM source, separate from z.ai and Perplexity) | **implementation, tests, fixes** in a worktree (agentic: edits files, runs pytest); second-opinion R0/R1 review | free for a limited time, no end date; 200K context cap; ZDR claimed (OpenCode statement via press, no primary doc). R2/R3 code only with the operator's OK |
| Local Qwen, LongCat (OpenCode free), Grok bot | night/offline, free extra lane, QA operator lane | opportunistic |

Highest-weight decisions and plans run in parallel at the highest efforts on
**Astra (Pro/max), Fable/Opus (xhigh), and Neon**; the supervisor synthesizes
the three, it does not average them.

> **Operating facts and bans (operator, 2026-10-19; supersedes the Codex/Luna/ChatGPT notes of 2026-10-18).**
>
> - **Codex: not used at all, Luna included.** The Codex weekly pool is at 100% until 2026-10-24 14:41; after the limit it burns paid credits. No Codex CLI, no Codex app, no `codex exec` for writing, review or supervision until the operator says otherwise in a new message. The earlier 'gpt-6-luna writer-only' exception (v1.9) is suspended.
> - **ChatGPT surfaces:** the Work surface shares the Codex pool, so anything that runs in ChatGPT Work is counted (GitHub-connector tasks go to Work: `cdp_chatgpt_code.py` with a GitHub reference). ChatGPT Chat (GPT-6 / GPT-6 Pro via the auditgpt default) is a separate, uncounted limit. Use Chat; never route Astra through the Codex app; wrap submits in `cdp_lane_lock.py` (section 5).
> - **z.ai GLM:** weekly limit exhausted (error 1310), resets 2026-10-25 21:55:17 as printed in the message. No GLM dispatch until then.
> - **Cursor:** monthly limit used up; send it no work (`--model auto` does not help).
> - **Writers now:** OpenCode DeepSeek V4.1 Flash free (unreliable: has hung or produced no output repeatedly; always wrap in `timeout` and check `git status`) and Claude Sonnet/Haiku subagents (Haiku only for well-specified R0/R1 slices). **Sub-sessions run on Sonnet 5.5 or Haiku, not Opus; writing goes to workers.**
> - **Reviews now:** Gemini 4 Neon (through `cdp_lane_lock.py`) or Perplexity Sol / Grok / Kimi through CoderPX. Neon has returned confident false 'ship-blocking' claims; verify each against the code and get a second family to arbitrate before overriding a BLOCK.
>
> **Precedence:** this block overrides every table row, invocation line and review requirement below that names Codex (incl. Luna), Cursor, z.ai GLM or Astra in Work mode. Where a rule below asks for one of them, use the substitutes above (writers: DeepSeek free or Sonnet/Haiku subagent; reviewers: Neon or Perplexity); never wait on an exhausted source and never stall a lane for lack of a named model. Each quota hit is still reported at once.

## 1a. Model map by task and R-class (v1.3, operator 2026-10-16)

The supervisor sets model and effort for every lane it dispatches; it cannot change its own session model or effort (`/model`, `/effort` belong to the operator).

**Model guard (every session, every resume):** read the session model with `get_session` (`session_context.model`, `last_served_model`). If it is Fable, stop and ask the operator for `/model claude-opus-5-5` (Fable is banned for supervision since 2026-10-16 ~05:15 MDT). A one-off Fable plan runs in a separate session that ends after the plan, so an auto-resume can never pull Fable into supervision.

| Task | R0/R1 | R2 | R3 |
|---|---|---|---|
| **Supervisor** | one Claude session, Opus 5.5, effort medium for routine dispatch/readback, high only at decisions | same | same |
| **Sub-supervisors** | none | none | only for an independent program with >=3 lanes and its own repo/worktree set: one Codex chat (Sol high) owns that program's integration; the Claude supervisor keeps cross-program custody and the handoff ledger |
| **Plan author** | any capable cheap model: Perplexity GLM 5.3 / Kimi K3 / Grok 4.7, ChatGPT Sol, z.ai GLM | Astra xhigh or Sol high; Kimi K3 / GLM 5.3 as fallback | **brainstorm**: Astra pro + Neon (High) + Opus high write independent proposals; Opus synthesises one plan; Fable only on explicit operator request in a separate session |
| **Grill** | one model of a different family than the author | two families other than the author | >=3 families other than the author, at least one with code access (agy); pick from Neon, Astra, Kimi K3, GLM 5.3, Grok 4.7, Nemotron, AGY |
| **Code + tests** | agy, z.ai GLM, Cursor, OpenCode free (DeepSeek V4.1 Flash / GLM-5.3-Flash), Codex Luna | agy high, Codex Luna/Sol high | agy high or Codex Sol high; one author per lane with an exclusive write-set (own worktree/branch, disjoint files); a second author never touches a held lane |
| **Review** | one model, other family | one strong model, other family | two families, neither the author's: Astra pro + Neon (<=50 KB paste) or Kimi K3; AGY for code-grounded review; Claude never reviews its own work; Haiku never reviews |
| **Root cause when local lanes are down** | Sonnet subagent | Sonnet subagent | Opus subagent |

Effort defaults: Astra `pro` for R2/R3 plans and R3 reviews (escalation reason required), `xhigh` otherwise; Neon at High with readback; Codex `high` for R3, `medium` routine; agy `high`; Perplexity Thinking variants. `/coderpxC` = Opus writes the packet, Perplexity/Astra answer, a local CLI implements; `/fwf` = fixed matrix (Astra + Neon/Gemini + Perplexity) with Claude Opus only as final synthesiser.

**Custody:** SUBMIT_UNCONFIRMED / RECOVERY_REQUIRED attempts are reconciled on the same attempt, never retried or replaced by another model — **except text-only `review` jobs (operator 2026-12-04):** a review that ends SUBMIT_UNCONFIRMED is abandoned (never resubmitted into the same page/thread; record its target id) and ONE fresh review of the same exact head is dispatched at once to the next other-family lane in the review order. A review writes no repo, order or runtime state, so a duplicate answer costs only a slot; never park the PR for the operator to read the kept page, day or night; a lane handed to another supervisor (e.g. a Codex chat) stays with it until an explicit written release.

## 2. Slots

- Every source gets **3 slots**; the supervisor keeps all slots busy. A free
  slot is a planning defect, not a rest. Report the slot table when asked for
  status.
- CDP slots are separate jobs per role (the Conductor `cdp:*` pool capacity
  must allow 3; if it does not, raise it or report it). Local CLI slots are
  separate worktrees with exclusive write-sets under `D:/APPS/_worktrees/`.
- Host gates still apply: free RAM >= 12 GB before a new pytest-running lane,
  3 self-hosted CI runners shared by all PRs, no CPU-heavy work 09:30–16:00 ET.

## 3. Limits: report, switch, never stall

- On any quota hit (HTTP 429, "usage limit", RESOURCE_EXHAUSTED; a
  SUBMIT_UNCONFIRMED is NOT a quota hit: report it, reconcile the ORIGINAL attempt first, and start no replacement or overlapping re-scoped job until that attempt is resolved; text-only `review` jobs are the exception in §1 Custody: abandon and re-dispatch to the next lane at once) tell the operator at once: source, time, reset time if
  known, and where the work was rerouted. `agy`: ask the operator to switch to
  another of the 5 accounts. z.ai GLM: report the window reset time (the 429 message prints it in UTC; e.g. 18:53 UTC = 12:53 MDT); error [1310] is the WEEKLY cap (reset date in the message) - tell the operator, who may hold resets. agy task specs: distinct read-only `spec_*.md` names and the instruction "never write to the task file" (a spec was overwritten by a lane once). Codex:
  report the reset time. Never queue work to wait for a reset while another
  source is free.
- `CONDUCTOR_UNAVAILABLE` / `HOST_RESOURCE_BUSY` is a slot problem to fix
  (receipts over quota -> archive; stale `RECOVERY_REQUIRED` rows ->
  `conductorctl.py resource-recover --request-id <rr> --attest-owner-gone
  --reason "<why the owner cannot exist>"`), never a reason to skip the source.
- App restarts (operator GO 2026-10-16 "chciałbym abyś dostał możliwość resetu appek samemu"): the supervisor restarts registry services itself through EcosystemControl's drop-file CLI - `cd D:/APPS/EcosystemControl && .venv/Scripts/python.exe -m ecosystem_control.cli restart <tsignal|watchf|lab|tsu|...> --reason "<why>" --actor "claude-supervisor" --wait 120` (`status <svc>` is read-only). A Tsignal restart still requires a fresh broker-flat readback on IBKR AND ProjectX first, and the checkout must equal origin/main. The CDP fleet (chrome_gpt/gemini/ppl) must come up with WatchF and be kept alive by the watchdog/Conductor; a role missing after a restart is relaunched with `cdp_watchdog.py --role <role> --recover-once`.

## 4. Delivery

Follow §0 for every variant. The supervisor owns the decision. Implementers
return the diff and test evidence. Required cross-family review, risk classes,
paper/live parity, operator gates and CI routing under `self-hosted-ci-only.md`
remain binding. Run independent assignments without waiting on blocked lanes.

## 5. Invocation cheat-sheet (measured 2026-10-15/16)

- ChatGPT CDP (counts against the Codex pool when it runs in Work/GitHub-connector mode; see the facts block above): `D:/APPS/WatchF/scripts/cdp_chatgpt_code.py --prompt-file F --write <rel> --repo-root <worktree> --model "GPT-6 Astra" --reasoning-effort pro --reasoning-fallback xhigh --escalation-reason "<why>"` (pro requires `--escalation-reason`).
- **CDP lane lock (landed 2026-10-18, scripts/cdp_lane_lock.py, rebusz/dotclaude-ecosystem#129):** every Neon/Gemini submit from any session is wrapped so concurrent sessions queue instead of colliding: `python D:/dotclaude/dotclaude-ecosystem/scripts/cdp_lane_lock.py --role chrome_gemini --wait-s 1800 -- python D:/APPS/WatchF/scripts/cdp_gemini_oneshot.py ...`. Exit 75 = LANE_BUSY (nothing was run; wait, never retry the wrapped command by hand), 70 = LOCK_ERROR. The wrapper kills the whole command tree if it dies, so a successor never overlaps. Perplexity (`coderpx.py`) already queues through the Conductor `cdp:perplexity` pool, so do not wrap it. `chrome_gpt` is wrapped the same way (`--role chrome_gpt`): one submit at a time machine-wide. Check status: `cdp_lane_lock.py --status`.
- Gemini CDP: `D:/APPS/WatchF/scripts/cdp_gemini_oneshot.py --prompt-file F --model "<Gemini 4 Neon|Gemini 4 Hydrogen>" --timeout-s 1500 --out r.json` (paste only, no tools; Pro accounts only — `dszuber` is permanently excluded; measured 2026-10-16: 37-45 KB reliable, 60 KB and 100-220 KB -> CDPSubmitUnconfirmed about half the time: keep packets under ~50 KB - production diff only, split large PRs by file; a failed or unconfirmed submit is never retried or replaced while the original attempt is unresolved; once reconciled, a smaller re-scoped packet is a NEW job; AGY Carbon plan authoring requires non-Gemini `grill`/`review` via `--author-family gemini`).
- Perplexity: `D:/APPS/WatchF/scripts/coderpx.py <packet> --model "<fragment>" --output out.md`; packet = `coderpx.packet.v2`, sections `## 0.`..`## 7.` between `=== CODERPX PACKET ===` and `=== END PACKET ===`; composer cap: 30k chars OK, 40k and 52k REJECTED (`send_control_disabled`) - keep packets under ~35k chars or split; `--probe-models` lists the live picker. Preferred Sonnet route: `--prefer-lane perplexity_sonnet` (`Claude Sonnet 5.5`).
- agy review / consult (read-only): `agy --mode plan --sandbox --model <gemini-4-hydrogen-high|gemini-4-carbon-high|gemini-4-neon-high|claude-opus-5-5-high> --effort high --log-file L -p="<one line: read task file X>"` (or `--model gemini-pro-orchestrator` without `--effort` for automatic Orchestrator (Carbon); do NOT use AGY Sonnet — use `perplexity_sonnet`).
- agy implementation (headless): use the authorized dispatcher route with exact manual selection of `agy_helium_high` per §0. Print mode cannot confirm tools: commands must match `userSettings.globalPermissionGrants.allow` in `C:/Users/dszub/.gemini/config/config.json` (NOT `permissions.allow`, which is ignored); since 2026-10-16 it holds `command(*)`, `write_file(*)`, `edit(*)`, `read_file(*)` plus venv/python/pytest patterns, so agy edits and runs tests without prompts. After each run check `git status` in the live checkout for stray writes.
- z.ai GLM: `glm.cmd -p --permission-mode acceptEdits --allowedTools "Bash Read Edit Write Grep Glob" < task.md` from the worktree. **Use GLM sparingly (operator 2026-10-18):** easy tasks run `glm.cmd --model haiku` (the wrapper maps the `haiku` alias to the `model.fast` pin `glm-5.3-flash[1m]`; `--model glm-5.3-flash` is rejected as unrecognized_model and SILENTLY runs the full model) or at lower effort; the wrapper pins `glm-5.4` as main (since 2026-11-23; z.ai has no 5.4 Flash) and `glm-5.3-flash` as fast in `~/.claude-glm/model` and `model.fast`, so never pass the flash name directly; full `glm-5.4` only for hard work (R2 reworks, multi-file design). A 5-hour or weekly 429 is reported at once and the lane is rerouted.
- Cursor: `cursor-agent.cmd -p --trust --force --workspace <worktree> "<one line: read task file X>"`. **Quota (2026-10-18):** composer-2.5 out of usage machine-wide ("Switch to Auto") -> writers use `--model auto`; if that is also out, GLM full for hard work, DeepSeek free for R0/R1. Report each quota hit to the main supervisor.
- OpenCode free (measured 2026-10-18, opencode 1.18.19): from the worktree, `opencode run -m opencode/deepseek-v4.1-flash-free "<one line: read task file X>"` (or `opencode/glm-5.3-flash-free`). **Free models only (operator 2026-10-18): never dispatch a paid OpenCode model** — the account has no funds ("Insufficient account funds"). Key renewed 2026-10-18; if it expires again, an isolated `$env:XDG_DATA_HOME="$env:LOCALAPPDATA\opencode_free_anon"` runs the free models anonymously. "Upstream request failed: Endpoint is unavailable" is a provider outage (GLM-5.3-Flash, 2026-10-18 midday): switch to the other free model, do not retry in a loop. Measured: plain reply 23-50 s, write two files + run pytest ~21 s. `opencode models opencode | Select-String free` lists the current free set (also LongCat 2.5, MiMo-V2.6-Flash, Nemotron 3 Ultra / 3.5 Super VL / 3.5 Lightning). **First real slice (v1.6, 2026-10-18, rebusz/Tsignal#2399, R1 tests-only):** DeepSeek V4.1 Flash Free, run under the branch guard, read the spec, read only the files it needed (4 bounded reads of a 1.8k-line module), wrote ONE new test file, ran the listed pytest targets and reported the exit code honestly, in ~2 min. There were no stray writes in the live checkout, and it did not touch the spec. Quality: correct call-site test driving the real `main()`. It stubbed minimally but missed one process-global side effect (an `os.environ` write before the stop point); the cross-family review caught it, and the fix was `monkeypatch.setenv`. It left one unused import. Lessons: (1) give it an exact file list plus pytest targets and it stays in scope; (2) the supervisor still verifies the diff, reruns pytest in randomized order and does the git steps; (3) cross-family review is still required, because its blind spot is global-state leakage, not logic. In the same session, GLM-5.3-Flash Free answered `Endpoint is unavailable` on the first probe, so DeepSeek is the primary free writer and GLM is opportunistic. Use: R0/R1 tests and tooling slices, never the order path.
- **[BANNED 2026-10-18 - DO NOT EXECUTE]** Codex: `codex exec -m gpt-6-luna -C <worktree> --sandbox workspace-write -o out.md - < task.md` (its sandbox cannot write `.git`; the supervisor does git).
- Guard every launch: `cd <worktree> && [ "$(git rev-parse --abbrev-ref HEAD)" = "<branch>" ] && <launch>`; never `git add -A`.

## 6. Changelog

- v2.4 (2026-12-09, operator): Gemini models Argon and Flash no longer exist in Antigravity (`agy`) or the Gemini web picker. The Gemini family is **Hydrogen** (picker "Pomoc na co dzień / 4 Hydrogen") and **Neon** (picker "Pogłębiona analiza / 4 Neon") only. Gemini CDP = Gemini 4 Neon (router lane id `argon_cdp`, kept for compatibility) for reviews, grills, diagnose and top decisions, plus Gemini 4 Hydrogen (`hydrogen_cdp`) on demand; AGY default `gemini-4-hydrogen-high`, `gemini-4-neon-high` for harder slices, Orchestrator/Carbon entries unchanged. Router lanes `agy_flash_high`, `agy_argon_high`, `agy_argon_consult` removed (rebusz/apps-shared#266). AGY stays operator-only.
- v2.3 (2026-12-04, operator: "Od nowa, dlaczego marnujesz czas czekając na mnie gdy śpię"): a `review` that ends SUBMIT_UNCONFIRMED is no longer held for the operator; it is abandoned and one fresh review of the same head goes to the next other-family review lane at once. Impl/plan/diagnose custody is unchanged. Trigger: Tsignal #3121, #3124 and #3125 sat a whole night on kept Gemini pages nobody could read.
- v2.2 (2026-11-23, operator): z.ai GLM CLI lanes (`glm_zai`, `glm_zai_review`, dispatch `glm`) switched from GLM 5.3 to **GLM 5.4** (`glm-5.4[1m]`, listed by z.ai `/v1/models` 2026-11-23). Fast/haiku pin stays `glm-5.3-flash[1m]` (no 5.4 Flash). Perplexity's "GLM 5.3 Thinking" picker entry and OpenCode `glm-5.3-flash-free` are separate sources and unchanged.
- v2.1 (2026-11-16, operator): `coderpxA` may author plans **only** via Carbon on AGY (`agy_orchestrator_carbon_plan` / `agy_carbon_plan`, `--caller coderpxA`), with non-Gemini `grill`/`review` (`--author-family gemini`); consultation uses `agy_opus55_consult` (Claude Opus 5.5 / Fable) or read-only `codex_astra_high` (`-s read-only`) via `diagnose`/`grill`; AGY defaults to `Gemini 4 Hydrogen` (`gemini-4-hydrogen-high`) ahead of Flash/GLM/Cursor, with `Orchestrator (Carbon)` (`gemini-pro-orchestrator`) for orchestration and `Argon` (`agy_argon_high`/`agy_argon_consult`)/`Flash` on demand; Gemini CDP runs on Pro accounts only (`dszuber` Ultra account remains strictly excluded due to ban risk) and provides `argon_cdp` and non-plan `hydrogen_cdp` (no `carbon_cdp`; `WatchF` fails closed with `model_not_entitled` on upsell items); read-only `agy` examples use `--mode plan --sandbox`; AGY Sonnet (~5-minute quota limit) is avoided in favor of `perplexity_sonnet` (`Claude Sonnet 5.5`).
- v2.0 (2026-10-19, operator): quota facts - Codex off entirely (Luna exception suspended) until 10-24 14:41; ChatGPT Work shares the Codex pool, Chat is separate; GLM out until 10-25; Cursor monthly spent; writers DeepSeek free / Sonnet / Haiku subagents; reviews Argon / Perplexity; sub-sessions on Sonnet/Haiku.
- v1.9 (2026-10-18, operator): narrow writer exception - Codex gpt-6-luna as WRITER only and Haiku subagents for well-specified R0/R1 slices when other writers are out/saturated; all other Codex/ChatGPT-code bans stand. CDP lane lock wired into the invocation cheat-sheet. Afternoon correction (operator in chat): the Codex ban never covered the ChatGPT CDP / Astra lane; that ban note is withdrawn. agy (Antigravity, vavopuzzles account): Gemini models 100% for the 5h window, 23% weekly; Claude/GPT models in agy hit their 5h limit and refresh in about 4h; the classifier denies --dangerously-skip-permissions, so run agy read-only with --mode plan. Cursor hit its MONTHLY limit: send it no work.
- v1.8 (2026-10-18): GLM fast model is `--model haiku` (flash name silently falls back to the full model); GLM 5-hour limit hit twice the same day - dispatch only after the reset time in the 429.
- v1.7 (2026-10-18, operator): z.ai GLM used sparingly - glm-5.3-flash or lower effort for easy tasks, full glm-5.3 only for hard work. Same day: Codex CLI/app banned (weekly quota burned in hours, repeatedly); the ChatGPT CDP lane has its own limit and was never banned.
- v1.6 (2026-10-18): first real OpenCode free-lane slice measured (DeepSeek V4.1 Flash Free, rebusz/Tsignal#2399): in scope, honest pytest, ~2 min; review caught an env leak; GLM-5.3-Flash Free unavailable at probe; DeepSeek = primary free writer for R0/R1 tests/tooling.
- v1.5 (2026-10-18, operator): OpenCode Zen free lane added — DeepSeek V4.1 Flash and GLM-5.3-Flash as local writers (code, tests, fixes) and R0/R1 second opinions; anonymous invocation because the stored OpenCode key expired. Same day: key renewed, plain invocation, free models only (no paid OpenCode models).
- v1.4 (2026-10-16 evening, operator): Antigravity accounts rotate AUTOMATICALLY on a pre-model `RESOURCE_EXHAUSTED ... Resets in X` (no lane shrinking; quota must not sit idle) - only pre-model 429s move to the next account, SUBMIT_UNCONFIRMED is never retried; design in progress (`agy-rotate`). z.ai has two quotas: the GLM CLI coding plan and the separate ZCode MCP quota (vision / webReader / image_search plugin tools) - route research reading and screenshot analysis there via the GLM lane once wired. Trading-logic parameters are never proposed from anecdote; they go to TsignalLAB / Edge150 / Argon research.
- v1.3 (2026-10-16): model map by task and R-class, session model guard (Fable banned again), R3 plan brainstorm, grill coverage of other families, sub-supervisor rule, custody of handed-over lanes.
- v1.2 2026-10-16: supervisor may restart apps via the EcosystemControl CLI (operator GO); fleet comes up with WatchF.
- v1.1 2026-10-16: agy headless implementation recipe (globalPermissionGrants), z.ai reset times are UTC.
- v1 2026-10-16: initial, from the operator directive after the roster
  confusion (z.ai GLM CLI and Perplexity's GLM entry are two sources).
