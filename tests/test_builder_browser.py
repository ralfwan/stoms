"""Browser tests for Issue 07: btoms interactive structure builder.

Covers:
- Read-only start on Build tab -> "Start editing a copy" -> persistent top banner
- Delete, move, change species, duplicate, and click-to-place (with ghost preview)
- Undo / Redo via buttons and Ctrl+Z / Ctrl+Shift+Z
- "Save copy to session" via POST /api/structures/add -> appears in sidebar ->
  original structure untouched & saved extxyz has zero energy/forces/stress
- Read-only server (!canAdd) disables/hides "Save copy to session" while allowing local export
"""

from __future__ import annotations

import os
import threading
import urllib.request
from collections.abc import Iterator
from typing import Any

import numpy as np
import pytest
from ase import Atoms
from web_access_helpers import TEST_TOKEN

from stoms.atomsledger import (
    AggregationMemberInput,
    AtomsLedger,
    MethodSpec,
    Provenance,
    StructureSourceSpec,
)
from stoms.web import AccessOptions, create_server

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    saved = os.environ.pop("NODE_OPTIONS", None)
    try:
        manager = playwright.sync_playwright()
        p = manager.start()
    except Exception as error:
        pytest.skip(f"Playwright cannot start: {error}")
    finally:
        if saved is not None:
            os.environ["NODE_OPTIONS"] = saved
    try:
        args = os.environ.get("STOMS_TEST_CHROMIUM_ARGS", "").split()
        chromium = p.chromium.launch(args=args)
    except Exception as error:
        manager.__exit__(None, None, None)
        pytest.skip(f"Chromium is not available: {error}")
    yield chromium
    chromium.close()
    manager.__exit__(None, None, None)


