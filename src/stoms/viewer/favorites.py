"""Persistent user favorites for the viewer controls.

Favorites are a list of canonical control IDs (``CONTROLS`` in
``stoms/web/static/viewer.js`` / ``controls.json``). Like GUI profiles, they
only organize which controls are shown together; they never change a setting
or the rendered structure, and are not part of ``get_settings()`` or settings
files.

User defaults live in ``~/.config/stoms/viewer.json`` (or
``$XDG_CONFIG_HOME/stoms/viewer.json``, overridable via
``STOMS_VIEWER_CONFIG``).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .profiles import control_registry


def config_path() -> Path:
    """Path of the user-level viewer config file."""
    override = os.environ.get("STOMS_VIEWER_CONFIG")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "stoms" / "viewer.json"


def check_favorites(ids: Any) -> list[str]:
    """Validate and normalize a list of favorite control IDs.

    Resolves ``CONTROL_ALIASES``, drops unknown IDs (for forward compatibility
    with newer STOMS versions), and deduplicates while preserving order.
    """
    if isinstance(ids, (str, bytes)) or not isinstance(ids, Iterable):
        raise ValueError(
            f"favorites must be a list of control IDs, not {type(ids).__name__}"
        )
    registry = control_registry()
    known = set(registry["ids"])
    aliases = registry["aliases"]
    result: list[str] = []
    seen: set[str] = set()
    for item in ids:
        if not isinstance(item, str):
            raise ValueError(
                f"each favorite control ID must be a string, not {item!r}"
            )
        current = aliases.get(item, item)
        if current in known and current not in seen:
            seen.add(current)
            result.append(current)
    return result


def load_default_favorites() -> list[str]:
    """Load the user's saved favorite control IDs, or ``[]`` if unavailable."""
    path = config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, dict):
        return []
    favs = raw.get("favorites")
    if not isinstance(favs, list):
        return []
    try:
        return check_favorites(favs)
    except ValueError:
        return []


def save_default_favorites(ids: Iterable[str]) -> Path | None:
    """Persist ``ids`` as the user's default favorites in ``viewer.json``.

    Preserves other keys in the file. Returns the path written, or ``None`` if
    the config directory is not writable (e.g. a read-only sandbox).
    """
    normalized = check_favorites(ids)
    path = config_path()
    existing: dict[str, Any] = {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            existing = loaded
    except (OSError, ValueError):
        pass
    existing["favorites"] = normalized
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        return None
    return path
