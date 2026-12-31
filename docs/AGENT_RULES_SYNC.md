# Agent Rules Sync

The Git-tracked `agent-rules/` directory is the source of managed instruction
blocks. Use the reviewed repository copy of `scripts/sync_agent_rules.py`.
An older file in a per-user scripts directory can miss the Git source gate,
operation records or recovery. Every run prints the path and SHA-256 of the
script that is executing on stderr (unless `--quiet`), and each operation record
stores both. Compare them with the reviewed commit before use.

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
Code 2 reports drift. Code 3 reports an inspected operation that is not a
confirmed deployment, or a recovery whose targets do not match the recorded
outcome. Code 1 reports a validation or I/O failure, a refused
write or a refused recovery. Keep old and new evidence. A hash match
cannot verify client loading, review independence, ownership or CI.

## Operation record

Before taking a lock or replacing a file, `--write` creates
`~/.claude/state/agent-rules-ops/<operation id>/` and prints its id:

- `operation.json`: every selected target (changed or not) with canonical path,
  existence, mode and SHA-256 before and after, plus the script path and hash,
  source commit and hashes, reviewed manifest hash, and owner.
- `NNNN.bak`: the original bytes. A missing file and an empty file both have an
  empty backup. `existed` tells them apart.
- `outcome-NNNN.json`: `committed`, `rolled_back` or `incomplete`, written last.
  No outcome means the process died or could not write one, for example on a
  full disk.
- `owner.lock`: held by the operating system while the owner process lives.

Records hold full copies of instruction files. Keep them private. They are not
deleted automatically.

Each replacement is atomic, but there is no cross-file transaction. A caught
failure rolls back in reverse order under the locks. The locks are released only
after an outcome is recorded. Process death, or a failure that also prevents
recording, leaves the locks and an unresolved record, and `--write` then refuses every selection that
shares a target with that operation.

## Inspect

```powershell
python -I -B scripts/sync_agent_rules.py --inspect-operation $id --json @targets
```

Inspection changes nothing. Use the same target selection as the write.

| State | Meaning |
|---|---|
| `all_original` / `all_generated` | Every target matches the recorded bytes before / after |
| `partial` | A mix of the two, or a file with two names |
| `diverged` | Someone changed a target after the operation |
| `undetermined` | A target is outside the selection, unreadable or has unexplained names, or the evidence is damaged |

Code 0 requires `all_generated`, a `committed` outcome and full coverage.
Everything else is code 3 with `"blocking": true`. Matching bytes without an
outcome do not confirm a deployment.

A target in state `linked` shares one file with its staging name because the
process died between creating the link and removing that name. The report gives
the file id, link count and the origin of each name. Only POSIX installs can
stop there. Windows installs a missing target with a rename.

## Recover

Rehearse on copies first. Agree a window in which nobody edits the targets.
The tool checks again right before each replacement, but it cannot stop an
external editor in the remaining instant.

```powershell
python -I -B scripts/sync_agent_rules.py --recover-operation $id --edits-paused @targets
```

Recovery writes nothing unless the owner process is gone, the host matches, all
targets are selected, the locks belong to this operation, the backups match
their hashes and every target holds its original or generated content. It then
restores the originals, records the outcome and releases only its own locks. It
can be repeated if it is interrupted. For an operation that already has a
`committed` or `rolled_back` outcome it keeps the content and only releases
leftover locks.

Code 0, with `"confirmed": true`, means every target matches the outcome: the
generated content after `committed`, the originals after `rolled_back`. Code 3
means the locks were released but the content differs, so inspect the operation.
`"blocking"` keeps its meaning from inspection: it is true after a rollback,
because nothing is deployed.

- A `diverged` target belongs to its editor. Save that work elsewhere, put back
  the original bytes with its owner, then recover and reapply the edit.
- Staging files (`.<name>.<operation id>.*.tmp`) are reported and never removed,
  including the second name of a `linked` target. Remove them by hand once the
  outcome is recorded.
- A lock that is foreign, empty or missing stops recovery. Identify its owner.
  Never remove an active lock.
- Directories created for a missing target stay.
- ACLs, alternate streams and other filesystem metadata are not covered.
- Older copies of the script do not read these records. Do not run them while an
  operation is unresolved.
