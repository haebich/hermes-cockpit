from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def test_shipped_ui_matches_sources():
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_ui.py"), "--check"],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_node_check_dashboard_bundle():
    proc = subprocess.run([NODE, "--check", str(ROOT / "dashboard" / "dist" / "index.js")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_node_check_desktop_plugin(tmp_path):
    module = tmp_path / "plugin.mjs"
    module.write_text((ROOT / "desktop" / "plugin.js").read_text(encoding="utf-8"), encoding="utf-8")
    proc = subprocess.run([NODE, "--check", str(module)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(not NODE or not os.environ.get("COCKPIT_JS_DEPS"),
                    reason="UI render tests need COCKPIT_JS_DEPS (react, react-dom, happy-dom)")
def test_ui_render_suite():
    proc = subprocess.run([NODE, "--test", str(ROOT / "tests" / "js")], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]


def test_manifest_contract():
    import json

    manifest = json.loads((ROOT / "dashboard" / "manifest.json").read_text())
    assert manifest["name"] == "cockpit"
    assert manifest["tab"]["path"] == "/cockpit"
    assert manifest["entry"] == "dist/index.js" and manifest["api"] == "plugin_api.py"
    for rel in (manifest["entry"], manifest["css"], manifest["api"]):
        assert (ROOT / "dashboard" / rel).is_file()
