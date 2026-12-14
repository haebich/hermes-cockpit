"""Cockpit inbox store: questions, topics, todos and an event log under one cockpit home.

Several agents (different Hermes profiles) write the same home, so every mutation runs under
an exclusive file lock and replaces the JSON file atomically.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from .util import clip, file_lock, now, read_json, write_json

QUESTION_STATUSES = ("open", "answered", "withdrawn")
TOPIC_STATUSES = ("ok", "warn", "bad", "info", "idle")
SOURCE_TYPES = ("chat", "kanban", "none")
TODO_STATES = ("open", "done", "ignored")
_URL_RE = re.compile(r"^https?://", re.I)
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")


def todo_state(item: dict) -> str:
    """State of a todo; items written before ``state`` existed only carry ``done``."""
    state = item.get("state")
    if state in TODO_STATES:
        return state
    return "done" if item.get("done") else "open"


class StoreError(ValueError):
    pass


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return slug[:48] or "topic"


def _option_key(index: int) -> str:
    return chr(ord("A") + index) if index < 26 else f"O{index + 1}"


def normalize_options(options: Optional[Iterable[Any]]) -> list[dict]:
    result: list[dict] = []
    for index, raw in enumerate(options or []):
        if isinstance(raw, str):
            raw = {"label": raw}
        if not isinstance(raw, dict) or not str(raw.get("label", "")).strip():
            raise StoreError(f"option {index + 1} needs a label")
        result.append({
            "key": str(raw.get("key") or _option_key(index)),
            "label": clip(raw["label"], 200),
            "consequence": clip(raw.get("consequence", ""), 1000),
            "recommended": bool(raw.get("recommended", False)),
        })
    keys = [o["key"] for o in result]
    if len(set(keys)) != len(keys):
        raise StoreError("option keys must be unique")
    return result


def normalize_links(links: Optional[Iterable[Any]]) -> list[dict]:
    result = []
    for raw in links or []:
        if isinstance(raw, str):
            if _URL_RE.match(raw.strip()):
                raw = {"label": raw.strip(), "url": raw.strip()}
            else:
                label, _, url = raw.partition("=")
                raw = {"label": label.strip(), "url": url.strip()}
        if not isinstance(raw, dict):
            raise StoreError("link must be an object with label and url")
        url = str(raw.get("url", "")).strip()
        if not _URL_RE.match(url):
            raise StoreError(f"link url must start with http(s)://: {url!r}")
        result.append({"label": clip(raw.get("label") or url, 120), "url": url})
    return result


def normalize_source(source: Optional[dict]) -> dict:
    source = dict(source or {})
    kind = str(source.get("type") or "none")
    if kind not in SOURCE_TYPES:
        raise StoreError(f"source.type must be one of {SOURCE_TYPES}")
    out = {"type": kind, "agent": str(source.get("agent") or "").strip()}
    if kind == "chat":
        if not str(source.get("session_id") or "").strip():
            raise StoreError("chat source needs session_id")
        out["session_id"] = str(source["session_id"]).strip()
        out["profile"] = str(source.get("profile") or "").strip()
    elif kind == "kanban":
        if not str(source.get("task_id") or "").strip():
            raise StoreError("kanban source needs task_id")
        out["task_id"] = str(source["task_id"]).strip()
        out["board"] = str(source.get("board") or "").strip()
    return out


def same_card(source: dict, task_id: str, board: str) -> bool:
    """Kanban source of the card (task_id, board). An empty board on either side matches any board:
    agents asking without ``HERMES_KANBAN_BOARD`` still count as the same card."""
    if (source or {}).get("type") != "kanban" or source.get("task_id") != task_id:
        return False
    mine, theirs = _board(source.get("board")), _board(board)
    return not mine or not theirs or mine == theirs


def _board(value: Any) -> str:
    return str(value or "").strip().lower()


class Store:
    def __init__(self, home: Path):
        self.home = Path(home)
        self.lock_path = self.home / ".cockpit.lock"
        self.inbox_path = self.home / "inbox.json"
        self.topics_path = self.home / "topics.json"
        self.todo_path = self.home / "todo.json"
        self.events_path = self.home / "events.jsonl"

    # -- internals -------------------------------------------------------------------------

    def _inbox(self) -> dict:
        data = read_json(self.inbox_path, {})
        data.setdefault("next_id", 1)
        data.setdefault("questions", [])
        return data

    def _todo(self) -> dict:
        data = read_json(self.todo_path, {})
        data.setdefault("next_id", 1)
        data.setdefault("items", [])
        return data

    def _topics(self) -> dict:
        data = read_json(self.topics_path, {})
        data.setdefault("topics", [])
        return data

    def _event(self, kind: str, **data: Any) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        record = {"ts": now(), "kind": kind, **data}
        with open(self.events_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    # -- questions -------------------------------------------------------------------------

    def ask(self, *, title: str, topic: str = "", context_md: str = "", options: Any = None,
            source: Optional[dict] = None, links: Any = None, prefix: str = "F", auto: bool = False,
            mirror: Optional[dict] = None) -> Optional[dict]:
        """Add a question.

        ``auto=True`` (hook-generated) returns ``None`` instead of adding a duplicate when an open
        question for the same card or the same mirrored prompt exists. A question the agent asks for a
        card takes over an open auto question of that card: same id, new content.
        """
        if not str(title or "").strip():
            raise StoreError("title is required")
        question = {
            "title": clip(title, 300),
            "topic": str(topic or "").strip(),
            "context_md": str(context_md or "").strip()[:20000],
            "options": normalize_options(options),
            "source": normalize_source(source),
            "links": normalize_links(links),
            "status": "open",
            "asked_at": now(),
            "answer": None,
            "auto": bool(auto),
        }
        if mirror:
            question["mirror"] = {"kind": str(mirror.get("kind") or ""), "request_id": str(mirror.get("request_id") or "")}
        src = question["source"]
        with file_lock(self.lock_path):
            inbox = self._inbox()
            open_items = [q for q in inbox["questions"] if q.get("status") == "open"]
            if auto:
                if src["type"] == "kanban" and any(same_card(q.get("source") or {}, src["task_id"], src["board"])
                                                   for q in open_items):
                    return None
                if mirror and any((q.get("mirror") or {}).get("request_id") == question["mirror"]["request_id"]
                                  for q in open_items):
                    return None
            elif src["type"] == "kanban":
                taken = next((q for q in open_items if q.get("auto")
                              and same_card(q.get("source") or {}, src["task_id"], src["board"])), None)
                if taken is not None:
                    keep = {"id": taken["id"], "asked_at": taken.get("asked_at"), "replaced_auto_at": now()}
                    taken.clear()
                    taken.update({**question, **keep})
                    write_json(self.inbox_path, inbox)
                    self._event("asked", id=taken["id"], topic=taken["topic"], agent=src["agent"], replaced_auto=True)
                    return taken
            question["id"] = f"{prefix}-{inbox['next_id']}"
            inbox["next_id"] += 1
            inbox["questions"].append(question)
            write_json(self.inbox_path, inbox)
            self._event("asked", id=question["id"], topic=question["topic"], agent=question["source"]["agent"])
        return question

    def get(self, qid: str) -> Optional[dict]:
        return next((q for q in self._inbox()["questions"] if q["id"] == qid), None)

    def list_questions(self, status: Optional[str] = None, topic: Optional[str] = None) -> list[dict]:
        items = self._inbox()["questions"]
        if status and status != "all":
            items = [q for q in items if q.get("status") == status]
        if topic:
            items = [q for q in items if q.get("topic") == topic]
        return items

    def _mutate_question(self, qid: str, fn) -> dict:
        with file_lock(self.lock_path):
            inbox = self._inbox()
            question = next((q for q in inbox["questions"] if q["id"] == qid), None)
            if question is None:
                raise KeyError(qid)
            fn(question)
            write_json(self.inbox_path, inbox)
            return question

    def answer(self, qid: str, *, text: str = "", option: Optional[str] = None, by: str = "user",
               allow_reanswer: bool = False) -> dict:
        text = str(text or "").strip()
        state: dict = {}

        def apply(question: dict) -> None:
            if question["status"] == "withdrawn":
                raise StoreError(f"{qid} was withdrawn")
            if question["status"] == "answered" and not allow_reanswer:
                raise StoreError(f"{qid} is already answered")
            chosen = None
            if option:
                chosen = next((o for o in question["options"] if o["key"] == option), None)
                if chosen is None:
                    raise StoreError(f"{qid} has no option {option}")
            if chosen is None and not text:
                raise StoreError("answer needs an option or text")
            answered_at = now()
            question["status"] = "answered"
            question["answer"] = {
                "option": chosen["key"] if chosen else None,
                "option_label": chosen["label"] if chosen else None,
                "text": text[:8000],
                "by": by,
                "answered_at": answered_at,
                "delivery": {"status": "pending", "channel": None, "detail": ""},
            }
            state["latency"] = answered_at - float(question.get("asked_at") or answered_at)

        question = self._mutate_question(qid, apply)
        with file_lock(self.lock_path):
            self._event("answered", id=qid, topic=question.get("topic", ""), by=by, latency=state["latency"])
        return question

    def set_delivery(self, qid: str, *, status: str, channel: Optional[str], detail: str = "",
                     extra: Optional[dict] = None) -> dict:
        def apply(question: dict) -> None:
            if not question.get("answer"):
                raise StoreError(f"{qid} has no answer")
            delivery = {"status": status, "channel": channel, "detail": clip(detail, 2000), "at": now()}
            if extra:
                delivery.update(extra)
            question["answer"]["delivery"] = delivery

        return self._mutate_question(qid, apply)

    def withdraw(self, qid: str, reason: str = "") -> dict:
        def apply(question: dict) -> None:
            if question["status"] != "open":
                raise StoreError(f"{qid} is not open")
            question["status"] = "withdrawn"
            question["withdrawn"] = {"at": now(), "reason": clip(reason, 500)}

        question = self._mutate_question(qid, apply)
        with file_lock(self.lock_path):
            self._event("withdrawn", id=qid)
        return question

    def withdraw_auto_for_card(self, task_id: str, board: str, reason: str) -> list[str]:
        """Withdraw open AUTO questions of a card; questions the agent asked stay open."""
        closed: list[str] = []
        with file_lock(self.lock_path):
            inbox = self._inbox()
            for q in inbox["questions"]:
                if q.get("status") == "open" and q.get("auto") and same_card(q.get("source") or {}, task_id, board):
                    q["status"] = "withdrawn"
                    q["withdrawn"] = {"at": now(), "reason": clip(reason, 500), "by": "hook"}
                    closed.append(q["id"])
            if closed:
                write_json(self.inbox_path, inbox)
                for qid in closed:
                    self._event("withdrawn", id=qid, auto=True)
        return closed

    def settle_mirror(self, request_id: str, *, answered: bool, note: str) -> Optional[str]:
        """Close the open question mirroring a chat prompt: answered in the chat, or withdrawn."""
        with file_lock(self.lock_path):
            inbox = self._inbox()
            q = next((q for q in inbox["questions"] if q.get("status") == "open"
                      and (q.get("mirror") or {}).get("request_id") == request_id), None)
            if q is None:
                return None
            stamp = now()
            if answered:
                q["status"] = "answered"
                q["answer"] = {"option": None, "option_label": None, "text": note, "by": "chat", "answered_at": stamp,
                               "delivery": {"status": "external", "channel": "chat", "detail": note, "at": stamp}}
            else:
                q["status"] = "withdrawn"
                q["withdrawn"] = {"at": stamp, "reason": clip(note, 500), "by": "hook"}
            write_json(self.inbox_path, inbox)
            self._event("answered" if answered else "withdrawn", id=q["id"], mirror=True)
            return q["id"]

    # -- topics ----------------------------------------------------------------------------

    def set_topic(self, topic_id: Optional[str], *, title: Optional[str] = None, status: Optional[str] = None,
                  next_step: Optional[str] = None, links: Any = None, order: Optional[int] = None) -> dict:
        if status is not None and status not in TOPIC_STATUSES:
            raise StoreError(f"status must be one of {TOPIC_STATUSES}")
        topic_id = topic_id or (slugify(title) if title else None)
        if not topic_id or not _ID_RE.match(topic_id):
            raise StoreError("topic needs a valid id (letters, digits, - _ . :)")
        with file_lock(self.lock_path):
            data = self._topics()
            topic = next((t for t in data["topics"] if t["id"] == topic_id), None)
            if topic is None:
                topic = {"id": topic_id, "title": title or topic_id, "status": "info", "next": "", "links": []}
                data["topics"].append(topic)
            if title is not None:
                topic["title"] = clip(title, 200)
            if status is not None:
                topic["status"] = status
            if next_step is not None:
                topic["next"] = clip(next_step, 500)
            if links is not None:
                topic["links"] = normalize_links(links)
            if order is not None:
                topic["order"] = int(order)
            topic["updated_at"] = now()
            write_json(self.topics_path, data)
            return topic

    def remove_topic(self, topic_id: str) -> bool:
        with file_lock(self.lock_path):
            data = self._topics()
            before = len(data["topics"])
            data["topics"] = [t for t in data["topics"] if t["id"] != topic_id]
            write_json(self.topics_path, data)
            return len(data["topics"]) != before

    def list_topics(self) -> list[dict]:
        topics = self._topics()["topics"]
        return sorted(topics, key=lambda t: (t.get("order", 1000), t.get("title", "")))

    # -- todos -----------------------------------------------------------------------------

    def add_todo(self, text: str, *, topic: str = "", note: str = "", by: str = "") -> dict:
        if not str(text or "").strip():
            raise StoreError("todo text is required")
        with file_lock(self.lock_path):
            data = self._todo()
            item = {
                "id": f"T-{data['next_id']}", "text": clip(text, 300), "topic": topic or "",
                "note": clip(note, 200), "by": by, "state": "open", "done": False, "created_at": now(), "done_at": None,
            }
            data["next_id"] += 1
            data["items"].append(item)
            write_json(self.todo_path, data)
            return item

    def set_todo_done(self, todo_id: str, done: bool = True) -> dict:
        return self.set_todo_state(todo_id, "done" if done else "open")

    def set_todo_state(self, todo_id: str, state: str) -> dict:
        if state not in TODO_STATES:
            raise StoreError(f"todo state must be one of {TODO_STATES}")
        with file_lock(self.lock_path):
            data = self._todo()
            item = next((t for t in data["items"] if t["id"] == todo_id), None)
            if item is None:
                raise KeyError(todo_id)
            stamp = now()
            item["state"] = state
            item["done"] = state == "done"
            item["done_at"] = stamp if state == "done" else None
            item["ignored_at"] = stamp if state == "ignored" else None
            write_json(self.todo_path, data)
            self._event({"done": "todo_done", "ignored": "todo_ignored"}.get(state, "todo_reopened"), id=todo_id)
            return item

    def list_todos(self, include_done: bool = False, include_ignored: bool = False) -> list[dict]:
        items = self._todo()["items"]
        return [t for t in items
                if (include_done or not t.get("done")) and (include_ignored or todo_state(t) != "ignored")]

    # -- events ----------------------------------------------------------------------------

    def events(self, since: float = 0.0) -> list[dict]:
        out = []
        try:
            with open(self.events_path, encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if float(record.get("ts", 0)) >= since:
                        out.append(record)
        except FileNotFoundError:
            pass
        return out
