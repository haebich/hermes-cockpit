#!/usr/bin/env python3
"""Release progress per component for the cockpit ``steps`` view.

Agents keep a small YAML/JSON state file; this script renders it (default) or updates it.

  release_progress.py --state release/state.yaml
  release_progress.py init --state release/state.yaml --title "Release 49" \
      --component Backend=v2.4.0 --component Frontend=v1.9.0
  release_progress.py set --state release/state.yaml --component Frontend --step Test --note "3/12"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

from cockpit_core.util import file_lock, load_structured, save_structured  # noqa: E402

DEFAULT_STEPS = ["Scope", "Merged", "RC auf STAGING", "Test", "Freigabe", "PROD"]


def _steps_of(component: dict, state: dict) -> list[str]:
    steps = component.get("steps") or state.get("steps") or DEFAULT_STEPS
    return [str(s) for s in steps]


def render(state: dict, mtime: float | None = None) -> dict:
    groups = []
    for component in state.get("components") or []:
        steps = _steps_of(component, state)
        current = component.get("current")
        explicit_done = {str(s) for s in component.get("done") or []}
        complete = bool(component.get("complete"))
        blocked = bool(component.get("blocked"))
        notes = component.get("notes") or {}
        current_index = steps.index(current) if current in steps else (-1 if not complete else len(steps))
        rendered = []
        for index, label in enumerate(steps):
            if complete or label in explicit_done or (not explicit_done and index < current_index):
                step_state = "done"
            elif index == current_index:
                step_state = "blocked" if blocked else "now"
            else:
                step_state = "todo"
            rendered.append({"label": label, "state": step_state, "note": str(notes.get(label, "") or "")})
        status = "ok" if complete else "bad" if blocked else "info"
        group = {"label": str(component.get("name") or "?"), "version": str(component.get("version") or ""),
                 "status": status, "steps": rendered}
        for key in ("footer", "meta"):
            if component.get(key):
                group[key] = str(component[key])
        if component.get("link"):
            group["href"] = str(component["link"])
        groups.append(group)
    payload = {"groups": groups}
    if state.get("title"):
        payload["title"] = str(state["title"])
    if state.get("meta"):
        payload["meta"] = str(state["meta"])
    if mtime:
        payload["updated_at"] = mtime
    return payload


def _load(path: Path) -> dict:
    data = load_structured(path) if path.exists() else None
    return data if isinstance(data, dict) else {}


def _component(state: dict, name: str, create: bool) -> dict:
    components = state.setdefault("components", [])
    found = next((c for c in components if str(c.get("name", "")).lower() == name.lower()), None)
    if found is None:
        if not create:
            raise SystemExit(f"unknown component {name!r}")
        found = {"name": name}
        components.append(found)
    return found


def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.state)
    with file_lock(path.with_name(path.name + ".lock")):
        state = _load(path) if args.keep else {}
        state["title"] = args.title or state.get("title", "")
        if args.steps:
            state["steps"] = [s.strip() for s in args.steps.split(",") if s.strip()]
        for raw in args.component or []:
            name, _, version = raw.partition("=")
            component = _component(state, name.strip(), create=True)
            component["version"] = version.strip()
            component.setdefault("current", (state.get("steps") or DEFAULT_STEPS)[0])
        save_structured(path, state)
    print(json.dumps(render(state), ensure_ascii=False))
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    path = Path(args.state)
    with file_lock(path.with_name(path.name + ".lock")):
        state = _load(path)
        component = _component(state, args.component, create=args.create)
        steps = _steps_of(component, state)
        if args.version:
            component["version"] = args.version
        if args.step:
            if args.step not in steps:
                raise SystemExit(f"unknown step {args.step!r}; steps: {', '.join(steps)}")
            component["current"] = args.step
            component.pop("done", None)
            component["complete"] = False
        if args.complete:
            component["complete"] = True
        if args.blocked is not None:
            component["blocked"] = args.blocked
        if args.note is not None:
            target = args.note_step or component.get("current") or steps[0]
            component.setdefault("notes", {})[target] = args.note
        if args.footer is not None:
            component["footer"] = args.footer
        if args.title is not None:
            state["title"] = args.title
        save_structured(path, state)
    print(json.dumps(render(state), ensure_ascii=False))
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    path = Path(args.state)
    if not path.exists():
        print(f"state file not found: {path}", file=sys.stderr)
        return 2
    print(json.dumps(render(_load(path), path.stat().st_mtime), ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-"):
        argv = ["render", *argv]
    parser = argparse.ArgumentParser(prog="release_progress.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    rend = sub.add_parser("render")
    rend.add_argument("--state", required=True)
    init = sub.add_parser("init")
    init.add_argument("--state", required=True)
    init.add_argument("--title")
    init.add_argument("--steps", help="comma separated default steps")
    init.add_argument("--component", action="append", help="Name=version")
    init.add_argument("--keep", action="store_true", help="keep existing components")
    upd = sub.add_parser("set")
    upd.add_argument("--state", required=True)
    upd.add_argument("--component", required=True)
    upd.add_argument("--create", action="store_true")
    upd.add_argument("--version")
    upd.add_argument("--step", help="step now in progress (earlier steps count as done)")
    upd.add_argument("--complete", action="store_true", help="all steps done")
    upd.add_argument("--blocked", dest="blocked", action="store_true", default=None)
    upd.add_argument("--unblocked", dest="blocked", action="store_false")
    upd.add_argument("--note")
    upd.add_argument("--note-step", help="step the note belongs to (default: current)")
    upd.add_argument("--footer")
    upd.add_argument("--title")
    args = parser.parse_args(argv)
    return {"render": cmd_render, "init": cmd_init, "set": cmd_set}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
