"""Unit tests for the pure JS structure builder engine (builder.js)."""

from __future__ import annotations

import io
import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from ase.io import read

ROOT = Path(__file__).parents[1]
BUILDER_JS = ROOT / "src" / "stoms" / "web" / "static" / "builder.js"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="needs node"
)

_RUNNER = """
const BUILDER = require(process.argv[1]);
const fn = eval(`(${process.argv[2]})`);
const input = JSON.parse(process.argv[3]);
try {
  const out = fn(BUILDER, input);
  process.stdout.write(JSON.stringify({ ok: true, value: out }));
} catch (err) {
  process.stdout.write(JSON.stringify({ ok: false, error: err.message }));
}
"""


def _run(js_fn: str, payload: Any = None) -> Any:
    proc = subprocess.run(
        ["node", "-e", _RUNNER, str(BUILDER_JS), js_fn, json.dumps(payload)],
        capture_output=True,
        text=True,
        check=True,
    )
    res = json.loads(proc.stdout)
    if not res["ok"]:
        raise RuntimeError(res["error"])
    return res["value"]


def _evaluated_structure() -> dict[str, Any]:
    return {
        "id": "struct-001",
        "formula": "H2O",
        "file": "water.extxyz",
        "source": "file:water.extxyz",
        "tags": ["dft", "relaxed"],
        "symbols": ["O", "H", "H"],
        "numbers": [8, 1, 1],
        "positions": [
            [0.0, 0.0, 0.0],
            [0.757, 0.586, 0.0],
            [-0.757, 0.586, 0.0],
        ],
        "cell": [[10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [0.0, 0.0, 10.0]],
        "pbc": [True, True, True],
        "mass": 18.015,
        "evaluations": [
            {
                "id": "eval-1",
                "method": "vasp/pbe",
                "scalars": [{"name": "energy", "value": -14.23, "unit": "eV"}],
                "vectors": [{"name": "forces", "unit": "eV/A"}],
            }
        ],
        "arrays": {
            "forces": [[0.1, -0.2, 0.0], [-0.05, 0.1, 0.0], [-0.05, 0.1, 0.0]],
            "charges": [-0.8, 0.4, 0.4],
            "magmoms": [0.0, 0.0, 0.0],
            "velocities": [[0.01, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]],
        },
        "info": {
            "energy": -14.23,
            "free_energy": -14.23,
            "stress": [0.1, 0.1, 0.1, 0.0, 0.0, 0.0],
            "dipole": [0.0, 1.85, 0.0],
        },
        "metadata": {"calculator": "VASP"},
        "forces": [[0.1, -0.2, 0.0], [-0.05, 0.1, 0.0], [-0.05, 0.1, 0.0]],
        "energy": -14.23,
        "stress": [0.1, 0.1, 0.1, 0.0, 0.0, 0.0],
        "has_modes": True,
        "has_phonons": True,
        "has_orbitals": True,
    }


def test_fork_strips_all_evaluations_and_never_mutates_original() -> None:
    res = _run(
        """(B, orig) => {
          const before = JSON.stringify(orig);
          const session = B.forkForEdit(orig);
          const s2 = B.moveAtoms(session, [0], [1, 0, 0]);
          return {
            origUnchanged: JSON.stringify(orig) === before,
            present: session.present,
            moved: s2.present,
            originalName: session.originalName,
            dirtyInit: session.dirty,
            dirtyAfter: s2.dirty,
          };
        }""",
        _evaluated_structure(),
    )
    assert res["origUnchanged"] is True
    assert res["originalName"] == "water.extxyz"
    assert res["dirtyInit"] is False
    assert res["dirtyAfter"] is True
    p = res["present"]
    assert p["symbols"] == ["O", "H", "H"]
    assert p["numbers"] == [8, 1, 1]
    assert p["positions"] == [
        [0.0, 0.0, 0.0],
        [0.757, 0.586, 0.0],
        [-0.757, 0.586, 0.0],
    ]
    assert p["cell"] == [[10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [0.0, 0.0, 10.0]]
    assert p["pbc"] == [True, True, True]
    # Hard invariant: zero evaluations survive forkForEdit
    assert p["evaluations"] == []
    assert p["arrays"] == {}
    assert p["info"] == {}
    assert p["metadata"] == {}
    assert p["has_modes"] is False
    assert p["has_phonons"] is False
    assert p["has_orbitals"] is False
    for forbidden in (
        "forces",
        "energy",
        "stress",
        "velocities",
        "charges",
        "magmoms",
        "dipole",
    ):
        assert forbidden not in p


def test_delete_move_species_add_duplicate_and_undo_redo() -> None:
    res = _run(
        """(B, orig) => {
          let s = B.forkForEdit(orig);
          // Move atom 1 in Cartesian
          s = B.moveAtoms(s, [1], [0.5, -0.2, 0.1]);
          const afterMoveCart = s.present.positions[1];
          // Move atom 2 in fractional (0.1 along a = 1.0 A)
          s = B.moveAtoms(s, [2], [0.1, 0, 0], { fractional: true });
          const afterMoveFrac = s.present.positions[2];
          // Change species of atom 0 to N (case-insensitive)
          s = B.changeSpecies(s, [0], "n");
          const afterSpecies = { symbols: s.present.symbols, numbers: s.present.numbers, formula: s.present.formula };
          // Add atom relative to atom 0
          s = B.addAtom(s, "C", [0, 0, 1.5], { relativeTo: 0 });
          const afterAdd = { count: s.present.positions.length, lastSym: s.present.symbols.at(-1), lastPos: s.present.positions.at(-1) };
          // Duplicate atoms [0, 3] with offset [2, 0, 0]
          s = B.duplicateAtoms(s, [0, 3], [2, 0, 0]);
          const afterDup = { count: s.present.positions.length, symbols: s.present.symbols, lastPos: s.present.positions.at(-1) };
          // Delete atoms [1, 2]
          s = B.deleteAtoms(s, [1, 2]);
          const afterDel = { count: s.present.positions.length, symbols: s.present.symbols };
          // Undo twice, then redo once
          const canUndoBefore = B.canUndo(s);
          s = B.undo(s);
          const afterUndo1 = s.present.positions.length;
          s = B.undo(s);
          const afterUndo2 = s.present.positions.length;
          const canRedoAfterUndo = B.canRedo(s);
          s = B.redo(s);
          const afterRedo1 = s.present.positions.length;
          // Branching edit clears redo stack
          s = B.addAtom(s, "Fe", [5, 5, 5]);
          const canRedoAfterBranch = B.canRedo(s);
          return {
            afterMoveCart, afterMoveFrac, afterSpecies, afterAdd, afterDup, afterDel,
            canUndoBefore, afterUndo1, afterUndo2, canRedoAfterUndo, afterRedo1, canRedoAfterBranch,
          };
        }""",
        _evaluated_structure(),
    )
    assert np.allclose(res["afterMoveCart"], [1.257, 0.386, 0.1])
    assert np.allclose(res["afterMoveFrac"], [0.243, 0.586, 0.0])
    assert res["afterSpecies"] == {
        "symbols": ["N", "H", "H"],
        "numbers": [7, 1, 1],
        "formula": "H2N",
    }
    assert res["afterAdd"] == {
        "count": 4,
        "lastSym": "C",
        "lastPos": [0.0, 0.0, 1.5],
    }
    assert res["afterDup"]["count"] == 6
    assert res["afterDup"]["symbols"] == ["N", "H", "H", "C", "N", "C"]
    assert np.allclose(res["afterDup"]["lastPos"], [2.0, 0.0, 1.5])
    assert res["afterDel"] == {"count": 4, "symbols": ["N", "C", "N", "C"]}
    assert res["canUndoBefore"] is True
    assert res["afterUndo1"] == 6
    assert res["afterUndo2"] == 4
    assert res["canRedoAfterUndo"] is True
    assert res["afterRedo1"] == 6
    assert res["canRedoAfterBranch"] is False


def test_invalid_element_symbol_rejected() -> None:
    with pytest.raises(RuntimeError, match="Unknown element symbol"):
        _run(
            """(B, orig) => {
              const s = B.forkForEdit(orig);
              return B.changeSpecies(s, [0], "Zz");
            }""",
            _evaluated_structure(),
        )


def test_screen_delta_to_world_and_axis_locks() -> None:
    # Identity camera: screen x = world x, screen y = -world y, scale = 20 px/A
    # Plus a tilted camera and non-orthogonal hexagonal cell.
    res = _run(
        """(B) => {
          const camId = { R: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], scale: 20 };
          const free = B.screenDeltaToWorld(40, -20, camId);
          const lockX = B.screenDeltaToWorld(40, 30, camId, { axisLock: "x" });
          const lockY = B.screenDeltaToWorld(40, -20, camId, { axisLock: "y" });
          // Looking straight down z -> lockZ falls back smoothly to vertical drag (-dy / scale)
          const lockZEdgeOn = B.screenDeltaToWorld(40, -20, camId, { axisLock: "z" });
          const zEndOn = B.isAxisEndOn("z", camId);
          const xEndOn = B.isAxisEndOn("x", camId);
          // Hexagonal cell: a = [4, 0, 0], b = [2, 2*sqrt(3), 0], c = [0, 0, 10]
          const hexCell = [[4, 0, 0], [2, 2 * Math.sqrt(3), 0], [0, 0, 10]];
          // Drag along b direction in screen coords: b_hat = (0.5, sqrt(3)/2, 0), screen (dx, dy) = (10, -10*sqrt(3)) -> 20 px = 1 A along b
          const lockB = B.screenDeltaToWorld(10, -10 * Math.sqrt(3), camId, { axisLock: "b", cell: hexCell });
          return { free, lockX, lockY, lockZEdgeOn, zEndOn, xEndOn, lockB };
        }""",
    )
    assert np.allclose(res["free"], [2.0, 1.0, 0.0])
    assert np.allclose(res["lockX"], [2.0, 0.0, 0.0])
    assert np.allclose(res["lockY"], [0.0, 1.0, 0.0])
    assert np.allclose(res["lockZEdgeOn"], [0.0, 0.0, 1.0])
    assert res["zEndOn"] is True
    assert res["xEndOn"] is False
    assert np.allclose(res["lockB"], [0.5, math.sqrt(3) / 2, 0.0], atol=1e-6)


def test_ray_plane_intersect_and_reference_depth_plane() -> None:
    res = _run(
        """(B, orig) => {
          const s = B.forkForEdit(orig).present;
          // Camera looking down -z (R = identity), centre = [0, 0, 0], scale = 25 px/A, pan = [0, 0], 400x300
          const cam = {
            R: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            scale: 25,
            pan: [0, 0],
            centre: [0, 0, 0],
            width: 400,
            height: 300,
          };
          // Plane at z = 3.5 parallel to screen
          const hit = B.rayPlaneIntersect(250, 125, cam, { point: [0, 0, 3.5], normal: [0, 0, 1] });
          // Selected atom plane uses selected atom centroid
          const planeSel = B.referenceDepthPlane(s, { mode: "auto", selectedIndices: [1], camera: cam });
          // Slice plane overrides when mode === "slice"
          const planeSlice = B.referenceDepthPlane(s, {
            mode: "slice",
            selectedIndices: [1],
            slicePlane: { point: [5, 5, 4], normal: [0, 0, 1] },
            camera: cam,
          });
          // Centre plane uses all atoms
          const planeCentre = B.referenceDepthPlane(s, { mode: "centre", selectedIndices: [1], camera: cam });
          return { hit, planeSel, planeSlice, planeCentre };
        }""",
        _evaluated_structure(),
    )
    # screenX=250 -> (250-200)/25 = +2.0 A; screenY=125 -> (150-125)/25 = +1.0 A; z=3.5
    assert np.allclose(res["hit"], [2.0, 1.0, 3.5])
    assert np.allclose(res["planeSel"]["point"], [0.757, 0.586, 0.0])
    assert np.allclose(res["planeSlice"]["point"], [5.0, 5.0, 4.0])
    assert np.allclose(
        res["planeCentre"]["point"], [0.0, (0.586 + 0.586) / 3, 0.0]
    )


def test_geometry_only_exports_parse_cleanly_with_ase() -> None:
    res = _run(
        """(B, orig) => {
          let s = B.forkForEdit(orig);
          s = B.addAtom(s, "C", [2.5, 3.5, 4.5]);
          return {
            extxyz: B.exportGeometry(s.present, "extxyz", { stem: "water" }),
            vasp: B.exportGeometry(s.present, "vasp", { stem: "water" }),
            cif: B.exportGeometry(s.present, "cif", { stem: "water" }),
          };
        }""",
        _evaluated_structure(),
    )
    # 1. extxyz: parses with ASE, has exact geometry, ZERO evaluations
    extxyz_text = res["extxyz"]["content"]
    assert res["extxyz"]["filename"] == "water_edited.extxyz"
    for forbidden in (
        "energy",
        "forces",
        "stress",
        "charges",
        "magmoms",
        "dipole",
        "velocities",
    ):
        assert forbidden not in extxyz_text.lower()
    atoms_xyz = read(io.StringIO(extxyz_text), format="extxyz")
    assert atoms_xyz.get_chemical_symbols() == ["O", "H", "H", "C"]
    assert np.allclose(atoms_xyz.positions[3], [2.5, 3.5, 4.5])
    assert atoms_xyz.info == {}
    assert set(atoms_xyz.arrays.keys()) == {"numbers", "positions"}

    # 2. VASP POSCAR: parses with ASE
    vasp_text = res["vasp"]["content"]
    assert res["vasp"]["filename"] == "water_edited.vasp"
    atoms_vasp = read(io.StringIO(vasp_text), format="vasp")
    assert len(atoms_vasp) == 4
    assert sorted(atoms_vasp.get_chemical_symbols()) == ["C", "H", "H", "O"]

    # 3. CIF: parses with ASE
    cif_text = res["cif"]["content"]
    assert res["cif"]["filename"] == "water_edited.cif"
    atoms_cif = read(io.StringIO(cif_text), format="cif")
    assert len(atoms_cif) == 4
    assert sorted(atoms_cif.get_chemical_symbols()) == ["C", "H", "H", "O"]


def test_clean_stem_and_nonperiodic_and_2d_slab_extxyz() -> None:
    res = _run(
        """(B) => {
          const stems = {
            path: B.cleanStem("/home/user/projects/v2.0/" + "a".repeat(120) + "/my slab (2).extxyz"),
            edited: B.cleanStem("slab_edited.extxyz (2)"),
            dots: B.cleanStem("..."),
            winPath: B.cleanStem("C:\\\\data\\\\mol.xyz"),
          };
          const mol = {
            symbols: ["O", "H", "H"],
            positions: [[0, 0, 0], [0.757, 0.586, 0], [-0.757, 0.586, 0]],
            cell: [[0, 0, 0], [0, 0, 0], [0, 0, 0]],
            pbc: [false, false, false],
          };
          const slab2d = {
            symbols: ["C", "C"],
            positions: [[0, 0, 0], [1.42, 0, 0]],
            cell: [[2.46, 0, 0], [1.23, 2.13, 0], [0, 0, 0]],
            pbc: [true, true, false],
          };
          return {
            stems,
            molExtxyz: B.serializeExtxyz(mol),
            slab2dExtxyz: B.serializeExtxyz(slab2d),
          };
        }""",
    )
    assert res["stems"]["path"] == "my_slab_2"
    assert res["stems"]["edited"] == "slab"
    assert res["stems"]["dots"] == "structure"
    assert res["stems"]["winPath"] == "mol"
    assert "Lattice=" not in res["molExtxyz"]
    assert 'pbc="F F F"' in res["molExtxyz"]
    mol_atoms = read(io.StringIO(res["molExtxyz"]), format="extxyz")
    assert mol_atoms.get_chemical_symbols() == ["O", "H", "H"]
    assert not any(mol_atoms.pbc)

    assert "Lattice=" in res["slab2dExtxyz"]
    assert 'pbc="T T F"' in res["slab2dExtxyz"]
    slab_atoms = read(io.StringIO(res["slab2dExtxyz"]), format="extxyz")
    assert list(slab_atoms.pbc) == [True, True, False]
    assert np.allclose(slab_atoms.cell[0], [2.46, 0, 0])


def test_safe_filename_preserves_suffix_on_truncation() -> None:
    from stoms.web.server import _safe_filename

    long_name = "a" * 130 + "_edited.extxyz"
    safe = _safe_filename(long_name)
    assert len(safe) <= 120
    assert safe.endswith(".extxyz")


def test_poscar_prefixed_extxyz_loads_cleanly(tmp_path: Path) -> None:
    """Filenames like POSCAR_Ti7O9_g_edited.extxyz must be read as extxyz, not VASP."""
    from stoms.atomsledger import AtomsLedger
    from stoms.web.extxyz import load_extxyz

    extxyz_path = tmp_path / "POSCAR_Ti7O9_g_edited.extxyz"
    extxyz_path.write_text(
        '2\nLattice="5.0 0.0 0.0 0.0 5.0 0.0 0.0 0.0 5.0" '
        'Properties=species:S:1:pos:R:3 pbc="T T T"\n'
        "Ti 0.0 0.0 0.0\n"
        "O 1.8 0.0 0.0\n",
        encoding="utf-8",
    )
    ledger = AtomsLedger(tmp_path / "test.ledger")
    agg = load_extxyz(ledger, extxyz_path, file_format=None)
    structures = ledger.get_aggregation_structures(agg.id)
    assert len(structures) == 1
    assert structures[0].get_chemical_symbols() == ["Ti", "O"]


def test_unsupported_vesta_and_poscar_suffixed_errors_are_human_readable(
    tmp_path: Path,
) -> None:
    """Dropping POSCAR_*.vesta or other non-structure files explains why clearly."""
    from stoms.atomsledger import AtomsLedger
    from stoms.web.extxyz import ExtxyzLoadError, load_extxyz

    vesta_path = tmp_path / "POSCAR_Founder_4x1.vesta"
    vesta_path.write_text("#VESTA_FORMAT_VERSION 3.5.4\n", encoding="utf-8")

    weird_path = tmp_path / "POSCAR_notes.bak"
    weird_path.write_text("not a poscar at all\nline two\n", encoding="utf-8")

    ledger = AtomsLedger(tmp_path / "test.ledger")
    with pytest.raises(ExtxyzLoadError) as exc_vesta:
        load_extxyz(ledger, vesta_path, file_format=None)
    msg_vesta = str(exc_vesta.value)
    assert "VESTA project files (.vesta)" in msg_vesta
    assert "scaling factors" not in msg_vesta

    with pytest.raises(ExtxyzLoadError) as exc_weird:
        load_extxyz(ledger, weird_path, file_format=None)
    msg_weird = str(exc_weird.value)
    assert "'.bak' is not a supported structure format" in msg_weird
    assert "scaling factors" not in msg_weird


def test_nearest_neighbour_guides_classification_filtering_and_sorting() -> (
    None
):
    res = _run(
        """(B) => {
          const struct = {
            symbols: ["Pt", "O", "C", "O", "Pt"],
            positions: [
              [0.0, 0.0, 0.0],   // dist 0.80 from probe [0.8, 0, 0] -> O-Pt covSum=2.02 -> 0.7*2.02=1.414 -> clash
              [2.2, 0.0, 0.0],   // dist 1.40 from probe -> O-O covSum=1.32 -> 1.25*1.32=1.65 -> bonded
              [4.0, 0.0, 0.0],   // dist 3.20 from probe -> O-C covSum=1.42 -> near
              [6.0, 0.0, 0.0],   // dist 5.20 from probe -> beyond maxDist=4.5
              [0.8, 1.0, 0.0],   // dist 1.00 from probe -> clash (excluded in second call)
            ],
            cell: [[0, 0, 0], [0, 0, 0], [0, 0, 0]],
            pbc: [false, false, false],
          };
          const probe = [0.8, 0.0, 0.0];
          const top3 = B.nearestNeighbourGuides(struct, probe, "O", { maxCount: 3, maxDist: 4.5 });
          const excluded = B.nearestNeighbourGuides(struct, probe, "O", {
            excludeIndices: [0, 4],
            maxCount: 3,
            maxDist: 4.5,
          });
          const customCov = B.nearestNeighbourGuides(struct, probe, "O", {
            excludeIndices: [0, 4],
            maxCount: 2,
            maxDist: 4.5,
            covalentRadius: () => 2.0, // covSum=4.0 -> dist 1.40 < 2.8 clash, dist 3.20 <= 5.0 bonded
          });
          return {
            top3,
            excluded,
            customCov,
            ghostHud: B.formatGhostHud("O", [1.2, 2.5, 4.1]),
            dragHud: B.formatDragHud([0.3, 0.4, 0.0]),
          };
        }""",
    )
    top3 = res["top3"]
    assert [g["index"] for g in top3] == [0, 4, 1]
    assert [g["status"] for g in top3] == ["clash", "clash", "bonded"]
    assert np.allclose(
        [g["distance"] for g in top3], [0.8, 1.0, 1.4], atol=1e-6
    )
    assert np.allclose(top3[0]["targetPos"], [0.0, 0.0, 0.0])

    excluded = res["excluded"]
    assert [g["index"] for g in excluded] == [1, 2]
    assert [g["status"] for g in excluded] == ["bonded", "near"]
    assert np.allclose(
        [g["distance"] for g in excluded], [1.4, 3.2], atol=1e-6
    )

    custom = res["customCov"]
    assert [g["status"] for g in custom] == ["clash", "bonded"]
    assert np.allclose([g["covSum"] for g in custom], [4.0, 4.0])

    assert res["ghostHud"] == "O  (1.20, 2.50, 4.10) Å"
    assert res["dragHud"] == "Δr = 0.50 Å  (0.30, 0.40, 0.00)"


def test_nearest_neighbour_guides_periodic_mic_and_selection_guides() -> None:
    res = _run(
        """(B) => {
          // Orthogonal periodic slab (pbc = [T, T, F]):
          // Atom 0 at x=9.5 is only 0.8 A across periodic x boundary from probe at x=0.3!
          // Atom 1 at z=9.5 is NOT wrapped because pbc[2]=false (dist = 9.2 > maxDist).
          const slab = {
            symbols: ["O", "O", "C"],
            positions: [
              [9.5, 0.0, 2.0],
              [0.3, 0.0, 11.5],
              [0.3, 1.5, 2.0],
            ],
            cell: [[10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [0.0, 0.0, 12.0]],
            pbc: [true, true, false],
          };
          const slabGuides = B.nearestNeighbourGuides(slab, [0.3, 0.0, 2.0], "O", {
            maxCount: 3,
            maxDist: 4.5,
          });

          // Non-orthogonal hexagonal cell: a = [6, 0, 0], b = [3, 3*sqrt(3), 0], c = [0, 0, 10]
          const hex = {
            symbols: ["C"],
            positions: [[5.6, 0.0, 0.0]],
            cell: [[6.0, 0.0, 0.0], [3.0, 3.0 * Math.sqrt(3), 0.0], [0.0, 0.0, 10.0]],
            pbc: [true, true, true],
          };
          const hexGuides = B.nearestNeighbourGuides(hex, [0.2, 0.0, 0.0], "C", {
            maxCount: 3,
            maxDist: 4.5,
          });

          // Multi-atom selection drag guides exclude all dragged indices from measuring each other
          const dragStruct = {
            symbols: ["O", "H", "Pt"],
            positions: [
              [0.0, 0.0, 0.0],
              [0.96, 0.0, 0.0],
              [2.0, 0.0, 0.0],
            ],
            cell: [[0, 0, 0], [0, 0, 0], [0, 0, 0]],
            pbc: [false, false, false],
          };
          const sel = B.selectionNeighbourGuides(dragStruct, [0, 1], {
            maxCount: 3,
            maxDist: 4.5,
          });
          return { slabGuides, hexGuides, sel };
        }""",
    )
    slab_guides = res["slabGuides"]
    assert [g["index"] for g in slab_guides] == [0, 2]
    assert math.isclose(slab_guides[0]["distance"], 0.8, abs_tol=1e-6)
    assert np.allclose(slab_guides[0]["targetPos"], [-0.5, 0.0, 2.0])
    assert slab_guides[0]["status"] == "clash"
    assert slab_guides[1]["status"] == "bonded"

    hex_guides = res["hexGuides"]
    assert len(hex_guides) == 1
    assert math.isclose(hex_guides[0]["distance"], 0.6, abs_tol=1e-6)
    assert np.allclose(hex_guides[0]["targetPos"], [-0.4, 0.0, 0.0])
    assert hex_guides[0]["status"] == "clash"

    sel = res["sel"]
    assert (
        sel["hasClash"] is True
    )  # H (0.31) + Pt (1.36) = 1.67 -> 0.7*1.67 = 1.169; dist = 1.04 < 1.169
    assert all(g["index"] == 2 for g in sel["guides"])
    assert np.allclose(sel["centroid"], [0.48, 0.0, 0.0])
