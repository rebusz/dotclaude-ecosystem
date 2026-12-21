# Repository safety rules

- Do not let local servers select another app's port. If the canonical port is occupied, report the owner and stop the launch. Starting, stopping, killing or restarting a long-running app or device requires task scope or explicit operator authorization.
- Preserve unrelated work. Keep secrets, local environment files, logs, fixture dumps, generated caches, large media and machine-local tool state out of Git.
- Live-money triggers, production deployments, paid API fallbacks, destructive data changes, hardware/device control and external writes require explicit approval. LLM outputs are advisory unless an approved repo contract grants a validated, reversible write/action path.
