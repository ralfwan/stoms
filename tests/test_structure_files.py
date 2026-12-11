"""Structure files written in the browser (viewer.js structureFileText, for
the notebook viewer and its HTML files), read back with ASE; and rings found
by Python for the notebook viewer (as the ledger server finds them)."""

import io
import json
from typing import Any
from urllib.parse import quote

import numpy as np
import pytest
from ase.build import bulk, graphene, molecule
from ase.calculators.singlepoint import SinglePointCalculator
from ase.io import read
from test_web_viewer import _evaluate

from stoms.analysis.rings import ring_request
from stoms.viewer import view
from stoms.viewer.frames import frame_payload


def _written(frames: list[dict[str, Any]], fmt: str) -> str:
    [text] = _evaluate((f"structureFileText(structure, {fmt!r})", frames))
    return text


def _frame(atoms: Any, k: int = 0) -> dict[str, Any]:
    return json.loads(json.dumps(frame_payload(atoms, k)))


def test_extxyz_keeps_energy_and_forces_of_every_frame() -> None:
    frames = []
    for k in range(2):
        atoms = bulk("Cu", "fcc", a=3.6, cubic=True)
        atoms.positions[0] += [0.1 * k, 0, 0]
        forces = np.arange(12, dtype=float).reshape(4, 3) * (k + 1)
        atoms.calc = SinglePointCalculator(
            atoms, energy=-3.5 - k, forces=forces
        )
        frames.append(atoms)
    text = _written([_frame(a, k) for k, a in enumerate(frames)], "extxyz")
    back = read(io.StringIO(text), index=":", format="extxyz")
    assert len(back) == 2
    for original, copy in zip(frames, back, strict=True):
        assert np.allclose(copy.positions, original.positions)
        assert np.allclose(copy.cell[:], original.cell[:])
        assert copy.get_potential_energy() == pytest.approx(
            original.get_potential_energy()
        )
        assert np.allclose(copy.get_forces(), original.get_forces())


def test_poscar_and_cif_hold_the_geometry() -> None:
    atoms = bulk("NaCl", "rocksalt", a=5.64, cubic=True)
    atoms.rattle(0.05, seed=1)
    frame = _frame(atoms)
    poscar = read(io.StringIO(_written(frame, "poscar")), format="vasp")
    cif = read(io.StringIO(_written(frame, "cif")), format="cif")
    for copy in (poscar, cif):
        assert sorted(copy.get_chemical_symbols()) == sorted(
            atoms.get_chemical_symbols()
        )
        assert copy.cell.cellpar() == pytest.approx(atoms.cell.cellpar())
        # The same positions, as a set (POSCAR groups atoms by element).
        pairs = sorted(
            (s, *np.round(p, 4))
            for s, p in zip(
                copy.get_chemical_symbols(),
                copy.get_scaled_positions(wrap=True),
                strict=True,
            )
        )
        wanted = sorted(
            (s, *np.round(p, 4))
            for s, p in zip(
                atoms.get_chemical_symbols(),
                atoms.get_scaled_positions(wrap=True),
                strict=True,
            )
        )
        assert pairs == wanted


def test_a_molecule_needs_extxyz() -> None:
    frame = _frame(molecule("H2O"))
    back = read(io.StringIO(_written(frame, "extxyz")), format="extxyz")
    assert back.get_chemical_symbols() == ["O", "H", "H"]
    [message] = _evaluate(
        (
            "(() => { try { structureFileText(structure, 'poscar'); }"
            " catch (error) { return error.message; } })()",
            frame,
        )
    )
    assert "needs a cell" in message


def test_python_finds_rings_for_the_notebook_viewer() -> None:
    sheet = graphene(a=2.46, vacuum=5).repeat((3, 3, 1))
    viewer = view([sheet, sheet], static=True)
    settings = json.dumps({"method": "planar", "max_size": 12})
    found = viewer._answer_rings(
        f"structures/frame-1/rings?settings={quote(settings, safe='-_.!~*()')}"
    )
    assert found is not None and len(found["rings"]) == 9
    assert found == ring_request(sheet, settings)
    assert viewer._answer_rings("structures/frame-0/symmetry") is None
    with pytest.raises(LookupError):
        viewer._answer_rings("structures/frame-5/rings?settings=%7B%7D")
    with pytest.raises(ValueError):
        ring_request(sheet, json.dumps({"max_size": 99}))
