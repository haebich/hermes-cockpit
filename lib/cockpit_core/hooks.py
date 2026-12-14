"""Plugin hooks: questions land in the cockpit even when an agent forgets ``cockpit ask``.

Hermes calls these with keyword arguments (``hermes_cli.plugins.invoke_hook``). Every entry point is
wrapped by :func:`guarded`: nothing ever propagates into Hermes, a failure is one WARNING with the
hook name and the exception type (never task or chat content). Work per call is local and small:
one read-only SQLite query and one locked JSON write at most, no network.

Which Hermes hooks fire when (checked against hermes_cli/kanban_db.py):

* ``kanban_task_blocked`` (block_task) carries ``reason``; the block kind is stored in
  ``tasks.block_kind`` in the same transaction, so it is read back from the board.
* ``on_kanban_task_updated`` only fires for field edits / reassignments (notify_task_updated), NOT
  for block, unblock, claim, completion or archive.
* ``kanban_task_claimed`` / ``kanban_task_completed`` mean the card is no longer blocked.
* unblock and archive fire no hook at all: the inbox read catches those up (coremods.inbox).
* ``on_human_input_request`` / ``on_human_input_resolved`` fire for clarify, sudo, approval and MCP
  elicitation; only ``kind == "clarify"`` is mirrored. The payload carries no choices and never the
  human's answer.
"""

from __future__ import annotations

import functools
import json
import logging
import re
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Optional

from .config import load_config
from .hermes_data import board_db_path, connect_ro, kanban_home
from .store import Store
from .util import clip, cockpit_home, hermes_home, hermes_root

logger = logging.getLogger("hermes_plugins.cockpit")

