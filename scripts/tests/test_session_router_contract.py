"""Session lifecycle must not inject model policy or launch background probes."""
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import codex_session_adapter as adapter  # noqa: E402
import session_router as router  # noqa: E402


@pytest.mark.parametrize("source", ["startup", "resume", "compact", "clear"])
@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_lifecycle_only(tmp_path, monkeypatch, capsys, source, runtime):
    legacy = tmp_path / "old.md"
    legacy.write_text("STALE_POLICY", encoding="utf-8")
    monkeypatch.setenv("SUPERVISOR_CONTRACT_PATH", str(legacy))
    monkeypatch.setenv("CLAUDE_SESSION_STATE_DIR", str(tmp_path))
    event = dict(hook_event_name="SessionStart", cwd=str(tmp_path), source=source,
                 transcript_path=str(tmp_path / "session.jsonl"), session_id="fresh")
    module = adapter if runtime == "codex" else router
    with mock.patch.object(module, "read_stdin_text", return_value=json.dumps(event)), \
         mock.patch.object(router, "resolve_repository", return_value=None), \
         mock.patch.object(router.subprocess, "Popen") as launch:
        assert module.main() == 0
    result = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert result["hookEventName"] == "SessionStart"
    assert result["additionalContext"] == "[session-lifecycle] Repository not registered; full routing skipped."
    launch.assert_not_called()


def test_missing_policy_does_not_add_an_instruction(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERVISOR_CONTRACT_PATH", str(tmp_path / "absent.md"))
    result = router._output("repo context", title="work")["hookSpecificOutput"]
    assert result["additionalContext"] == "repo context"
    assert result["sessionTitle"] == "work"
