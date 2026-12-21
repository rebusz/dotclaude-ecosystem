# Token Budget Protocol

The shared [Context Discipline rules](../core.md#context-discipline) apply across all projects and runtimes. Use this procedure when scoping a broad investigation, delegating work or resuming from a handoff.

## Reads and evidence

- Read root agent files, relevant plan context and required safety contracts before narrowing the rest. For runtime or server work, follow repo rules and the shared `D:/APPS/_shared/PORTS.md` requirement. Inspect the live path when the task or paper/live parity calls for it. Keep active entries in hot indexes such as `MEMORY.md` and `AGENTS.md`, archive completed entries, and restore them if they reopen.
- For broad work, identify the evidence needed, likely expensive reads, stop condition and no-go boundaries. Use indexes, code-graph results and `rg` to find relevant symbols, then read the smallest useful line range. Expand when a contract, dependency, failure or validation warrants it. Use browser, connectors and other broad queries when they answer a specific question that the available evidence cannot. Do not prune connectors, skills, MCP servers or account-level surfaces without audit evidence and explicit GO. Record the owner, affected projects, rollback path, and whether the action is manual or account-level.
- Set `max_output_tokens: 1000` on routine tool calls when supported. Otherwise use the closest supported cap or ask the command for a compact readback. Raise the cap for required context or verification. For noisy output, retain the full raw evidence in the tool or a scoped artifact before clipping what enters the conversation. A summary must preserve the actual exit status, timeouts, skipped critical checks, stderr error groups, the first failing assertion or node, and the raw evidence location. Report a pass only when the intended target ran and returned zero.

## Waits, assignments and handoffs

- Prefer completion events or supported wait commands for jobs, CI and child sessions. When polling is needed, tie the next bounded check to expected progress or a deadline. Continue independent work while waiting. Recheck sooner when an error or new evidence requires action.
- Give each authorized assignment a narrow objective, scope, owned write set, dependencies, and definition of done with verification. Reuse scripts for deterministic searches, validation and status reads. Match native model and effort to the assignment using roster §0 and the current platform catalog. Use Codex Luna, Terra, Sol and Astra as defaults for routine, component, integration and hard or critical work respectively, where available. Follow explicit operator selections and record the reason for escalation to Astra. The current platform's supported choices govern Claude and other native sessions.
- At delivery milestones, research phase completion, pauses and compaction, update one existing handoff with the repo and cwd, branch and HEAD, owner and dirty-tree boundary, changed files, validation and artifact links, blockers, no-go boundaries and exact next action. Include scope, risk class, no-go boundaries and a repo refresh requirement in any next GO token. Keep the source artifacts and attempt receipts. Resume from the handoff and current repo truth, avoid copying transcript history, and close completed child sessions.

Token savings leave risk classes, repo boundaries, review, CI, attempt custody, permissions, deployment, live triggers and paper/live parity in force.

## Local Codex measurement

Run `python -I scripts/codex_token_report.py --start <installation-UTC-ISO> --directory <private-output-directory>` daily with the same start time. Keep the output outside Git. The report reads indexed local Codex counters and needs no model call. The paired scripts must stay together.

Check `report.md` and the coverage in `latest.json`. The initial partial week is provisional. Compare the first seven days in `week-1.json` with the preceding seven days and use the rolling comparison thereafter. Negative post-minus-baseline values indicate lower observed use. Check calls, uncached input and generated output per session and per call alongside task mix, regressions and verification results. Session counts include workers. These figures cannot establish causal savings, billing, quality or usage by other providers.
