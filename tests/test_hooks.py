"""Plugin hooks (1.1.0): auto questions for blocked cards, optional clarify mirror, cleanup.

Offline: throwaway board DBs and cockpit homes under tmp_path; the hooks are called the way Hermes'
``invoke_hook`` calls them (keyword arguments only).
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import ROOT, write_config

BOARD_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT, assignee TEXT, status TEXT NOT NULL,
  created_at INTEGER NOT NULL, started_at INTEGER, block_kind TEXT);
CREATE TABLE task_comments (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, author TEXT NOT NULL,
  body TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE task_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, run_id INTEGER,
  kind TEXT NOT NULL, payload TEXT, created_at INTEGER NOT NULL);
"""

REASON = "Welche Kampagne soll abgeschaltet werden?\nDetails: zwei Kandidaten, beide aktiv seit 01.12."


class FakeCtx:
    def __init__(self):
        self.hooks: dict = {}

    def register_hook(self, name, callback, **_):
        self.hooks.setdefault(name, []).append(callback)

    def fire(self, name, **kwargs):
        for callback in self.hooks.get(name, []):
            assert callback(**kwargs) is None


@pytest.fixture
def plugin(env):
    spec = importlib.util.spec_from_file_location("cockpit_plugin_under_test", ROOT / "__init__.py",
                                                  submodule_search_locations=[str(ROOT)])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    ctx = FakeCtx()
    module.register(ctx)
    yield ctx
    sys.modules.pop(spec.name, None)


@pytest.fixture
def ops(env):
    """Assignee profile ``ops`` with its own cockpit."""
    home = env["root"] / "profiles" / "ops"
    write_config(home / "cockpit", "instance: Test\n")
    return home / "cockpit"


@pytest.fixture
def card(env):
    path = env["root"] / "kanban" / "boards" / "demo" / "kanban.db"
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as conn:
        conn.executescript(BOARD_SCHEMA)
        conn.execute("INSERT INTO tasks (id, title, assignee, status, created_at) VALUES "
                     "('t_1', 'Kampagne prüfen', 'ops', 'running', ?)", (int(time.time()),))

    def set_state(status, kind=None, reason=REASON):
        with sqlite3.connect(path) as conn:
            conn.execute("UPDATE tasks SET status=?, block_kind=COALESCE(?, block_kind) WHERE id='t_1'", (status, kind))
            if status == "blocked":
                conn.execute("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES ('t_1','blocked',?,?)",
                             (json.dumps({"reason": reason, "kind": kind}), int(time.time())))
    return set_state


def block(plugin, card, kind="needs_input", reason=REASON):
    card("blocked", kind, reason)
    plugin.fire("kanban_task_blocked", task_id="t_1", board="demo", assignee="ops", run_id=1,
                profile_name="ops", reason=reason)


def questions(cockpit: Path) -> list[dict]:
    path = cockpit / "inbox.json"
    return json.loads(path.read_text())["questions"] if path.exists() else []


def open_questions(cockpit):
    return [q for q in questions(cockpit) if q["status"] == "open"]


# -- registration ---------------------------------------------------------------------------

def test_registers_the_hooks_it_needs(plugin):
    for name in ("kanban_task_blocked", "kanban_task_claimed", "kanban_task_completed", "on_kanban_task_updated",
                 "on_human_input_request", "on_human_input_resolved"):
        assert name in plugin.hooks, name


def test_manifest_is_1_1_0_and_declares_hooks():
    text = (ROOT / "plugin.yaml").read_text()
    assert "version: 1.1.0" in text
    assert "provides_hooks:" in text and "kanban_task_blocked" in text


# -- auto question on blocked cards ---------------------------------------------------------

def test_needs_input_block_creates_exactly_one_auto_question(plugin, card, ops):
    block(plugin, card)
    items = open_questions(ops)
    assert len(items) == 1
    q = items[0]
    assert q["auto"] is True and q["options"] == []
    assert q["title"] == "Welche Kampagne soll abgeschaltet werden?"
    assert q["source"] == {"type": "kanban", "agent": "ops", "task_id": "t_1", "board": "demo"}
    assert "Automatisch aus Kartenblock erzeugt" in q["context_md"] and "zwei Kandidaten" in q["context_md"]
    plugin.fire("kanban_task_blocked", task_id="t_1", board="demo", assignee="ops", run_id=1,
                profile_name="ops", reason=REASON)
    plugin.fire("on_kanban_task_updated", task_id="t_1", board="demo", assignee="ops", run_id=None,
                profile_name="ops", changed_fields=["priority"])
    assert len(open_questions(ops)) == 1


def test_title_is_clipped_and_context_respects_max_chars(plugin, card, ops):
    write_config(ops, "context:\n  max_chars: 50\n")
    block(plugin, card, reason="x" * 400)
    q = open_questions(ops)[0]
    assert len(q["title"]) <= 140
    assert q["context_md"].count("x") <= 50


@pytest.mark.parametrize("kind", ["capability", "transient", "dependency", None])
def test_other_block_kinds_are_not_mirrored(plugin, card, ops, kind):
    block(plugin, card, kind=kind)
    assert questions(ops) == []


