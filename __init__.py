"""Hermes plugin entry point for the cockpit: lifecycle hooks only.

The dashboard tab (``dashboard/``) and the desktop page (``desktop/``) are loaded by Hermes on their
own; this module adds the hooks that put questions into the cockpit when an agent forgets to ask
(see ``lib/cockpit_core/hooks.py``).
"""

from __future__ import annotations

import sys
from pathlib import Path

_LIB = str(Path(__file__).resolve().parent / "lib")
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)


def register(ctx) -> None:
    from cockpit_core import hooks

    hooks.register(ctx)
