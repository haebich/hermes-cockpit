"""Cockpit dashboard plugin backend, mounted by Hermes under ``/api/plugins/cockpit/``.

Every agent (Hermes profile) has its own cockpit under ``<profile home>/cockpit``; nothing is
shared between agents. ``?agent=<profile>`` selects which one a request reads; without it the active
profile is used, falling back to ``cockpit.default_agent`` in the launch profile's config.
Config and inbox are read on every request, so edits apply without a restart.
"""

import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT / "lib") not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT / "lib"))

from cockpit_core import __version__  # noqa: E402
from cockpit_core.config import load_config  # noqa: E402
from cockpit_core.coremods import CORE_BUILDERS  # noqa: E402
from cockpit_core.datamods import DataModules  # noqa: E402
from cockpit_core.delivery import plan_delivery, plan_group_delivery, recipient_key  # noqa: E402
from cockpit_core.hermes_data import (  # noqa: E402
    board_db_path, chat_excerpt, connect_ro, kanban_home, recent_comments, task_summary,
)
from cockpit_core.store import Store, StoreError  # noqa: E402
from cockpit_core.util import clip, cockpit_home, hermes_home, hermes_root, load_yaml_text, now  # noqa: E402

router = APIRouter()

_runners: dict[str, DataModules] = {}
_runners_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cockpit-module")


def _runner(home: Path) -> DataModules:
    key = str(home)
    with _runners_lock:
        if key not in _runners:
            _runners[key] = DataModules(home, PLUGIN_ROOT)
        return _runners[key]


_AGENT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _profile_home(agent: str) -> Path:
    root = hermes_root()
    return root if agent == "default" else root / "profiles" / agent


def _has_cockpit(home: Path) -> bool:
    data = cockpit_home(home=home)
    return (data / "cockpit.yaml").is_file() or (data / "inbox.json").is_file()


def _agents() -> list[str]:
    """Profiles with a cockpit. A profile whose ``cockpit-home`` points at a cockpit another listed
    profile owns is not listed again (same resolved directory = one entry, under its owner)."""
    root = hermes_root()
    candidates = [("default", root)] if _has_cockpit(root) else []
    profiles = root / "profiles"
    if profiles.is_dir():
        candidates += sorted((p.name, p) for p in profiles.iterdir()
                             if p.is_dir() and _AGENT_RE.match(p.name) and _has_cockpit(p))

    def key(home: Path) -> str:
        try:
            return str(cockpit_home(home=home).resolve())
        except OSError:
            return str(cockpit_home(home=home))

    owners = {key(home) for _, home in candidates if not (home / "cockpit-home").is_file()}
    seen: set = set()
    names = []
    for name, home in candidates:
        target = key(home)
        pointer = (home / "cockpit-home").is_file()
        if target in seen or (pointer and target in owners):
            continue
        seen.add(target)
        names.append(name)
    return names


def _active_agent() -> str:
    home, root = hermes_home(), hermes_root()
    return "default" if home == root else home.name


def _configured_default() -> Optional[str]:
    value = os.environ.get("COCKPIT_DEFAULT_AGENT", "").strip()
    if value:
        return value
    try:
        cfg = load_yaml_text((hermes_root() / "config.yaml").read_text(encoding="utf-8")) or {}
        value = ((cfg.get("cockpit") or {}).get("default_agent") or "").strip()
    except Exception:  # noqa: BLE001 - a missing or broken config just means no preference
        return None
    return value or None


def _default_agent(agents: list[str]) -> str:
    """Active profile if it has a cockpit, else the configured default, else the active profile."""
    active = _active_agent()
    for candidate in (active, _configured_default()):
        if candidate in agents:
            return candidate
    return active


def _resolve_agent(agent: Optional[str]) -> str:
    agents = _agents()
    if not agent:
        return _default_agent(agents)
    if not _AGENT_RE.match(agent) or (agent not in agents and agent != _active_agent()):
        raise HTTPException(status_code=404, detail=f"no cockpit for agent {agent}")
    return agent


def _context(agent: Optional[str] = None) -> tuple[Path, dict, Store]:
    name = _resolve_agent(agent)
    home = cockpit_home(home=_profile_home(name))
    cfg = load_config(home)
    cfg["_agent"] = name
    if not cfg.get("agent"):
        cfg["agent"] = name
    return home, cfg, Store(home)


