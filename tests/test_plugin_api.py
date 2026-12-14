from __future__ import annotations

import json
import sqlite3
import subprocess
import time

from cockpit_core import delivery
from cockpit_core.store import Store

from conftest import write_config

BASE = "/api/plugins/cockpit"

FULL_CONFIG = """
instance: Acme
agent: lead
refresh: 5m
kanban:
  default_board: demo
modules:
  - core: inbox
  - core: topics
  - core: todo
  - core: agents
    assignees: [qa, ops, backend]
  - core: score
  - id: release
    title: Release
    view: steps
    source:
      file: release.json
  - id: broken
    title: Kaputt
    view: table
    source:
      command: scripts/fail.py
  - id: weird
    view: pie
    source: {file: x.json}
"""


def _setup(env):
    write_config(env["cockpit"], FULL_CONFIG)
    data = env["cockpit"] / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "release.json").write_text(json.dumps({"groups": [{"label": "Backend", "steps": [{"label": "Scope", "state": "done"}]}]}))
    scripts = env["cockpit"] / "scripts"
    scripts.mkdir(exist_ok=True)
    (scripts / "fail.py").write_text("import sys\nsys.stderr.write('kaputt')\nsys.exit(4)\n")


class FakeHermesCli:
    """Stands in for `hermes kanban comment|unblock`, applying the effect to the fixture board."""

    def __init__(self, db_path, fail_unblock=False):
        self.db_path = db_path
        self.calls = []
        self.fail_unblock = fail_unblock

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        sub = argv.index("kanban")
        board = argv[sub + 2]
        command = argv[sub + 3]
        conn = sqlite3.connect(self.db_path)
        try:
            if command == "comment":
                author = argv[argv.index("--author") + 1]
                task_id, body = argv[argv.index("--") + 1], argv[argv.index("--") + 2]
                conn.execute("INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?,?,?,?)",
                             (task_id, author, body, int(time.time())))
            elif command == "unblock":
                if self.fail_unblock:
                    return subprocess.CompletedProcess(argv, 1, "", "cannot unblock")
                task_id = argv[argv.index("--") + 1]
                conn.execute("UPDATE tasks SET status='ready' WHERE id=? AND status='blocked'", (task_id,))
            conn.commit()
        finally:
            conn.close()
        assert board == "demo"
        return subprocess.CompletedProcess(argv, 0, "ok", "")


def test_overview_renders_modules_and_isolates_failures(env, board, client):
    _setup(env)
    store = Store(env["cockpit"])
    store.set_topic("release", title="Release 8.135", status="warn", next_step="Release-Test")
    store.ask(title="Frage", topic="release", context_md="Erster Absatz mit **fett**.\n\nZweiter.",
              source={"type": "none", "agent": "lead"})
    store.add_todo("Token widerrufen", note="seit 10.12.")

    res = client.get(f"{BASE}/overview")
    assert res.status_code == 200
    body = res.json()
    modules = body["modules"]
    assert body["config"]["instance"] == "Acme"
    assert [m["id"] for m in body["config"]["modules"]] == [
        "inbox", "topics", "todo", "agents", "score", "release", "broken", "weird"]
    assert body["config"]["modules"][-1]["kind"] == "invalid"
    inbox = modules["inbox"]["data"]
    assert inbox["open_count"] == 1 and inbox["open"][0]["summary"] == "Erster Absatz mit fett."
    assert inbox["open"][0]["topic_title"] == "Release 8.135"
    assert modules["topics"]["data"]["topics"][0]["open_questions"] == 1
    agents = {a["name"]: a for a in modules["agents"]["data"]["agents"]}
    assert agents["qa"]["status"] == "ok" and agents["qa"]["task"]["id"] == "t_running"
    assert agents["ops"]["status"] == "warn" and agents["backend"]["status"] == "idle"
    assert modules["score"]["data"]["blocked_agents"] == 1
    assert modules["release"]["ok"]
    assert not modules["broken"]["ok"] and "exit 4" in modules["broken"]["error"]
    assert "view must be one of" in modules["weird"]["error"]
    assert client.get(f"{BASE}/summary").json() == {"open": 1, "late": 0, "language": "de"}


