"""Integration against the real Hermes kanban code on a throwaway board.

Skipped when Hermes is not importable or when this process is fenced from Kanban writes
(delegated agent contexts); run it from a normal shell to exercise both transports.
"""

from __future__ import annotations

import shutil
from contextlib import closing

import pytest

from cockpit_core import delivery
from cockpit_core.config import normalize
from cockpit_core.store import Store

kanban_db = pytest.importorskip("hermes_cli.kanban_db")
kanban_db_connect = pytest.importorskip("hermes_cli.kanban_db_connect")


def _fenced(path) -> bool:
    try:
        from agent.delegation_context import kanban_path_is_fenced
    except ImportError:
        return False
    return kanban_path_is_fenced(path)


@pytest.fixture
def live_board(env):
    path = env["root"] / "kanban" / "boards" / "itest" / "kanban.db"
    if _fenced(path):
        pytest.skip("Kanban writes are fenced in this (delegated) context")
    path.parent.mkdir(parents=True)
    from hermes_cli.kanban_db_boards import create_board

    create_board("itest")
    with closing(kanban_db_connect.connect(db_path=path)) as conn:
        task_id = kanban_db.create_task(conn, title="Cockpit integration", assignee="qa", created_by="test")
        assert kanban_db.block_task(conn, task_id, reason="needs a decision", kind="needs_input")
    return path, task_id


def _question(env, task_id):
    return Store(env["cockpit"]).ask(title="Integration?", source={"type": "kanban", "task_id": task_id,
                                                                    "board": "itest", "agent": "qa"})


def _status_and_comment(path, task_id):
    with closing(kanban_db_connect.connect(db_path=path)) as conn:
        status = conn.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()[0]
        comments = [c.body for c in kanban_db.list_comments(conn, task_id)]
    return status, comments


def test_api_transport_comments_and_unblocks(env, live_board):
    path, task_id = live_board
    cfg = normalize({"delivery": {"kanban": "api"}})
    store = Store(env["cockpit"])
    question = store.answer(_question(env, task_id)["id"], text="go")
    result = delivery.plan_delivery(question, cfg)
    assert result["status"] == "delivered", result
    status, comments = _status_and_comment(path, task_id)
    assert status != "blocked" and comments[-1].endswith("go")


def test_real_needs_input_block_creates_one_auto_question(env, live_board):
    """block_task(kind=needs_input) from the real Hermes code, then the hook as Hermes would call it."""
    from cockpit_core import hooks
    from conftest import write_config

    path, task_id = live_board
    qa_cockpit = env["root"] / "profiles" / "qa" / "cockpit"
    write_config(qa_cockpit, "instance: Test\n")
    for _ in range(2):
        hooks.on_blocked(task_id=task_id, board="itest", assignee="qa", run_id=None, profile_name="qa",
                         reason="needs a decision")
    items = Store(qa_cockpit).list_questions("open")
    assert len(items) == 1 and items[0]["auto"] is True and items[0]["title"] == "needs a decision"
    with closing(kanban_db_connect.connect(db_path=path)) as conn:
        assert kanban_db.unblock_task(conn, task_id)
    hooks.on_updated(task_id=task_id, board="itest", assignee="qa", run_id=None, profile_name="qa",
                     changed_fields=["status"])
    assert Store(qa_cockpit).list_questions("open") == []


@pytest.mark.skipif(not shutil.which("hermes"), reason="hermes CLI not on PATH")
def test_cli_transport_comments_and_unblocks(env, live_board):
    path, task_id = live_board
    cfg = normalize({"delivery": {"kanban": "cli"}})
    store = Store(env["cockpit"])
    question = store.answer(_question(env, task_id)["id"], text="go via cli")
    result = delivery.plan_delivery(question, cfg)
    assert result["status"] == "delivered", result
    status, comments = _status_and_comment(path, task_id)
    assert status != "blocked" and comments[-1].endswith("go via cli")
