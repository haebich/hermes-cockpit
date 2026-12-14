from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from cockpit_core.config import load_config, normalize
from cockpit_core.datamods import DataModules, validate_payload
from cockpit_core.util import parse_interval

ROOT = Path(__file__).resolve().parents[1]


def test_interval_parsing():
    assert parse_interval("5m", 1) == 300
    assert parse_interval("30s", 1) == 30
    assert parse_interval("1h", 1) == 3600
    assert parse_interval(None, 42) == 42
    assert parse_interval(15, 1) == 15
    with pytest.raises(ValueError):
        parse_interval("soon", 1)


def test_defaults_without_config(env):
    cfg = load_config(env["cockpit"])
    assert [m["core"] for m in cfg["modules"]] == ["inbox", "topics", "todo"]
    assert cfg["delivery"] == {"chat": "rpc", "kanban": "cli", "kanban_unblock": True, "author": "cockpit",
                               "hermes_bin": "", "message_prefix": "[Cockpit]"}
    assert cfg["path"] is None


def test_invalid_modules_are_isolated():
    cfg = normalize({
        "instance": "X", "refresh": "nope", "ui": {"accent": "red; background:url(x)"},
        "delivery": {"chat": "telepathy"},
        "modules": [
            {"core": "inbox"},
            {"core": "weather"},
            {"id": "a", "view": "pie", "source": {"file": "a.json"}},
            {"id": "b", "view": "table", "source": {"file": "../etc/passwd"}},
            {"id": "c", "view": "table", "source": {"file": "x.json", "command": "y"}},
            {"id": "inbox", "view": "table", "source": {"file": "x.json"}},
            {"id": "ok", "view": "kpi", "source": {"command": "plugin:modules/release_progress.py --state s.yaml",
                                                   "every": "2m", "timeout": "500s"}},
            "garbage",
        ],
    })
    kinds = [m["kind"] for m in cfg["modules"]]
    assert kinds == ["core", "invalid", "invalid", "invalid", "invalid", "invalid", "data", "invalid"]
    assert len({m["id"] for m in cfg["modules"]}) == len(cfg["modules"])
    ok = cfg["modules"][6]
    assert ok["source"]["argv"][0] == "plugin:modules/release_progress.py"
    assert ok["source"]["every"] == 120 and ok["source"]["timeout"] == 120
    assert cfg["refresh"] == 120 and cfg["ui"]["accent"] == "" and cfg["delivery"]["chat"] == "clipboard"
    assert len(cfg["errors"]) == 3


def test_yaml_config_and_parse_error(env):
    env["cockpit"].mkdir(parents=True)
    (env["cockpit"] / "cockpit.yaml").write_text(
        "instance: Acme\nlanguage: en\nmodules:\n  - core: inbox\n  - core: agents\n    board: demo\n")
    cfg = load_config(env["cockpit"])
    assert cfg["instance"] == "Acme" and cfg["language"] == "en"
    assert cfg["modules"][1]["options"] == {"board": "demo"}
    (env["cockpit"] / "cockpit.yaml").write_text("modules: [\n")
    broken = load_config(env["cockpit"])
    assert broken["errors"] and broken["modules"][0]["core"] == "inbox"


def test_validate_payload():
    assert validate_payload("table", {"columns": [], "rows": []}) is None
    assert validate_payload("matrix", {"columns": []}) == "matrix view needs a list 'rows'"
    assert validate_payload("steps", {"groups": []}) is None
    assert validate_payload("steps", {"x": 1})
    assert validate_payload("kpi", [1, 2])


def _module(mid="m", view="kpi", **source):
    return {"id": mid, "view": view, "kind": "data", "source": source}


def test_file_source(env):
    data = env["cockpit"] / "data"
    data.mkdir(parents=True)
    (data / "kpi.json").write_text(json.dumps({"items": [{"label": "Rechnungen", "value": 3}]}))
    (data / "bad.json").write_text("{")
    runner = DataModules(env["cockpit"], ROOT)
    assert runner.get(_module(type="file", path="kpi.json", every=60))["data"]["items"][0]["value"] == 3
    assert "cannot read" in runner.get(_module(type="file", path="bad.json", every=60))["error"]
    assert "not found" in runner.get(_module(type="file", path="nope.json", every=60))["error"]
    assert runner.get(_module(type="file", path="../../x.json", every=60))["error"]


class FakeRun:
    def __init__(self):
        self.calls = []
        self.stdout = json.dumps({"items": [{"label": "a", "value": 1}]})
        self.code = 0

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.code == "timeout":
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return subprocess.CompletedProcess(argv, self.code, self.stdout, "boom on stderr")


