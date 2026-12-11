"""Browser tests for Issue 06: richer side-by-side comparison.

Covers camera unlock, per-panel overrides (colour, slice, measure, labels),
and difference highlighting (same-index relaxation + differing-count
slab/adsorbate/substitution comparison).
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from typing import Any, cast

import pytest
from ase import Atoms
from web_access_helpers import TEST_TOKEN

from stoms.atomsledger import (
    AggregationMemberInput,
    AtomsLedger,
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


@pytest.fixture(scope="module")
def compare_site(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[dict[str, Any]]:
    """Ledger with:
    - s0: 4-atom Pt slab
    - s1: same 4-atom Pt slab with atom 1 displaced by 0.4 Å (same-index relaxation)
    - s2: 4-atom slab with atom 2 substituted (Au), atom 3 removed, and O adsorbed (differing-count/species)
    """
    path = tmp_path_factory.mktemp("compare06") / "compare06.ledger"
    ledger = AtomsLedger(path)
    source = StructureSourceSpec(kind="generated", name="compare06")
    prov = Provenance(created_by="test", purpose="issue06")

    cell = [[8.0, 0.0, 0.0], [0.0, 8.0, 0.0], [0.0, 0.0, 12.0]]
    s0 = Atoms(
        symbols=["Pt", "Pt", "Pt", "Pt"],
        positions=[
            [1.0, 1.0, 2.0],
            [4.0, 1.0, 2.0],
            [1.0, 4.0, 2.0],
            [4.0, 4.0, 2.0],
        ],
        cell=cell,
        pbc=[True, True, True],
    )
    s1 = Atoms(
        symbols=["Pt", "Pt", "Pt", "Pt"],
        positions=[
            [1.0, 1.0, 2.0],
            [4.0, 1.0, 2.4],
            [1.0, 4.0, 2.0],
            [4.0, 4.0, 2.0],
        ],
        cell=cell,
        pbc=[True, True, True],
    )
    s2 = Atoms(
        symbols=["O", "Au", "Pt", "Pt"],
        positions=[
            [1.0, 1.0, 5.2],
            [1.0, 4.0, 2.05],
            [4.0, 1.0, 2.3],
            [1.0, 1.0, 2.0],
        ],
        cell=cell,
        pbc=[True, True, True],
    )
    ids = [
        cast(str, ledger.add_structure(atoms, source, prov))
        for atoms in (s0, s1, s2)
    ]
    agg = ledger.create_aggregation(
        name="compare06",
        members=[AggregationMemberInput(sid) for sid in ids],
    )
    server = create_server(
        ledger,
        str(path),
        port=0,
        access=AccessOptions(token=TEST_TOKEN),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    yield {
        "url": f"http://{host}:{port}",
        "ids": ids,
        "aggregation": agg.id,
    }
    server.shutdown()
    server.server_close()


@pytest.fixture()
def page(browser: Any) -> Iterator[Any]:
    context = browser.new_context(viewport={"width": 1400, "height": 960})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    yield page
    context.close()
    assert not errors, f"Browser console/page errors: {errors}"


def _open_compare(
    page: Any,
    site: dict[str, Any],
    left_idx: int,
    right_idx: int,
    prefs: dict[str, Any] | None = None,
    profile: str = "advanced",
) -> None:
    ids = site["ids"]
    page.goto(
        f"{site['url']}/?token={TEST_TOKEN}", wait_until="domcontentloaded"
    )
    page.evaluate(
        """([prefs, profile]) => {
          localStorage.setItem("stoms.viewer.prefs", JSON.stringify(prefs));
          localStorage.setItem("stoms.viewer.profile", profile);
        }""",
        [prefs or {}, profile],
    )
    url = (
        f"{site['url']}/#/structures/{ids[left_idx]}"
        f"?from={site['aggregation']}&compare={ids[right_idx]}"
    )
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function(
        "() => typeof currentPage !== 'undefined' && currentPage && currentPage.panels.length === 2 && currentPage.panels.every((p) => p.scene)"
    )


def test_camera_unlock_rotates_and_zooms_panels_independently(
    page: Any, compare_site: dict[str, Any]
) -> None:
    _open_compare(page, compare_site, 0, 1)

    sync_box = page.locator(
        "[data-control='compare.sync-camera'] input[type='checkbox']"
    )
    assert sync_box.is_checked()

    # Unlock camera
    sync_box.uncheck()
    assert not sync_box.is_checked()

    # Verify both panels now have independent view objects
    before = page.evaluate(
        "() => currentPage.panels.map((p) => ({ R00: p.view.R[0][0], scale: p.view.scale }))"
    )
    assert len(before) == 2

    # Drag and wheel on the left panel only
    left_stage = page.locator(".viewer-panel").nth(0).locator(".viewer-stage")
    box = left_stage.bounding_box()
    assert box is not None
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + 80, cy + 40)
    page.mouse.up()
    page.mouse.wheel(0, -120)

    after = page.evaluate(
        "() => currentPage.panels.map((p) => ({ R00: p.view.R[0][0], scale: p.view.scale }))"
    )
    assert after[0]["R00"] != before[0]["R00"]
    assert after[0]["scale"] != before[0]["scale"]
    # Right panel did NOT move or zoom
    assert after[1]["R00"] == pytest.approx(before[1]["R00"])
    assert after[1]["scale"] == pytest.approx(before[1]["scale"])

    # Re-lock camera: panel.view is cleared and both panels share sharedView
    sync_box.check()
    assert page.evaluate(
        "() => currentPage.panels.every((p) => p.view === null)"
    )


def test_per_panel_overrides_colour_slice_measure_and_labels(
    page: Any, compare_site: dict[str, Any]
) -> None:
    _open_compare(page, compare_site, 0, 1, prefs={"tab": "colour"})

    # 1) Colour override: Left -> height, Right stays element
    page.locator("[data-override='colour']").check()
    page.locator("button.tab", has_text="Colour").click()
    page.locator("[data-control='colour.mode']").select_option("height")
    page.wait_for_function(
        "() => currentPage.panels[0].overrides?.colour?.colour === 'height'"
    )
    assert (
        page.evaluate("() => currentPage.panels[1].overrides?.colour?.colour")
        == "element"
    )

    # Switch active panel to Right and check UI syncs back to "element"
    page.locator(
        ".compare-overrides-row button.segment", has_text="Right"
    ).click()
    assert (
        page.locator("[data-control='colour.mode']").input_value() == "element"
    )

    # 2) Labels override: Right -> "element", Left stays "off"
    page.locator("[data-override='annotations']").check()
    page.locator("button.tab", has_text="Style").click()
    page.locator("select[aria-label='Atom labels']").select_option("element")
    page.wait_for_function(
        "() => currentPage.panels[1].scene.labels.length === 4"
    )
    assert (
        page.evaluate("() => currentPage.panels[0].scene.labels.length") == 0
    )

    # 3) Slice override: Right hides Pt -> 0 visible atoms on Right, 4 on Left
    page.locator("[data-override='slice']").check()
    page.locator("button.tab", has_text="Slice").click()
    page.locator(
        "[data-control='slice.elements'] input[type='checkbox']"
    ).first.uncheck()
    page.wait_for_function(
        "() => currentPage.panels[1].scene.atoms.length === 0"
    )
    assert page.evaluate("() => currentPage.panels[0].scene.atoms.length") == 4

    # 4) Measure override: pick 2 atoms on Left -> mark appears only on Left
    page.locator("[data-override='measure']").check()
    page.locator("button.tab", has_text="Measure").click()
    page.locator("[data-control='measure.mode']").select_option("distance")
    page.evaluate(
        """() => {
          const p0 = currentPage.panels[0], s0 = currentPage.structures[0];
          p0.onPick({ index: 0, image: [0, 0, 0], symbol: s0.symbols[0], count: s0.symbols.length }, p0);
          p0.onPick({ index: 1, image: [0, 0, 0], symbol: s0.symbols[1], count: s0.symbols.length }, p0);
        }"""
    )
    page.wait_for_function(
        "() => currentPage.panels[0].scene.marks.length === 1"
    )
    assert page.evaluate("() => currentPage.panels[1].scene.marks.length") == 0

    # Turning overrides off restores shared state without polluting saved prefs
    for key in ("colour", "annotations", "slice", "measure"):
        page.locator(f"[data-override='{key}']").uncheck()
    page.wait_for_function(
        "() => currentPage.panels.every((p) => p.scene.atoms.length === 4)"
    )
    saved = json.loads(
        page.evaluate(
            "() => localStorage.getItem('stoms.viewer.prefs') || '{}'"
        )
    )
    assert saved.get("colour", "element") == "element"
    assert saved.get("labels", "off") == "off"


def test_difference_highlighting_same_index_relaxation(
    page: Any, compare_site: dict[str, Any]
) -> None:
    _open_compare(page, compare_site, 0, 1)

    diff_box = page.locator(
        "[data-control='compare.diff'] input[type='checkbox']"
    )
    diff_box.check()
    page.wait_for_function("() => Boolean(currentPage.compare.diffResult)")

    # Auto-detects index mode, 1 moved (0.4 Å), 3 unchanged
    summary = page.locator(".compare-diff-summary")
    assert summary.is_visible()
    assert (
        "by index" in summary.locator("[data-diff-stat='mode']").inner_text()
    )
    assert "0.400 Å" in summary.locator("[data-diff-stat='max']").inner_text()
    assert "0.200 Å" in summary.locator("[data-diff-stat='rmsd']").inner_text()
    assert (
        "1 moved" in summary.locator("[data-diff-stat='moved']").inner_text()
    )
    assert (
        "3 unchanged"
        in summary.locator("[data-diff-stat='unchanged']").inner_text()
    )

    # Unchanged atoms are dimmed (alpha < 1), moved atom is opaque (alpha === 1)
    alphas = page.evaluate(
        "() => currentPage.panels[0].scene.atoms.map((a) => a.alpha)"
    )
    assert alphas[1] == pytest.approx(1.0)
    assert all(alphas[i] < 0.5 for i in (0, 2, 3))

    # Displacement arrows toggle produces opposite-direction arrows on the two panels
    page.locator(
        "[data-control='compare.diff-arrows'] input[type='checkbox']"
    ).check()
    page.wait_for_function(
        "() => currentPage.panels[0].scene.arrows.length === 1 && currentPage.panels[1].scene.arrows.length === 1"
    )
    arrow_vecs = page.evaluate(
        """() => currentPage.panels.map((p) => {
          const a = p.scene.arrows[0];
          return [a.to[0] - a.from[0], a.to[1] - a.from[1], a.to[2] - a.from[2]];
        })"""
    )
    assert arrow_vecs[1] == pytest.approx(
        [-v for v in arrow_vecs[0]], abs=1e-6
    )

    # Scaling displacement arrows via slider & numeric input updates rendered arrow lengths cleanly
    arrow_len = lambda: page.evaluate(  # noqa: E731
        """() => {
          const a = currentPage.panels[0].scene.arrows[0];
          return Math.hypot(a.to[0] - a.from[0], a.to[1] - a.from[1], a.to[2] - a.from[2]);
        }"""
    )
    len_initial = arrow_len()
    scale_slider = page.locator(
        "input[aria-label='Displacement arrow scale slider']"
    )
    scale_input = page.locator("input[aria-label='Displacement arrow scale']")
    assert scale_slider.is_visible()
    assert scale_input.is_visible()

    # Dragging slider to exponent +0.6 (~3.98x) scales the rendered arrow
    scale_slider.evaluate(
        """(el) => {
          el.value = '0.6';
          el.dispatchEvent(new Event('input', { bubbles: true }));
        }"""
    )
    len_after_slider = arrow_len()
    assert len_after_slider > len_initial * 1.5
    assert float(scale_input.input_value()) == pytest.approx(3.98, rel=0.05)

    # Changing numeric input directly scales the rendered arrow and keeps control visible
    scale_input.fill("2.5")
    assert scale_input.is_visible()
    assert scale_slider.is_visible()
    assert arrow_len() == pytest.approx(0.4 * 2.5, rel=0.05)

    # Colourbar and accent swatches are rendered in legend
    assert page.locator(".viewer-legend .ramp-bar").is_visible()
    assert page.locator(".viewer-legend .diff-legend-swatches").is_visible()


def test_difference_highlighting_differing_count_adsorbate_and_substitution(
    page: Any, compare_site: dict[str, Any]
) -> None:
    _open_compare(page, compare_site, 0, 2)

    page.locator(
        "[data-control='compare.diff'] input[type='checkbox']"
    ).check()
    page.wait_for_function("() => Boolean(currentPage.compare.diffResult)")

    summary = page.locator(".compare-diff-summary")
    assert (
        "nearest neighbour"
        in summary.locator("[data-diff-stat='mode']").inner_text()
    )
    assert (
        "1 added" in summary.locator("[data-diff-stat='added']").inner_text()
    )
    assert (
        "1 removed"
        in summary.locator("[data-diff-stat='removed']").inner_text()
    )
    assert (
        "1 substituted"
        in summary.locator("[data-diff-stat='substituted']").inner_text()
    )
    assert (
        "1 moved" in summary.locator("[data-diff-stat='moved']").inner_text()
    )

    # Verify accent colours applied in scenes (added=green, removed=red, substituted=purple)
    left_colours = page.evaluate(
        "() => currentPage.panels[0].scene.atoms.map((a) => a.colour)"
    )
    right_colours = page.evaluate(
        "() => currentPage.panels[1].scene.atoms.map((a) => a.colour)"
    )
    assert "#dc2626" in left_colours  # removed
    assert "#9333ea" in left_colours  # substituted
    assert "#16a34a" in right_colours  # added
    assert "#9333ea" in right_colours  # substituted

    # Manual override to "By index" works
    page.locator("[data-control='compare.diff-mode']").select_option("index")
    page.wait_for_function(
        "() => currentPage.compare.diffResult?.effectiveMode === 'index'"
    )
    assert (
        "by index" in summary.locator("[data-diff-stat='mode']").inner_text()
    )