def test_assignee_without_cockpit_is_a_silent_no_op(plugin, card, env, caplog):
    caplog.set_level(logging.WARNING)
    block(plugin, card)
    assert not (env["root"] / "profiles" / "ops" / "cockpit").exists()
    assert not [r for r in caplog.records if "cockpit" in r.name.lower() or "cockpit" in r.getMessage().lower()]


def test_kanban_blocked_hook_can_be_switched_off(plugin, card, ops):
    write_config(ops, "hooks:\n  kanban_blocked: false\n")
    block(plugin, card)
    assert questions(ops) == []


def test_handler_runs_fast(plugin, card, ops):
    card("blocked", "needs_input")
    started = time.perf_counter()
    plugin.fire("kanban_task_blocked", task_id="t_1", board="demo", assignee="ops", run_id=1,
                profile_name="ops", reason=REASON)
    assert time.perf_counter() - started < 0.2


# -- dedupe with questions the agent asks itself ---------------------------------------------

def _cli(cockpit, *args):
    return subprocess.run([sys.executable, str(ROOT / "bin" / "cockpit"), "--home", str(cockpit), "--json", *args],
                          capture_output=True, text=True, check=True)


def test_cli_ask_for_the_card_takes_over_the_auto_question(plugin, card, ops):
    block(plugin, card)
    auto_id = open_questions(ops)[0]["id"]
    out = json.loads(_cli(ops, "ask", "--title", "Kampagne A oder B abschalten?", "--context", "A kostet mehr.",
                          "--option", "*A::spart 40 %", "--option", "B", "--source", "kanban",
                          "--task-id", "t_1", "--board", "demo", "--agent", "ops").stdout)
    assert out["id"] == auto_id
    items = open_questions(ops)
    assert len(items) == 1
    q = items[0]
    assert q["id"] == auto_id and q["title"] == "Kampagne A oder B abschalten?"
    assert q["context_md"] == "A kostet mehr." and [o["label"] for o in q["options"]] == ["A", "B"]
    assert q["auto"] is False


def test_cli_question_first_means_no_auto_question(plugin, card, ops):
    _cli(ops, "ask", "--title", "Kampagne?", "--source", "kanban", "--task-id", "t_1", "--board", "demo")
    block(plugin, card)
    assert len(open_questions(ops)) == 1 and open_questions(ops)[0]["auto"] is False


def test_cli_question_without_board_counts_as_the_same_card(plugin, card, ops):
    _cli(ops, "ask", "--title", "Kampagne?", "--source", "kanban", "--task-id", "t_1")
    block(plugin, card)
    assert len(open_questions(ops)) == 1


# -- cleanup ---------------------------------------------------------------------------------

@pytest.mark.parametrize("hook", ["kanban_task_claimed", "kanban_task_completed"])
def test_auto_question_is_withdrawn_when_the_card_moves_on(plugin, card, ops, hook):
    block(plugin, card)
    card("running" if hook == "kanban_task_claimed" else "done")
    plugin.fire(hook, task_id="t_1", board="demo", assignee="ops", run_id=2, profile_name="ops")
    q = questions(ops)[0]
    assert q["status"] == "withdrawn" and q["withdrawn"]["reason"] == "Karte nicht mehr blockiert"


def test_status_edit_closes_auto_question(plugin, card, ops):
    block(plugin, card)
    card("ready")
    plugin.fire("on_kanban_task_updated", task_id="t_1", board="demo", assignee="ops", run_id=None,
                profile_name="ops", changed_fields=["status"])
    assert questions(ops)[0]["status"] == "withdrawn"


def test_agent_question_stays_open_and_is_flagged(plugin, card, ops):
    from cockpit_core.config import load_config
    from cockpit_core.coremods import inbox
    from cockpit_core.store import Store

    _cli(ops, "ask", "--title", "Kampagne?", "--source", "kanban", "--task-id", "t_1", "--board", "demo")
    card("done")
    plugin.fire("kanban_task_completed", task_id="t_1", board="demo", assignee="ops", run_id=2, profile_name="ops")
    assert open_questions(ops)[0]["auto"] is False
    view = inbox(Store(ops), load_config(ops), {})
    assert view["open"][0]["card_unblocked"] is True


def test_unblock_without_hook_is_caught_up_when_the_inbox_is_read(plugin, card, ops):
    """Hermes fires no hook on unblock/archive: the inbox read closes stale auto questions."""
    from cockpit_core.config import load_config
    from cockpit_core.coremods import inbox
    from cockpit_core.store import Store

    block(plugin, card)
    card("todo")
    view = inbox(Store(ops), load_config(ops), {})
    assert view["open"] == [] and questions(ops)[0]["status"] == "withdrawn"


def test_auto_close_can_be_switched_off(plugin, card, ops):
    write_config(ops, "hooks:\n  auto_close: false\n")
    block(plugin, card)
    card("done")
    plugin.fire("kanban_task_completed", task_id="t_1", board="demo", assignee="ops", run_id=2, profile_name="ops")
    assert questions(ops)[0]["status"] == "open"


# -- clarify mirror ---------------------------------------------------------------------------

