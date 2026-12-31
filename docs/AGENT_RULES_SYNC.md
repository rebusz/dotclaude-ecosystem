# Agent Rules Sync

The Git-tracked `agent-rules/` directory is the source of managed instruction
blocks. Use the reviewed repository copy of `scripts/sync_agent_rules.py`.
An older file in a per-user scripts directory can miss the Git source gate,
backup validation or batch recovery. Verify the checkout and the script before use.


## Layout

- `agent-rules/core.md` - shared operating rules.
- `agent-rules/overlays/claude-global.md` - Claude-only global overlay.
- `agent-rules/overlays/codex-global.md` - Codex-only global overlay.
- `agent-rules/repos/<repo-slug>/shared.md` - repo-local shared rules.
- `agent-rules/repos/<repo-slug>/claude.md` - repo Claude overlay.
- `agent-rules/repos/<repo-slug>/codex.md` - repo Codex overlay.

## Inspect a proposed change

From the reviewed checkout, select the exact targets. A repository selector
also includes the four global files unless narrowed with repeated `--target`.
Use `--init-managed-blocks` only to insert a missing block intentionally.
The examples below scope the operation to two local project files.

```powershell
$targets = @('--repo', 'D:/APPS/Tsignal 5.0', '--target', 'tsignal-5.0-claude', '--target', 'tsignal-5.0-codex')
python -I -B scripts/sync_agent_rules.py --check @targets
python -I -B scripts/sync_agent_rules.py --diff @targets
python -I -B scripts/sync_agent_rules.py --candidate-manifest @targets
```

The sync tool edits only this versioned block:

```markdown
<!-- BEGIN AGENT-RULES:shared:v1 -->
...
<!-- END AGENT-RULES:shared:v1 -->
```

The ordinary check reports managed drift and `full=unverified`. Compare **all**
rendered text, including local additions, with the owner's approved sources,
the current PR head and applicable protections. The candidate manifest prints
the hashes of proposed complete files, including manual text and line endings.
It has no authority. Store independently reviewed hashes as a trusted UTF-8
JSON file. Never regenerate that reference automatically from the file under test.
Use a separate manifest for each exact target set. Keep it outside the target set.

```powershell
python -I -B scripts/sync_agent_rules.py --check --expect-manifest reviewed.json @targets
# Only when installation is in scope and the exact proposed results were reviewed
python -I -B scripts/sync_agent_rules.py --write --expect-manifest reviewed.json @targets
python -I -B scripts/sync_agent_rules.py --check --expect-manifest reviewed.json @targets
```

Code 0 means the requested operation succeeded within the reported scope.
Code 2 reports drift or a divergent current file in backup verification. Code 1
reports a validation or I/O failure. Keep old and new evidence. A hash match
cannot verify client loading, review independence, ownership or CI.

## Recovery

Before replacing a file the CLI checks committed sources in the canonical Git
worktree family, renders the entire selection, validates all markers and limits,
locks targets in a stable order and verifies a private batch of raw preimages.
The backup folder under the system temporary directory contains one manifest
and one uniquely named file per changed path. The manifest records existence
separately from an empty file, POSIX mode, path and both SHA-256 digests.
Keep it private. Temporary storage may expire. Retain the evidence separately
if recovery must survive cleanup.

Each replacement is atomic. A caught failure triggers reverse recovery while
the locks are held. The writer checks identity, time, bytes and lock ownership.
It reports incomplete recovery when it detects another edit, a missing lock
or an invalid backup. It cannot enforce cooperation from external editors in
the final interval between checking a path and replacing it. Quiesce other
writers before installation. There is no cross-file crash transaction. File
contents and ordinary modes are covered. ACLs, alternate streams and other
filesystem metadata need their own protection.

After interruption, keep the locks and identify the owner. Read the evidence
using the same allowed target selection and the batch folder from the output.

```powershell
python -I -B scripts/sync_agent_rules.py --verify-backup $batchFolder @targets
```

The check compares each backup to its recorded original and classifies current
content as `original`, `generated` or `diverged`. It never takes write paths
from a manifest. A digest provides consistency only. Verify provenance and
ownership separately. For interrupted operations, rehearse restoration on
copies first. Preserve diverged or disputed paths for their owner. After an
authorized manual recovery, verify the original bytes or original absence,
then repeat the managed and full-file checks. Never remove an active lock.