def test_agents_module_reports_missing_board(env, client):
    write_config(env["cockpit"], "modules:\n  - core: agents\n    board: nope\n  - core: inbox\n")
    modules = client.get(f"{BASE}/overview").json()["modules"]
    assert not modules["agents"]["ok"] and "not found" in modules["agents"]["error"]
    assert modules["inbox"]["ok"]


def test_question_context_from_chat_session(env, state_db, client):
    store = Store(env["cockpit"])
    question = store.ask(title="Chatfrage", source={"type": "chat", "session_id": "s1", "profile": "lead",
                                                   "agent": "lead"})
    inbox = json.loads((env["cockpit"] / "inbox.json").read_text())
    inbox["questions"][0]["asked_at"] = state_db["asked_at"]
    (env["cockpit"] / "inbox.json").write_text(json.dumps(inbox))
    write_config(env["cockpit"], "context:\n  chat_messages: 3\n  max_chars: 50\n")

    excerpt = client.get(f"{BASE}/questions/{question['id']}").json()["excerpt"]
    assert excerpt["kind"] == "chat" and excerpt["error"] is None
    texts = [m["text"] for m in excerpt["messages"]]
    assert texts[0] == "Beide RCs laufen auf STAGING."
    assert texts[1] == "Multipart text"
    assert len(texts[2]) == 50 and texts[2].endswith("…")
    assert all("tool output" not in t and "hidden" not in t and "after the question" not in t
               and "tool step" not in t for t in texts)


def test_question_context_from_kanban_and_missing_db(env, board, client):
    write_config(env["cockpit"], "kanban:\n  default_board: demo\ncontext:\n  kanban_comments: 3\n")
    store = Store(env["cockpit"])
    card = store.ask(title="Kartenfrage", source={"type": "kanban", "task_id": "t_blocked", "agent": "ops"})
    detail = client.get(f"{BASE}/questions/{card['id']}").json()
    assert detail["excerpt"]["task"]["status"] == "blocked"
    assert [m["text"] for m in detail["excerpt"]["messages"]] == ["comment 5", "comment 6", "comment 7"]
    chat = store.ask(title="Ohne DB", source={"type": "chat", "session_id": "zzz", "profile": "ghost"})
    excerpt = client.get(f"{BASE}/questions/{chat['id']}").json()["excerpt"]
    assert excerpt["messages"] == [] and "another agent" in excerpt["error"]
    assert client.get(f"{BASE}/questions/F-99").status_code == 404


