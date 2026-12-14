#!/usr/bin/env python3
"""Deployed versions per app and environment, read from GitOps files, as cockpit ``matrix`` JSON.

  github_deployed_versions.py --config deployments.yaml

The config names, per app and environment, a file in a GitHub repo (or a local checkout) and how
to read the version from it: a dotted YAML/JSON key (``image.tag``, ``spec.items[0].tag``) or a
regex with one group. The token is read from the environment variable named in ``token_env``;
it is never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

from cockpit_core.util import load_structured, load_yaml_text  # noqa: E402

_SEGMENT_RE = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


class FetchError(Exception):
    pass


def extract_key(document: Any, dotted: str) -> Optional[str]:
    node = document
    for name, index in _SEGMENT_RE.findall(dotted):
        if index:
            if not isinstance(node, list) or int(index) >= len(node):
                return None
            node = node[int(index)]
        else:
            if not isinstance(node, dict) or name not in node:
                return None
            node = node[name]
    if node is None or isinstance(node, (dict, list)):
        return None
    return str(node)


def extract(text: str, spec: dict) -> Optional[str]:
    if spec.get("regex"):
        match = re.search(spec["regex"], text, re.M)
        if not match:
            return None
        return match.group(1) if match.groups() else match.group(0)
    if spec.get("key"):
        return extract_key(load_yaml_text(text), spec["key"])
    raise ValueError("env needs 'key' or 'regex'")


def github_fetcher(api_url: str, token: Optional[str], timeout: float = 15.0) -> Callable[[str, str, str], str]:
    def fetch(repo: str, path: str, ref: str) -> str:
        url = (f"{api_url.rstrip('/')}/repos/{urllib.parse.quote(repo, safe='/')}/contents/"
               f"{urllib.parse.quote(path.lstrip('/'), safe='/')}")
        if ref:
            url += "?" + urllib.parse.urlencode({"ref": ref})
        request = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github.raw", "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "hermes-cockpit",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        })
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise FetchError(f"HTTP {exc.code} for {repo}:{path}@{ref or 'default'}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FetchError(f"{type(exc).__name__} for {repo}:{path}") from None

    return fetch


def local_fetcher(root: Path) -> Callable[[str, str, str], str]:
    def fetch(repo: str, path: str, ref: str) -> str:
        base = (root / repo).resolve()
        target = (base / path).resolve()
        try:
            target.relative_to(base)
            return target.read_text(encoding="utf-8")
        except (ValueError, OSError) as exc:
            raise FetchError(f"cannot read {repo}/{path}: {type(exc).__name__}") from None

    return fetch


def build_matrix(config: dict, fetch: Callable[[str, str, str], str], clock: Callable[[], float] = time.time) -> dict:
    apps = config.get("apps") or []
    columns = [str(c) for c in (config.get("columns") or [])]
    if not columns:
        for app in apps:
            for env in (app.get("envs") or {}):
                if env not in columns:
                    columns.append(str(env))
    compare_to = config.get("compare_to")
    cache: dict[tuple, Any] = {}
    rows = []
    sources = set()
    for app in apps:
        values: dict[str, dict] = {}
        for env in columns:
            spec = (app.get("envs") or {}).get(env)
            if not spec:
                values[env] = {"text": "–", "status": "idle"}
                continue
            spec = {**{k: app.get(k) for k in ("repo", "ref", "key", "regex") if app.get(k)}, **spec}
            repo, path, ref = spec.get("repo"), spec.get("path"), spec.get("ref") or ""
            if not repo or not path:
                values[env] = {"text": "?", "status": "bad", "note": "repo and path required"}
                continue
            sources.add(f"{repo}@{ref}" if ref else repo)
            key = (repo, path, ref)
            try:
                if key not in cache:
                    try:
                        cache[key] = fetch(repo, path, ref)
                    except FetchError as exc:
                        cache[key] = exc
                text = cache[key]
                if isinstance(text, FetchError):
                    raise text
                version = extract(text, spec)
                values[env] = ({"text": version, "status": "ok"} if version
                               else {"text": "?", "status": "warn", "note": f"no match in {path}"})
            except (FetchError, ValueError) as exc:
                values[env] = {"text": "?", "status": "bad", "note": str(exc)}
            if spec.get("href"):
                values[env]["href"] = str(spec["href"])
        baseline = values.get(compare_to, {}).get("text") if compare_to else None
        if baseline and baseline not in ("–", "?"):
            for env, cell in values.items():
                if env != compare_to and cell.get("status") == "ok" and cell["text"] != baseline:
                    cell["highlight"] = True
        rows.append({"label": str(app.get("name") or "?"), "cells": [values[env] for env in columns]})
    payload = {"columns": columns, "rows": rows, "updated_at": clock()}
    meta = config.get("meta") or ("GitHub" if sources else "")
    if meta:
        payload["meta"] = meta
    if sources:
        payload["sources"] = sorted(sources)
    if config.get("title"):
        payload["title"] = str(config["title"])
    return payload


def read_env_file(path: Path, name: str) -> Optional[str]:
    """Return ``name`` from a dotenv-style file, or None."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        if not line.startswith(name + "="):
            continue
        value = line.split("=", 1)[1].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        return value or None
    return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="github_deployed_versions.py")
    parser.add_argument("--config", required=True, help="YAML/JSON config (relative to cockpit/data)")
    args = parser.parse_args(argv)
    config = load_structured(Path(args.config))
    if not isinstance(config, dict):
        print("config must be a mapping", file=sys.stderr)
        return 2
    if config.get("local_root"):
        fetch = local_fetcher(Path(config["local_root"]).expanduser())
    else:
        token_env = str(config.get("token_env") or "GITHUB_TOKEN")
        token = os.environ.get(token_env, "").strip() or None
        if not token and config.get("token_file"):
            token = read_env_file(Path(config["token_file"]).expanduser(), token_env)
        fetch = github_fetcher(str(config.get("api_url") or "https://api.github.com"), token,
                               float(config.get("timeout", 15)))
    print(json.dumps(build_matrix(config, fetch), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
