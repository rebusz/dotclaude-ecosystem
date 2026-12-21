# WatchF safety rules

- WatchF produces advisory candidates. It cannot submit broker orders or write live decision or order state. Swing/Long signals require operator approval. Scalp/intraday signals can auto-send via the advisory bridge envelope.
- Bridge events require `source`, `schema_version` and `timestamp_utc`. Files in `data/bridge/watchf/` use atomic write-temp-rename. Keep blocking I/O off scanner hot paths.
- AI services are limited to OpenRouter or approved browser/subscription runtimes. Direct Anthropic REST is prohibited. Keep Trading Edge session authentication shared with Tsignal. See `design/plans/2026-07-22_cdp_fleet_job_manager_r2.md` for CDP account and ownership safeguards.
- Canonical ports are React GUI `7175`, WebSocket `7176`, Basket callback `7177`, Tsignal target `6101` and Obsidian Gemma `5100`. Do not use legacy WatchF/Vite ports `5174`, `5178` or `5179`, or send bridge traffic to legacy `9001`.