def test_answer_kanban_question_comments_and_unblocks(env, board, client, monkeypatch):
    write_config(env["cockpit"], "kanban:\n  default_board: demo\ndelivery:\n  hermes_bin: /usr/bin/hermes-test\n")
    fake = FakeHermesCli(board["path"])
    monkeypatch.setattr(delivery.subprocess, "run", fake)
    question = Store(env["cockpit"]).ask(
        title="Drift als Ticket?", options=[{"label": "Ticket", "recommended": True}, {"label": "Ignorieren"}],
        source={"type": "kanban", "task_id": "t_blocked", "agent": "ops"})

    res = client.post(f"{BASE}/answer", json={"id": question["id"], "option": "A", "text": "bitte fürs nächste Release"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["delivery"]["status"] == "delivered"
    assert body["delivery"]["detail"] == "comment on t_blocked (demo), unblocked"
    assert fake.calls[0][:4] == ["/usr/bin/hermes-test", "kanban", "--board", "demo"]
    assert fake.calls[0][4:7] == ["comment", "--author", "cockpit"]
    assert fake.calls[1][4:] == ["unblock", "--", "t_blocked"]
    conn = sqlite3.connect(board["path"])
    status = conn.execute("SELECT status FROM tasks WHERE id='t_blocked'").fetchone()[0]
    last = conn.execute("SELECT author, body FROM task_comments ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    assert status == "ready"
    assert last[0] == "cockpit"
    assert last[1].splitlines() == ["[Cockpit] Antwort auf F-1 – Drift als Ticket?", "Gewählt: A – Ticket",
                                    "bitte fürs nächste Release"]
    stored = Store(env["cockpit"]).get(question["id"])
    assert stored["status"] == "answered" and stored["answer"]["delivery"]["status"] == "delivered"
    again = client.post(f"{BASE}/answer", json={"id": question["id"], "text": "nochmal"})
    assert again.status_code == 409


def test_answer_kanban_running_card_is_not_unblocked_and_failure_is_reported(env, board, client, monkeypatch):
    write_config(env["cockpit"], "kanban:\n  default_board: demo\n")
    fake = FakeHermesCli(board["path"], fail_unblock=True)
    monkeypatch.setattr(delivery.subprocess, "run", fake)
    store = Store(env["cockpit"])
    running = store.ask(title="Läuft", source={"type": "kanban", "task_id": "t_running"})
    res = client.post(f"{BASE}/answer", json={"id": running["id"], "text": "weiter so"}).json()
    assert res["delivery"]["detail"].endswith("not unblocked (status running)")
    assert [c[4] for c in fake.calls] == ["comment"]
    blocked = store.ask(title="Blockiert", source={"type": "kanban", "task_id": "t_blocked"})
    res = client.post(f"{BASE}/answer", json={"id": blocked["id"], "text": "ok"}).json()
    assert res["delivery"]["status"] == "partial"
    assert res["question"]["answer"]["delivery"]["status"] == "partial"


def test_answer_chat_question_returns_client_delivery_and_accepts_report(env, client):
    question = Store(env["cockpit"]).ask(title="Chat?", options=["Ja", "Nein"],
                                         source={"type": "chat", "session_id": "s1", "profile": "lead"})
    body = client.post(f"{BASE}/answer", json={"id": question["id"], "option": "B"}).json()
    assert body["delivery"]["status"] == "client"
    client_part = body["delivery"]["client"]
    assert client_part["mode"] == "rpc" and client_part["session_id"] == "s1" and client_part["profile"] == "lead"
    assert client_part["text"].startswith("[Cockpit] Antwort auf F-1 – Chat?\nGewählt: B – Nein")
    assert client_part["submission_id"].startswith("cockpit-F-1-")
    assert body["question"]["answer"]["delivery"]["status"] == "client_pending"

    bad = client.post(f"{BASE}/questions/{question['id']}/delivery", json={"status": "teleported"})
    assert bad.status_code == 400
    ok = client.post(f"{BASE}/questions/{question['id']}/delivery",
                     json={"status": "copied", "detail": "rpc: down; clipboard", "mode": "rpc"}).json()
    assert ok["question"]["answer"]["delivery"]["status"] == "copied"
    redeliver = client.post(f"{BASE}/answer", json={"id": question["id"], "redeliver": True}).json()
    assert redeliver["delivery"]["status"] == "client"
    unanswered = Store(env["cockpit"]).ask(title="x")
    assert client.post(f"{BASE}/answer", json={"id": unanswered["id"], "redeliver": True}).status_code == 409
    assert client.post(f"{BASE}/answer", json={"id": unanswered["id"]}).status_code == 400
    assert client.post(f"{BASE}/answer", json={"id": "F-404", "text": "x"}).status_code == 404


def test_delivery_modes_off_and_no_source(env, client):
    write_config(env["cockpit"], "delivery:\n  chat: off\n  kanban: off\n")
    store = Store(env["cockpit"])
    chat = store.ask(title="c", source={"type": "chat", "session_id": "s"})
    card = store.ask(title="k", source={"type": "kanban", "task_id": "t"})
    plain = store.ask(title="n")
    for question in (chat, card, plain):
        res = client.post(f"{BASE}/answer", json={"id": question["id"], "text": "ok"}).json()
        assert res["delivery"]["status"] == "stored"


def test_batch_answers_combine_chat_sessions_and_cards(env, board, client, monkeypatch):
    write_config(env["cockpit"], "kanban:\n  default_board: demo\n")
    fake = FakeHermesCli(board["path"])
    monkeypatch.setattr(delivery.subprocess, "run", fake)
    store = Store(env["cockpit"])
    chat = {"type": "chat", "session_id": "s1", "profile": "lead", "agent": "lead"}
    a = store.ask(title="Release freigeben?", options=["Ja", "Nein"], source=chat)
    b = store.ask(title="Jira umstellen?", source=chat)
    other = store.ask(title="Andere Session?", source={**chat, "session_id": "s2"})
    card1 = store.ask(title="Drift?", options=["Ticket", "Ignorieren"], source={"type": "kanban", "task_id": "t_blocked"})
    card2 = store.ask(title="Prio?", source={"type": "kanban", "task_id": "t_blocked"})
    plain = store.ask(title="Ohne Quelle")

    res = client.post(f"{BASE}/answers", json={"answers": [
        {"id": a["id"], "option": "A"}, {"id": card1["id"], "option": "A", "text": "nächstes Release"},
        {"id": b["id"], "text": "erst nach dem Test"}, {"id": other["id"], "text": "ok"},
        {"id": card2["id"], "text": "hoch"}, {"id": plain["id"], "text": "notiert"},
        {"id": "F-99", "text": "x"}, {"id": a["id"], "text": "doppelt"},
    ]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert [r["ok"] for r in body["results"]] == [True] * 6 + [False, False]
    assert "already answered" in body["results"][-1]["error"]
    groups = {tuple(g["ids"]): g["delivery"] for g in body["deliveries"]}
    assert set(groups) == {("F-1", "F-2"), ("F-3",), ("F-4", "F-5"), ("F-6",)}

    combined = groups[("F-1", "F-2")]
    assert combined["status"] == "client" and combined["client"]["session_id"] == "s1"
    assert combined["client"]["text"] == (
        "[Cockpit] Antworten auf F-1, F-2\n\nF-1 – Release freigeben?\nGewählt: A – Ja\n\n"
        "F-2 – Jira umstellen?\nerst nach dem Test")
    assert combined["client"]["submission_id"].startswith("cockpit-F-1+F-2-")
    assert groups[("F-3",)]["client"]["text"] == "[Cockpit] Antwort auf F-3 – Andere Session?\nok"
    assert groups[("F-6",)]["status"] == "stored"

    assert [c[4] for c in fake.calls] == ["comment", "unblock"], "one comment and one unblock per card"
    comment = fake.calls[0][fake.calls[0].index("--") + 2]
    assert comment.startswith("[Cockpit] Antworten auf F-4, F-5\n\nF-4 – Drift?\nGewählt: A – Ticket\nnächstes Release")
    assert groups[("F-4", "F-5")]["status"] == "delivered"

    stored = {q["id"]: q for q in Store(env["cockpit"]).list_questions("all")}
    assert stored["F-2"]["answer"]["delivery"]["status"] == "client_pending"
    assert stored["F-2"]["answer"]["delivery"]["batch"] == ["F-1", "F-2"]
    assert stored["F-5"]["answer"]["delivery"]["status"] == "delivered"
    assert "batch" not in stored["F-3"]["answer"]["delivery"]


def test_batch_answers_stay_in_the_selected_agent(env, client):
    _setup(env)
    _other_agent(env, "ops", "Frage von ops")
    res = client.post(f"{BASE}/answers?agent=ops", json={"answers": [{"id": "F-1", "text": "ja"}]}).json()
    assert res["results"][0]["ok"]
    ops = Store(env["root"] / "profiles" / "ops" / "cockpit").get("F-1")
    assert ops["status"] == "answered"
    assert Store(env["cockpit"]).get("F-1") is None


def test_todo_endpoints(env, client):
    item = client.post(f"{BASE}/todo", json={"text": "PROD-Sync freigeben", "note": "nach Release-Test"}).json()["item"]
    assert item["id"] == "T-1"
    assert client.post(f"{BASE}/todo/T-1", json={"done": True}).json()["item"]["done"] is True
    todo = client.get(f"{BASE}/overview").json()["modules"]["todo"]["data"]["items"]
    assert todo[0]["done"] is True
    assert client.post(f"{BASE}/todo/T-9", json={"done": True}).status_code == 404
    assert client.post(f"{BASE}/todo", json={"text": "  "}).status_code == 400


def test_todo_ignore_state_hides_item_and_can_be_restored(env, client):
    store = Store(env["cockpit"])
    store.add_todo("Jenkins-Token widerrufen")
    legacy = json.loads((env["cockpit"] / "todo.json").read_text())
    del legacy["items"][0]["state"]
    (env["cockpit"] / "todo.json").write_text(json.dumps(legacy))
    store.add_todo("Nicht nötig")

    item = client.post(f"{BASE}/todo/T-2", json={"state": "ignored"}).json()["item"]
    assert item["state"] == "ignored" and item["done"] is False and item["ignored_at"]
    todo = client.get(f"{BASE}/modules/todo").json()["data"]
    assert [t["id"] for t in todo["items"]] == ["T-1"] and todo["items"][0]["state"] == "open"
    assert todo["ignored_count"] == 1 and todo["ignored"][0]["id"] == "T-2"
    assert [t["id"] for t in store.list_todos()] == ["T-1"]
    assert client.post(f"{BASE}/todo/T-2", json={"state": "later"}).status_code == 400
    assert client.post(f"{BASE}/todo/T-2", json={"state": "open"}).json()["item"]["ignored_at"] is None
    assert client.post(f"{BASE}/todo/T-1", json={"done": False}).json()["item"]["state"] == "open"
    assert [e["kind"] for e in store.events()].count("todo_ignored") == 1


def test_score_counts_today_and_streak(env, client):
    store = Store(env["cockpit"])
    first = store.ask(title="a")
    store.answer(first["id"], text="x")
    yesterday = store.ask(title="b")
    store.answer(yesterday["id"], text="y")
    inbox = json.loads((env["cockpit"] / "inbox.json").read_text())
    day = 86400
    inbox["questions"][1]["asked_at"] -= day
    inbox["questions"][1]["answer"]["answered_at"] -= day
    (env["cockpit"] / "inbox.json").write_text(json.dumps(inbox))
    write_config(env["cockpit"], "modules:\n  - core: score\n")
    score = client.get(f"{BASE}/overview").json()["modules"]["score"]["data"]
    assert score["answered_today"] == 2
    assert score["streak_days"] == 1
    assert score["open"] == 0 and score["blocked_agents"] is None


def _other_agent(env, name, title):
    home = env["root"] / "profiles" / name
    write_config(home / "cockpit", f"instance: Acme\nagent: {name}\nmodules:\n  - core: inbox\n")
    return Store(home / "cockpit").ask(title=title)


def test_each_agent_reads_only_its_own_cockpit(env, client):
    _setup(env)
    Store(env["cockpit"]).ask(title="Frage von lead")
    _other_agent(env, "ops", "Frage von ops")
    listing = client.get(f"{BASE}/agents").json()
    assert listing == {"agents": ["lead", "ops"], "default": "lead"}
    own = client.get(f"{BASE}/overview").json()["modules"]["inbox"]["data"]["open"]
    ops = client.get(f"{BASE}/overview?agent=ops").json()["modules"]["inbox"]["data"]["open"]
    assert [q["title"] for q in own] == ["Frage von lead"]
    assert [q["title"] for q in ops] == ["Frage von ops"]
    client.post(f"{BASE}/todo?agent=ops", json={"text": "nur ops"})
    assert not (env["cockpit"] / "todo.json").exists() or "nur ops" not in (env["cockpit"] / "todo.json").read_text()


def test_unknown_or_invalid_agent_is_rejected(env, client):
    _setup(env)
    assert client.get(f"{BASE}/overview?agent=ghost").status_code == 404
    assert client.get(f"{BASE}/overview?agent=../lead").status_code == 404


def test_configured_default_agent_applies_when_active_profile_has_no_cockpit(env, client, monkeypatch):
    _other_agent(env, "ops", "Frage von ops")
    (env["root"] / "config.yaml").write_text("cockpit:\n  default_agent: ops\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(env["root"]))
    assert client.get(f"{BASE}/agents").json()["default"] == "ops"
    assert client.get(f"{BASE}/overview").json()["config"]["profile"] == "ops"
