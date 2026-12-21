# Tsignal runtime and local assets

- `data/`, `AI/` and `scratch/bench/models/` are NTFS junctions into `D:/APPS/Tsignal_ASSETS`, including the live SQLite database and large models. Never stage them.
- Preserve the pandas and dateutil imports before PySide6 in `tsignal_bot.py` to avoid the shiboken6 startup crash.
- The active bot runs from the main checkout. EcosystemControl normally owns the backend process.
