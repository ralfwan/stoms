"""The notebook viewer as a widget (anywidget), linked to Python."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import anywidget
import traitlets

from .base import (
    DEFAULT_PROFILE,
    PROFILES,
    ViewerBase,
    check_direction,
    check_measurements,
    check_profile,
    check_rotation,
    check_view,
)
from .document import DEFAULT_HEIGHT, document
from .favorites import (
    check_favorites,
    load_default_favorites,
    save_default_favorites,
)
from .frames import as_images, frame_payload
from .static import _frame_index

if TYPE_CHECKING:
    from ..web.orbitals import OrbitalModel
    from ..web.phonons import PhononModel


class StaleViewError(RuntimeError):
    """The browser has not drawn the viewer's current state yet."""


class Viewer(ViewerBase, anywidget.AnyWidget):
    """STOMS viewer in a notebook, linked to Python.

    ``frame``, ``settings``, ``camera`` and ``profile`` are synced both ways: what you
    change in the viewer is seen here once the cell has finished, and what
    you set here is shown at once. The browser draws, so SVG images come from
    the browser too: after every change it sends the SVG of what it shows,
    which ``save()`` writes.
    """

    _esm = Path(__file__).with_name("widget.js")
    _document = traitlets.Unicode("").tag(sync=True)
    frame = traitlets.Int(0).tag(sync=True)
    settings = traitlets.Dict().tag(sync=True)
    camera = traitlets.Dict().tag(sync=True)
    # The controls shown (see ViewerBase.profile); not a setting.
    _profile = traitlets.Unicode(DEFAULT_PROFILE).tag(sync=True)
    # Control IDs shown in the ★ Favorites panel; not a setting.
    _favorites: traitlets.List[str] = traitlets.List().tag(sync=True)
    # The browser's last drawing: {"state": {frame, settings, camera}, "svg"}.
    _snapshot = traitlets.Dict().tag(sync=True)
    # Measurements made in the browser (📏), with their values; see measurements.
    _measurements: traitlets.List[dict[str, Any]] = traitlets.List().tag(
        sync=True
    )

    def __init__(
        self,
        images: Any,
        *,
        frame: int = 0,
        settings: dict[str, Any] | None = None,
        camera: dict[str, Any] | None = None,
        measurements: list[dict[str, Any]] | None = None,
        height: int = DEFAULT_HEIGHT,
        title: str = "STOMS viewer",
        phonons: PhononModel | None = None,
        orbitals: OrbitalModel | None = None,
        profile: str = DEFAULT_PROFILE,
        favorites: list[str] | None = None,
    ) -> None:
        self._images = as_images(images)
        self._frames = [
            frame_payload(atoms, i) for i, atoms in enumerate(self._images)
        ]
        self._phonons = phonons
        if phonons is not None:
            if len(self._frames) != 1:
                raise ValueError("phonons belong to one structure")
            # The page then shows the vibration panel and the band plot.
            self._frames[0].update(has_modes=True, has_phonons=True)
        self._orbitals = orbitals
        if orbitals is not None:
            if len(self._frames) != 1:
                raise ValueError("orbitals belong to one structure")
            self._frames[0].update(has_orbitals=True)
        self._height = height
        self._title = title
        initial_favorites = (
            load_default_favorites()
            if favorites is None
            else check_favorites(favorites)
        )
        super().__init__(
            frame=_frame_index(frame, len(self._images)),
            settings=copy.deepcopy(settings or {}),
            camera=copy.deepcopy(camera or {}),
            _profile=check_profile(profile),
            _favorites=initial_favorites,
            # Values follow from the page's first snapshot.
            _measurements=check_measurements(measurements or []),
        )
        self._document = document(self._data(bridge=True))
        self.on_msg(self._on_message)

    @property
    def phonons(self) -> PhononModel | None:
        """The phonon calculation behind the vibration panel, if any."""
        return self._phonons

    @property
    def orbitals(self) -> OrbitalModel | None:
        """The orbital/volumetric model behind the orbitals panel, if any."""
        return self._orbitals

    def _on_message(self, _: Any, content: Any, buffers: Any) -> None:
        """Requests of the page: what ``stoms serve`` computes on request
        (phonons, orbitals; symmetry at another tolerance; rings), and
        persisting favorites edited in the viewer. Replies carry the
        request's ``id``."""
        if not isinstance(content, dict):
            return
        if content.get("type") == "favorites":
            try:
                checked = check_favorites(content.get("favorites") or [])
            except ValueError:
                return
            self._favorites = checked
            save_default_favorites(checked)
            return
        if content.get("type") != "api":
            return
        reply: dict[str, Any] = {"type": "api", "id": content.get("id")}
        try:
            path = str(content.get("path"))
            found = self._answer_symmetry(path)
            if found is None:
                found = self._answer_rings(path)
            if found is not None:
                reply["data"] = found
                self.send(reply)
                return
            if self._orbitals is not None:
                from .orbitals import answer as answer_orbitals

                orb = answer_orbitals(self._orbitals, path)
                if orb is not None:
                    reply["data"] = orb
                    self.send(reply)
                    return
            if self._phonons is None:
                raise LookupError("this viewer has no phonon calculation")
            from .phonons import answer

            reply["data"] = answer(self._phonons, path)
        except Exception as error:  # reported in the viewer
            reply["error"] = str(error) or type(error).__name__
        self.send(reply)

    @property
    def measurements(self) -> list[dict[str, Any]]:
        result = []
        for item in self._measurements:
            atoms = item.get("atoms") or []
            entry = {
                "kind": item.get("kind"),
                "atoms": [ref.get("index") for ref in atoms],
                "images": [
                    tuple(ref.get("image") or (0, 0, 0)) for ref in atoms
                ],
                "value": tuple(item["value"])
                if item.get("kind") == "position"
                and item.get("value") is not None
                else item.get("value"),
                "unit": "Å"
                if item.get("kind")
                in ("position", "distance", "plane-distance")
                else "°",
            }
            if item.get("kind") == "distance":
                entry["nearest"] = item.get("nearest")
                if item.get("delta_frac") is not None:
                    entry["delta_frac"] = tuple(item["delta_frac"])
            if "planes" in item:
                entry["planes"] = [_plane_summary(p) for p in item["planes"]]
            result.append(entry)
        return result

    def _measurement_items(self) -> list[dict[str, Any]]:
        return [
            {
                "kind": item.get("kind"),
                "atoms": item.get("atoms"),
                **({"planes": item["planes"]} if "planes" in item else {}),
            }
            for item in self._measurements
        ]

    def _api_cache(self) -> dict[str, Any]:
        cache: dict[str, Any] = {}
        if self._phonons is not None:
            from .phonons import initial_answers

            cache.update(initial_answers(self._phonons))
        if self._orbitals is not None:
            from .orbitals import initial_answers as orbital_initial_answers

            cache.update(orbital_initial_answers(self._orbitals))
        return cache

    @traitlets.validate("_profile")
    def _valid_profile(self, proposal: Any) -> str:
        if proposal["value"] not in PROFILES:
            raise traitlets.TraitError(
                f'profile is "simple" or "advanced", not {proposal["value"]!r}'
            )
        return str(proposal["value"])

    @traitlets.validate("_favorites")
    def _valid_favorites(self, proposal: Any) -> list[str]:
        try:
            return check_favorites(proposal["value"])
        except ValueError as error:
            raise traitlets.TraitError(str(error)) from None

    @traitlets.validate("frame")
    def _valid_frame(self, proposal: Any) -> int:
        try:
            return _frame_index(proposal["value"], len(self._images))
        except (TypeError, IndexError) as error:
            raise traitlets.TraitError(str(error)) from None

    def set_images(self, images: Any) -> None:
        """Show other frames, keeping the settings and the view."""
        found = as_images(images)
        frames = [frame_payload(atoms, i) for i, atoms in enumerate(found)]
        self._images, self._frames = found, frames
        self._phonons = None  # they belonged to the old structure
        self._orbitals = None
        with self.hold_sync():
            self.frame = min(self.frame, len(found) - 1)
            self._measurements = []
            self._snapshot = {}
            self._document = document(self._data(bridge=True))

    def set_view(self, name: str) -> None:
        """Turn the view: "top", "side-a", "side-b", or along an axis ("a",
        "b", "c", "x", "y", "z"; "-c" from the other side).

        The browser turns it, so the viewer must be displayed; ``camera``
        holds the new view once the cell has finished.
        """
        self.send({"type": "view", "name": check_view(name)})

    def rotate(self, angle: float, axis: str = "screen-z") -> None:
        """Turn the view by ``angle`` degrees about ``axis``: "screen-z" (in
        the screen plane), "screen-x", "screen-y", a cell axis ("a", "b",
        "c") or a Cartesian one ("x", "y", "z"). Positive is anticlockwise
        seen from the axis' tip; turns add up.

        The browser turns it, so the viewer must be displayed; ``camera``
        holds the new view once the cell has finished.
        """
        value, name = check_rotation(angle, axis)
        self.send({"type": "turn", "axis": name, "angle": value})

    def view_along(
        self,
        direction: Any,
        kind: str = "uvw",
        up: Any = None,
    ) -> None:
        """Look along ``direction`` (it points at you): a lattice direction
        [u, v, w] (``kind="uvw"``), the normal of the plane (h, k, l)
        (``"hkl"``) or a Cartesian vector (``"xyz"``). ``up``, in the same
        kind, points up the screen as far as it can (default: the surface
        normal, or a when looking along it).

        The browser turns it, so the viewer must be displayed.
        """
        vector, name, up_vector = check_direction(direction, kind, up)
        self.send(
            {
                "type": "along",
                "kind": name,
                "direction": vector,
                "up": up_vector,
            }
        )

    def _state(self) -> dict[str, Any]:
        return {
            "frame": self.frame,
            "settings": self.settings,
            "camera": self.camera,
        }

    def to_svg(self) -> str:
        """The SVG image the browser drew for the current state.

        Raises StaleViewError when nothing was drawn yet, or the state was
        changed from Python in the running cell (the browser's drawing of it
        arrives once the cell has finished).
        """
        snapshot = self._snapshot
        if not snapshot or "svg" not in snapshot:
            raise StaleViewError(
                "no SVG has been drawn yet: the browser draws it. Display "
                "the viewer (end a cell with it), then save in a later cell."
            )
        if snapshot.get("state") != self._state():
            raise StaleViewError(
                "the browser has not drawn the latest changes yet (made in "
                "this cell?); Jupyter delivers its drawing when the cell has "
                "finished: call save() in the next cell"
            )
        return str(snapshot["svg"])

    def save(self, path: str | os.PathLike[str]) -> Path:
        """Write the view as an ``.svg`` image (vector graphics, as shown)
        or as a standalone, interactive ``.html`` file."""
        target = Path(path)
        suffix = target.suffix.lower()
        if suffix == ".svg":
            target.write_text(self.to_svg(), encoding="utf-8")
            return target
        if suffix in (".html", ".htm"):
            return self._save_html(target)
        raise ValueError(
            f"save() writes .svg or .html files, not {target.suffix!r}"
        )


def _plane_summary(plane: Any) -> dict[str, Any]:
    """A plane of a plane measurement for ``measurements``: ``{"h", "k",
    "l", "t"}``, or ``{"atoms": [index], "images": [(i, j, k)]}``."""
    if not isinstance(plane, dict) or "atoms" not in plane:
        return dict(plane) if isinstance(plane, dict) else {}
    refs = plane.get("atoms") or []
    return {
        "atoms": [ref.get("index") for ref in refs],
        "images": [tuple(ref.get("image") or (0, 0, 0)) for ref in refs],
    }