AUTO_NOTE = "_Automatisch aus Kartenblock erzeugt._"
NOT_BLOCKED = "Karte nicht mehr blockiert"
CHAT_ANSWERED = "im Chat beantwortet"
_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_TASK_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
_BOARD_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def guarded(name: str) -> Callable:
    """Hook wrapper: never raise into Hermes, never log content, always return None."""
    def wrap(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def run(**kwargs: Any) -> None:
            try:
                fn(**kwargs)
            except Exception as exc:  # noqa: BLE001 - observers must never break agent work
                logger.warning("cockpit hook %s skipped (%s)", name, type(exc).__name__)
            return None
        return run
    return wrap


# -- where things live -------------------------------------------------------------------------

def _profile_home(name: str) -> Optional[Path]:
    if not isinstance(name, str) or not _PROFILE_RE.match(name):
        return None
    root = hermes_root()
    return root if name == "default" else root / "profiles" / name


def _cockpit_of(profile: str) -> Optional[tuple[Path, dict]]:
    """(cockpit home, config) of a profile that has a cockpit (a cockpit.yaml/json), else None."""
    home = _profile_home(profile)
    if home is None:
        return None
    data = cockpit_home(home=home)
    if not ((data / "cockpit.yaml").is_file() or (data / "cockpit.json").is_file()):
        return None
    return data, load_config(data)


def _assignee_cockpit(assignee: Any) -> Optional[tuple[Path, dict]]:
    return _cockpit_of(assignee) if isinstance(assignee, str) and assignee else None


def _session_profile() -> str:
    home = hermes_home()
    return home.name if home.parent.name == "profiles" else "default"


def _session_cockpit() -> Optional[tuple[str, Path, dict]]:
    profile = _session_profile()
    found = _cockpit_of(profile)
    return (profile, *found) if found else None


def _card_args(task_id: Any, board: Any) -> Optional[tuple[str, str]]:
    board = (board if isinstance(board, str) and board else "default").strip().lower()
    if not isinstance(task_id, str) or not _TASK_RE.match(task_id) or not _BOARD_RE.match(board):
        return None
    return task_id, board


def read_card(cfg: dict, board: str, task_id: str) -> Optional[dict]:
    """status, title, block_kind and the latest block reason, read-only. None when unknown."""
    path = board_db_path(kanban_home(cfg), board)
    if not path.is_file():
        return None
    with closing(connect_ro(path)) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
        kind_col = "block_kind" if "block_kind" in cols else "NULL AS block_kind"
        row = conn.execute(f"SELECT status, title, {kind_col} FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        event = conn.execute("SELECT payload FROM task_events WHERE task_id = ? AND kind = 'blocked' "
                             "ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()
    reason = ""
    if event and event["payload"]:
        try:
            reason = str((json.loads(event["payload"]) or {}).get("reason") or "")
        except (ValueError, AttributeError):
            reason = ""
    return {"status": row["status"], "title": row["title"], "block_kind": row["block_kind"], "reason": reason}


# -- kanban ------------------------------------------------------------------------------------

def _first_line(text: str) -> str:
    return next((line.strip() for line in (text or "").splitlines() if line.strip()), "")


def _auto_question(cockpit: Path, cfg: dict, assignee: str, board: str, task_id: str, card: dict,
                   reason: str) -> Optional[dict]:
    reason = (reason or card.get("reason") or "").strip()
    title = clip(_first_line(reason) or f"Karte {task_id} wartet auf Eingabe", 140)
    limit = max(0, int(cfg["context"]["max_chars"]))
    parts = [f"**Karte:** {clip(card.get('title') or task_id, 200)} (`{task_id}`, Board `{board}`)"]
    if reason:
        parts.append(clip(reason, limit) if limit else reason)
    parts.append(AUTO_NOTE)
    return Store(cockpit).ask(
        title=title, context_md="\n\n".join(parts), options=[], auto=True,
        source={"type": "kanban", "agent": assignee, "task_id": task_id, "board": board},
        prefix=cfg["inbox"]["id_prefix"],
    )


def on_blocked(task_id: Any = None, board: Any = None, assignee: Any = None, reason: Any = None, **_: Any) -> None:
    card_args = _card_args(task_id, board)
    target = _assignee_cockpit(assignee) if card_args else None
    if target is None:
        return
    cockpit, cfg = target
    task_id, board = card_args
    card = read_card(cfg, board, task_id) if cfg["hooks"]["kanban_blocked"] else None
    if card and card["status"] == "blocked" and card["block_kind"] == "needs_input":
        _auto_question(cockpit, cfg, assignee, board, task_id, card, str(reason or ""))


def on_moved_on(task_id: Any = None, board: Any = None, assignee: Any = None, **_: Any) -> None:
    """claimed / completed: the card is not blocked any more."""
    card_args = _card_args(task_id, board)
    target = _assignee_cockpit(assignee) if card_args else None
    if target is None or not target[1]["hooks"]["auto_close"]:
        return
    Store(target[0]).withdraw_auto_for_card(*card_args, NOT_BLOCKED)


def on_updated(task_id: Any = None, board: Any = None, assignee: Any = None, **_: Any) -> None:
    """Field edits (incl. a status set from the dashboard): mirror a needs_input block, close otherwise."""
    card_args = _card_args(task_id, board)
    target = _assignee_cockpit(assignee) if card_args else None
    if target is None:
        return
    cockpit, cfg = target
    task_id, board = card_args
    card = read_card(cfg, board, task_id)
    if card is None:
        return
    if card["status"] == "blocked":
        if card["block_kind"] == "needs_input" and cfg["hooks"]["kanban_blocked"]:
            _auto_question(cockpit, cfg, assignee, board, task_id, card, "")
    elif cfg["hooks"]["auto_close"]:
        Store(cockpit).withdraw_auto_for_card(task_id, board, NOT_BLOCKED)


# -- clarify mirror ------------------------------------------------------------------------------

def on_human_input_request(kind: Any = None, request_id: Any = None, session_id: Any = None, prompt: Any = None,
                           **_: Any) -> None:
    if kind != "clarify" or not isinstance(request_id, str) or not request_id or not session_id:
        return
    target = _session_cockpit()
    if target is None:
        return
    profile, cockpit, cfg = target
    if not cfg["hooks"]["clarify_mirror"]:
        return
    prompt = str(prompt or "")  # force-redacted by Hermes; the only content stored
    context = ("Rückfrage im Chat (clarify). Bitte im Chat beantworten: eine Antwort hier erreicht den wartenden "
               "Agenten nicht, sie wird ihm nur als Nachricht in die Session zugestellt.")
    if len([line for line in prompt.splitlines() if line.strip()]) > 1:
        context = clip(prompt, 4000) + "\n\n" + context
    Store(cockpit).ask(
        title=clip(_first_line(prompt) or "Rückfrage im Chat", 140), context_md=context, options=[], auto=True,
        source={"type": "chat", "agent": profile, "session_id": str(session_id), "profile": profile},
        mirror={"kind": "clarify", "request_id": request_id}, prefix=cfg["inbox"]["id_prefix"],
    )


def on_human_input_resolved(kind: Any = None, request_id: Any = None, outcome: Any = None, **_: Any) -> None:
    if kind != "clarify" or not isinstance(request_id, str) or not request_id:
        return
    target = _session_cockpit()
    if target is None:
        return  # settled regardless of clarify_mirror: a mirror made before switching off must not dangle
    answered = outcome == "submitted"
    Store(target[1]).settle_mirror(request_id, answered=answered,
                                   note=CHAT_ANSWERED if answered else f"im Chat nicht beantwortet ({clip(outcome, 40)})")


HOOKS: dict[str, Callable] = {
    "kanban_task_blocked": on_blocked,
    "kanban_task_claimed": on_moved_on,
    "kanban_task_completed": on_moved_on,
    "on_kanban_task_updated": on_updated,
    "on_human_input_request": on_human_input_request,
    "on_human_input_resolved": on_human_input_resolved,
}


def register(ctx: Any) -> None:
    for name, handler in HOOKS.items():
        ctx.register_hook(name, guarded(name)(_late(handler.__name__)))


def _late(attr: str) -> Callable:
    """Look the handler up at call time (tests and hot reload can swap module functions)."""
    def call(**kwargs: Any) -> None:
        globals()[attr](**kwargs)
    return call
