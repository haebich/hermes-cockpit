"""Load and normalise ``cockpit.yaml``. Invalid modules become error entries, never exceptions."""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any

from .util import load_structured, parse_interval

CORE_MODULES = ("inbox", "topics", "todo", "agents", "score")
VIEWS = ("table", "matrix", "list", "kpi", "steps")
DELIVERY_CHAT = ("rpc", "composer", "clipboard", "off")
DELIVERY_KANBAN = ("cli", "api", "off")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_COLOR_RE = re.compile(r"^(#[0-9a-fA-F]{3,8}|[a-z]+|(rgb|hsl|oklch)a?\([0-9.,%\s/a-z-]+\))$")

CORE_TITLES = {
    "de": {"inbox": "Wartet auf dich", "topics": "Themen", "todo": "Nur du kannst", "agents": "Agenten",
           "score": "Bilanz"},
    "en": {"inbox": "Waiting for you", "topics": "Topics", "todo": "Only you can", "agents": "Agents",
           "score": "Scoreboard"},
}
DEFAULT_COLUMNS = {"inbox": "left", "topics": "left"}

HOOK_DEFAULTS = {"kanban_blocked": True, "clarify_mirror": False, "auto_close": True}

DEFAULT_CONFIG: dict[str, Any] = {
    "instance": "Hermes",
    "modules": [{"core": "inbox"}, {"core": "topics"}, {"core": "todo"}],
}


def _interval(value: Any, default: float, errors: list, label: str) -> float:
    try:
        return parse_interval(value, default)
    except ValueError as exc:
        errors.append(f"{label}: {exc}")
        return float(default)