def _public_config(cfg: dict) -> dict:
    return {
        "version": __version__,
        "instance": cfg["instance"], "agent": cfg["agent"], "profile": cfg.get("_agent"),
        "language": cfg["language"],
        "refresh": cfg["refresh"], "ui": cfg["ui"],
        "inbox": {"late_after": cfg["inbox"]["late_after"]},
        "delivery": {"chat": cfg["delivery"]["chat"], "kanban": cfg["delivery"]["kanban"]},
        "modules": [{k: m.get(k) for k in ("id", "kind", "core", "view", "title", "column", "error")}
                    for m in cfg["modules"]],
        "errors": cfg["errors"],
        "config_file": Path(cfg["path"]).name if cfg.get("path") else None,
    }


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, FileNotFoundError):
        return f"not found: {exc}"
    return clip(f"{type(exc).__name__}: {exc}", 400)


def _module_payload(module: dict, cfg: dict, store: Store, runner: DataModules, force: bool) -> dict:
    try:
        if module["kind"] == "invalid":
            return {"ok": False, "data": None, "error": module["error"]}
        if module["kind"] == "core":
            data = CORE_BUILDERS[module["core"]](store, cfg, module)
            return {"ok": True, "data": data, "error": None, "updated_at": now()}
        return runner.get(module, force=force)
    except Exception as exc:  # noqa: BLE001 - one broken module must not break the page
        return {"ok": False, "data": None, "error": _error_text(exc)}


@router.get("/agents")
def get_agents() -> dict:
    agents = _agents()
    default = _default_agent(agents)
    return {"agents": agents if default in agents else [default] + agents, "default": default}


@router.get("/config")
def get_config(agent: Optional[str] = Query(None)) -> dict:
    _, cfg, _ = _context(agent)
    return _public_config(cfg)


@router.get("/overview")
def get_overview(force: bool = Query(False), agent: Optional[str] = Query(None)) -> dict:
    home, cfg, store = _context(agent)
    runner = _runner(home)
    futures = {m["id"]: _pool.submit(_module_payload, m, cfg, store, runner, force) for m in cfg["modules"]}
    modules: dict[str, Any] = {}
    for module_id, future in futures.items():
        try:
            modules[module_id] = future.result(timeout=150)
        except Exception as exc:  # noqa: BLE001
            modules[module_id] = {"ok": False, "data": None, "error": _error_text(exc)}
    return {"config": _public_config(cfg), "modules": modules, "generated_at": now()}


@router.get("/summary")
def get_summary(agent: Optional[str] = Query(None)) -> dict:
    _, cfg, store = _context(agent)
    current = now()
    open_items = store.list_questions("open")
    late = sum(1 for q in open_items if current - float(q.get("asked_at") or current) > cfg["inbox"]["late_after"])
    return {"open": len(open_items), "late": late, "language": cfg["language"]}


@router.get("/modules/{module_id}")
def get_module(module_id: str, force: bool = Query(False), agent: Optional[str] = Query(None)) -> dict:
    home, cfg, store = _context(agent)
    module = next((m for m in cfg["modules"] if m["id"] == module_id), None)
    if module is None:
        raise HTTPException(status_code=404, detail=f"unknown module {module_id}")
    return _module_payload(module, cfg, store, _runner(home), force)


def _excerpt(question: dict, cfg: dict) -> dict:
    source = question.get("source") or {}
    limit_chars = cfg["context"]["max_chars"]
    try:
        if source.get("type") == "chat":
            if (source.get("profile") or cfg["_agent"]) != cfg["_agent"]:
                raise ValueError("chat context of another agent is not shown")
            path = _profile_home(cfg["_agent"]) / "state.db"
            messages = chat_excerpt(path, source["session_id"], float(question.get("asked_at") or now()),
                                    cfg["context"]["chat_messages"], limit_chars)
            return {"kind": "chat", "messages": messages, "error": None}
        if source.get("type") == "kanban":
            board = source.get("board") or cfg["kanban"].get("default_board") or "default"
            with closing(connect_ro(board_db_path(kanban_home(cfg), board))) as conn:
                task = task_summary(conn, source["task_id"])
                comments = recent_comments(conn, source["task_id"], cfg["context"]["kanban_comments"], limit_chars)
            return {"kind": "kanban", "task": task, "board": board, "messages": comments, "error": None}
    except Exception as exc:  # noqa: BLE001 - the panel still shows the stored context
        return {"kind": source.get("type"), "messages": [], "error": _error_text(exc)}
    return {"kind": "none", "messages": [], "error": None}


