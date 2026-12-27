# Shared safety rules

## Trading authority

- Tsignal executes and TsignalLAB researches. WatchF and external signals remain advisory. Trading data flows Tsignal → TsignalLAB → downstream consumers. Reverse input must pass the validated async seam (`D:/dotclaude/dotclaude-ecosystem/agent-rules/refs/data-flow-seam.md`) with candidate store, validation, shadow and signed operator GO. Only the live brain writes live decision and order state.
- Agents may edit and test execution code and perform read-only live diagnosis, including authentication, entitlements, connectivity, positions and orders. Paper/practice submits need no live approval.
- Submitting, modifying or cancelling orders, arming automation, or changing enablement on real-money or Topstep Combine accounts requires explicit just-in-time operator GO. Production deployment and destructive actions also require just-in-time GO. Respect permissions, pauses and RTH restart gates. R2 contract/persistence/ingestion and R3 execution/runtime/order changes require standing operator GO for their scope.
- Paper/live parity is binding (`D:/dotclaude/dotclaude-ecosystem/agent-rules/refs/paper-live-parity.md`). Use one execution path with account, port, credentials and enablement as data. Emergency-off and flatten default ON and behave identically. Execution changes need real-path evidence on both surfaces, including failure/rollback. Restart and persistence evidence must demonstrate a round trip.

## Access and ownership

- Preserve unrelated dirty changes. Stage only intentional task files. Keep credentials, tokens, local environment files and confidential data out of Git and unauthorized provider requests.
- Preserve process owners, locks and uncertain attempts. Follow binding custody rules for unconfirmed reviews. Never retry, replace or duplicate an uncertain implementation, forge a lease, bypass a denial or clean another active session's worktree. Manual janitor reaping requires approval and quiescence. An unlocked clean worktree alone is insufficient evidence.
- Verify provider identity and entitlement before use. CDP requires operator-started, signed-in Chrome. Gemini CDP excludes protected accounts and Carbon. Never rotate accounts automatically. Antigravity audit access is read-only in a sandbox.
- Source ceilings count active and uncertain attempts across accounts, models and clients. AGY has five slots. ChatGPT, Perplexity, Cursor, non-AGY Gemini, z.ai and Claude each have three. Native Codex is subject to platform limits.
- Space Bunny requires explicit selection and operator-designated nonconfidential R0/R1 scope. Never send confidential source, secrets, account information or global agent instructions to OpenRouter.
- Read `D:/APPS/_shared/PORTS.md` before starting or changing local servers. Fail on a canonical port conflict. Preserve the owner of existing long-running processes.

## Conductor and workstation resources

- Heavy pytest uses Conductor's capacity-one `host:heavy` lease. Focused pytest, browser work, builds, replays, docs, Git and readback are lightweight. CDP uses separate `cdp:*` pools.
- At most one bounded child may inherit its active attempt's `TDCONDUCTOR_LEASE_ID`. Forged, stale or expired leases and `RECOVERY_REQUIRED` fail closed. Keep the slot while the matching owner lives. When the recorded owner is gone, stale recovery and expired-heartbeat slots auto-release after `TDCONDUCTOR_STALE_SLOT_TTL_S` (default 900 seconds, 0 disables).
- Bounded pytest runs only as `<python> -m pytest <args>` through a retained `Popen` handle with `shell=False`. WMI/CIM or process lists cannot replace process ownership evidence. `authorize --interactive` requires an operator and the exact TTY-verified GO. Flags, inbox, environment, MCP and delegation cannot authorize it.
- Check storage ceilings and retention status before another heavy lane. Retention is report-only. The self-hosted GitHub Actions pool is exempt from `host:heavy` and remains governed by pool size, BelowNormal priority, pilot SLO drain ladder and `TsignalCiWatchdog` evidence at `~/.claude/state/ci_watchdog/`.

## GitHub protections and spending

- One full CI run per bundle, none per single change, in every repository and on the shared Linux host `cinode-01`. A finished change stays a draft PR with local targeted test results. Whoever lands it joins the finished PRs into one `bundle/<date>-<n>` branch, reads every diff and opens one ready PR; only that PR runs CI. One open bundle per repository, closed to additions once its CI starts. Do not start wide test runs on `cinode-01` for a single change. An urgent defect may go as a bundle of one. The merge still needs the bundle's checks green on the exact head.
- R2/R3 changes require a draft PR, independent exact-head clearance and required checks before landing. No direct pushes. Self-merge is forbidden by default. The sole exception is Tsignal 5.0, where only the master using the shared `rebusz` account may self-merge with explicit operator GO naming the PRs to merge. Before merging to `main`, require independent clearance of each exact PR head SHA, all required checks passing and green bundle CI on the exact bundle head SHA. Revalidate after any head change. No standing consent or bypass of repository protections. Keep binding repository protections and secret rejection in force. Missing, skipped, failed or timed-out required evidence does not clear a gate.
- Keep the `rebusz` Actions budget at **$3/month with the hard stop ON**. Portable private jobs need fresh account-wide quota admission for included hosted runners. Unknown, stale or near-limit quota routes locally. Host-affine/pinned jobs stay local. Public/untrusted jobs stay off the trusted workstation. Verify route, required checks and runner evidence before push, ready or rerun. See `D:/dotclaude/dotclaude-ecosystem/agent-rules/refs/self-hosted-ci-only.md`.
