"""Payloads of the built-in modules: inbox, topics, todo, agents, score."""

from __future__ import annotations

import re
from contextlib import closing
from datetime import datetime, timedelta, tzinfo
from typing import Optional

from .hermes_data import agents_overview, board_db_path, connect_ro, kanban_home
from .store import Store, todo_state
from .util import clip, now

_MD_STRIP = re.compile(r"[*_`#>\[\]]|\(https?://[^)]*\)")
IGNORED_SHOWN = 20


def _tz(cfg: dict) -> Optional[tzinfo]:
    name = cfg.get("timezone")
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - unknown zone falls back to host local time
        return None


def _day(ts: float, tz: Optional[tzinfo]):
    return datetime.fromtimestamp(ts, tz).date()


def summary_of(context_md: str, limit: int = 240) -> str:
    first = next((p for p in re.split(r"\n\s*\n", context_md or "") if p.strip()), "")
    return clip(" ".join(_MD_STRIP.sub("", first).split()), limit)


def topic_titles(store: Store) -> dict:
    return {t["id"]: t["title"] for t in store.list_topics()}


NOT_BLOCKED = "Karte nicht mehr blockiert"


def _card_statuses(questions: list[dict], cfg: dict) -> dict:
    """{(board, task_id): status} for open kanban questions, read-only; unknown cards are left out."""
    wanted: dict[str, set] = {}
    for q in questions:
        src = q.get("source") or {}
        if src.get("type") == "kanban" and src.get("task_id"):
            board = (src.get("board") or cfg["kanban"].get("default_board") or "default").strip().lower()
            wanted.setdefault(board, set()).add(src["task_id"])
    found: dict = {}
    for board, ids in wanted.items():
        try:
            with closing(connect_ro(board_db_path(kanban_home(cfg), board))) as conn:
                marks = ",".join("?" * len(ids))
                for row in conn.execute(f"SELECT id, status FROM tasks WHERE id IN ({marks})", tuple(ids)):
                    found[(board, row["id"])] = row["status"]
        except Exception:  # noqa: BLE001 - no board, no hint; the inbox itself must render
            continue
    return found


def _reconcile_cards(store: Store, cfg: dict, open_items: list[dict]) -> tuple[list[dict], set]:
    """Hermes fires no hook on unblock/archive: close stale AUTO questions here, flag the others."""
    statuses = _card_statuses(open_items, cfg)
    keep, unblocked = [], set()
    for q in open_items:
        src = q.get("source") or {}
        board = (src.get("board") or cfg["kanban"].get("default_board") or "default").strip().lower()
        status = statuses.get((board, src.get("task_id")))
        if status is None or status == "blocked":
            keep.append(q)
        elif q.get("auto") and cfg.get("hooks", {}).get("auto_close", True):
            store.withdraw_auto_for_card(src["task_id"], src.get("board") or "", NOT_BLOCKED)
        else:
            keep.append(q)
            unblocked.add(q["id"])
    return keep, unblocked


def inbox(store: Store, cfg: dict, module: dict) -> dict:
    current = now()
    titles = topic_titles(store)
    late_after = cfg["inbox"]["late_after"]
    show_answered = cfg["inbox"]["show_answered"]

    def view(q: dict) -> dict:
        return {
            "id": q["id"], "title": q["title"], "topic": q.get("topic", ""),
            "topic_title": titles.get(q.get("topic", ""), q.get("topic", "")),
            "summary": summary_of(q.get("context_md", "")), "has_context": bool(q.get("context_md")),
            "options": q.get("options", []), "links": q.get("links", []), "source": q.get("source", {}),
            "status": q.get("status"), "asked_at": q.get("asked_at"),
            "late": q.get("status") == "open" and current - float(q.get("asked_at") or current) > late_after,
            "answer": q.get("answer"), "auto": bool(q.get("auto")),
            "card_unblocked": q["id"] in unblocked,
        }

    questions = store.list_questions()
    open_items = sorted((q for q in questions if q.get("status") == "open"),
                        key=lambda q: float(q.get("asked_at") or 0), reverse=True)
    open_items, unblocked = _reconcile_cards(store, cfg, open_items)
    answered = [q for q in questions if q.get("status") == "answered" and q.get("answer")
                and current - float(q["answer"].get("answered_at") or 0) <= show_answered]
    answered.sort(key=lambda q: float(q["answer"].get("answered_at") or 0), reverse=True)
    return {"open": [view(q) for q in open_items], "answered": [view(q) for q in answered],
            "open_count": len(open_items)}


