---
name: coderpxC
description: Coordinate explicitly requested CoderPX work in Claude Code, verify evidence and preserve independent review. Use for /coderpxC or /coderpx.

argument-hint: "[plan|implement|review|grill] <target> [--model \"<fragment>\"] [--lane gpt|ppl|glm|local]"
---

# `/coderpxC` — you plan, they build, you verify

Use this workflow only when selected. Follow current task permissions,
repository rules and `D:/dotclaude/dotclaude-ecosystem/agent-rules/core.md`.
Choose authorized capabilities for this task. No fixed provider order or
automatic delegation. Preserve manual-only routes, pauses, active owners,
shared source limits and uncertain attempts. Verify identity, entitlement,
capacity and actual model before use. Report quota hits to the operator.
CDP requires operator-started, signed-in Chrome. Gemini CDP excludes the
protected operator account and Carbon. Never rotate accounts automatically.
Never send confidential sources, secrets, account data or global instructions
to OpenRouter. No automatic retries or replacement of uncertain submissions.

Use `D:/APPS/_shared/coderpx/DISPATCHERS.md` for adapter syntax, stamp v2,
receipts and ledger formats only. Preserve the authorized scope and existing
review contract. Never grade your own work. Read the full diff before landing.
Prefer connector access over pasting source when authorized.

## Step 1 — infer the kind, do not ask

| Kind | You want | Returns | Default owner |
|---|---|---|---|
| `plan` | design or implementation plan | text | **you** (delegate only the grill) |
| `implement` | complete file(s), or a patch above the size gate | file/patch between sentinels, or a draft PR | authorized producer |
| `review` | ship-blocking findings on a diff, branch or PR | text | independent reviewer |
| `grill` | adversarial hunt for unstated assumptions | text | independent reviewer |

A diff or PR pasted means `review`. A plan pasted with "is this right" means
`review` or `grill`. A change described means `implement`. If genuinely
ambiguous, state the kind you chose in one line and proceed — a clarifying
question costs a bounded invocation.

## Step 2 — choose a qualified route

Use the operator's selected workflow and verify actual access. Respect
source ceilings across clients. Never fill slots just because they are free.
Record the owner and evidence for every assignment. Keep Qwen night-only.
Set Claude subagent models explicitly. Haiku cannot write or review code.
Retain dispatcher C in the ledger. Only the authorized owner defines scope.

## Step 3 — verify identity before submission

Use the supported selector and verify model and effort through the adapter.
If a route is disabled, do not probe or use it. Candidate instructions below
grant no permission to enable or use a paused route.

## Candidate Vertex dispatch

Vertex is a candidate, explicitly selected response-only producer and
independent reviewer with no local access; it is active only after an
installed ordinary-router receipt identifies the served Vertex lane,
`modelVersion`, and a successful result for the requested role.

- **Task stamp**: For code use the ordinary CoderPX task stamp `lane: vertex_gemini`,
  `mode: file` or `mode: patch`, and allow an optional model selector from the
  installed route's allowlist, verified against returned `modelVersion`.
  Supervised work goes through `dispatch.py lane` with a supported role.
  There is no automatic reorder of the outward chain.
- **Review selector**: Use candidate review selector `review: vertex_gemini` if
  qualified against a producer of another family. Strict family independence
  applies: no Gemini family reviewer for a Gemini producer even if different
  transport; Vertex may review a verified independent non-Gemini producer.
- **Local execution under C**: Vertex has no local access. The C assignment
  selects a qualified local executor. That executor verifies the base,
  applies the returned file or patch in its
  owned worktree, runs the component suite, then routes the exact applied head
  to an independent other-family reviewer.
- **Packet and stream handling**: Use normal scan on the rendered outbound
  packet and attachments and reject unsafe packets before sending. If SSE stops
  after a possible submit without confirmed completion, keep the original attempt
  and reservation as `SUBMIT_UNCONFIRMED`. Do not retry or replace it. Exclude
  Google AI Studio from the Vertex fallback chain.
- **Receipt readback**: Verify returned `modelVersion` vs request, effort only
  from a provider response that explicitly reports it. A copy of the request
  in `verified_effort` is unverified. Omit `effort` from the slice stamp until
  the installed stamp parser supports it. Actual cost requires billing readback.

## Step 4 — write the packet

Fill `D:/APPS/_shared/coderpx/PACKET_TEMPLATE.md`, every section, UTF-8. The
model receives **only this paste**: no repo by default, no chat history, no
idea what CoderPX is.

Three rules that have each cost a real submit:

- **Orient it in the first 200 words** (section 0): which repo, that "CoderPX"
  is a workflow and *not* a repository to search for, and what kind this is.
- **State the git topology explicitly** for `implement`. For `plan` / `review`
  write "none — text-only, no branch, no commit, no PR" rather than deleting
  the line.
- **Forbid tool use in the reply.** The transport's stability detector counts a
  pause for a tool call as end-of-answer: it saves the preamble while the
  manifest still says SUCCESS. The cure is a packet that bans tools, not a
  longer timeout. Tell: `wc -c` on the result against what was asked for.

Run the template's secret-hygiene checklist and fail closed. `dispatch.py`
scans outbound packets as well, but the checklist is yours and comes first.

## Step 5 — submit once, and let the manifest decide