def _make_site(
    tmp_path_factory: pytest.TempPathFactory,
    *,
    allow_uploads: bool = True,
) -> Iterator[dict[str, Any]]:
    path = tmp_path_factory.mktemp("btoms07") / "btoms07.ledger"
    ledger = AtomsLedger(path)
    source = StructureSourceSpec(kind="file", name="slab.extxyz")
    prov = Provenance(created_by="test", purpose="issue07")

    cell = [[8.0, 0.0, 0.0], [0.0, 8.0, 0.0], [0.0, 0.0, 12.0]]
    atoms = Atoms(
        symbols=["Pt", "Pt", "Pt", "O"],
        positions=[
            [1.0, 1.0, 2.0],
            [4.0, 1.0, 2.0],
            [1.0, 4.0, 2.0],
            [2.5, 2.5, 4.0],
        ],
        cell=cell,
        pbc=[True, True, True],
    )
    atoms.info["energy"] = -25.5
    atoms.info["stress"] = [0.01, 0.01, 0.01, 0.0, 0.0, 0.0]
    s_id = ledger.add_structure(atoms, source_spec=source, provenance=prov)

    method = MethodSpec(
        name="vasp",
        family="dft",
        method_identifier="pbe-test",
        parameters={"encut": 500},
    )
    eval_id = ledger.add_evaluation(
        s_id,
        method=method,
        properties={
            "energy": np.array(-25.5),
            "forces": np.array(
                [
                    [0.1, -0.2, 0.3],
                    [-0.1, 0.2, -0.1],
                    [0.0, 0.0, -0.2],
                    [0.0, 0.0, 0.0],
                ]
            ),
            "stress": np.array([0.01, 0.01, 0.01, 0.0, 0.0, 0.0]),
        },
        units={"energy": "eV", "forces": "eV/A", "stress": "eV/A^3"},
        provenance=prov,
    )
    agg = ledger.create_aggregation(
        name="btoms-slab",
        members=[
            AggregationMemberInput(
                structure_id=s_id,
                evaluation_id=eval_id,
            )
        ],
    )
    server = create_server(
        ledger,
        "btoms07",
        port=0,
        access=AccessOptions(token=TEST_TOKEN, uploads=allow_uploads),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {
        "base": f"http://127.0.0.1:{server.server_address[1]}",
        "structure_id": s_id,
        "evaluation_id": eval_id,
        "aggregation_id": agg.id,
    }
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


@pytest.fixture(scope="module")
def builder_site(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[dict[str, Any]]:
    yield from _make_site(tmp_path_factory, allow_uploads=True)


@pytest.fixture(scope="module")
def readonly_site(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[dict[str, Any]]:
    yield from _make_site(tmp_path_factory, allow_uploads=False)


def _open_structure(
    browser: Any, site: dict[str, Any]
) -> tuple[Any, Any, list[str]]:
    context = browser.new_context(viewport={"width": 1400, "height": 960})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    page.goto(f"{site['base']}/?token={TEST_TOKEN}")
    page.wait_for_selector("#agg-list li")
    page.goto(
        f"{site['base']}/#/structures/{site['structure_id']}?from={site['aggregation_id']}"
    )
    page.wait_for_function(
        "() => currentPage?.panels?.[0]?.scene?.atoms?.length === 4"
    )
    return context, page, errors


def test_btoms_full_workflow_and_evaluation_stripping(
    browser: Any,
    builder_site: dict[str, Any],
) -> None:
    context, page, errors = _open_structure(browser, builder_site)
    try:
        # 1. Open Build tab -> starts read-only, banner hidden
        page.click("#tab-build")
        assert page.locator('[data-control="build.start"]').is_visible()
        assert page.locator(".build-banner").is_hidden()
        assert page.locator(".build-editor").is_hidden()

        # 2. Click "Start editing a copy" -> banner appears, evaluations stripped
        page.click('[data-control="build.start"]')
        banner = page.locator(".build-banner")
        assert banner.is_visible()
        banner_text = banner.inner_text()
        assert (
            "Editing copy of slab.extxyz — original file untouched"
            in banner_text
        )
        assert (
            page.evaluate("() => currentPage.structures[0].evaluations.length")
            == 0
        )
        assert (
            page.evaluate(
                "() => Object.keys(currentPage.structures[0].arrays).length"
            )
            == 0
        )
        assert (
            page.evaluate(
                "() => Object.keys(currentPage.structures[0].info).length"
            )
            == 0
        )

        # Banner stays visible when switching to Select tab
        page.click("#tab-select")
        assert banner.is_visible()
        # Switch to Advanced profile to reveal Select by element, then pick O (atom 3)
        page.locator('.profile-switch label:has-text("Advanced")').click()
        page.select_option('select[aria-label="Select by element"]', "O")
        page.wait_for_function(
            "() => paintState.selected.length === 1 && paintState.selected[0].index === 3"
        )

        # Switch back to Build tab
        page.click("#tab-build")
        assert (
            "1 atom selected" in page.locator(".build-sel-note").inner_text()
        )

        # 3. Move selected atom (O) by (0.5, 0, 1.0) Å
        move_inputs = page.locator(
            '[data-control="build.move"] .build-vec-input'
        )
        move_inputs.nth(0).fill("0.5")
        move_inputs.nth(1).fill("0")
        move_inputs.nth(2).fill("1.0")
        page.locator(
            '[data-control="build.move"] button:has-text("Move selected")'
        ).click()
        pos3 = page.evaluate("() => currentPage.structures[0].positions[3]")
        assert np.allclose(pos3, [3.0, 2.5, 5.0])

        # 4. Change species of selected atom from O -> N
        page.locator('[data-control="build.species"] input').fill("N")
        page.locator(
            '[data-control="build.species"] button:has-text("Change species")'
        ).click()
        assert (
            page.evaluate("() => currentPage.structures[0].symbols[3]") == "N"
        )

        # 5. Duplicate selected atom (N) with offset (1.5, 0, 0) -> 5 atoms
        page.locator(
            '[data-control="build.duplicate"] button:has-text("Duplicate selected")'
        ).click()
        assert (
            page.evaluate("() => currentPage.structures[0].positions.length")
            == 5
        )
        assert (
            page.evaluate("() => currentPage.structures[0].symbols[4]") == "N"
        )
        assert np.allclose(
            page.evaluate("() => currentPage.structures[0].positions[4]"),
            [4.5, 2.5, 5.0],
        )

        # 6. Delete the newly duplicated atom -> back to 4 atoms
        page.click('[data-control="build.delete"]')
        assert (
            page.evaluate("() => currentPage.structures[0].positions.length")
            == 4
        )

        # 7. Click-to-place atom in 3D view (hover ghost preview + click to place)
        page.locator('[data-control="build.add"] .build-el-input').fill("H")
        page.locator('[data-control="build.click-place"] button').click()
        stage = page.locator(".viewer-stage").first
        box = stage.bounding_box()
        assert box is not None
        cx, cy = box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.4
        page.mouse.move(cx, cy)
        page.wait_for_function(
            "() => currentPage.panels[0].ghostAtom?.symbol === 'H'"
        )
        page.mouse.click(cx, cy)
        page.wait_for_function(
            "() => currentPage.structures[0].positions.length === 5"
        )
        assert (
            page.evaluate("() => currentPage.structures[0].symbols[4]") == "H"
        )
        # Exit click-to-place tool with Escape
        page.keyboard.press("Escape")
        page.wait_for_function(
            "() => currentPage.panels[0].ghostAtom === null"
        )

        # 8. Undo & Redo via Ctrl+Z / Ctrl+Shift+Z
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("Control+z")
        page.wait_for_function(
            "() => currentPage.structures[0].positions.length === 4"
        )
        page.keyboard.press("Control+Shift+z")
        page.wait_for_function(
            "() => currentPage.structures[0].positions.length === 5"
        )

        # 9. Save copy to session -> appears in sidebar & compare link shown
        page.locator(
            '.build-banner button:has-text("Save copy to session")'
        ).click()
        page.wait_for_function(
            "() => state.aggregations.some((a) => a.name.includes('slab_edited'))"
        )
        assert page.locator(
            ".build-saved-links a:has-text('Compare with original')"
        ).is_visible()

        # Fetch saved structure ID and verify its exported extxyz has NO evaluations
        saved_id = page.evaluate(
            """() => {
              const link = document.querySelector(".build-saved-links a[href*='compare=']");
              const url = new URL(link.getAttribute("href").slice(1), "http://localhost");
              return url.searchParams.get("compare");
            }"""
        )
        assert saved_id and saved_id != builder_site["structure_id"]
        with urllib.request.urlopen(
            f"{builder_site['base']}/api/structures/{saved_id}/extxyz?token={TEST_TOKEN}"
        ) as resp:
            saved_extxyz = resp.read().decode("utf-8")
        assert saved_extxyz.splitlines()[0].strip() == "5"
        for forbidden in ("energy", "forces", "stress", "charges", "magmoms"):
            assert forbidden not in saved_extxyz.lower()

        # 10. Verify original structure on server is 100% untouched (still 4 atoms + evaluation)
        with urllib.request.urlopen(
            f"{builder_site['base']}/api/structures/{builder_site['structure_id']}?token={TEST_TOKEN}"
        ) as resp:
            import json

            orig_api = json.loads(resp.read().decode("utf-8"))
        assert len(orig_api["positions"]) == 4
        assert orig_api["symbols"] == ["Pt", "Pt", "Pt", "O"]
        assert len(orig_api["evaluations"]) == 1

        # 11. Discard -> restores original untouched structure & hides banner
        page.locator('.build-banner button:has-text("Discard")').click()
        assert page.locator(".build-banner").is_hidden()
        assert (
            page.evaluate("() => currentPage.structures[0].positions.length")
            == 4
        )
        assert (
            page.evaluate("() => currentPage.structures[0].symbols[3]") == "O"
        )
        assert (
            page.evaluate("() => currentPage.structures[0].evaluations.length")
            == 1
        )

        assert errors == [], f"Unexpected browser errors: {errors}"
    finally:
        context.close()


def test_btoms_readonly_server_disables_session_save_but_allows_export(
    browser: Any,
    readonly_site: dict[str, Any],
) -> None:
    context, page, errors = _open_structure(browser, readonly_site)
    try:
        page.click("#tab-build")
        page.click('[data-control="build.start"]')
        assert page.locator(".build-banner").is_visible()
        # "Save copy to session" is hidden in banner and disabled in Build tab
        assert page.locator(
            '.build-banner button:has-text("Save copy to session")'
        ).is_hidden()
        assert page.locator(
            '[data-control="build.save-session"]'
        ).is_disabled()
        # Export button remains enabled
        assert page.locator(
            '.build-banner button:has-text("Export")'
        ).is_enabled()
        assert errors == [], f"Unexpected browser errors: {errors}"
    finally:
        context.close()


def test_btoms_lasso_available_and_synced_on_build_tab(
    browser: Any,
    builder_site: dict[str, Any],
) -> None:
    context, page, errors = _open_structure(browser, builder_site)
    try:
        page.click("#tab-build")
        page.click('[data-control="build.start"]')
        build_lasso = page.locator('[data-control="build.lasso"]')
        assert build_lasso.is_visible()
        assert build_lasso.get_attribute("aria-pressed") == "false"

        # Toggle Lasso ON from Build tab -> synced with stage and Select tab
        build_lasso.click()
        assert build_lasso.get_attribute("aria-pressed") == "true"
        assert (
            page.evaluate(
                "() => document.querySelector('.viewer-stage').classList.contains('lassoing')"
            )
            is True
        )
        assert (
            page.locator(
                '[data-control="highlight.lasso"] button'
            ).get_attribute("aria-pressed")
            == "true"
        )

        # Draw a lasso polygon covering the entire stage directly from Build tab
        stage = page.locator(".viewer-stage").first
        box = stage.bounding_box()
        assert box is not None
        x0, y0 = box["x"] + 5, box["y"] + 5
        x1, y1 = box["x"] + box["width"] - 5, box["y"] + box["height"] - 5
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x1, y0)
        page.mouse.move(x1, y1)
        page.mouse.move(x0, y1)
        page.mouse.up()
        page.wait_for_function("() => paintState.selected.length === 4")

        # Activating Click-in-3D-to-place cleanly deactivates Lasso
        page.locator('[data-control="build.click-place"] button').click()
        assert build_lasso.get_attribute("aria-pressed") == "false"
        assert (
            page.locator(
                '[data-control="highlight.lasso"] button'
            ).get_attribute("aria-pressed")
            == "false"
        )
        assert (
            page.locator(
                '[data-control="build.click-place"] button'
            ).get_attribute("aria-pressed")
            == "true"
        )

        # Toggling Lasso back ON cleanly deactivates Click-in-3D-to-place
        build_lasso.click()
        assert build_lasso.get_attribute("aria-pressed") == "true"
        assert (
            page.locator(
                '[data-control="build.click-place"] button'
            ).get_attribute("aria-pressed")
            == "false"
        )
        assert errors == [], f"Unexpected browser errors: {errors}"
    finally:
        context.close()


def test_btoms_bonds_recompute_on_delete_and_move(
    browser: Any,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    path = tmp_path_factory.mktemp("btoms_bonds") / "chain.ledger"
    ledger = AtomsLedger(path)
    source = StructureSourceSpec(kind="file", name="chain.extxyz")
    prov = Provenance(created_by="test", purpose="issue07-bonds")
    # 6-atom C chain spaced 1.4 A apart (bonded adjacent pairs: 0-1, 1-2, 2-3, 3-4, 4-5)
    atoms = Atoms(
        symbols=["C"] * 6,
        positions=[[1.4 * i, 5.0, 5.0] for i in range(6)],
        cell=[[20.0, 0.0, 0.0], [0.0, 12.0, 0.0], [0.0, 0.0, 12.0]],
        pbc=[False, False, False],
    )
    s_id = ledger.add_structure(atoms, source_spec=source, provenance=prov)
    agg = ledger.create_aggregation(
        name="c6-chain",
        members=[AggregationMemberInput(structure_id=s_id)],
    )
    server = create_server(
        ledger,
        "btoms_bonds",
        port=0,
        access=AccessOptions(token=TEST_TOKEN, uploads=True),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    context = browser.new_context(viewport={"width": 1400, "height": 960})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    try:
        page.goto(f"{base}/?token={TEST_TOKEN}")
        page.wait_for_selector("#agg-list li")
        page.goto(f"{base}/#/structures/{s_id}?from={agg.id}")
        page.wait_for_function(
            "() => currentPage?.panels?.[0]?.scene?.atoms?.length === 6"
        )

        # 1. Enable Bonds BEFORE editing (5 undirected bonds -> 10 half-bonds)
        page.click("#tab-style")
        bonds_cb = page.locator('[data-control="bonds.show"] input')
        if not bonds_cb.is_checked():
            bonds_cb.check()
        page.wait_for_function(
            "() => currentPage.panels[0].scene.halfBonds.length === 10"
        )

        # 2. Start editing & delete middle atoms [2, 3] while bonds are already shown
        page.click("#tab-build")
        page.click('[data-control="build.start"]')
        page.wait_for_function(
            "() => currentPage.panels[0].scene.halfBonds.length === 10"
        )
        page.click("#tab-select")
        page.locator('.profile-switch label:has-text("Advanced")').click()
        num_input = page.locator('input[aria-label="Select by atom number"]')
        num_input.fill("2-3")
        num_input.press("Enter")
        page.wait_for_function("() => paintState.selected.length === 2")
        page.click("#tab-build")
        page.click('[data-control="build.delete"]')
        page.wait_for_function(
            "() => currentPage.structures[0].positions.length === 4"
        )
        # Only 2 undirected bonds remain (0-1 and 2-3 after reindexing) -> 4 half-bonds,
        # and every half-bond length is ~0.7 A (no stretched cross-gap bonds!).
        bond_stats = page.evaluate(
            """() => {
              const hbs = currentPage.panels[0].scene.halfBonds;
              const n = currentPage.structures[0].positions.length;
              const maxLen = hbs.reduce((m, b) => {
                const dx = b.to[0] - b.from[0], dy = b.to[1] - b.from[1], dz = b.to[2] - b.from[2];
                return Math.max(m, Math.hypot(dx, dy, dz));
              }, 0);
              const allInRange = hbs.every((b) => b.i >= 0 && b.i < n && b.j >= 0 && b.j < n);
              return { count: hbs.length, maxLen, allInRange };
            }"""
        )
        assert bond_stats["count"] == 4
        assert bond_stats["maxLen"] < 0.9
        assert bond_stats["allInRange"] is True

        # 3. Hide bonds, move atom 0 far away (+5 A in z), then re-enable bonds
        page.click("#tab-style")
        bonds_cb.uncheck()
        page.wait_for_function(
            "() => currentPage.panels[0].scene.halfBonds.length === 0"
        )
        page.click("#tab-select")
        num_input.fill("0")
        num_input.press("Enter")
        page.wait_for_function(
            "() => paintState.selected.length === 1 && paintState.selected[0].index === 0"
        )
        page.click("#tab-build")
        move_inputs = page.locator(
            '[data-control="build.move"] .build-vec-input'
        )
        move_inputs.nth(0).fill("0")
        move_inputs.nth(1).fill("0")
        move_inputs.nth(2).fill("5.0")
        page.locator(
            '[data-control="build.move"] button:has-text("Move selected")'
        ).click()
        page.wait_for_function(
            "() => Math.abs(currentPage.structures[0].positions[0][2] - 10.0) < 1e-6"
        )

        # Re-enable bonds -> atom 0 is now 5 A away so only 1 bond remains (2 half-bonds)
        page.click("#tab-style")
        bonds_cb.check()
        page.wait_for_function(
            "() => currentPage.panels[0].scene.halfBonds.length === 2"
        )
        assert errors == [], f"Unexpected browser errors: {errors}"
    finally:
        context.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_btoms_save_copy_multiple_times_and_long_nonperiodic(
    browser: Any,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    path = tmp_path_factory.mktemp("btoms_save") / "mol.ledger"
    ledger = AtomsLedger(path)
    long_source = (
        "/very/long/path/" + "segment_" * 16 + "my water mol (1).extxyz"
    )
    source = StructureSourceSpec(kind="file", name=long_source)
    prov = Provenance(created_by="test", purpose="issue07-save")
    atoms = Atoms(
        symbols=["O", "H", "H"],
        positions=[[0.0, 0.0, 0.0], [0.757, 0.586, 0.0], [-0.757, 0.586, 0.0]],
        cell=[[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]],
        pbc=[False, False, False],
    )
    s_id = ledger.add_structure(atoms, source_spec=source, provenance=prov)
    agg = ledger.create_aggregation(
        name="nonperiodic-mol",
        members=[AggregationMemberInput(structure_id=s_id)],
    )
    server = create_server(
        ledger,
        "btoms_save",
        port=0,
        access=AccessOptions(token=TEST_TOKEN, uploads=True),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    context = browser.new_context(viewport={"width": 1400, "height": 960})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    try:
        page.goto(f"{base}/?token={TEST_TOKEN}")
        page.wait_for_selector("#agg-list li")
        page.goto(f"{base}/#/structures/{s_id}?from={agg.id}")
        page.wait_for_function(
            "() => currentPage?.panels?.[0]?.scene?.atoms?.length === 3"
        )

        page.click("#tab-build")
        page.click('[data-control="build.start"]')
        # Switch to Style tab and save from top banner -> banner status shows confirmation
        page.click("#tab-style")
        page.locator(
            '.build-banner button:has-text("Save copy to session")'
        ).click()
        page.wait_for_function(
            "() => state.aggregations.filter((a) => a.added).length === 1"
        )
        assert "Saved" in page.locator(".build-banner-status").inner_text()

        # Save a second copy of the same structure -> no collision failure, gets (2)
        page.locator(
            '.build-banner button:has-text("Save copy to session")'
        ).click()
        page.wait_for_function(
            "() => state.aggregations.filter((a) => a.added).length === 2"
        )
        added_names = page.evaluate(
            "() => state.aggregations.filter((a) => a.added).map((a) => a.name)"
        )
        assert len(added_names) == 2
        assert any("(2)" in name for name in added_names)
        assert all(".extxyz" in name for name in added_names)
        assert errors == [], f"Unexpected browser errors: {errors}"
    finally:
        context.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_btoms_banner_compare_link_and_session_compare_dropdown(
    browser: Any,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """After 'Save copy to session' on a single-frame file:
    1) 'Compare with original' and 'Open saved copy' appear immediately in the top Build banner.
    2) 'Compare with' dropdown becomes visible and lists the saved session copy so it can be selected directly.
    """
    path = tmp_path_factory.mktemp("btoms_compare_session") / "single.ledger"
    ledger = AtomsLedger(path)
    source = StructureSourceSpec(kind="file", name="POSCAR")
    prov = Provenance(created_by="test", purpose="issue07-banner-compare")
    atoms = Atoms(
        symbols=["Pt", "Pt", "O"],
        positions=[[1.0, 1.0, 2.0], [3.6, 1.0, 2.0], [2.3, 2.3, 4.0]],
        cell=[[8.0, 0.0, 0.0], [0.0, 8.0, 0.0], [0.0, 0.0, 12.0]],
        pbc=[True, True, True],
    )
    s_id = ledger.add_structure(atoms, source_spec=source, provenance=prov)
    agg = ledger.create_aggregation(
        name="POSCAR",
        members=[AggregationMemberInput(structure_id=s_id)],
    )
    server = create_server(
        ledger,
        "btoms_compare_session",
        port=0,
        access=AccessOptions(token=TEST_TOKEN, uploads=True),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    context = browser.new_context(viewport={"width": 1400, "height": 960})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    try:
        page.goto(f"{base}/?token={TEST_TOKEN}")
        page.wait_for_selector("#agg-list li")
        page.goto(f"{base}/#/structures/{s_id}?from={agg.id}")
        page.wait_for_function(
            "() => currentPage?.panels?.[0]?.scene?.atoms?.length === 3"
        )

        # Start editing and switch away from Build tab so Build tab's bottom links are off-screen.
        page.click("#tab-build")
        page.click('[data-control="build.start"]')
        page.click("#tab-style")

        # Click "Save copy to session" in the top yellow banner.
        page.locator(
            '.build-banner button:has-text("Save copy to session")'
        ).click()
        page.wait_for_function(
            "() => state.aggregations.filter((a) => a.added).length === 1"
        )

        # Both action links appear immediately in the top banner.
        banner_compare = page.locator(
            '.build-banner .build-banner-links a:has-text("Compare with original")'
        )
        banner_open = page.locator(
            '.build-banner .build-banner-links a:has-text("Open saved copy")'
        )
        assert banner_compare.is_visible()
        assert banner_open.is_visible()
        compare_href = banner_compare.get_attribute("href") or ""
        assert f"#/structures/{s_id}?compare=" in compare_href

        # Compare with dropdown is now visible on this single-frame structure and lists the saved copy.
        compare_select = page.locator('select[data-control="compare.with"]')
        page.wait_for_function(
            "() => document.querySelectorAll('select[data-control=\"compare.with\"] option').length >= 2"
        )
        assert compare_select.is_visible()
        option_texts = compare_select.locator("option").all_inner_texts()
        assert any("POSCAR_edited.extxyz" in text for text in option_texts), (
            option_texts
        )

        # Discard clears banner links.
        page.locator('.build-banner button:has-text("Discard")').click()
        assert not page.locator(".build-banner").is_visible()
        assert page.locator(".build-banner-links a").count() == 0

        # Pick the saved copy from the Compare with dropdown -> 2-panel comparison opens.
        saved_value = page.evaluate(
            """() => {
              const sel = document.querySelector('select[data-control="compare.with"]');
              const opt = [...sel.options].find((o) => o.textContent.includes('POSCAR_edited.extxyz'));
              return opt ? opt.value : '';
            }"""
        )
        assert saved_value
        compare_select.select_option(saved_value)
        page.wait_for_function(
            "() => currentPage?.panels?.length === 2 && currentPage.panels.every((p) => p.scene)"
        )
        assert errors == [], f"Unexpected browser errors: {errors}"
    finally:
        context.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_btoms_live_neighbour_guides_for_ghost_hover_and_3d_drag(
    browser: Any,
    builder_site: dict[str, Any],
) -> None:
    """Verify live neighbour-distance & steric-clash guides + HUD for both
    click-to-place ghost hover and interactive 3D drag with zero errors.
    """
    context, page, errors = _open_structure(browser, builder_site)
    try:
        page.click("#tab-build")
        page.click('[data-control="build.start"]')

        # Select atom 3 (O at [2.5, 2.5, 4.0])
        page.click("#tab-select")
        page.locator('.profile-switch label:has-text("Advanced")').click()
        page.select_option('select[aria-label="Select by element"]', "O")
        page.wait_for_function(
            "() => paintState.selected.length === 1 && paintState.selected[0].index === 3"
        )
        page.click("#tab-build")

        # 1. Click-to-place ghost hover over the selected atom -> clash guide
        page.locator('[data-control="build.add"] .build-el-input').fill("O")
        page.locator('[data-control="build.click-place"] button').click()

        stage = page.locator(".viewer-stage").first
        box = stage.bounding_box()
        assert box is not None

        # Project atom 3 onto screen coordinates so the ghost atom lands right on top of it
        atom3_screen = page.evaluate(
            """() => {
              const p = currentPage.panels[0];
              const b = p.stage.getBoundingClientRect();
              const proj = projector(p.scene, b.width, b.height);
              const [sx, sy] = proj(currentPage.structures[0].positions[3]);
              return { x: b.left + sx, y: b.top + sy };
            }"""
        )
        page.mouse.move(atom3_screen["x"], atom3_screen["y"])
        page.wait_for_function(
            "() => Array.isArray(currentPage.panels[0].ghostAtom?.guides) && currentPage.panels[0].ghostAtom.guides.length > 0"
        )
        ghost_state = page.evaluate("() => currentPage.panels[0].ghostAtom")
        assert ghost_state["symbol"] == "O"
        assert ghost_state["guides"][0]["index"] == 3
        assert ghost_state["guides"][0]["status"] == "clash"
        assert ghost_state["guides"][0]["distance"] < 0.5

        # Exit click-to-place -> ghost overlay clears
        page.keyboard.press("Escape")
        page.wait_for_function(
            "() => currentPage.panels[0].ghostAtom === null"
        )

        # 2. Interactive 3D drag with X axis lock -> live buildDrag guides & delta HUD
        page.select_option('[data-control="build.drag"] select', "x")
        page.locator('[data-control="build.drag"] button').click()

        start_x = box["x"] + box["width"] * 0.5
        start_y = box["y"] + box["height"] * 0.5
        page.mouse.move(start_x, start_y)
        page.mouse.down()
        page.mouse.move(start_x + 45, start_y + 10, steps=5)
        page.wait_for_function(
            "() => currentPage.panels[0].buildDrag !== null && Math.hypot(...currentPage.panels[0].buildDrag.delta) > 0.05"
        )
        drag_overlay = page.evaluate("() => currentPage.panels[0].buildDrag")
        assert drag_overlay["axisLock"] == "x"
        assert drag_overlay["indices"] == [3]
        assert abs(drag_overlay["delta"][0]) > 0.05
        assert abs(drag_overlay["delta"][1]) < 1e-6
        assert abs(drag_overlay["delta"][2]) < 1e-6
        assert isinstance(drag_overlay["guides"], list)
        # Dragged atom index 3 must never appear as a target in its own guides
        assert all(g["index"] != 3 for g in drag_overlay["guides"])

        # Releasing mouse commits drag and clears buildDrag overlay
        page.mouse.up()
        page.wait_for_function(
            "() => currentPage.panels[0].buildDrag === null"
        )
        assert errors == [], f"Unexpected browser errors: {errors}"
    finally:
        context.close()
