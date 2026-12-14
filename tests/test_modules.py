from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "modules" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = _load("release_progress")
deployed = _load("github_deployed_versions")


def run_script(name, *args, cwd, env_extra=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(ROOT / "modules" / f"{name}.py"), *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=30)


# -- release_progress ---------------------------------------------------------------------------

def test_release_progress_per_component():
    state = {
        "title": "Release 49",
        "components": [
            {"name": "Backend", "version": "v2.4.0", "current": "Test", "notes": {"Test": "0/12 dokumentiert"}},
            {"name": "Frontend", "version": "v1.9.0", "current": "RC auf STAGING", "blocked": True},
            {"name": "Directus", "version": "9.26.0", "steps": ["Upgrade PREPROD", "Upgrade PROD"], "complete": True},
            {"name": "PIM", "steps": ["A", "B", "C"], "done": ["A", "C"], "current": "B"},
        ],
    }
    out = release.render(state)
    assert out["title"] == "Release 49"
    states = {g["label"]: [s["state"] for s in g["steps"]] for g in out["groups"]}
    assert states["Backend"] == ["done", "done", "done", "now", "todo", "todo"]
    assert states["Frontend"] == ["done", "done", "blocked", "todo", "todo", "todo"]
    assert states["Directus"] == ["done", "done"]
    assert states["PIM"] == ["done", "now", "done"]
    status = {g["label"]: g["status"] for g in out["groups"]}
    assert status == {"Backend": "info", "Frontend": "bad", "Directus": "ok", "PIM": "info"}
    assert out["groups"][0]["steps"][3]["note"] == "0/12 dokumentiert"


def test_release_progress_cli_init_set_render(tmp_path):
    state = tmp_path / "release" / "state.json"
    state.parent.mkdir()
    init = run_script("release_progress", "init", "--state", "release/state.json", "--title", "Release 49",
                      "--component", "Backend=v2.4.0", "--component", "Frontend=v1.9.0", cwd=tmp_path)
    assert init.returncode == 0, init.stderr
    upd = run_script("release_progress", "set", "--state", "release/state.json", "--component", "frontend",
                     "--step", "Test", "--note", "12/48", cwd=tmp_path)
    assert upd.returncode == 0, upd.stderr
    bad = run_script("release_progress", "set", "--state", "release/state.json", "--component", "Frontend",
                     "--step", "Bogus", cwd=tmp_path)
    assert bad.returncode != 0 and "unknown step" in bad.stderr
    rendered = json.loads(run_script("release_progress", "--state", "release/state.json", cwd=tmp_path).stdout)
    web = next(g for g in rendered["groups"] if g["label"] == "Frontend")
    spry = next(g for g in rendered["groups"] if g["label"] == "Backend")
    assert [s["state"] for s in web["steps"]][3] == "now" and web["steps"][3]["note"] == "12/48"
    assert [s["state"] for s in spry["steps"]][0] == "now"
    assert rendered["updated_at"] > 0
    assert json.loads(state.read_text())["components"][1]["version"] == "v1.9.0"
    missing = run_script("release_progress", "--state", "nope.yaml", cwd=tmp_path)
    assert missing.returncode == 2


def test_release_progress_yaml_state(tmp_path):
    pytest.importorskip("ruamel.yaml") if not _has_yaml() else None
    (tmp_path / "s.yaml").write_text("title: R\ncomponents:\n  - name: Backend\n    version: v1\n    current: Merged\n")
    out = json.loads(run_script("release_progress", "--state", "s.yaml", cwd=tmp_path).stdout)
    assert [s["state"] for s in out["groups"][0]["steps"]][:2] == ["done", "now"]


def _has_yaml():
    try:
        import yaml  # noqa: F401
        return True
    except ImportError:
        return False


# -- github_deployed_versions -------------------------------------------------------------------

VALUES_STAGING = "image:\n  repository: x\n  tag: v2.4.0-RC1\n"
VALUES_PROD = "image:\n  repository: x\n  tag: v8.134.1\n"
KUSTOMIZE = "images:\n  - name: frontend\n    newTag: v1.9.0-rc.1\n"
HELM_APP = "spec:\n  source:\n    targetRevision: \"v1.144.2\"\n"

CONFIG = {
    "title": "Deployte Versionen",
    "columns": ["DEV", "STAGING", "PROD"],
    "compare_to": "PROD",
    "apps": [
        {"name": "Backend", "repo": "org/gitops", "ref": "main", "key": "image.tag",
         "envs": {"STAGING": {"path": "backend/staging/values.yaml"},
                  "PROD": {"path": "backend/prod/values.yaml"},
                  "DEV": {"path": "backend/dev/values.yaml"}}},
        {"name": "Frontend", "repo": "org/gitops",
         "envs": {"STAGING": {"path": "frontend/staging/kustomization.yaml", "key": "images[0].newTag"},
                  "PROD": {"path": "frontend/prod/app.yaml", "regex": r"targetRevision:\s*\"?([^\"\s]+)"}}},
        {"name": "Directus", "envs": {"PROD": {"repo": "org/other", "path": "d.yaml", "key": "missing.key"}}},
    ],
}

