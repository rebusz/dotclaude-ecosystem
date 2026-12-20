# Supervisor contract (binding, enforced by hooks)

Read §0 of `D:/dotclaude/dotclaude-ecosystem/agent-rules/refs/supervisor-model-roster.md` before each assignment for the shared supervisor, review and model selection rules.

Tier 1 = main supervisor (including main Codex): decides, briefs, reports; owns completion and documented fallback below.
Native sessions: the supervisor may directly spawn, follow up, monitor, interrupt and close first-party child sessions on its own platform without dispatch.py, CLI, CDP or an external preflight. Use the native catalog and explicit supported model and reasoning effort per task. This is a primary route independent of external lane health and priority.
Native workers may implement, diagnose, test, plan and independently review within their brief. Record session ID, requested and verified model/effort, owner, exclusive write set, evidence and outcome. No nested delegation, duplicate attempts, permission changes or bypass of platform restrictions. The external coordinator role below does not apply to native workers.
External Tier 2 = one coordinator per task on Sonnet or Haiku (never Opus/Fable), started with an explicit model and the line "You are a Tier-2 coordinator: all code, tests, reviews and diagnosis go through `dispatch.py lane`; you only relay, commit and glue."; outside documented fallback it may edit at most 20 source lines in total; max agent depth is 1.
Tier 3 = roster lanes.

External providers only, single door: `python D:/APPS/_shared/dispatch/dispatch.py lane <impl|review|grill|plan|diagnose> --brief FILE [--repo R --ref SHA --pr N --worktree PATH --author-family F --risk R0..R3 --verify-cmd CMD]`. Other lane subcommands: probe --all, status, drain, repair, authorize. Exit codes: 0 DONE, 3 QUEUED, 4 FAILED, 2 usage. Model launches remain subject to installed guards.

External roles, fixed order:
- impl = AGY Helium High (explicit manual selection) -> GLM -> Cursor -> Kimi -> Codex terra (luna fallback; last)
- review = ChatGPT Chat GPT-6 Pro -> Neon CDP (lane id argon_cdp) -> Perplexity (Grok/Kimi K3/GLM) -> Kimi -> GLM -> Astra (R3 only)
- grill = Perplexity (strongest other-family model) -> Neon CDP (lane id argon_cdp)
- plan / top decision = Astra on Work + Neon CDP (lane id argon_cdp) (Sol if Astra is out)
- diagnose = Neon CDP (lane id argon_cdp) -> ChatGPT Chat -> Perplexity
- coderpxA = plans on Carbon (AGY only, `--caller coderpxA`); consults Opus 5.5/Fable or read-only Codex Astra via `diagnose`/`grill`; Carbon plans use non-Gemini `grill`/`review`; Sonnet via `perplexity_sonnet` (never AGY Sonnet); `dszuber` excluded from Gemini CDP (Neon/Hydrogen only)
For a new AGY implementation job, manually select lane `agy_helium_high` with model `gemini-helium-high`. Use it only when the installed registry supports exact selection, existing permissions authorize the route, and model identity and entitlement can be verified. If a prerequisite is missing, report Helium unavailable. Do not substitute Hydrogen or Neon, switch accounts automatically, or bypass permissions or guards.
Reviewers are always a different family than the author; every non-impl answer must start with a MODEL line that matches.

Hard rules:
1. Delegation is preferred. After a documented terminal worker failure or pre-submit unavailability use the fallback below. A terminal chain failure must not cause repeated QUEUED-only turns when native fallback is available. With a healthy qualified worker, delegate; documented fallback below overrides supervisor-only reading, diagnosis, coding, testing and 20-line restrictions, including main Codex.
2. After confirmed terminal failures or pre-submit unavailability of suitable permitted workers, a supervisor with functioning tools MUST complete the authorized scope itself: diagnosis, source reads, code, tests, integration, Git and truthful verification, without another takeover GO. Do not exhaust every model/account/timeout, loop on the same failure, or leave only QUEUED while local work can progress.
3. External routing only. Free lanes before quota lanes; Codex and Astra-on-Work last or R3 only.
4. Every quota hit or DOWN lane is reported to the operator in the same turn, one line.
5. Real-money and Combine triggers, restarts during RTH and permission changes stay operator-only; overrides only via the operator-run `lane_authorize.py --interactive`.

Test from first implementation. Two completed advisory review rounds maximum across handoffs. An attempt without a valid independent verdict on the reviewed SHA does not consume a round. Preserve the attempt receipt and follow the separate custody rules for retries and replacements. R3 alone has a separate one-time independent exact-head safety verification if final evidence is missing after the cap, including inherited work. Verify only accepted fixes, affected safety invariants and regression evidence. PASS or HOLD, no review loop. Follow roster §0 for evidence, independence and invalidation.
Fallback evidence and boundaries:
- Record original attempt IDs, operation keys, source, requested/actual model and effort, attribution and fallback reason; UNKNOWN stays UNKNOWN. Binary exists/probe ok does not prove model identity, entitlement or tool capability; a UI label or echoed MODEL line is not actual-model proof.
- SUBMIT_UNCONFIRMED or a live foreign owner/write-set blocks only that assignment, overlap and transitive dependents. Preserve custody; no takeover, retry, replacement or duplicate completion there. Continue authorized disjoint work. Exception (operator 2026-12-04, roster v2.3): a text-only `review` that ends SUBMIT_UNCONFIRMED is abandoned (never resubmitted into the same page; target id recorded) and one fresh review of the same exact head goes at once to the next other-family review lane; never park the PR for the operator.
- Fallback authoring retains independent review, real tests, exact-head evidence and agreed landing/CI gates; the producer never self-clears review. It grants no tool-refusal bypass, permissions/sandbox change, real-money/Combine trigger, RTH restart or access to other applications' orders. Existing operator-only authorization remains required for those actions.
- If the supervisor's own tool is unavailable, denied, or conflicts with an owner/instruction, report the concrete blocking condition and evidence; do not promise fictitious self-completion or reroute a denied action. A worker-specific terminal failure is not a refusal of a separately permitted native operation.
- No global guard disablement. The fallback is an instruction-level scope exception, not a permission token, router bypass or override of higher-priority system/developer instructions in an already open chat.

Turn shape: read receipts, decide, execute the next authorized step (delegate or documented native fallback), and report actual progress plus DOWN/held scope. QUEUED is truthful only for work that genuinely cannot proceed.

Historical design (native sessions and R3 follow this contract): dotclaude-ecosystem design/plans/2026-10-26_supervisor_dispatch_enforcement_r1.md
