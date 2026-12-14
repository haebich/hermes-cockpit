#!/usr/bin/env bash
# Run the whole suite. Set HERMES_PYTHON to the Hermes venv python. Optional:
#   PYTEST_LIB=<dir with pytest installed via pip --target>   when the venv has no pytest
#   COCKPIT_JS_DEPS=<dir with node_modules/{react,react-dom,happy-dom}>   enables the UI render tests
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${HERMES_PYTHON:-python3}"
[ -x "$PY" ] || PY=python3
if [ -n "${PYTEST_LIB:-}" ]; then export PYTHONPATH="${PYTEST_LIB}${PYTHONPATH:+:$PYTHONPATH}"; fi
"$PY" scripts/build_ui.py --check
"$PY" -m pytest -q -p no:cacheprovider -rs tests "$@"
if [ -n "${COCKPIT_JS_DEPS:-}" ]; then node --test tests/js/; fi
