from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

MINIMAL_KANBAN_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT, assignee TEXT, status TEXT NOT NULL,
  priority INTEGER DEFAULT 0, created_by TEXT, created_at INTEGER NOT NULL, started_at INTEGER, completed_at INTEGER);
CREATE TABLE task_comments (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, author TEXT NOT NULL,
  body TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE task_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, run_id INTEGER,
  kind TEXT NOT NULL, payload TEXT, created_at INTEGER NOT NULL);
"""


def kanban_schema() -> str:
    """Hermes' own board schema when importable, else the subset the cockpit reads."""
    try:
        from hermes_cli.kanban_db import SCHEMA_SQL

        return SCHEMA_SQL
    except Exception:  # noqa: BLE001
        return MINIMAL_KANBAN_SCHEMA


@pytest.fixture
def env(tmp_path, monkeypatch):
    hermes_home = tmp_path / "root" / "profiles" / "lead"
    hermes_home.mkdir(parents=True)
    cockpit = hermes_home / "cockpit"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    monkeypatch.setenv("COCKPIT_HOME", str(cockpit))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(tmp_path / "root"))
    for key in ("HERMES_SESSION_ID", "HERMES_SESSION_PROFILE", "HERMES_KANBAN_TASK", "HERMES_KANBAN_BOARD",
                "HERMES_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    return {"tmp": tmp_path, "root": tmp_path / "root", "hermes_home": hermes_home, "cockpit": cockpit}


@pytest.fixture
def board(env):
    """Fixture board ``demo`` with one blocked and one running card (plain sqlite, no Hermes writes)."""
    path = env["root"] / "kanban" / "boards" / "demo" / "kanban.db"
    path.parent.mkdir(parents=True)
    conn = sqlite3.connect(path)
    conn.executescript(kanban_schema())
    now = int(time.time())
    rows = [
        ("t_blocked", "Drift customer store", "ops", "blocked", now - 600),
        ("t_running", "Release test API", "qa", "running", now - 300),
        ("t_done", "Old card", "qa", "done", now - 9000),
    ]
    for task_id, title, assignee, status, created in rows:
        conn.execute("INSERT INTO tasks (id, title, assignee, status, created_at, started_at) VALUES (?,?,?,?,?,?)",
                     (task_id, title, assignee, status, created, created))
    for i in range(8):
        conn.execute("INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?,?,?,?)",
                     ("t_blocked", "ops", f"comment {i}", now - 500 + i))
    conn.commit()
    conn.close()
    return {"path": path, "slug": "demo"}


@pytest.fixture
def state_db(env):
    """state.db of profile ``lead`` with a short conversation, a tool message and a hidden row."""
    path = env["root"] / "profiles" / "lead" / "state.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL, started_at REAL NOT NULL);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL,
          content TEXT, tool_calls TEXT, timestamp REAL NOT NULL, display_kind TEXT);
    """)
    base = time.time() - 3600
    conn.execute("INSERT INTO sessions VALUES ('s1', 'desktop', ?)", (base,))
    messages = [
        ("user", "Wie ist der Stand beim Release?", None),
        ("assistant", "Ich prüfe kurz die RCs (tool step)", "tool_calls"),
        ("tool", "{\"huge\": \"tool output\"}", None),
        ("assistant", "Beide RCs laufen auf STAGING.", None),
        ("user", "hidden widget intent", "hidden"),
        ("user", json.dumps([{"type": "text", "text": "Multipart text"}, {"type": "image_url", "image_url": {}}]), None),
        ("assistant", "x" * 2000, None),
    ]
    for i, (role, content, kind) in enumerate(messages):
        tool_calls = '[{"id": "c1"}]' if kind == "tool_calls" else None
        conn.execute("INSERT INTO messages (session_id, role, content, tool_calls, timestamp, display_kind) "
                     "VALUES (?,?,?,?,?,?)", ("s1", role, content, tool_calls, base + i * 10,
                                              None if kind == "tool_calls" else kind))
    conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?,?,?,?)",
                 ("s1", "user", "after the question", time.time() + 3600))
    conn.commit()
    conn.close()
    return {"path": path, "session_id": "s1", "asked_at": base + 100}


def write_config(cockpit: Path, text: str) -> None:
    cockpit.mkdir(parents=True, exist_ok=True)
    (cockpit / "cockpit.yaml").write_text(text, encoding="utf-8")


@pytest.fixture
def plugin_api(env):
    spec = importlib.util.spec_from_file_location("cockpit_plugin_api_test", ROOT / "dashboard" / "plugin_api.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


@pytest.fixture
def client(plugin_api):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(plugin_api.router, prefix="/api/plugins/cockpit")
    return TestClient(app)
