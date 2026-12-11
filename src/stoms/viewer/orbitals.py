"""Orbitals in the notebook viewer: the browser asks, OrbitalModel answers.

Mirrors :mod:`stoms.viewer.phonons`: in a live notebook widget, requests for
orbital metadata and isosurfaces travel over the widget bridge to the kernel.
Static HTML exports pre-populate the orbital list and the default orbital's
initial surface via :func:`initial_answers`.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

if TYPE_CHECKING:
    from ..web.orbitals import OrbitalModel

STRUCTURE_ID = "frame-0"


def orbital_model(source: Any) -> OrbitalModel:
    """An :class:`OrbitalModel` from a Molden/Cube file path or an existing
    ``OrbitalModel``."""
    from ..web.orbitals import OrbitalModel

    if isinstance(source, OrbitalModel):
        return source
    if isinstance(source, str | os.PathLike):
        return OrbitalModel.from_path(Path(source))
    raise TypeError(
        "view_orbitals() takes a .molden/.molden.input/.cube file path or "
        f"an OrbitalModel, not {type(source).__name__}"
    )


def answer(model: OrbitalModel, request: str) -> dict[str, Any] | None:
    """Reply to an orbital request (``structures/frame-0/orbitals`` or
    ``structures/frame-0/orbitals/surface?...``), or ``None`` if ``request``
    is not an orbital route."""
    from ..web.orbitals import DEFAULT_ISOVALUE, DEFAULT_RESOLUTION

    url = urlsplit(request)
    query = parse_qs(url.query)

    def one(name: str) -> str | None:
        return query.get(name, [None])[0]

    match url.path.strip("/").split("/"):
        case ["structures", structure_id, "orbitals"] if (
            structure_id == STRUCTURE_ID
        ):
            return model.metadata()
        case ["structures", structure_id, "orbitals", "surface"] if (
            structure_id == STRUCTURE_ID
        ):
            idx_raw = one("index")
            iso_raw = one("isovalue")
            res = one("resolution") or DEFAULT_RESOLUTION
            idx = (
                model.default_index if idx_raw in (None, "") else int(idx_raw)
            )
            iso = DEFAULT_ISOVALUE if iso_raw in (None, "") else float(iso_raw)
            return model.surface(idx, iso, res)
    return None


def initial_answers(model: OrbitalModel) -> dict[str, Any]:
    """Pre-computed API replies embedded in static/initial HTML documents."""
    from ..web.orbitals import (
        DEFAULT_ISOVALUE,
        DEFAULT_RESOLUTION,
        orbitals_available,
    )

    cache: dict[str, Any] = {
        f"structures/{STRUCTURE_ID}/orbitals": model.metadata(),
    }
    if orbitals_available():
        idx = model.default_index
        iso = DEFAULT_ISOVALUE
        res = DEFAULT_RESOLUTION if model.source_kind == "molden" else "fixed"
        key = (
            f"structures/{STRUCTURE_ID}/orbitals/surface"
            f"?index={idx}&isovalue={iso}&resolution={res}"
        )
        cache[key] = model.surface(idx, iso, DEFAULT_RESOLUTION)
    return cache
