"""Deliver a stored answer back to the asking agent.

* Kanban questions: comment on the card, then unblock it when it is blocked. Default transport is
  the public ``hermes kanban`` CLI (``comment`` / ``unblock``); ``api`` uses ``hermes_cli.kanban_db``
  in-process (the module the bundled Kanban dashboard plugin uses, not a published plugin API).
* Chat questions: the backend has no gateway socket. It returns a ``client`` delivery that the
  Desktop plugin completes over the gateway RPC (``session.resume`` + ``prompt.submit``) or by
  the composer / clipboard fallbacks, then reports the outcome back.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from contextlib import closing
from typing import Callable, Optional

from .hermes_data import board_db_path, connect_ro, kanban_home, task_summary
from .util import clip


def compose_message(question: dict, cfg: dict) -> str:
    de = cfg.get("language") == "de"
    head = f"{cfg['delivery']['message_prefix']} {'Antwort auf' if de else 'Answer to'} {question['id']} – {question['title']}"
    return "\n".join([head, *_answer_lines(question, de)])


def _answer_lines(question: dict, de: bool) -> list[str]:
    answer = question.get("answer") or {}
    lines = []
    if answer.get("option"):
        lines.append(f"{'Gewählt' if de else 'Chosen'}: {answer['option']} – {answer.get('option_label') or ''}".rstrip())
    if answer.get("text"):
        lines.append(answer["text"])
    return lines


def compose_combined(questions: list[dict], cfg: dict) -> str:
    """One message for several answers to the same recipient; a single answer reads as before."""
    if len(questions) == 1:
        return compose_message(questions[0], cfg)
    de = cfg.get("language") == "de"
    ids = ", ".join(q["id"] for q in questions)
    blocks = [f"{cfg['delivery']['message_prefix']} {'Antworten auf' if de else 'Answers to'} {ids}"]
    for question in questions:
        blocks.append("\n".join([f"{question['id']} – {question['title']}", *_answer_lines(question, de)]))
    return "\n\n".join(blocks)


def submission_id(question: dict) -> str:
    answer = question.get("answer") or {}
    stamp = int(float(answer.get("answered_at") or 0) * 1000)
    return f"cockpit-{question['id']}-{stamp}"


def group_submission_id(questions: list[dict]) -> str:
    if len(questions) == 1:
        return submission_id(questions[0])
    stamp = max(int(float((q.get("answer") or {}).get("answered_at") or 0) * 1000) for q in questions)
    return f"cockpit-{'+'.join(q['id'] for q in questions)}-{stamp}"


def recipient_key(question: dict, cfg: dict) -> tuple:
    """Answers with the same key go out as one message (chat session) or one comment (card)."""
    source = question.get("source") or {}
    if source.get("type") == "chat":
        return ("chat", cfg.get("_agent") or source.get("profile") or "", source.get("session_id"))
    if source.get("type") == "kanban":
        return ("kanban", _board(question, cfg), source.get("task_id"))
    return ("none", question["id"])


def _hermes_argv(cfg: dict) -> list[str]:
    configured = cfg["delivery"].get("hermes_bin")
    if configured:
        return [configured]
    found = shutil.which("hermes")
    return [found] if found else [sys.executable, "-m", "hermes_cli.main"]


def _board(question: dict, cfg: dict) -> str:
    return question["source"].get("board") or cfg["kanban"].get("default_board") or "default"


def _task_status(question: dict, cfg: dict) -> Optional[str]:
    try:
        path = board_db_path(kanban_home(cfg), _board(question, cfg))
        with closing(connect_ro(path)) as conn:
            task = task_summary(conn, question["source"]["task_id"])
        return task["status"] if task else None
    except Exception:  # noqa: BLE001 - status is advisory; delivery still tries
        return None


def deliver_kanban_cli(question: dict, message: str, cfg: dict,
                       run: Optional[Callable[..., subprocess.CompletedProcess]] = None) -> dict:
    run = run or subprocess.run
    task_id = question["source"]["task_id"]
    board = _board(question, cfg)
    base = [*_hermes_argv(cfg), "kanban", "--board", board]
    author = cfg["delivery"]["author"]

    def call(args: list[str]) -> subprocess.CompletedProcess:
        return run([*base, *args], capture_output=True, text=True, timeout=60, check=False)

    proc = call(["comment", "--author", author, "--", task_id, message])
    if proc.returncode != 0:
        return {"status": "failed", "channel": "kanban",
                "detail": f"comment failed: {clip(proc.stderr or proc.stdout, 400)}"}
    steps = [f"comment on {task_id} ({board})"]
    if cfg["delivery"]["kanban_unblock"]:
        status = _task_status(question, cfg)
        if status in ("blocked", None):
            proc = call(["unblock", "--", task_id])
            if proc.returncode == 0:
                steps.append("unblocked")
            elif status == "blocked":
                return {"status": "partial", "channel": "kanban",
                        "detail": f"commented, unblock failed: {clip(proc.stderr or proc.stdout, 400)}"}
        else:
            steps.append(f"not unblocked (status {status})")
    return {"status": "delivered", "channel": "kanban", "detail": ", ".join(steps)}


def deliver_kanban_api(question: dict, message: str, cfg: dict) -> dict:
    try:
        from hermes_cli import kanban_db, kanban_db_connect
    except ImportError as exc:
        return {"status": "failed", "channel": "kanban", "detail": f"hermes_cli not importable: {exc}"}
    task_id = question["source"]["task_id"]
    board = _board(question, cfg)
    path = board_db_path(kanban_home(cfg), board)
    try:
        with closing(kanban_db_connect.connect(db_path=path)) as conn:
            kanban_db.add_comment(conn, task_id, author=cfg["delivery"]["author"], body=message)
            steps = [f"comment on {task_id} ({board})"]
            if cfg["delivery"]["kanban_unblock"]:
                row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
                status = row[0] if row else None
                if status == "blocked" and kanban_db.unblock_task(conn, task_id):
                    steps.append("unblocked")
                elif status != "blocked":
                    steps.append(f"not unblocked (status {status})")
        return {"status": "delivered", "channel": "kanban", "detail": ", ".join(steps)}
    except Exception as exc:  # noqa: BLE001 - report any board failure to the UI
        return {"status": "failed", "channel": "kanban", "detail": clip(str(exc), 400)}


def plan_delivery(question: dict, cfg: dict, *, kanban_cli: Optional[Callable[..., dict]] = None,
                  kanban_api: Optional[Callable[..., dict]] = None) -> dict:
    """Deliver server-side where possible; otherwise describe what the client must do."""
    return plan_group_delivery([question], cfg, kanban_cli=kanban_cli, kanban_api=kanban_api)


def plan_group_delivery(questions: list[dict], cfg: dict, *, kanban_cli: Optional[Callable[..., dict]] = None,
                        kanban_api: Optional[Callable[..., dict]] = None) -> dict:
    """Like ``plan_delivery`` for answers that share one ``recipient_key``: one message for all."""
    kanban_cli = kanban_cli or deliver_kanban_cli
    kanban_api = kanban_api or deliver_kanban_api
    question = questions[0]
    source = question["source"]
    message = compose_combined(questions, cfg)
    if source["type"] == "kanban":
        mode = cfg["delivery"]["kanban"]
        if mode == "off":
            return {"status": "stored", "channel": None, "detail": "kanban delivery disabled"}
        return (kanban_api if mode == "api" else kanban_cli)(question, message, cfg)
    if source["type"] == "chat":
        mode = cfg["delivery"]["chat"]
        if mode == "off":
            return {"status": "stored", "channel": None, "detail": "chat delivery disabled"}
        return {
            "status": "client", "channel": "chat", "detail": f"client delivery via {mode}",
            "client": {"mode": mode, "session_id": source["session_id"], "profile": cfg.get("_agent") or source.get("profile") or "",
                       "text": message, "submission_id": group_submission_id(questions)},
        }
    return {"status": "stored", "channel": None, "detail": "no source; agent reads it with `cockpit list`"}
