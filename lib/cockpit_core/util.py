"""Small shared helpers: paths, time, structured file IO, locking."""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX
    fcntl = None


def hermes_home() -> Path:
    """Active Hermes home; inside Hermes this honours the per-request profile override."""
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:  # noqa: BLE001 - standalone use without Hermes on the path
        pass
    raw = os.environ.get("HERMES_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".hermes"


def hermes_root(home: Optional[Path] = None) -> Path:
    """Root of the Hermes install that owns ``home`` (unwraps ``<root>/profiles/<name>``)."""
    home = Path(home) if home else hermes_home()
    if home.parent.name == "profiles":
        return home.parent.parent
    return home


def cockpit_home(explicit: Optional[str] = None, home: Optional[Path] = None) -> Path:
    """Inbox/data directory: explicit > $COCKPIT_HOME > pointer file > <hermes home>/cockpit.

    With ``home`` the lookup is pinned to that profile home and ``$COCKPIT_HOME`` is ignored."""
    if explicit:
        return Path(explicit).expanduser()
    if home is not None:
        return _profile_cockpit(Path(home))
    env = os.environ.get("COCKPIT_HOME", "").strip()
    if env:
        return Path(env).expanduser()
    return _profile_cockpit(hermes_home())


def _profile_cockpit(home: Path) -> Path:
    pointer = home / "cockpit-home"
    if pointer.is_file():
        target = pointer.read_text(encoding="utf-8").strip()
        if target:
            return Path(target).expanduser()
    return home / "cockpit"


def now() -> float:
    return time.time()


_INTERVAL_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$")


def parse_interval(value: Any, default: float) -> float:
    """``"5m"`` / ``"30s"`` / ``"1h"`` / ``300`` -> seconds."""
    if value is None or value == "":
        return float(default)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    match = _INTERVAL_RE.match(str(value))
    if not match:
        raise ValueError(f"invalid interval: {value!r}")
    factor = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)]
    return float(match.group(1)) * factor


def load_yaml_text(text: str) -> Any:
    """Parse YAML with PyYAML or ruamel.yaml; JSON (a YAML subset) works without either."""
    try:
        import yaml  # type: ignore

        return yaml.safe_load(text)
    except ImportError:
        pass
    try:
        from ruamel.yaml import YAML  # type: ignore

        return YAML(typ="safe", pure=True).load(text)
    except ImportError:
        pass
    try:
        return json.loads(text) if text.strip() else None
    except json.JSONDecodeError as exc:
        raise RuntimeError("no YAML parser available (install PyYAML) and file is not JSON") from exc


def dump_yaml_text(data: Any) -> str:
    try:
        import yaml  # type: ignore

        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    except ImportError:
        pass
    try:
        import io

        from ruamel.yaml import YAML  # type: ignore

        buf = io.StringIO()
        dumper = YAML(typ="safe", pure=True)
        dumper.default_flow_style = False
        dumper.dump(data, buf)
        return buf.getvalue()
    except ImportError:
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def load_structured(path: Path) -> Any:
    text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix.lower() == ".json":
        return json.loads(text) if text.strip() else None
    return load_yaml_text(text)


def save_structured(path: Path, data: Any) -> None:
    path = Path(path)
    if path.suffix.lower() == ".json":
        atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    else:
        atomic_write_text(path, dump_yaml_text(data))


def atomic_write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_json(path: Path, default: Any) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    return json.loads(text) if text.strip() else default


def write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Exclusive advisory lock shared by every process writing the same cockpit home."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as handle:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def safe_child(base: Path, relative: str) -> Path:
    """Resolve ``relative`` under ``base``; refuse absolute paths and traversal."""
    if not relative or Path(relative).is_absolute():
        raise ValueError(f"path must be relative to {base}: {relative!r}")
    base_resolved = Path(base).resolve()
    target = (base_resolved / relative).resolve()
    target.relative_to(base_resolved)
    return target


def clip(text: Any, limit: int) -> str:
    text = "" if text is None else str(text)
    text = text.strip()
    if limit > 0 and len(text) > limit:
        return text[: max(0, limit - 1)].rstrip() + "…"
    return text