@router.get("/questions/{qid}")
def get_question(qid: str, agent: Optional[str] = Query(None)) -> dict:
    _, cfg, store = _context(agent)
    question = store.get(qid)
    if question is None:
        raise HTTPException(status_code=404, detail=f"unknown question {qid}")
    return {"question": question, "excerpt": _excerpt(question, cfg)}


class AnswerBody(BaseModel):
    id: str
    option: Optional[str] = None
    text: Optional[str] = ""
    redeliver: bool = False


@router.post("/answer")
def post_answer(body: AnswerBody, agent: Optional[str] = Query(None)) -> dict:
    _, cfg, store = _context(agent)
    question = store.get(body.id)
    if question is None:
        raise HTTPException(status_code=404, detail=f"unknown question {body.id}")
    if body.redeliver:
        if question.get("status") != "answered":
            raise HTTPException(status_code=409, detail=f"{body.id} has no answer to deliver")
    else:
        try:
            question = store.answer(body.id, text=body.text or "", option=body.option, by="cockpit")
        except StoreError as exc:
            code = 409 if "already" in str(exc) or "withdrawn" in str(exc) else 400
            raise HTTPException(status_code=code, detail=str(exc)) from exc
    delivery = plan_delivery(question, cfg)
    question = _record_delivery(store, [body.id], delivery)[0]
    return {"question": question, "delivery": delivery}


def _record_delivery(store: Store, ids: list[str], delivery: dict) -> list[dict]:
    status = "client_pending" if delivery["status"] == "client" else delivery["status"]
    extra = {"mode": delivery["client"]["mode"]} if delivery.get("client") else None
    if len(ids) > 1:
        extra = {**(extra or {}), "batch": ids}
    return [store.set_delivery(qid, status=status, channel=delivery.get("channel"),
                               detail=delivery.get("detail", ""), extra=extra) for qid in ids]


class BatchAnswer(BaseModel):
    id: str
    option: Optional[str] = None
    text: Optional[str] = ""


class BatchBody(BaseModel):
    answers: list[BatchAnswer]


@router.post("/answers")
def post_answers(body: BatchBody, agent: Optional[str] = Query(None)) -> dict:
    """Record several answers, then deliver one message per chat session and one comment per card."""
    _, cfg, store = _context(agent)
    results: list[dict] = []
    groups: dict[tuple, list[dict]] = {}
    for item in body.answers:
        try:
            question = store.answer(item.id, text=item.text or "", option=item.option, by="cockpit")
        except KeyError:
            results.append({"id": item.id, "ok": False, "error": f"unknown question {item.id}"})
            continue
        except StoreError as exc:
            results.append({"id": item.id, "ok": False, "error": str(exc)})
            continue
        results.append({"id": item.id, "ok": True, "error": None})
        groups.setdefault(recipient_key(question, cfg), []).append(question)
    deliveries = []
    for questions in groups.values():
        ids = [q["id"] for q in questions]
        delivery = plan_group_delivery(questions, cfg)
        _record_delivery(store, ids, delivery)
        deliveries.append({"ids": ids, "delivery": delivery})
    return {"results": results, "deliveries": deliveries}


class DeliveryReport(BaseModel):
    status: str
    detail: Optional[str] = ""
    mode: Optional[str] = None


@router.post("/questions/{qid}/delivery")
def post_delivery(qid: str, body: DeliveryReport, agent: Optional[str] = Query(None)) -> dict:
    if body.status not in ("delivered", "copied", "drafted", "failed"):
        raise HTTPException(status_code=400, detail="invalid delivery status")
    _, _, store = _context(agent)
    try:
        question = store.set_delivery(qid, status=body.status, channel="chat", detail=body.detail or "",
                                      extra={"mode": body.mode} if body.mode else None)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"unknown question {qid}") from exc
    except StoreError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"question": question}


class TodoBody(BaseModel):
    text: str
    topic: Optional[str] = ""
    note: Optional[str] = ""


@router.post("/todo")
def post_todo(body: TodoBody, agent: Optional[str] = Query(None)) -> dict:
    _, _, store = _context(agent)
    try:
        return {"item": store.add_todo(body.text, topic=body.topic or "", note=body.note or "", by="cockpit")}
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class TodoState(BaseModel):
    done: Optional[bool] = None
    state: Optional[str] = None


@router.post("/todo/{todo_id}")
def post_todo_state(todo_id: str, body: TodoState, agent: Optional[str] = Query(None)) -> dict:
    _, _, store = _context(agent)
    state = body.state or ("open" if body.done is False else "done")
    try:
        return {"item": store.set_todo_state(todo_id, state)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"unknown todo {todo_id}") from exc
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
