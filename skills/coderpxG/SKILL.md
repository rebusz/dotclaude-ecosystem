---
name: coderpxg
description: Coordinate explicitly requested CoderPX work, verify implementation and independent review evidence, and retain local custody.

---

# CoderPX G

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

Keep existing assignment contracts, receipts and original identities. Never impersonate another model.

## Idea to one full workflow

Accept an idea, task or exact plan path. Inspect intent files and the plan
index, reuse a relevant plan, or prepare the R1/R2/R3 plan with scope,
risk, acceptance and assignments. R0 needs a plan only when requested or
required by the repository. Never choose a plan merely because it is newest.

For R1/R2/R3 full-workflow requests, when /fwf is selected, pass the exact plan to
[the full workflow](../../commands/fwf.md); preserve /fwp when
selected. A plan-writing-only request stops after writing the plan; run only
reviews included in the request, without automatically launching the full
panel. R0 uses its repository publication path without requiring /fwf.
R2/R3 code still needs scoped standing GO. Already inside /fwf: resume that stage, never start a
second cycle. /fwa consumes the existing approved plan/assignments.
/model-team forwards its task, plan, authorization and stage once to this owner.

## Delegate code and review; retain local custody

Read the active D:/APPS/_shared/coderpx/DISPATCHERS.md and the provider's actual
adapter contract before dispatch. D:/APPS/_shared/coderpx/README.md describes
the Perplexity lane; it is not the ChatGPT driver specification. For those adapters use verified
chrome_ppl and chrome_gpt routes and existing stamps, limits and Conductor.
Do not use these design instructions as an invented driver interface.

If evaluating the optional GCP Vertex AI authoring route, see [vertex-ai.md](references/vertex-ai.md).

1. Prepare one self-contained packet per coherent slice: exact base HEAD,
   allowed paths, current relevant files/contracts, intended behavior, test
   commands and return format (complete files or an applicable patch). Use
   existing packet renderers and secret rejection. Browser models have no
   local filesystem access; missing context must come from Codex, not guesses.
2. Use an approved producer with suitable access. Preserve role constraints
   and verify actual model and effort. Never copy credentials or irrelevant
   history into a packet.

3. Codex retains the response and manifest, checks paths/base, applies the
   authorized result in its owned worktree and runs actual local validation.
   Return only relevant failures and changed context in a bounded delta round.
   Remote claims of test success do not prove local tests ran.
4. Send the actual resulting diff, exact HEAD, relevant contracts and local
   checks to an independent qualified reviewer. Verify identity.
   Changing providers alone cannot establish independence.

   Preserve the full workflow's configured required review panel, without
   duplicating a gate already satisfied for that exact head.
5. Codex applies justified fixes, validates, records authorship and completes
   authorized Git/PR/CI/merge steps. Escalate disputed findings with evidence.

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

## Token discipline and local workers

Use [workers.md](references/workers.md) for applicable worker safeguards.

Reuse task/attempt state and bounded packets; summarize tool output and retain
full artifacts on disk. Record actual dispatches and observable local usage;
do not promise savings or infer per-model costs from aggregate quota.

Do not automatically switch to coding after a dispatch failure. Preserve
the failed attempt and use only authorized alternatives after confirmed
terminal evidence. Never launch nested Codex CLI to fake independent review.

SUBMIT_UNCONFIRMED stops automatic retry and chain fallback. Reconcile a late
reply only with the same attempt, packet and verified identity through the
transport's documented process. Retain the uncertain event; reconciliation
never resets caps or grants a new submit. Missing proof stays UNVERIFIED or
NO_REVIEW; an unused lane is NOT USED.

Record plan author, remote code author, local applying runtime/model, material
local edits, tests and independent reviewer separately. Local application does
not transfer code authorship from the CDP producer to Astra or Luna.

## Review and Ownership Invariants

1. **CoderPX G does not replace configured panels.**
   - CoderPX G cannot replace the configured `/fwf` or `/fwp` panel.
   - Any workflow that requires `/fwf` or `/fwp` must still route through those panels as configured in the host agent.

2. **Independent model identities for implementation and review.**
   - Implementation and review assignments must resolve to distinct, independent model identities.
   - Changing provider alone is not independence.
   - Independence requires different model families or verified independent identities with non-overseeing roles.

3. **Ship-blocking repairs require re-review.**
   - Any ship-blocking repair creates a new exact HEAD that must pass through the required independent review gate again before landing.
   - `/model-team` forwards into the already-running workflow and cannot own landing, merge, or review closeout.
   - Only the designated review panel (e.g. `/fwf` or `/fwp`) may close the review gate.