def topics(store: Store, cfg: dict, module: dict) -> dict:
    open_by_topic: dict[str, int] = {}
    for q in store.list_questions("open"):
        open_by_topic[q.get("topic", "")] = open_by_topic.get(q.get("topic", ""), 0) + 1
    items = [{**t, "open_questions": open_by_topic.get(t["id"], 0)} for t in store.list_topics()]
    return {"topics": items}


def todo(store: Store, cfg: dict, module: dict) -> dict:
    tz = _tz(cfg)
    today = _day(now(), tz)
    titles = topic_titles(store)
    everything = store.list_todos(include_done=True, include_ignored=True)
    items = [t for t in everything if todo_state(t) != "ignored"
             and (not t.get("done") or (t.get("done_at") and _day(float(t["done_at"]), tz) == today))]
    ignored = sorted((t for t in everything if todo_state(t) == "ignored"),
                     key=lambda t: float(t.get("ignored_at") or 0), reverse=True)

    def view(t: dict) -> dict:
        return {**t, "state": todo_state(t), "topic_title": titles.get(t.get("topic", ""), t.get("topic", ""))}

    return {"items": [view(t) for t in items], "ignored": [view(t) for t in ignored[:IGNORED_SHOWN]],
            "ignored_count": len(ignored)}


def _board_of(cfg: dict, module: dict) -> str:
    return str(module.get("options", {}).get("board") or cfg["kanban"].get("default_board") or "default")


def agents(store: Store, cfg: dict, module: dict) -> dict:
    board = _board_of(cfg, module)
    assignees = module.get("options", {}).get("assignees") or []
    path = board_db_path(kanban_home(cfg), board)
    with closing(connect_ro(path)) as conn:
        rows = agents_overview(conn, [str(a) for a in assignees])
    return {"board": board, "agents": rows}


def score(store: Store, cfg: dict, module: dict) -> dict:
    tz = _tz(cfg)
    current = now()
    today = _day(current, tz)
    events = store.events(since=current - 60 * 86400)
    answered_today = [e for e in events if e.get("kind") == "answered" and _day(float(e["ts"]), tz) == today]
    latencies = [float(e.get("latency") or 0) for e in answered_today if e.get("latency") is not None]
    avg_latency = sum(latencies) / len(latencies) if latencies else None

    asked_by_day: dict = {}
    answered_same_day: dict = {}
    questions = {q["id"]: q for q in store.list_questions()}
    for q in questions.values():
        day = _day(float(q.get("asked_at") or 0), tz)
        asked_by_day[day] = asked_by_day.get(day, 0) + 1
        answer = q.get("answer") or {}
        if q.get("status") == "withdrawn" or (
                answer.get("answered_at") and _day(float(answer["answered_at"]), tz) == day):
            answered_same_day[day] = answered_same_day.get(day, 0) + 1
    streak = 0
    day = today - timedelta(days=1)
    while day in asked_by_day and answered_same_day.get(day, 0) >= asked_by_day[day]:
        streak += 1
        day -= timedelta(days=1)

    blocked = None
    if module.get("options", {}).get("board") or cfg["kanban"].get("default_board"):
        try:
            board_agents = agents(store, cfg, module)["agents"]
            blocked = sum(1 for a in board_agents if a["counts"]["blocked"] > 0)
        except Exception:  # noqa: BLE001 - the score strip stays usable without a board
            blocked = None
    return {
        "answered_today": len(answered_today),
        "avg_response_seconds": avg_latency,
        "streak_days": streak,
        "open": len([q for q in questions.values() if q.get("status") == "open"]),
        "blocked_agents": blocked,
    }


CORE_BUILDERS = {"inbox": inbox, "topics": topics, "todo": todo, "agents": agents, "score": score}