def _source(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("source must be a mapping with 'file' or 'command'")
    has_file, has_cmd = "file" in raw, "command" in raw
    if has_file == has_cmd:
        raise ValueError("source needs exactly one of 'file' or 'command'")
    every = parse_interval(raw.get("every"), 300)
    timeout = parse_interval(raw.get("timeout"), 20)
    if has_file:
        path = str(raw["file"] or "").strip()
        if not path or Path(path).is_absolute() or ".." in Path(path).parts:
            raise ValueError("source.file must be a relative path inside cockpit/data")
        return {"type": "file", "path": path, "every": every}
    command = raw["command"]
    argv = shlex.split(command) if isinstance(command, str) else [str(a) for a in (command or [])]
    if not argv:
        raise ValueError("source.command is empty")
    return {"type": "command", "argv": argv, "every": every, "timeout": max(1.0, min(timeout, 120.0))}


def _section(raw: dict, key: str) -> dict:
    value = raw.get(key)
    return value if isinstance(value, dict) else {}


def _hooks(raw: Any, errors: list) -> dict:
    """``hooks:`` switches; a wrong value keeps the default and becomes an error entry."""
    hooks = dict(HOOK_DEFAULTS)
    if raw is None:
        return hooks
    if not isinstance(raw, dict):
        errors.append("hooks must be a mapping of switches (kanban_blocked, clarify_mirror, auto_close)")
        return hooks
    for key, value in raw.items():
        if key not in HOOK_DEFAULTS:
            errors.append(f"hooks.{key}: unknown switch (known: {', '.join(HOOK_DEFAULTS)})")
        elif not isinstance(value, bool):
            errors.append(f"hooks.{key} must be true or false; using {str(HOOK_DEFAULTS[key]).lower()}")
        else:
            hooks[key] = value
    return hooks


def normalize(raw: Any) -> dict:
    errors: list[str] = []
    if raw is None:
        raw = dict(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        errors.append("cockpit.yaml must be a mapping; using defaults")
        raw = dict(DEFAULT_CONFIG)
    language = str(raw.get("language") or "de")
    language = language if language in CORE_TITLES else "en"
    ui = _section(raw, "ui")
    accent = str(ui.get("accent") or "").strip()
    if accent and not _COLOR_RE.match(accent):
        errors.append(f"ui.accent ignored: {accent!r}")
        accent = ""
    inbox = _section(raw, "inbox")
    context = _section(raw, "context")
    delivery = _section(raw, "delivery")
    kanban = _section(raw, "kanban")

    chat_mode = str(delivery.get("chat") or "rpc")
    if chat_mode not in DELIVERY_CHAT:
        errors.append(f"delivery.chat must be one of {DELIVERY_CHAT}")
        chat_mode = "clipboard"
    kanban_mode = str(delivery.get("kanban") or "cli")
    if kanban_mode not in DELIVERY_KANBAN:
        errors.append(f"delivery.kanban must be one of {DELIVERY_KANBAN}")
        kanban_mode = "off"

    cfg = {
        "instance": str(raw.get("instance") or "Hermes"),
        "agent": str(raw.get("agent") or ""),
        "language": language,
        "refresh": _interval(raw.get("refresh"), 120, errors, "refresh"),
        "timezone": str(raw.get("timezone") or ""),
        "ui": {"accent": accent},
        "inbox": {
            "late_after": _interval(inbox.get("late_after"), 8 * 3600, errors, "inbox.late_after"),
            "show_answered": _interval(inbox.get("show_answered"), 24 * 3600, errors, "inbox.show_answered"),
            "id_prefix": str(inbox.get("id_prefix") or "F"),
        },
        "context": {
            "chat_messages": int(context.get("chat_messages", 8)),
            "kanban_comments": int(context.get("kanban_comments", 6)),
            "max_chars": int(context.get("max_chars", 700)),
            "profiles_root": str(context.get("profiles_root") or ""),
        },
        "delivery": {
            "chat": chat_mode,
            "kanban": kanban_mode,
            "kanban_unblock": bool(delivery.get("kanban_unblock", True)),
            "author": str(delivery.get("author") or "cockpit"),
            "hermes_bin": str(delivery.get("hermes_bin") or ""),
            "message_prefix": str(delivery.get("message_prefix") or "[Cockpit]"),
        },
        "kanban": {
            "home": str(kanban.get("home") or ""),
            "default_board": str(kanban.get("default_board") or ""),
        },
        "hooks": _hooks(raw.get("hooks"), errors),
        "modules": [],
        "errors": errors,
    }

    seen: set[str] = set()
    raw_modules = raw.get("modules")
    if raw_modules is None:
        raw_modules = DEFAULT_CONFIG["modules"]
    if not isinstance(raw_modules, list):
        errors.append("modules must be a list")
        raw_modules = []
    for index, item in enumerate(raw_modules):
        cfg["modules"].append(_module(item, index, language, seen))
    return cfg


def _module(item: Any, index: int, language: str, seen: set) -> dict:
    base = {"id": f"module-{index + 1}", "title": f"Module {index + 1}", "column": "right", "error": None}
    try:
        if not isinstance(item, dict):
            raise ValueError("module entry must be a mapping")
        if "core" in item:
            core = str(item["core"])
            if core not in CORE_MODULES:
                raise ValueError(f"unknown core module {core!r}")
            module = {
                **base, "id": str(item.get("id") or core), "kind": "core", "core": core,
                "title": str(item.get("title") or CORE_TITLES[language][core]),
                "column": str(item.get("column") or DEFAULT_COLUMNS.get(core, "right")),
                "options": {k: v for k, v in item.items() if k not in ("core", "id", "title", "column")},
            }
        else:
            view = str(item.get("view") or "")
            if view not in VIEWS:
                raise ValueError(f"view must be one of {VIEWS}")
            module = {
                **base, "id": str(item.get("id") or ""), "kind": "data", "view": view,
                "title": str(item.get("title") or item.get("id") or base["title"]),
                "column": str(item.get("column") or "right"),
                "source": _source(item.get("source")),
                "options": {k: v for k, v in item.items() if k not in ("id", "title", "view", "column", "source")},
            }
        if not _ID_RE.match(module["id"]):
            raise ValueError(f"invalid module id {module['id']!r} (lowercase letters, digits, - _)")
        if module["id"] in seen:
            raise ValueError(f"duplicate module id {module['id']!r}")
        if module["column"] not in ("left", "right"):
            module["column"] = "right"
        seen.add(module["id"])
        return module
    except (ValueError, TypeError) as exc:
        title = item.get("title") if isinstance(item, dict) else None
        mid = item.get("id") if isinstance(item, dict) and isinstance(item.get("id"), str) else base["id"]
        return {**base, "id": mid if _ID_RE.match(str(mid)) and mid not in seen else base["id"],
                "kind": "invalid", "title": str(title or base["title"]), "error": str(exc)}


def load_config(home: Path) -> dict:
    path = Path(home) / "cockpit.yaml"
    if not path.exists():
        alt = Path(home) / "cockpit.json"
        path = alt if alt.exists() else path
    if not path.exists():
        cfg = normalize(None)
        cfg["path"] = None
        return cfg
    try:
        raw = load_structured(path)
    except Exception as exc:  # noqa: BLE001 - surface any parse failure in the UI
        cfg = normalize(None)
        cfg["errors"].append(f"{path.name}: {exc}")
        cfg["path"] = str(path)
        return cfg
    cfg = normalize(raw)
    cfg["path"] = str(path)
    return cfg
