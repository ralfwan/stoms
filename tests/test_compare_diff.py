"""Unit tests for the pure JS structural difference engine (compare_diff.js)."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[1]
COMPARE_DIFF_JS = ROOT / "src" / "stoms" / "web" / "static" / "compare_diff.js"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="needs node"
)

_RUNNER = """
const vm = require("vm"), fs = require("fs");
const context = vm.createContext({ console });
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
const payload = JSON.parse(process.argv[2]);
const result = context.compareStructures(payload.left, payload.right, payload.options);
process.stdout.write(JSON.stringify(result));
"""


def _compare(
    left: dict[str, Any],
    right: dict[str, Any],
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = json.dumps(
        {"left": left, "right": right, "options": options or {}}
    )
    proc = subprocess.run(
        ["node", "-e", _RUNNER, str(COMPARE_DIFF_JS), payload],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def _cubic(
    symbols: list[str],
    positions: list[list[float]],
    a: float = 10.0,
    pbc: list[bool] | None = None,
) -> dict[str, Any]:
    return {
        "symbols": symbols,
        "positions": positions,
        "cell": [[a, 0.0, 0.0], [0.0, a, 0.0], [0.0, 0.0, a]],
        "pbc": pbc if pbc is not None else [True, True, True],
    }


def test_auto_selects_index_for_same_order_and_computes_stats() -> None:
    left = _cubic(
        ["Ti", "O", "O"], [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 2.0, 0.0]]
    )
    right = _cubic(
        ["Ti", "O", "O"], [[0.0, 0.0, 0.0], [2.3, 0.4, 0.0], [0.0, 2.01, 0.0]]
    )

    res = _compare(left, right, {"mode": "auto", "threshold": 0.05})
    assert res["effectiveMode"] == "index"
    assert res["stats"]["matchedCount"] == 3
    assert res["stats"]["movedCount"] == 1
    assert res["stats"]["unchangedCount"] == 2
    assert res["stats"]["addedCount"] == 0
    assert res["stats"]["removedCount"] == 0
    assert res["stats"]["substitutedCount"] == 0
    assert math.isclose(res["stats"]["maxDisplacement"], 0.5, abs_tol=1e-6)
    expected_rmsd = math.sqrt((0.0**2 + 0.5**2 + 0.01**2) / 3.0)
    assert math.isclose(res["stats"]["rmsd"], expected_rmsd, abs_tol=1e-6)
    assert res["stats"]["maxIndex"] == {"left": 1, "right": 1}
    assert res["left"][1]["status"] == "moved"
    assert res["left"][0]["status"] == "unchanged"
    assert res["left"][2]["status"] == "unchanged"
    # Left atom vector points left -> right; right atom vector points right -> left.
    assert res["left"][1]["vector"] == pytest.approx([0.3, 0.4, 0.0], abs=1e-6)
    assert res["right"][1]["vector"] == pytest.approx(
        [-0.3, -0.4, 0.0], abs=1e-6
    )


def test_periodic_mic_wraparound_orthorhombic_and_2d_slab() -> None:
    # Atom 0 crosses the x=0/10 periodic boundary by -0.1 Å.
    left = _cubic(
        ["Cu", "Cu"],
        [[0.05, 5.0, 2.0], [5.0, 5.0, 9.8]],
        a=10.0,
        pbc=[True, True, True],
    )
    right = _cubic(
        ["Cu", "Cu"],
        [[9.95, 5.0, 2.0], [5.0, 5.0, 0.2]],
        a=10.0,
        pbc=[True, True, True],
    )
    res_3d = _compare(left, right, {"mode": "auto", "threshold": 0.05})
    assert math.isclose(res_3d["left"][0]["magnitude"], 0.1, abs_tol=1e-6)
    assert math.isclose(res_3d["left"][0]["vector"][0], -0.1, abs_tol=1e-6)
    assert math.isclose(res_3d["left"][1]["magnitude"], 0.4, abs_tol=1e-6)
    assert math.isclose(res_3d["left"][1]["vector"][2], 0.4, abs_tol=1e-6)

    # In a 2D slab (pbc=[True, True, False]), x wraps but z does NOT wrap.
    left_slab = _cubic(
        ["Cu", "Cu"],
        [[0.05, 5.0, 2.0], [5.0, 5.0, 9.8]],
        a=10.0,
        pbc=[True, True, False],
    )
    right_slab = _cubic(
        ["Cu", "Cu"],
        [[9.95, 5.0, 2.0], [5.0, 5.0, 0.2]],
        a=10.0,
        pbc=[True, True, False],
    )
    res_2d = _compare(
        left_slab, right_slab, {"mode": "index", "threshold": 0.05}
    )
    assert math.isclose(res_2d["left"][0]["magnitude"], 0.1, abs_tol=1e-6)
    assert math.isclose(res_2d["left"][1]["magnitude"], 9.6, abs_tol=1e-6)


def test_periodic_mic_skewed_cell() -> None:
    # Strongly skewed 2D cell where naive fractional rounding is suboptimal
    # compared to checking neighbouring lattice images.
    cell = [[4.0, 0.0, 0.0], [3.0, 2.0, 0.0], [0.0, 0.0, 10.0]]
    left = {
        "symbols": ["C"],
        "positions": [[0.0, 0.0, 0.0]],
        "cell": cell,
        "pbc": [True, True, True],
    }
    # Shift by (1, -1, 0) lattice vector + tiny [0.05, 0, 0]
    right = {
        "symbols": ["C"],
        "positions": [[1.05, -2.0, 0.0]],
        "cell": cell,
        "pbc": [True, True, True],
    }
    res = _compare(left, right, {"mode": "index", "threshold": 0.01})
    assert math.isclose(res["left"][0]["magnitude"], 0.05, abs_tol=1e-6)


def test_homogeneous_cell_relaxation_gives_zero_fractional_displacement() -> (
    None
):
    left = _cubic(["Fe", "Fe"], [[0.0, 0.0, 0.0], [5.0, 5.0, 5.0]], a=10.0)
    right = _cubic(["Fe", "Fe"], [[0.0, 0.0, 0.0], [5.5, 5.5, 5.5]], a=11.0)
    res = _compare(left, right, {"mode": "auto", "threshold": 0.05})
    assert res["cellsDiffer"] is True
    assert math.isclose(res["stats"]["maxDisplacement"], 0.0, abs_tol=1e-6)
    assert res["stats"]["unchangedCount"] == 2


def test_auto_falls_back_to_nearest_neighbour_for_adsorbate_vacancy_and_substitution() -> (
    None
):
    # Left: 4-atom slab (Pt0, Pt1, Pt2, Pt3).
    # Right: Pt0 unchanged, Pt1 moved by 0.25 Å, Pt2 substituted by Au,
    # Pt3 removed (vacancy), and O adsorbed 3.5 Å above Pt0 (added).
    left = _cubic(
        ["Pt", "Pt", "Pt", "Pt"],
        [[1.0, 1.0, 2.0], [4.0, 1.0, 2.0], [1.0, 4.0, 2.0], [4.0, 4.0, 2.0]],
    )
    right = _cubic(
        ["O", "Au", "Pt", "Pt"],
        [[1.0, 1.0, 5.5], [1.0, 4.0, 2.05], [4.0, 1.0, 2.25], [1.0, 1.0, 2.0]],
    )
    res = _compare(
        left, right, {"mode": "auto", "cutoff": 1.5, "threshold": 0.05}
    )
    assert res["effectiveMode"] == "nearest"
    st = res["stats"]
    assert st["matchedCount"] == 3
    assert st["unchangedCount"] == 1
    assert st["movedCount"] == 1
    assert st["substitutedCount"] == 1
    assert st["addedCount"] == 1
    assert st["removedCount"] == 1
    assert math.isclose(st["maxDisplacement"], 0.25, abs_tol=1e-6)

    # Check per-atom classifications.
    assert [a["status"] for a in res["left"]] == [
        "unchanged",
        "moved",
        "substituted",
        "removed",
    ]
    assert res["left"][2]["otherSymbol"] == "Au"
    assert [a["status"] for a in res["right"]] == [
        "added",
        "substituted",
        "moved",
        "unchanged",
    ]
    assert res["right"][1]["otherSymbol"] == "Pt"


def test_manual_mode_overrides_and_cutoff() -> None:
    # Same count & order, but atoms swapped in space -> index sees large move,
    # nearest sees 0 displacement.
    left = _cubic(["H", "H"], [[1.0, 0.0, 0.0], [3.0, 0.0, 0.0]])
    right = _cubic(["H", "H"], [[3.0, 0.0, 0.0], [1.0, 0.0, 0.0]])

    by_index = _compare(left, right, {"mode": "index", "threshold": 0.05})
    assert by_index["effectiveMode"] == "index"
    assert math.isclose(
        by_index["stats"]["maxDisplacement"], 2.0, abs_tol=1e-6
    )
    assert by_index["stats"]["movedCount"] == 2

    by_nearest = _compare(
        left, right, {"mode": "nearest", "cutoff": 0.5, "threshold": 0.05}
    )
    assert by_nearest["effectiveMode"] == "nearest"
    assert math.isclose(
        by_nearest["stats"]["maxDisplacement"], 0.0, abs_tol=1e-6
    )
    assert by_nearest["stats"]["unchangedCount"] == 2

    # Cutoff too small -> atoms become removed + added.
    left2 = _cubic(["H"], [[0.0, 0.0, 0.0]])
    right2 = _cubic(["H"], [[1.2, 0.0, 0.0]])
    no_match = _compare(
        left2, right2, {"mode": "nearest", "cutoff": 1.0, "threshold": 0.05}
    )
    assert no_match["stats"]["matchedCount"] == 0
    assert no_match["stats"]["removedCount"] == 1
    assert no_match["stats"]["addedCount"] == 1


def test_non_periodic_molecule_comparison() -> None:
    zero_cell = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    left = {
        "symbols": ["O", "H", "H"],
        "positions": [[0, 0, 0], [0.96, 0, 0], [0, 0.96, 0]],
        "cell": zero_cell,
        "pbc": [False, False, False],
    }
    right = {
        "symbols": ["O", "H", "H"],
        "positions": [[0, 0, 0], [1.06, 0, 0], [0, 0.96, 0]],
        "cell": zero_cell,
        "pbc": [False, False, False],
    }
    res = _compare(left, right, {"mode": "auto", "threshold": 0.05})
    assert res["effectiveMode"] == "index"
    assert res["stats"]["movedCount"] == 1
    assert res["stats"]["unchangedCount"] == 2
    assert math.isclose(res["stats"]["maxDisplacement"], 0.1, abs_tol=1e-6)
