# Tsignal 5.0 safety rules

- Tsignal owns execution. WatchF, TsignalLAB, Obsidian Flow, Discord and OpusF cannot write live decisions or orders. Live decision changes require operator approval.
- The live trigger gate includes Questrade and Topstep Combine. Agent code access includes broker adapters, arming, flatten and reconciliation. Broker-side differences require a declared adapter seam and rationale. See the shared paper/live parity and R3 GitHub protections. Direct pushes to `main` are limited to R0 documentation and CI-ignored paths.
- The retired PySide shell in `tsignal/ui/main_window.py` must never be opened, tested, screenshotted or used as runtime evidence. Only an operator-authored retirement task may change its widget code. React GUI testing or changes require frontend work in scope. The backend starts with `python tsignal_bot.py --headless`.
- Canonical ports are React GUI `6175`, HTTP/API/webhooks `6101`, WebSocket `6102` and manual-levels webhook `6103`. Do not use legacy ports `5173`, `5174`, `5178`, `5179`, `9001` or `9002`. Vite must fail if `6175` is occupied.
- Keep blocking I/O out of tick callbacks and network work off the GUI thread. `shared_memory` requires profiler evidence. SQLite WAL is the write master. Cloud and network storage stay off the live path. Persist with atomic write-temp-rename. Bridge events require idempotency key, schema version, timestamp and provenance.
- Never commit live data, `.env`, credentials or tokens. See `design/plans/DELEGATED_R3_EXECUTION_PROTOCOL.md` for the protected execution surface.
