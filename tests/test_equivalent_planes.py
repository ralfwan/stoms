"""Symmetry-equivalent planes ({h k l} and atom-defined planes):
Node geometry tests, Python API tests, and Playwright browser tests on
both the web viewer and the notebook viewer.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from ase import Atoms
from ase.build import add_adsorbate, bulk, fcc100
from web_access_helpers import TEST_TOKEN

from stoms.analysis.symmetry import symmetry_available, symmetry_payload
from stoms.viewer import view

ROOT = Path(__file__).parents[1]
VIEWER = ROOT / "src" / "stoms" / "web" / "static" / "viewer.js"

needs_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="needs node"
)
needs_spglib = pytest.mark.skipif(
    not symmetry_available(), reason="needs spglib (the symmetry extra)"
)

_RUNNER = """
const vm = require("vm"), fs = require("fs");
const context = vm.createContext({ localStorage: { getItem: () => null, setItem() {} }, console });
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
const payload = JSON.parse(process.argv[3]);
context.__INPUT__ = payload;
process.stdout.write(JSON.stringify(vm.runInContext(process.argv[2], context)));
"""


def _node(expression: str, payload: Any = None) -> Any:
    result = subprocess.run(
        ["node", "-e", _RUNNER, str(VIEWER), expression, json.dumps(payload)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def _slab_with_adsorbate() -> tuple[Atoms, list[int]]:
    slab = fcc100("Cu", size=(2, 2, 5), vacuum=10.0)
    slab.pbc = True
    add_adsorbate(slab, "O", 1.8, position=(0.5, 0.2))
    cu_indices = [
        i for i, sym in enumerate(slab.get_chemical_symbols()) if sym == "Cu"
    ]
    return slab, cu_indices


def _structure_dict(atoms: Atoms) -> dict[str, Any]:
    return {
        "id": "s0",
        "symbols": atoms.get_chemical_symbols(),
        "positions": atoms.positions.tolist(),
        "cell": atoms.cell.array.tolist(),
        "pbc": [bool(x) for x in atoms.pbc],
    }


# ------------------------------------------------------------------ Node unit tests


@needs_node
@needs_spglib
def test_cubic_bulk_100_and_111_equivalent_planes_in_node() -> None:
    si = bulk("Si", cubic=True)
    sym = symmetry_payload(si)
    cell = si.cell.array.tolist()
    rots = sym["rotations"]

    # {1 0 0} at t = 0.5 passes through cell centre -> 3 deduplicated planes
    eq100_mid = _node(
        "equivalentMillerPlanes(__INPUT__.cell, { h: 1, k: 0, l: 0, t: 0.5 }, __INPUT__.rots)",
        {"cell": cell, "rots": rots},
    )
    assert len(eq100_mid) == 3

    # {1 0 0} at t = 0.25 -> 6 planes (0.25 and 0.75 along x, y, z)
    eq100_off = _node(
        "equivalentMillerPlanes(__INPUT__.cell, { h: 1, k: 0, l: 0, t: 0.25 }, __INPUT__.rots)",
        {"cell": cell, "rots": rots},
    )
    assert len(eq100_off) == 6

    # {1 1 1} at t = 0.5 -> 8 octahedral planes slicing the 8 cube corners
    eq111_corner = _node(
        "equivalentMillerPlanes(__INPUT__.cell, { h: 1, k: 1, l: 1, t: 0.5 }, __INPUT__.rots)",
        {"cell": cell, "rots": rots},
    )
    assert len(eq111_corner) == 8

    # {1 1 1} at t = 1.5 passes through cell centre -> 4 deduplicated planes
    eq111_mid = _node(
        "equivalentMillerPlanes(__INPUT__.cell, { h: 1, k: 1, l: 1, t: 1.5 }, __INPUT__.rots)",
        {"cell": cell, "rots": rots},
    )
    assert len(eq111_mid) == 4


@needs_node
def test_antiparallel_plane_deduplication_in_node() -> None:
    dedup = _node("""
      (() => {
        const seen = [];
        return [
          isDuplicatePlane(seen, [1, 0, 0], 2.5),
          isDuplicatePlane(seen, [-1, 0, 0], -2.5),
          isDuplicatePlane(seen, [-1, 0, 0], 2.5),
          seen.length,
        ];
      })()
    """)
    assert dedup == [False, True, False, 2]


@needs_node
@needs_spglib
def test_slab_with_overlayer_subset_symmetry_in_node() -> None:
    slab, cu_indices = _slab_with_adsorbate()
    full_rots = symmetry_payload(slab)["rotations"]
    sub_rots = symmetry_payload(slab, indices=cu_indices)["rotations"]
    cell = slab.cell.array.tolist()

    eq_full = _node(
        "equivalentMillerPlanes(__INPUT__.cell, { h: 1, k: 0, l: 0, t: 0.5 }, __INPUT__.rots)",
        {"cell": cell, "rots": full_rots},
    )
    eq_sub = _node(
        "equivalentMillerPlanes(__INPUT__.cell, { h: 1, k: 0, l: 0, t: 0.5 }, __INPUT__.rots)",
        {"cell": cell, "rots": sub_rots},
    )
    # Full slab with off-symmetry O is P1 -> 1 plane; Cu substrate is P4/mmm -> 2 planes
    assert len(eq_full) == 1
    assert len(eq_sub) == 2


@needs_node
@needs_spglib
def test_atom_defined_plane_equivalents_in_node() -> None:
    # Simple cubic Po-like 2x2x2 supercell (8 atoms on cube corners + midpoints)
    # Pick 3 atoms in the z = 0.5 plane so cubic m-3m gives 3 orthogonal planes.
    atoms = Atoms(
        "Cu8",
        scaled_positions=[
            [0.0, 0.0, 0.5],
            [0.5, 0.0, 0.5],
            [0.0, 0.5, 0.5],
            [0.5, 0.5, 0.5],
            [0.5, 0.5, 0.0],
            [0.5, 0.0, 0.0],
            [0.0, 0.5, 0.0],
            [0.0, 0.0, 0.0],
        ],
        cell=[4.0, 4.0, 4.0],
        pbc=True,
    )
    rots = symmetry_payload(atoms)["rotations"]
    s = _structure_dict(atoms)
    plane = {
        "atoms": [
            {"index": i, "image": [0, 0, 0], "symbol": "Cu", "count": 8}
            for i in (0, 1, 2)
        ],
        "show": True,
        "patch": False,
        "equivalent": True,
    }
    count_cut = _node(
        "planePolygons(__INPUT__.s, __INPUT__.plane, [1, 1, 1], __INPUT__.rots).length",
        {"s": s, "plane": plane, "rots": rots},
    )
    assert count_cut == 3

    patch_plane = {**plane, "patch": True}
    count_patch = _node(
        "planePolygons(__INPUT__.s, __INPUT__.plane, [1, 1, 1], __INPUT__.rots).length",
        {"s": s, "plane": patch_plane, "rots": rots},
    )
    assert count_patch == 3


# ------------------------------------------------------------------ Python API


def test_viewer_add_plane_equivalent_flag() -> None:
    si = bulk("Si", cubic=True)
    v = view(si, static=True)
    v.add_plane(1, 0, 0, 0.5, equivalent=True)
    assert v.planes == [
        {"h": 1, "k": 0, "l": 0, "t": 0.5, "show": True, "equivalent": True}
    ]
    v.add_plane(0, 0, 1, 0.5)
    assert "equivalent" not in v.planes[1]


# ------------------------------------------------------------------ Browser tests


@pytest.fixture
def served_structures(tmp_path: Path) -> Iterator[dict[str, Any]]:
    from stoms.atomsledger import AtomsLedger, Provenance, StructureSourceSpec
    from stoms.web import AccessOptions, create_server

    si = bulk("Si", cubic=True)
    slab, cu_indices = _slab_with_adsorbate()
    sc = Atoms(
        "Cu8",
        scaled_positions=[
            [0.0, 0.0, 0.5],
            [0.5, 0.0, 0.5],
            [0.0, 0.5, 0.5],
            [0.5, 0.5, 0.5],
            [0.5, 0.5, 0.0],
            [0.5, 0.0, 0.0],
            [0.0, 0.5, 0.0],
            [0.0, 0.0, 0.0],
        ],
        cell=[4.0, 4.0, 4.0],
        pbc=True,
    )
    ledger = AtomsLedger(tmp_path / "eq_planes.ledger")
    src = StructureSourceSpec(kind="generated", name="eq")
    prov = Provenance(created_by="t", purpose="eq planes")
    ids = [
        cast(str, ledger.add_structure(atoms, src, prov))
        for atoms in (si, slab, sc)
    ]
    server = create_server(
        ledger,
        "eq_planes.ledger",
        port=0,
        access=AccessOptions(token=TEST_TOKEN),
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {
        "base": f"http://127.0.0.1:{server.server_address[1]}",
        "si": ids[0],
        "slab": ids[1],
        "sc": ids[2],
        "cu_indices": cu_indices,
    }
    server.shutdown()
    server.server_close()


def _open_structure(
    browser: Any, base: str, sid: str
) -> tuple[Any, Any, list[str]]:
    context = browser.new_context(
        viewport={"width": 1400, "height": 1000},
        extra_http_headers={"Authorization": f"token {TEST_TOKEN}"},
        bypass_csp=True,
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    page.goto(f"{base}/#/structures/{sid}")
    page.wait_for_function(
        "() => Boolean(typeof currentPage !== 'undefined' && currentPage?.panels?.[0]?.scene)"
    )
    return context, page, errors


@needs_spglib
def test_browser_web_viewer_cubic_equivalent_planes(
    served_structures: dict[str, Any],
) -> None:
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            context, page, errors = _open_structure(
                browser, served_structures["base"], served_structures["si"]
            )
            # Open Planes tab and add a Miller plane (1 0 0) at t = 0.5
            page.get_by_role("tab", name="Planes").click()
            page.locator("[data-control='planes.add-miller']").click()
            # Default is (0 0 1) t=0.5; check 1 plane initially
            assert (
                page.evaluate(
                    "() => currentPage.panels[0].scene.planes.length"
                )
                == 1
            )
            # Toggle Show equivalent planes -> 3 planes ({1 0 0} at t = 0.5)
            page.locator("[data-control='planes.equivalent'] input").check()
            page.wait_for_function(
                "() => currentPage.panels[0].scene.planes.length === 3"
            )
            # All 3 equivalent planes share the parent's colour and export to SVG
            colours = page.evaluate(
                "() => [...new Set(currentPage.panels[0].scene.planes.map((p) => p.colour))]"
            )
            assert len(colours) == 1
            svg = page.evaluate("() => panelsToSvg(currentPage.panels)")
            assert svg.count("<polygon") >= 3

            # Change indices to (1 1 1) -> 8 octahedral planes
            inputs = page.locator(
                "[data-control='planes.miller-indices'] input"
            )
            inputs.nth(0).fill("1")
            inputs.nth(0).dispatch_event("change")
            inputs.nth(1).fill("1")
            inputs.nth(1).dispatch_event("change")
            inputs.nth(2).fill("1")
            inputs.nth(2).dispatch_event("change")
            page.wait_for_function(
                "() => currentPage.panels[0].scene.planes.length === 8"
            )

            # Toggle off -> back to 1 plane
            page.locator("[data-control='planes.equivalent'] input").uncheck()
            page.wait_for_function(
                "() => currentPage.panels[0].scene.planes.length === 1"
            )
            assert not errors
            context.close()
        finally:
            browser.close()


@needs_spglib
def test_browser_web_viewer_slab_slice_and_selection_symmetry(
    served_structures: dict[str, Any],
) -> None:
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            context, page, errors = _open_structure(
                browser, served_structures["base"], served_structures["slab"]
            )
            # Add (1 0 0) plane with Show equivalent planes ON
            page.evaluate("""() => {
              viewerPrefs.planes = [{ h: 1, k: 0, l: 0, t: 0.5, show: true, equivalent: true }];
              savePrefs();
            }""")
            page.get_by_role("tab", name="Planes").click()
            page.evaluate("() => { currentPage.panels[0].rebuild(); }")
            # Full slab with O adsorbate is P1 -> only 1 plane
            page.wait_for_function(
                "() => Boolean(symmetryNow(currentPage.structures[0]))"
            )
            assert (
                page.evaluate(
                    "() => currentPage.panels[0].scene.planes.length"
                )
                == 1
            )

            # Hide element O (slice active) and switch Symmetry from -> slice
            page.evaluate("""() => {
              viewerPrefs.hiddenElements = ["O"];
              viewerPrefs.planeSymmetrySource = "slice";
              savePrefs();
            }""")
            # Reload controls/scene via UI click on Slice or direct rebuild
            page.reload()
            page.wait_for_function(
                "() => currentPage?.panels?.[0]?.scene?.planes?.length === 2"
            )

            # Now test selection source: show all elements, select Cu atoms
            cu = served_structures["cu_indices"]
            page.evaluate(
                """(cu) => {
                  const s = currentPage.structures[0];
                  viewerPrefs.hiddenElements = [];
                  viewerPrefs.planeSymmetrySource = "structure";
                  paintState.selected = cu.map((index) => ({
                    index, image: [0, 0, 0], symbol: s.symbols[index], count: s.symbols.length
                  }));
                  savePrefs();
                  measurementsTouched();
                }""",
                cu,
            )
            page.get_by_role("tab", name="Planes").click()
            # Switch Symmetry from -> selection via UI dropdown
            page.locator(
                "[data-control='planes.symmetry-source'] select"
            ).select_option("selection")
            page.wait_for_function(
                "() => currentPage.panels[0].scene.planes.length === 2"
            )
            assert not errors
            context.close()
        finally:
            browser.close()


@needs_spglib
def test_browser_web_viewer_atom_plane_equivalents(
    served_structures: dict[str, Any],
) -> None:
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            context, page, errors = _open_structure(
                browser, served_structures["base"], served_structures["sc"]
            )
            page.evaluate("""() => {
              const s = currentPage.structures[0];
              viewerPrefs.planes = [{
                atoms: [0, 1, 2].map((index) => ({ index, image: [0, 0, 0], symbol: s.symbols[index], count: s.symbols.length })),
                show: true,
                patch: false,
                equivalent: true,
              }];
              savePrefs();
            }""")
            page.reload()
            page.wait_for_function(
                "() => currentPage?.panels?.[0]?.scene?.planes?.length === 3"
            )
            assert not errors
            context.close()
        finally:
            browser.close()


@needs_spglib
def test_browser_notebook_viewer_equivalent_planes(tmp_path: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    from test_jupyter_viewer_browser import open_document

    v = view(bulk("Si", cubic=True), static=True)
    v.add_plane(1, 0, 0, 0.5, equivalent=True)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            context = browser.new_context(
                viewport={"width": 1000, "height": 800}
            )
            page = context.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            open_document(page, v, tmp_path)
            # Embedded symmetry has rotations -> 3 equivalent {1 0 0} planes
            page.locator("[data-control='embed.settings-toggle']").click()
            eq_checked = page.locator(
                "[data-control='planes.equivalent'] input"
            ).is_checked()
            assert eq_checked is True
            assert not errors
            context.close()
        finally:
            browser.close()