FILES = {
    ("org/gitops", "backend/staging/values.yaml"): VALUES_STAGING,
    ("org/gitops", "backend/prod/values.yaml"): VALUES_PROD,
    ("org/gitops", "frontend/staging/kustomization.yaml"): KUSTOMIZE,
    ("org/gitops", "frontend/prod/app.yaml"): HELM_APP,
    ("org/other", "d.yaml"): "other: 1\n",
}


def fake_fetch(calls):
    def fetch(repo, path, ref):
        calls.append((repo, path, ref))
        if (repo, path) not in FILES:
            raise deployed.FetchError(f"HTTP 404 for {repo}:{path}@{ref or 'default'}")
        return FILES[(repo, path)]
    return fetch


def test_matrix_from_gitops_files():
    calls = []
    out = deployed.build_matrix(CONFIG, fake_fetch(calls), clock=lambda: 123.0)
    assert out["columns"] == ["DEV", "STAGING", "PROD"]
    rows = {r["label"]: r["cells"] for r in out["rows"]}
    assert rows["Backend"][1] == {"text": "v2.4.0-RC1", "status": "ok", "highlight": True}
    assert rows["Backend"][2] == {"text": "v8.134.1", "status": "ok"}
    assert rows["Backend"][0]["status"] == "bad" and "404" in rows["Backend"][0]["note"]
    assert rows["Frontend"][0] == {"text": "–", "status": "idle"}
    assert rows["Frontend"][1]["text"] == "v1.9.0-rc.1" and rows["Frontend"][1]["highlight"]
    assert rows["Frontend"][2] == {"text": "v1.144.2", "status": "ok"}
    assert rows["Directus"][2]["status"] == "warn"
    assert ("org/gitops", "backend/staging/values.yaml", "main") in calls
    assert out["meta"] == "GitHub"
    assert out["sources"] == ["org/gitops", "org/gitops@main", "org/other"]
    assert out["updated_at"] == 123.0


def test_read_env_file_returns_named_value(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OTHER=x\nexport GH_RO='abc123'\n", encoding="utf-8")
    assert deployed.read_env_file(env, "GH_RO") == "abc123"
    assert deployed.read_env_file(env, "MISSING") is None
    assert deployed.read_env_file(tmp_path / "nope", "GH_RO") is None


def test_extract_key_paths():
    doc = {"a": {"b": [{"c": "x"}, {"c": 2}]}}
    assert deployed.extract_key(doc, "a.b[1].c") == "2"
    assert deployed.extract_key(doc, "a.b[5].c") is None
    assert deployed.extract_key(doc, "a.b") is None
    with pytest.raises(ValueError):
        deployed.extract("x", {})


def test_github_fetcher_builds_authenticated_request(monkeypatch):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"tag: v1\n"

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["headers"] = dict(request.header_items())
        return Response()

    monkeypatch.setattr(deployed.urllib.request, "urlopen", fake_urlopen)
    fetch = deployed.github_fetcher("https://api.github.com/", "secret-token")
    assert fetch("org/gitops", "/apps/x values.yaml", "release/1") == "tag: v1\n"
    assert seen["url"] == "https://api.github.com/repos/org/gitops/contents/apps/x%20values.yaml?ref=release%2F1"
    assert seen["headers"]["Authorization"] == "Bearer secret-token"
    assert seen["headers"]["Accept"] == "application/vnd.github.raw"

    def failing(request, timeout):
        raise deployed.urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(deployed.urllib.request, "urlopen", failing)
    with pytest.raises(deployed.FetchError) as info:
        fetch("org/gitops", "x.yaml", "main")
    assert "401" in str(info.value) and "secret-token" not in str(info.value)


def test_cli_with_local_checkout_and_no_token_leak(tmp_path):
    checkout = tmp_path / "checkouts"
    for (repo, path), text in FILES.items():
        target = checkout / repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    config = dict(CONFIG, local_root=str(checkout))
    config["apps"] = CONFIG["apps"] + [{"name": "Escape", "envs": {"PROD": {"repo": "org/gitops", "path": "../../../etc/passwd", "key": "x"}}}]
    (tmp_path / "deploy.json").write_text(json.dumps(config))
    proc = run_script("github_deployed_versions", "--config", "deploy.json", cwd=tmp_path,
                      env_extra={"GITHUB_TOKEN": "ghp_should_never_show"})
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    rows = {r["label"]: r["cells"] for r in out["rows"]}
    assert rows["Backend"][1]["text"] == "v2.4.0-RC1"
    assert rows["Escape"][2]["status"] == "bad"
    assert "ghp_should_never_show" not in proc.stdout + proc.stderr