Invocation lines for each driver are in `DISPATCHERS.md`. A response is usable
**only** when the sibling manifest says SUCCESS and `verified_model` proves who
answered. A reply file can exist while the manifest says `SUBMIT_UNCONFIRMED`;
that reply is not an answer, and it is terminal — a second attempt is a new,
deliberate invocation, never an automatic retry.

## Step 6 — verify before you believe it

Outward output is advisory until you check it against the repo.

- `implement`: apply it, run the project's test command, read the actual
  `git diff`. Never accept a narrative that says a change was made.
- `review` / `plan` / `grill`: verify each concrete claim. A model reasoning
  from a pasted excerpt will confidently report gaps in content it was never
  shown — reject those with evidence instead of fixing imaginary problems.

## Step 7 — landing

Follow the current repository rules and the GitHub protections in
`D:/dotclaude/dotclaude-ecosystem/agent-rules/core.md`. Keep changes in draft
PRs with targeted results. Only a ready bundle runs full CI. No direct push
for R2/R3. External workers never merge or mark PRs ready.
Operator GO for the merge or production release covers self-merge of that
scope without a separate confirmation. Before merging to `main`, require
exact-head review clearance of each PR head SHA, all required checks passing
and green bundle CI on the exact bundle head SHA. This includes R0/R1.
Same-family model review is permitted.
Revalidate changed heads. No standing consent, self-review or bypass.
Verify the merged tree and fast-forward the operator checkout when authorized.

## Red lines

- Two outbound rounds per slice, counted in the parent receipt. There is no
  third round.
- External models never merge, never mark a PR ready, never arm a runtime.
- No automatic retry, ever. Submit uncertainty is terminal.
- One bounded CDP owner: never start a second profile, port, browser stack or
  background loop. Reuse the WatchF-owned lifecycle.
- Relay output is advisory until it passes the normal R-class gates.
- Connector exposure is a per-repo operator decision.

## Status board — periodic operator table (binding, operator 2026-10-23)

While supervising lanes or a trading session, publish a status board about
every 15 minutes (in Claude Desktop: one in-session `CronCreate` job on
off-minutes, e.g. `7,22,37,52 * * * *`), and at once whenever something new
needs the operator. If nothing changed since the last board, say so in one
line ("bez zmian od HH:MM") instead of re-rendering it — every board costs
coordination tokens. Polish, Edmonton time first, ET in brackets.

Build it from fresh, cheap, deterministic reads, never from memory; anything
not read this cycle is `UNKNOWN`, never a guess:

- Trading truth: broker readback (`scripts/projectx_position_readback.py`;
  IBKR read-only on the PAPER port only unless the operator says otherwise),
  bot health `:6101/health`, checkout SHA vs `origin/main`, bot start time,
  last `OPTIONS_STARTUP_SAFETY`, entry holds, halts/containment, log-sentinel
  CRITICAL groups since the last board, loop lag.
- Work: `gh pr list`/`gh pr checks` per touched repo (Tsignal, TSU, WatchF,
  apps-shared, dotclaude), linked sessions (`list_sessions {"linked": true}`),
  background tasks and their owners, CI runner status.
- Capacity: `conductorctl.py resource-live --all --json` (slots per pool),
  Claude limits via `get_usage`, other sources from the last 429/quota receipt
  with its reset time (GLM z.ai, Codex, AGY accounts), CDP lane health
  (logged-out / timeout / ok).

Fixed layout, at most ~40 lines:

1. **Header** — Edmonton/ET time, session phase and time to close, checkout
   SHA, bot uptime, merged-but-not-deployed commits.
2. **Trading** — per account: positions, working orders, protection (stop/TP
   at broker vs software), armed/disarmed, engine modes, today's realized P&L
   per lane (`UNKNOWN` if no source), blocks and their cause, urgent items.
3. **Work** — one row per item: repo | PR/plan/task | owner (session/model) |
   state (`ACTIVE`, `WAITING_REVIEW`, `WAITING_CI`, `WAITING_OPERATOR`,
   `BLOCKED`, `DONE`) | next step.
4. **Capacity** — source | model/effort | slots used/total | quota left and
   reset | lane health.
5. **Decisions** — numbered; each with the exact text the operator can paste
   to approve (e.g. the `GO R3 ...` token).

Make decisions clickable with the app's own controls: the single most urgent
decision is the next-step box question with answer buttons (`wrap_up`), and
every startable lane or follow-up task is a New-task card
(`start_session` own_initiative). Operator-typed confirmation tokens
(R3 releases, real-money/Combine triggers) stay typed — never turn them into a
one-click button. A future local dashboard reads the same snapshot; until it
exists, the chat board is the source of truth.

## Closing — ownership ledger (mandatory)

Every response that used this skill ends with the ledger table from
`DISPATCHERS.md` §5. Generate it with `dispatch.py ledger <task>` rather than
typing it; `verified_model` comes from the manifest, never from what you asked
for. No table, no claim.

## Related

- `D:/APPS/_shared/coderpx/DISPATCHERS.md` — the shared dispatcher contract
- `D:/APPS/_shared/coderpx/README.md` — the ppl transport protocol
- `D:/APPS/_shared/coderpx/PACKET_TEMPLATE.md` — the packet contract
- `/fwf`, `/fwp` — the plan lifecycles; they own their own review stage
