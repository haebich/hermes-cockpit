"""Read-only access to Hermes data: Kanban board DBs and session state.db (``mode=ro``)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Optional
from urllib.request import pathname2url

from .util import clip, hermes_home, hermes_root

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
ACTIVE_STATUSES = ("running", "blocked", "review", "ready")


def connect_ro(path: Path) -> sqlite3.Connection:
    if not Path(path).is_file():
        raise FileNotFoundError(str(path))
    conn = sqlite3.connect(f"file:{pathname2url(str(path))}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


# -- kanban -----------------------------------------------------------------------------------

def kanban_home(cfg: Optional[dict] = None) -> Path:
    configured = ((cfg or {}).get("kanban") or {}).get("home")
    if configured:
        return Path(configured).expanduser()
    env = os.environ.get("HERMES_KANBAN_HOME", "").strip()
    return Path(env).expanduser() if env else hermes_root()


def board_db_path(home: Path, board: Optional[str]) -> Path:
    board = (board or "default").strip().lower()
    if board == "default":
        return Path(home) / "kanban.db"
    if not _SLUG_RE.match(board):
        raise ValueError(f"invalid board slug: {board!r}")
    return Path(home) / "kanban" / "boards" / board / "kanban.db"


def task_summary(conn: sqlite3.Connection, task_id: str) -> Optional[dict]:
    row = conn.execute("SELECT id, title, status, assignee FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def recent_comments(conn: sqlite3.Connection, task_id: str, limit: int, max_chars: int) -> list[dict]:
    rows = conn.execute(
        "SELECT author, body, created_at FROM task_comments WHERE task_id = ? ORDER BY id DESC LIMIT ?",
        (task_id, max(0, int(limit))),
    ).fetchall()
    return [{"role": "comment", "author": r["author"], "text": clip(r["body"], max_chars), "ts": r["created_at"]}
            for r in reversed(rows)]


def agents_overview(conn: sqlite3.Connection, assignees: Optional[list] = None) -> list[dict]:
    rows = conn.execute(
        "SELECT id, title, status, assignee, started_at, created_at FROM tasks "
        f"WHERE status IN ({','.join('?' * len(ACTIVE_STATUSES))}) AND assignee IS NOT NULL AND assignee != '' "
        "ORDER BY started_at DESC, created_at DESC",
        ACTIVE_STATUSES,
    ).fetchall()
    by_agent: dict[str, dict] = {}
    for name in assignees or []:
        by_agent[str(name)] = {"name": str(name), "running": [], "blocked": [], "review": [], "ready": []}
    for row in rows:
        agent = by_agent.setdefault(row["assignee"], {"name": row["assignee"], "running": [], "blocked": [],
                                                       "review": [], "ready": []})
        agent[row["status"]].append({"id": row["id"], "title": row["title"]})
    result = []
    for agent in by_agent.values():
        if agent["running"]:
            state, work = "ok", agent["running"][0]
        elif agent["blocked"]:
            state, work = "warn", agent["blocked"][0]
        elif agent["review"]:
            state, work = "info", agent["review"][0]
        else:
            state, work = "idle", (agent["ready"][0] if agent["ready"] else None)
        result.append({
            "name": agent["name"], "status": state, "task": work,
            "counts": {k: len(agent[k]) for k in ("running", "blocked", "review", "ready")},
        })
    order = {name: i for i, name in enumerate(assignees or [])}
    result.sort(key=lambda a: (order.get(a["name"], 1000), a["name"]))
    return result


# -- chat sessions ----------------------------------------------------------------------------

def state_db_path(profile: Optional[str], cfg: Optional[dict] = None) -> Path:
    configured = ((cfg or {}).get("context") or {}).get("profiles_root")
    root = Path(configured).expanduser() if configured else hermes_root()
    profile = (profile or "").strip()
    if not profile:
        return hermes_home() / "state.db"
    if profile == "default":
        return root / "state.db"
    if not _PROFILE_RE.match(profile):
        raise ValueError(f"invalid profile name: {profile!r}")
    return root / "profiles" / profile / "state.db"


def _message_text(content: Any) -> str:
    if content is None:
        return ""
    text = str(content)
    stripped = text.lstrip()
    if stripped.startswith("[") or stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            return text
        parts = parsed if isinstance(parsed, list) else [parsed]
        texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") in (None, "text")]
        return "\n".join(t for t in texts if t) or ""
    return text


def chat_excerpt(db_path: Path, session_id: str, before_ts: float, limit: int, max_chars: int) -> list[dict]:
    with closing(connect_ro(db_path)) as conn:
        cols = _columns(conn, "messages")
        where = ["session_id = ?", "role IN ('user', 'assistant')", "timestamp <= ?"]
        if "display_kind" in cols:
            where.append("(display_kind IS NULL OR display_kind != 'hidden')")
        if "tool_calls" in cols:
            where.append("(role = 'user' OR tool_calls IS NULL OR tool_calls IN ('', '[]', 'null'))")
        rows = conn.execute(
            f"SELECT role, content, timestamp FROM messages WHERE {' AND '.join(where)} "
            "ORDER BY timestamp DESC, id DESC LIMIT ?",
            (session_id, float(before_ts) + 5.0, max(0, int(limit)) * 4),
        ).fetchall()
    result = []
    for row in rows:
        text = _message_text(row["content"]).strip()
        if not text:
            continue
        result.append({"role": row["role"], "text": clip(text, max_chars), "ts": row["timestamp"]})
        if len(result) >= limit:
            break
    return list(reversed(result))