def _clarify(plugin, kind="clarify", request_id="r1", outcome=None):
    payload = {"kind": kind, "request_id": request_id, "session_id": "s1", "session_key": "k",
               "platform": "desktop", "prompt": "Welches Board soll ich nehmen?\nZweite Frage?"}
    if outcome is None:
        plugin.fire("on_human_input_request", **payload)
    else:
        plugin.fire("on_human_input_resolved", **payload, outcome=outcome)


@pytest.fixture
def lead(env):
    """The process' own profile (HERMES_HOME = profiles/lead) with a cockpit."""
    write_config(env["hermes_home"] / "cockpit", "instance: Test\n")
    return env["hermes_home"] / "cockpit"


def test_clarify_mirror_is_off_by_default(plugin, lead):
    _clarify(plugin)
    assert questions(lead) == []


def test_clarify_is_mirrored_and_resolved(plugin, lead):
    write_config(lead, "hooks:\n  clarify_mirror: true\n")
    _clarify(plugin)
    items = open_questions(lead)
    assert len(items) == 1
    q = items[0]
    assert q["title"] == "Welches Board soll ich nehmen?"
    assert q["source"] == {"type": "chat", "agent": "lead", "session_id": "s1", "profile": "lead"}
    assert q["mirror"] == {"kind": "clarify", "request_id": "r1"}
    _clarify(plugin)
    assert len(open_questions(lead)) == 1
    _clarify(plugin, outcome="submitted")
    q = questions(lead)[0]
    assert q["status"] == "answered" and q["answer"]["text"] == "im Chat beantwortet"
    assert q["answer"]["delivery"]["status"] == "external"


@pytest.mark.parametrize("outcome", ["timed_out", "cancelled", "error"])
def test_unanswered_clarify_is_withdrawn(plugin, lead, outcome):
    write_config(lead, "hooks:\n  clarify_mirror: true\n")
    _clarify(plugin)
    _clarify(plugin, outcome=outcome)
    assert questions(lead)[0]["status"] == "withdrawn"


@pytest.mark.parametrize("kind", ["sudo", "approval", "elicitation", "secret"])
def test_sudo_and_approval_are_never_mirrored(plugin, lead, kind):
    write_config(lead, "hooks:\n  clarify_mirror: true\n")
    _clarify(plugin, kind=kind)
    _clarify(plugin, kind=kind, outcome="submitted")
    assert questions(lead) == []


# -- robustness, config, agents ----------------------------------------------------------------

def test_internal_errors_never_escape(plugin, card, ops, monkeypatch, caplog):
    hooks = sys.modules["cockpit_core.hooks"]

    def boom(*_a, **_k):
        raise RuntimeError("secret task text must not be logged")

    monkeypatch.setattr(hooks, "_assignee_cockpit", boom)
    monkeypatch.setattr(hooks, "_session_cockpit", boom)
    caplog.set_level(logging.WARNING)
    card("blocked", "needs_input")
    for name in ("kanban_task_blocked", "kanban_task_claimed", "kanban_task_completed", "on_kanban_task_updated",
                 "on_human_input_request", "on_human_input_resolved"):
        plugin.fire(name, task_id="t_1", board="demo", assignee="ops", kind="clarify", request_id="r",
                    session_id="s", prompt="p", outcome="submitted", reason=REASON)
    assert caplog.records, "a failure is logged as a warning"
    assert all("secret task text" not in r.getMessage() for r in caplog.records)
    assert all(r.exc_info is None for r in caplog.records)


def test_garbage_payloads_are_ignored(plugin, ops):
    plugin.fire("kanban_task_blocked")
    plugin.fire("kanban_task_blocked", task_id=None, board=123, assignee="../etc")
    plugin.fire("on_human_input_request", kind="clarify")
    assert questions(ops) == []


def test_hooks_config_is_validated():
    from cockpit_core.config import normalize

    cfg = normalize({})
    assert cfg["hooks"] == {"kanban_blocked": True, "clarify_mirror": False, "auto_close": True}
    cfg = normalize({"hooks": {"kanban_blocked": "yes", "clarify_mirror": True, "auto_clsoe": False}})
    assert cfg["hooks"]["kanban_blocked"] is True and cfg["hooks"]["clarify_mirror"] is True
    assert any("hooks.kanban_blocked" in e for e in cfg["errors"])
    assert any("auto_clsoe" in e for e in cfg["errors"])
    cfg = normalize({"hooks": "on"})
    assert any(e.startswith("hooks") for e in cfg["errors"]) and cfg["hooks"]["kanban_blocked"] is True


def test_agents_list_skips_profiles_pointing_at_another_cockpit(env, plugin_api):
    root = env["root"]
    write_config(root / "profiles" / "lead" / "cockpit", "instance: Test\n")
    for name in ("qa", "ops"):
        home = root / "profiles" / name
        home.mkdir(parents=True, exist_ok=True)
        (home / "cockpit-home").write_text(str(root / "profiles" / "lead" / "cockpit"))
    write_config(root / "profiles" / "solo" / "cockpit", "instance: Solo\n")
    assert plugin_api._agents() == ["lead", "solo"]
