from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from cockpit_core.store import Store, StoreError

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin" / "cockpit"


def cockpit(*args: str, env_extra: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(env_extra or {})
    proc = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, env=env, timeout=30)
    if check and proc.returncode != 0:
        raise AssertionError(proc.stderr or proc.stdout)
    return proc


def test_ask_list_show_answer_roundtrip(env):
    proc = cockpit("--json", "ask", "--title", "Jira auf TESTING STAGING setzen?", "--topic", "release",
                   "--context", "Beide RCs laufen auf **STAGING**.",
                   "--option", "*Ja, nach Release-Test::Jira bleibt bis dahin", "--option", "Nein",
                   "--link", "Jira=https://example.atlassian.net/browse/SFE-1",
                   "--source", "chat", "--session-id", "s1", "--profile", "lead", "--agent", "lead")
    question = json.loads(proc.stdout)
    assert question["id"] == "F-1"
    assert question["options"][0] == {"key": "A", "label": "Ja, nach Release-Test",
                                      "consequence": "Jira bleibt bis dahin", "recommended": True}
    assert question["source"] == {"type": "chat", "agent": "lead", "session_id": "s1", "profile": "lead"}
    assert question["links"] == [{"label": "Jira", "url": "https://example.atlassian.net/browse/SFE-1"}]

    listing = cockpit("list").stdout
    assert "F-1" in listing and "[release]" in listing

    cockpit("answer", "F-1", "im Chat beantwortet", "--option", "B")
    shown = json.loads(cockpit("--json", "show", "F-1").stdout)
    assert shown["status"] == "answered"
    assert shown["answer"]["option"] == "B"
    assert shown["answer"]["delivery"]["status"] == "external"
    again = cockpit("answer", "F-1", "nochmal", check=False)
    assert again.returncode == 2 and "already answered" in again.stderr


def test_auto_source_from_hermes_env(env):
    chat = json.loads(cockpit("--json", "ask", "--title", "Chat?", env_extra={
        "HERMES_SESSION_ID": "20261211_1", "HERMES_SESSION_PROFILE": "lead"}).stdout)
    assert chat["source"] == {"type": "chat", "agent": "lead", "session_id": "20261211_1", "profile": "lead"}
    card = json.loads(cockpit("--json", "ask", "--title", "Card?", env_extra={
        "HERMES_SESSION_ID": "x", "HERMES_SESSION_PROFILE": "ops",
        "HERMES_KANBAN_TASK": "t_1", "HERMES_KANBAN_BOARD": "main"}).stdout)
    assert card["source"] == {"type": "kanban", "agent": "ops", "task_id": "t_1", "board": "main"}
    bare = json.loads(cockpit("--json", "ask", "--title", "Plain?").stdout)
    assert bare["source"]["type"] == "none"
    assert bare["source"]["agent"] == "lead"


def test_from_json_and_validation(env, tmp_path):
    payload = {"title": "Von JSON", "topic": "pim", "context_md": "## Hintergrund\n- a",
               "options": [{"label": "Ja", "recommended": True}], "links": [{"label": "x", "url": "https://x.test"}],
               "source": {"type": "kanban", "task_id": "t_9", "board": "demo", "agent": "ops"}}
    path = tmp_path / "q.json"
    path.write_text(json.dumps(payload))
    question = json.loads(cockpit("--json", "ask", "--from-json", str(path)).stdout)
    assert question["source"]["task_id"] == "t_9" and question["options"][0]["recommended"]
    bad = cockpit("ask", "--title", "x", "--link", "evil=javascript:alert(1)", check=False)
    assert bad.returncode == 2 and "http" in bad.stderr
    missing = cockpit("ask", "--title", "x", "--source", "chat", check=False)
    assert missing.returncode == 2 and "session_id" in missing.stderr


def test_topics_and_todos(env):
    cockpit("topic", "set", "release", "--title", "Release 8.135", "--status", "warn", "--next", "Release-Test",
            "--link", "RC=https://github.com/x/y/pull/1")
    cockpit("topic", "set", "release", "--status", "ok")
    topics = json.loads(cockpit("--json", "topic", "list").stdout)
    assert topics[0]["status"] == "ok" and topics[0]["next"] == "Release-Test"
    bad = cockpit("topic", "set", "release", "--status", "green", check=False)
    assert bad.returncode != 0
    item = json.loads(cockpit("--json", "todo", "add", "Token widerrufen", "--note", "seit 10.12.").stdout)
    assert item["id"] == "T-1"
    cockpit("todo", "done", "T-1")
    assert json.loads(cockpit("--json", "todo", "list").stdout) == []
    assert len(json.loads(cockpit("--json", "todo", "list", "--all").stdout)) == 1
    cockpit("todo", "add", "Nicht nötig")
    assert cockpit("todo", "ignore", "T-2").stdout.strip() == "T-2 ignored"
    assert json.loads(cockpit("--json", "todo", "list").stdout) == []
    assert "T-2    - Nicht nötig" in cockpit("todo", "list", "--all").stdout
    assert cockpit("todo", "reopen", "T-2").stdout.strip() == "T-2 open"
    assert cockpit("topic", "rm", "release").stdout.strip() == "removed"


def test_withdraw(env):
    cockpit("ask", "--title", "obsolete")
    cockpit("withdraw", "F-1", "--reason", "erledigt")
    assert json.loads(cockpit("--json", "list", "--status", "withdrawn").stdout)[0]["status"] == "withdrawn"
    assert cockpit("answer", "F-1", "x", check=False).returncode == 2


def test_home_resolution_pointer_file(env, monkeypatch, tmp_path):
    shared = tmp_path / "shared-inbox"
    (env["hermes_home"] / "cockpit-home").write_text(str(shared))
    monkeypatch.delenv("COCKPIT_HOME")
    assert cockpit("where").stdout.strip() == str(shared)
    cockpit("ask", "--title", "via pointer")
    assert (shared / "inbox.json").exists()
    assert cockpit("--home", str(tmp_path / "explicit"), "where").stdout.strip() == str(tmp_path / "explicit")


def test_concurrent_writers_get_unique_ids(env):
    store_home = env["cockpit"]

    def ask(i: int) -> str:
        return Store(store_home).ask(title=f"q{i}", source={"type": "none", "agent": f"a{i % 3}"})["id"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(ask, range(40)))
    procs = [subprocess.Popen([sys.executable, str(CLI), "ask", "--title", f"p{i}"], env=dict(os.environ),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(6)]
    ids += [p.communicate(timeout=30)[0].split()[0] for p in procs]
    assert len(set(ids)) == 46
    stored = Store(store_home).list_questions("all")
    assert len(stored) == 46
    assert sorted(int(q["id"][2:]) for q in stored) == list(range(1, 47))


def test_store_rejects_bad_options(env):
    store = Store(env["cockpit"])
    with pytest.raises(StoreError):
        store.ask(title="x", options=[{"label": ""}])
    with pytest.raises(StoreError):
        store.ask(title="x", options=[{"label": "a", "key": "A"}, {"label": "b", "key": "A"}])
    with pytest.raises(StoreError):
        store.ask(title="", options=[])
