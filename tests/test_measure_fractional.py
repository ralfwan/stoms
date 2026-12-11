"""Fractional atom-to-atom vector (Δa, Δb, Δc) and directional arrow tests
for distance measurements (Issue 01).
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from ase import Atoms
from ase.build import bulk, molecule

from stoms.viewer import view

ROOT = Path(__file__).parents[1]
VIEWER = ROOT / "src" / "stoms" / "web" / "static" / "viewer.js"

needs_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="needs node"
)

_RUNNER = """
const vm = require("vm"), fs = require("fs");
const context = vm.createContext({
  localStorage: { getItem: () => null, setItem() {} },
  console,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
process.stdout.write(JSON.stringify(vm.runInContext(process.argv[2], context)));
"""


def _node(expression: str) -> Any:
    result = subprocess.run(
        ["node", "-e", _RUNNER, str(VIEWER), expression],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def _payload(atoms: Atoms) -> dict[str, Any]:
    return {
        "id": "test",
        "symbols": atoms.get_chemical_symbols(),
        "positions": atoms.positions.tolist(),
        "cell": atoms.cell[:].tolist(),
        "pbc": [bool(p) for p in atoms.pbc],
    }


def _ref(
    atoms: Atoms, index: int, image: tuple[int, int, int] = (0, 0, 0)
) -> dict[str, Any]:
    return {
        "index": index,
        "image": list(image),
        "symbol": atoms[index].symbol,
        "count": len(atoms),
    }


@needs_node
def test_periodic_orthogonal_and_image_offsets() -> None:
    atoms = Atoms(
        "Cu2",
        scaled_positions=[[0.0, 0.0, 0.0], [0.5, 0.25, 0.0]],
        cell=[4.0, 4.0, 4.0],
        pbc=True,
    )
    structure = _payload(atoms)
    cases = [
        # Same cell
        (
            _ref(atoms, 0, (0, 0, 0)),
            _ref(atoms, 1, (0, 0, 0)),
            [0.5, 0.25, 0.0],
        ),
        # Atom B in a shifted periodic image
        (
            _ref(atoms, 0, (0, 0, 0)),
            _ref(atoms, 1, (1, 0, -1)),
            [1.5, 0.25, -1.0],
        ),
        # Both atoms in shifted periodic images
        (
            _ref(atoms, 0, (-1, 2, 0)),
            _ref(atoms, 1, (0, 1, 1)),
            [1.5, -0.75, 1.0],
        ),
        # Same atom to its own periodic image
        (
            _ref(atoms, 0, (0, 0, 0)),
            _ref(atoms, 0, (1, 0, 0)),
            [1.0, 0.0, 0.0],
        ),
        # Reversed order negates the relative vector
        (
            _ref(atoms, 1, (0, 0, 0)),
            _ref(atoms, 0, (0, 0, 0)),
            [-0.5, -0.25, 0.0],
        ),
    ]
    expr = f"""(() => {{
      const s = {json.dumps(structure)};
      const cases = {json.dumps([[a, b] for a, b, _ in cases])};
      return cases.map(([a, b]) => {{
        const v = measureValue(s, {{ kind: "distance", atoms: [a, b] }});
        return {{ value: v.value, deltaFrac: v.deltaFrac, formatted: deltaFracText(v.deltaFrac) }};
      }});
    }})()"""
    results = _node(expr)
    cell = atoms.cell[:]
    for result, (_ref_a, _ref_b, expected_frac) in zip(
        results, cases, strict=True
    ):
        assert result["deltaFrac"] == pytest.approx(expected_frac, abs=1e-9)
        delta_cart = np.dot(expected_frac, cell)
        assert result["value"] == pytest.approx(
            np.linalg.norm(delta_cart), abs=1e-9
        )
        expected_text = f"({expected_frac[0]:.3f}, {expected_frac[1]:.3f}, {expected_frac[2]:.3f})"
        assert result["formatted"] == expected_text


@needs_node
def test_non_orthogonal_triclinic_cell_and_image_offset() -> None:
    cell = np.array([[4.0, 0.0, 0.0], [1.5, 3.8, 0.0], [0.5, 0.7, 5.2]])
    atoms = Atoms(
        "Si2",
        scaled_positions=[[0.2, 0.3, 0.1], [0.7, 0.1, 0.6]],
        cell=cell,
        pbc=True,
    )
    structure = _payload(atoms)
    ref_a = _ref(atoms, 0, (0, 1, 0))
    ref_b = _ref(atoms, 1, (1, 0, -1))
    result = _node(
        f"""measureValue({json.dumps(structure)}, {{ kind: "distance", atoms: {json.dumps([ref_a, ref_b])} }})"""
    )
    pos_a = atoms.positions[0] + np.dot([0, 1, 0], cell)
    pos_b = atoms.positions[1] + np.dot([1, 0, -1], cell)
    expected_frac = np.linalg.solve(cell.T, pos_b - pos_a)
    assert result["deltaFrac"] == pytest.approx(expected_frac, abs=1e-9)
    assert result["value"] == pytest.approx(
        np.linalg.norm(pos_b - pos_a), abs=1e-9
    )


@needs_node
def test_non_periodic_and_degenerate_cells_omit_delta_frac() -> None:
    water = molecule("H2O")
    water_boxed = water.copy()
    water_boxed.set_cell([10.0, 10.0, 10.0])
    water_boxed.set_pbc(False)

    slab = Atoms(
        "Pt2",
        scaled_positions=[[0.0, 0.0, 0.2], [0.5, 0.5, 0.4]],
        cell=[3.0, 3.0, 12.0],
        pbc=[True, True, False],
    )
    degenerate = Atoms(
        "H2",
        positions=[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
        cell=[[3.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]],
        pbc=[True, False, False],
    )

    def _measure(atoms: Atoms) -> dict[str, Any]:
        return _node(
            f"""measureValue({json.dumps(_payload(atoms))}, {{ kind: "distance", atoms: {json.dumps([_ref(atoms, 0), _ref(atoms, 1)])} }})"""
        )

    assert _measure(water)["deltaFrac"] is None
    assert _measure(water_boxed)["deltaFrac"] is None
    assert _measure(degenerate)["deltaFrac"] is None
    assert _measure(slab)["deltaFrac"] == pytest.approx(
        [0.5, 0.5, 0.2], abs=1e-9
    )


@needs_node
def test_delta_frac_text_avoids_negative_zero() -> None:
    assert (
        _node("deltaFracText([-1e-6, 0.5, -0.25])") == "(0.000, 0.500, -0.250)"
    )


@needs_node
def test_scene_primitives_label_detail_and_directional_arrow() -> None:
    atoms = bulk("Cu", "fcc", a=3.6, cubic=True)
    structure = _payload(atoms)
    water = _payload(molecule("H2O"))
    ref_cu_0 = _ref(atoms, 0, (0, 0, 0))
    ref_cu_1 = _ref(atoms, 1, (0, 0, 0))
    ref_cu_2 = _ref(atoms, 2, (0, 0, 0))
    ref_w_0 = _ref(molecule("H2O"), 0)
    ref_w_1 = _ref(molecule("H2O"), 1)

    res = _node(f"""(() => {{
      const s = {json.dumps(structure)};
      const w = {json.dumps(water)};
      const dist = {{ kind: "distance", atoms: {json.dumps([ref_cu_0, ref_cu_1])} }};
      const ang = {{ kind: "angle", atoms: {json.dumps([ref_cu_0, ref_cu_1, ref_cu_2])} }};
      const wdist = {{ kind: "distance", atoms: {json.dumps([ref_w_0, ref_w_1])} }};
      const theme = {{ accent: "#2759c4", text: "#111111", halo: "#ffffff", cell: "#666666", bond: "#888888", bg: "#ffffff" }};
      const overlay = {{ colour: () => "#cc8033" }};

      sharedView.R = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
      sharedView.scale = 40;
      sharedView.pan = [0, 0];

      const run = (struct, items, mlPrefs) => {{
        measureState.items = items;
        viewerPrefs.measureLabels = normalizePrefs({{ measureLabels: mlPrefs }}).measureLabels;
        const scene = buildScene(struct, overlay, null);
        return displayList(scene, 400, 300, theme, {{ tripod: false, annotations: false }});
      }};

      const defPrims = run(s, [dist], {{}});
      const deltaPrims = run(s, [dist], {{ showDelta: true }});
      const arrowPrims = run(s, [dist, ang], {{ arrow: true }});
      const nonPeriodicDelta = run(w, [wdist], {{ showDelta: true }});

      const pick = (prims) => ({{
        labels: prims.filter((p) => p.kind === "label").map((p) => p.text),
        dashedLines: prims.filter((p) => p.kind === "line" && Array.isArray(p.dash) && p.dash[0] === 5).length,
        arrows: prims.filter((p) => p.kind === "arrow").length,
      }});
      return {{
        def: pick(defPrims),
        delta: pick(deltaPrims),
        arrow: pick(arrowPrims),
        nonPeriodic: pick(nonPeriodicDelta),
      }};
    }})()""")

    assert res["def"]["dashedLines"] == 1
    assert res["def"]["arrows"] == 0
    assert res["def"]["labels"] == ["2.546 Å"]

    assert res["delta"]["labels"] == ["2.546 Å Δ(0.000, 0.500, 0.500)"]

    # Distance becomes an arrow; angle keeps its two dashed lines.
    assert res["arrow"]["arrows"] == 1
    assert res["arrow"]["dashedLines"] == 2

    # Non-periodic structure never appends Δ even when showDelta is enabled.
    assert len(res["nonPeriodic"]["labels"]) == 1
    assert "Δ" not in res["nonPeriodic"]["labels"][0]


@needs_node
def test_measure_labels_prefs_and_control_in_use() -> None:
    res = _node("""(() => {
      const base = normalizePrefs({});
      const withDelta = normalizePrefs({ measureLabels: { showDelta: true } });
      const withArrow = normalizePrefs({ measureLabels: { arrow: true } });
      const invalid = normalizePrefs({ measureLabels: { showDelta: "yes", arrow: 1 } });
      const inUse = CONTROLS["measure.label-position"].inUse;
      return {
        defaults: [base.measureLabels.showDelta, base.measureLabels.arrow],
        invalid: [invalid.measureLabels.showDelta, invalid.measureLabels.arrow],
        inUseBase: inUse(base),
        inUseDelta: inUse(withDelta),
        inUseArrow: inUse(withArrow),
      };
    })()""")
    assert res["defaults"] == [False, False]
    assert res["invalid"] == [False, False]
    assert res["inUseBase"] is False
    assert res["inUseDelta"] is True
    assert res["inUseArrow"] is True


def test_widget_measurements_exposes_delta_frac_for_periodic_distances() -> (
    None
):
    atoms = bulk("Cu", "fcc", a=3.6, cubic=True)
    viewer = view(atoms)
    viewer.set_state(
        {
            "_measurements": [
                {
                    "kind": "distance",
                    "atoms": [_ref(atoms, 0), _ref(atoms, 1, (1, 0, 0))],
                    "value": 4.409,
                    "nearest": 2.546,
                    "delta_frac": [1.0, 0.5, 0.5],
                }
            ]
        }
    )
    [entry] = viewer.measurements
    assert entry["delta_frac"] == (1.0, 0.5, 0.5)
    assert entry["nearest"] == 2.546