def test_command_source_cache_and_stale(env):
    clock = [1000.0]
    fake = FakeRun()
    runner = DataModules(env["cockpit"], ROOT, run=fake, clock=lambda: clock[0])
    module = _module(type="command", argv=["plugin:modules/release_progress.py", "--state", "s.yaml"],
                     every=300, timeout=5)
    first = runner.get(module)
    assert first["ok"] and not first["cached"]
    argv, kwargs = fake.calls[0]
    assert argv[1].endswith("modules/release_progress.py") and kwargs["cwd"].endswith("data")
    assert kwargs["env"]["COCKPIT_MODULE_ID"] == "m" and str(ROOT / "lib") in kwargs["env"]["PYTHONPATH"]
    clock[0] += 100
    assert runner.get(module)["cached"] and len(fake.calls) == 1
    assert DataModules(env["cockpit"], ROOT, run=fake, clock=lambda: clock[0]).get(module)["cached"]
    clock[0] += 400
    fake.code = 3
    due = runner.get(module)
    assert due["ok"] and due["refreshing"] and not due["error"], "old data returned while refreshing"
    runner.pending("m").result(timeout=10)
    stale = runner.get(module)
    assert stale["ok"] and stale["stale"] and "exit 3" in stale["error"]
    fake.code = "timeout"
    assert "timed out" in runner.get(module, force=True)["error"]
    fake.code, fake.stdout = 0, "not json"
    assert "not JSON" in runner.get(module, force=True)["error"]
    fake.stdout = json.dumps({"wrong": 1})
    assert "needs a list 'items'" in runner.get(module, force=True)["error"]


def test_stale_data_is_served_while_refreshing_in_background(env):
    import threading

    clock = [1000.0]
    gate = threading.Event()
    fake = FakeRun()

    def slow(argv, **kwargs):
        if len(fake.calls) >= 1:
            assert gate.wait(10)
        return fake(argv, **kwargs)

    runner = DataModules(env["cockpit"], ROOT, run=slow, clock=lambda: clock[0])
    module = _module(type="command", argv=["plugin:modules/release_progress.py"], every=60, timeout=5)
    first = runner.get(module)
    assert first["ok"] and not first["refreshing"]
    clock[0] += 120
    fake.stdout = json.dumps({"items": [{"label": "a", "value": 2}]})
    due = runner.get(module)
    assert due["refreshing"] and due["updated_at"] == 1000.0 and due["data"]["items"][0]["value"] == 1
    again = runner.get(module)
    assert again["refreshing"] and runner.pending("m") is not None
    gate.set()
    runner.pending("m").result(timeout=10)
    assert len(fake.calls) == 2, "one background refresh for several requests"
    done = runner.get(module)
    assert not done["refreshing"] and done["data"]["items"][0]["value"] == 2 and done["updated_at"] == 1120.0
    fake.stdout = json.dumps({"items": [{"label": "a", "value": 3}]})
    forced = runner.get(module, force=True)
    assert forced["data"]["items"][0]["value"] == 3 and not forced["cached"]


def test_command_resolution_refuses_escape(env):
    runner = DataModules(env["cockpit"], ROOT)
    with pytest.raises(ValueError):
        runner.resolve_argv(["plugin:../../etc/passwd"])
    with pytest.raises(ValueError):
        runner.resolve_argv(["scripts/missing.py"])
    with pytest.raises(ValueError):
        runner.resolve_argv(["definitely-not-a-command-xyz"])
    error = runner.get(_module(type="command", argv=["../outside.py"], every=1, timeout=1))["error"]
    assert error


def test_real_command_end_to_end(env):
    data = env["cockpit"] / "data" / "release"
    data.mkdir(parents=True)
    (data / "state.yaml").write_text(json.dumps({
        "title": "Release 49",
        "components": [{"name": "Backend", "version": "v2.4.0", "current": "Test"},
                       {"name": "Frontend", "version": "v1.9.0", "current": "RC auf STAGING"}]}))
    runner = DataModules(env["cockpit"], ROOT)
    result = runner.get(_module(view="steps", type="command",
                                argv=["plugin:modules/release_progress.py", "--state", "release/state.yaml"],
                                every=60, timeout=20))
    assert result["ok"], result["error"]
    groups = result["data"]["groups"]
    assert [g["label"] for g in groups] == ["Backend", "Frontend"]
    assert [s["state"] for s in groups[0]["steps"]].index("now") == 3
    assert [s["state"] for s in groups[1]["steps"]].index("now") == 2


@pytest.mark.parametrize("name", ["generic.yaml"])
def test_example_configs_are_valid(name, tmp_path):
    (tmp_path / "cockpit.yaml").write_text((ROOT / "examples" / name).read_text())
    cfg = load_config(tmp_path)
    assert cfg["errors"] == []
    assert all(m["kind"] in ("core", "data") for m in cfg["modules"]), cfg["modules"]


def test_example_data_renders(env):
    import shutil

    shutil.copytree(ROOT / "examples" / "data", env["cockpit"] / "data")
    runner = DataModules(env["cockpit"], ROOT)
    kpi = runner.get(_module(type="file", path="kpi.json", every=1))
    listing = runner.get({**_module(type="file", path="projects.json", every=1), "view": "list"})
    steps = runner.get(_module(view="steps", type="command", every=1, timeout=20,
                               argv=["plugin:modules/release_progress.py", "--state", "release/state.yaml"]))
    assert kpi["ok"] and listing["ok"] and steps["ok"], (kpi, listing, steps)
    assert [g["version"] for g in steps["data"]["groups"]] == ["v2.4.0", "v1.9.0"]
