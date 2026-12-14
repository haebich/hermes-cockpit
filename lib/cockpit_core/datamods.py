"""Generic data modules: JSON from a file or a command, validated per view, cached server-side.

Command modules use stale-while-revalidate: a cached result is returned at once and refreshed in the
background once it is older than ``every``; only a module without any cache blocks the request.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

from .util import clip, now, read_json, safe_child, write_json

MAX_OUTPUT_BYTES = 2 * 1024 * 1024
REQUIRED_KEYS = {
    "table": ("columns", "rows"),
    "matrix": ("columns", "rows"),
    "list": ("items",),
    "kpi": ("items",),
}

_shared_pool: Optional[ThreadPoolExecutor] = None
_shared_guard = threading.Lock()


def _background_pool() -> ThreadPoolExecutor:
    global _shared_pool
    with _shared_guard:
        if _shared_pool is None:
            _shared_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cockpit-refresh")
        return _shared_pool


def validate_payload(view: str, data: Any) -> Optional[str]:
    if not isinstance(data, dict):
        return "module output must be a JSON object"
    if view == "steps":
        if not isinstance(data.get("groups"), list) and not isinstance(data.get("steps"), list):
            return "steps view needs 'groups' or 'steps'"
        return None
    for key in REQUIRED_KEYS.get(view, ()):
        if not isinstance(data.get(key), list):
            return f"{view} view needs a list '{key}'"
    return None


class DataModules:
    def __init__(self, home: Path, plugin_root: Path,
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                 clock: Callable[[], float] = now, executor: Optional[Executor] = None):
        self.home = Path(home)
        self.data_dir = self.home / "data"
        self.cache_dir = self.home / "cache"
        self.plugin_root = Path(plugin_root)
        self._run = run
        self._clock = clock
        self._memory: dict[str, dict] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self._executor = executor
        self._inflight: dict[str, Future] = {}
        self._inflight_guard = threading.Lock()
        self._generation: dict[str, int] = {}

    def _lock(self, module_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(module_id, threading.Lock())

    @staticmethod
    def _signature(module: dict) -> str:
        return json.dumps([module.get("view"), module.get("source")], sort_keys=True)

    def _cache_file(self, module_id: str) -> Path:
        return self.cache_dir / f"{module_id}.json"

    def _cached(self, module: dict) -> Optional[dict]:
        entry = self._memory.get(module["id"])
        if entry is None:
            entry = read_json(self._cache_file(module["id"]), None)
            if entry is not None:
                self._memory[module["id"]] = entry
        if entry is None or entry.get("signature") != self._signature(module):
            return None
        return entry

    def get(self, module: dict, force: bool = False) -> dict:
        """Cached result, refreshed in the background when due; ``force`` waits for fresh data."""
        source = module["source"]
        if source["type"] == "file":
            return self._from_file(module)
        entry = self._cached(module)
        if entry is None or force:
            return self._refresh(module, self._generation.get(module["id"], 0))
        if (self._clock() - entry.get("at", 0)) >= source["every"]:
            self._schedule(module)
        return self._result(entry, cached=True, refreshing=self.refreshing(module["id"]))

    def refreshing(self, module_id: str) -> bool:
        future = self._inflight.get(module_id)
        return future is not None and not future.done()

    def pending(self, module_id: str) -> Optional[Future]:
        return self._inflight.get(module_id)

    def _schedule(self, module: dict) -> None:
        with self._inflight_guard:
            if self.refreshing(module["id"]):
                return
            generation = self._generation.get(module["id"], 0)
            pool = self._executor or _background_pool()
            self._inflight[module["id"]] = pool.submit(self._refresh, module, generation)

    def _refresh(self, module: dict, generation: int) -> dict:
        """Run the command unless another refresh finished since ``generation`` was read."""
        with self._lock(module["id"]):
            entry = self._cached(module)
            if entry is not None and self._generation.get(module["id"], 0) != generation:
                return self._result(entry, cached=False)
            attempt = self._from_command(module)
            if attempt["error"] and entry is not None and entry.get("data") is not None:
                entry = {**entry, "error": attempt["error"], "attempt_at": self._clock()}
            else:
                entry = attempt
            self._memory[module["id"]] = entry
            self._generation[module["id"]] = self._generation.get(module["id"], 0) + 1
            try:
                write_json(self._cache_file(module["id"]), entry)
            except OSError:
                pass
            return self._result(entry, cached=False)

    def invalidate(self, module_id: str) -> None:
        self._memory.pop(module_id, None)
        try:
            self._cache_file(module_id).unlink()
        except OSError:
            pass

    @staticmethod
    def _result(entry: dict, cached: bool, refreshing: bool = False) -> dict:
        return {
            "ok": entry.get("data") is not None,
            "data": entry.get("data"),
            "error": entry.get("error"),
            "stale": bool(entry.get("error") and entry.get("data") is not None),
            "updated_at": entry.get("at"),
            "cached": cached,
            "refreshing": refreshing,
        }

    def _from_file(self, module: dict) -> dict:
        try:
            path = safe_child(self.data_dir, module["source"]["path"])
        except ValueError as exc:
            return {"ok": False, "data": None, "error": str(exc), "stale": False, "updated_at": None, "cached": False}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"ok": False, "data": None, "error": f"file not found: data/{module['source']['path']}",
                    "stale": False, "updated_at": None, "cached": False}
        except (OSError, json.JSONDecodeError) as exc:
            return {"ok": False, "data": None, "error": f"cannot read data/{module['source']['path']}: {exc}",
                    "stale": False, "updated_at": None, "cached": False}
        problem = validate_payload(module["view"], data)
        return {"ok": problem is None, "data": None if problem else data, "error": problem, "stale": False,
                "updated_at": path.stat().st_mtime, "cached": False}

    def resolve_argv(self, argv: list[str]) -> list[str]:
        head, rest = argv[0], list(argv[1:])
        if head.startswith("plugin:"):
            script = safe_child(self.plugin_root, head[len("plugin:"):])
        elif "/" in head or head.endswith(".py"):
            script = safe_child(self.home, head)
        else:
            found = shutil.which(head)
            if not found:
                raise ValueError(f"command not found: {head}")
            return [found, *rest]
        if not script.is_file():
            raise ValueError(f"script not found: {head}")
        if script.suffix == ".py":
            return [sys.executable, str(script), *rest]
        return [str(script), *rest]

    def _from_command(self, module: dict) -> dict:
        source = module["source"]
        base = {"signature": self._signature(module), "at": self._clock(), "data": None, "error": None}
        try:
            argv = self.resolve_argv(source["argv"])
        except ValueError as exc:
            return {**base, "error": str(exc)}
        self.data_dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        lib = str(self.plugin_root / "lib")
        env["PYTHONPATH"] = lib + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env.update({"COCKPIT_HOME": str(self.home), "COCKPIT_DATA": str(self.data_dir),
                    "COCKPIT_MODULE_ID": module["id"]})
        try:
            proc = self._run(argv, cwd=str(self.data_dir), env=env, capture_output=True, text=True,
                             timeout=source["timeout"], check=False)
        except subprocess.TimeoutExpired:
            return {**base, "error": f"timed out after {int(source['timeout'])}s"}
        except OSError as exc:
            return {**base, "error": f"cannot start command: {exc}"}
        if proc.returncode != 0:
            tail = clip((proc.stderr or proc.stdout or "").strip()[-500:], 500)
            return {**base, "error": f"exit {proc.returncode}: {tail}"}
        out = proc.stdout or ""
        if len(out.encode("utf-8", "replace")) > MAX_OUTPUT_BYTES:
            return {**base, "error": "output too large"}
        try:
            data = json.loads(out)
        except json.JSONDecodeError as exc:
            return {**base, "error": f"output is not JSON: {exc}"}
        problem = validate_payload(module["view"], data)
        if problem:
            return {**base, "error": problem}
        return {**base, "data": data}
