# TSU safety rules

- TSU owns execution for configured markets. WatchF, TsignalLAB and Obsidian Flow have advisory authority only. They cannot write live decision or order state directly.
- Practice and live share guards, presets, sizing, lifecycle, custody and execution policy. The allowed difference is broker routing/account identity (IBKR login and port, or selected ProjectX/Topstep account). Any other divergence requires explicit operator approval, tests, rationale and rollback. Shared live trigger, emergency-off and flatten gates apply.
- Keep tick callbacks and the event loop free of disk and blocking I/O. SQLite WAL is the write master, with a single journal writer and atomic write-temp-rename. Cloud and network storage stay off the live path. Bridge events require idempotency key, schema version, timestamp and provenance.
- PySide6/Qt and dynamic imports (`importlib`, `__import__`) are prohibited in TSU. Timing constants live in the manifest.
