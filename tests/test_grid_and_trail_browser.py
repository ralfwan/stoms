"""Browser tests for the 3D Cartesian grid and selected-atom trajectory trail."""

from __future__ import annotations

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
def traj_site(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[dict[str, Any]]:
    """Ledger with a 4-frame trajectory where atom 1 moves across a periodic boundary."""
    path = tmp_path_factory.mktemp("grid_trail") / "grid_trail.ledger"
    ledger = AtomsLedger(path)
    source = StructureSourceSpec(kind="generated", name="grid_trail")
    prov = Provenance(created_by="test", purpose="grid_trail")

    cell = [[8.0, 0.0, 0.0], [0.0, 8.0, 0.0], [0.0, 0.0, 8.0]]
    # Atom 1 crosses x=8 -> x=0 boundary smoothly: 7.4 -> 7.8 -> 0.2 -> 0.6.
    x_positions = [7.4, 7.8, 0.2, 0.6]
    ids: list[str] = []
    for x in x_positions:
        atoms = Atoms(
            symbols=["Cu", "O"],
            positions=[[4.0, 4.0, 4.0], [x, 4.0, 4.0]],
            cell=cell,
            pbc=[True, True, True],
        )
        sid = cast(str, ledger.add_structure(atoms, source, prov))
        ids.append(sid)

    agg = ledger.create_aggregation(
        name="diffusion-traj",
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
    try:
        yield {
            "url": f"http://{host}:{port}/?token={TEST_TOKEN}",
            "ids": ids,
            "agg_id": agg.id,
        }
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def page(browser: Any) -> Iterator[Any]:
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    p = context.new_page()
    errors: list[str] = []
    p.on("pageerror", lambda err: errors.append(str(err)))
    yield p
    context.close()
    assert errors == [], f"Uncaught JS errors: {errors}"


def test_3d_cartesian_grid_controls_and_rendering(
    page: Any, traj_site: dict[str, Any]
) -> None:
    sid = traj_site["ids"][0]
    page.goto(f"{traj_site['url']}#/structures/{sid}")
    page.wait_for_function("() => Boolean(currentPage?.panels?.[0]?.scene)")

    # Grid is off by default.
    assert page.evaluate("() => currentPage.panels[0].scene.grid") is None
    grid_check = page.locator(
        "[data-control='view.grid'] input[type='checkbox']"
    )
    assert not grid_check.is_checked()

    scale_before = cast(float, page.evaluate("() => sharedView.scale"))

    # Enabling grid populates inner/outer lattice segments and axis tick labels without jumping the camera.
    grid_check.check()
    page.wait_for_function("() => Boolean(currentPage.panels[0].scene.grid)")
    grid_info = page.evaluate(
        """() => {
          const g = currentPage.panels[0].scene.grid;
          return {
            step: g.step,
            innerCount: g.inner.length,
            outerCount: g.outer.length,
            axisCount: g.axisTicks.length,
          };
        }"""
    )
    assert grid_info["step"] == pytest.approx(1.0)
    assert (
        grid_info["outerCount"] == 72
    )  # 12 outer edges subdivided x6 for depth-cueing
    assert grid_info["innerCount"] > 0
    assert grid_info["axisCount"] == 3
    assert page.evaluate("() => sharedView.scale") == pytest.approx(
        scale_before
    )

    # Toggling depth-cue off switches to unsubdivided lines (12 outer edges).
    depth_check = page.locator(
        "[data-control='view.grid-depth-cue'] input[type='checkbox']"
    )
    assert depth_check.is_checked()
    depth_check.uncheck()
    page.wait_for_function(
        "() => currentPage.panels[0].scene.grid.outer.length === 12"
    )
    depth_check.check()
    page.wait_for_function(
        "() => currentPage.panels[0].scene.grid.outer.length === 72"
    )

    # Custom colour and thickness update scene.grid cleanly.
    colour_input = page.locator(
        "[data-control='view.grid-colour'] input[type='color']"
    )
    colour_input.fill("#2266aa")
    colour_input.dispatch_event("input")
    page.wait_for_function(
        "() => currentPage.panels[0].scene.grid.colour === '#2266aa'"
    )

    width_slider = page.locator(
        "[data-control='view.grid-width'] input[type='range']"
    )
    width_slider.fill("2.4")
    width_slider.dispatch_event("input")
    page.wait_for_function(
        "() => Math.abs(currentPage.panels[0].scene.grid.width - 2.4) < 1e-6"
    )
    # Grid line batches opt out of screen hairline forcing so thickness takes effect on screen,
    # and are drawn in the foreground after atom primitives.
    order_info = page.evaluate(
        """() => {
          const list = displayList(currentPage.panels[0].scene, 400, 300, themeColours(document.documentElement));
          const atomIndices = [];
          const gridIndices = [];
          const gridWidths = [];
          const gridAlphas = [];
          list.forEach((p, idx) => {
            if (p.kind === "sphere") atomIndices.push(idx);
            if (p.kind === "lines" && p.hairline === false) {
              gridIndices.push(idx);
              gridWidths.push(p.width);
              gridAlphas.push(p.alpha);
            }
          });
          return {
            lastAtom: Math.max(-1, ...atomIndices),
            firstGrid: gridIndices.length ? Math.min(...gridIndices) : -1,
            gridWidths,
            maxAlpha: Math.max(0, ...gridAlphas),
          };
        }"""
    )
    assert any(abs(w - 2.4) < 1e-6 for w in order_info["gridWidths"])
    assert order_info["lastAtom"] >= 0
    assert order_info["firstGrid"] > order_info["lastAtom"]

    # Opacity slider updates scene.grid.opacity and scales grid line alpha.
    opacity_slider = page.locator(
        "[data-control='view.grid-opacity'] input[type='range']"
    )
    opacity_slider.fill("0.2")
    opacity_slider.dispatch_event("input")
    page.wait_for_function(
        "() => Math.abs(currentPage.panels[0].scene.grid.opacity - 0.2) < 1e-6"
    )
    max_alpha_low = page.evaluate(
        """() => {
          const list = displayList(currentPage.panels[0].scene, 400, 300, themeColours(document.documentElement));
          return Math.max(0, ...list.filter((p) => p.kind === "lines" && p.hairline === false).map((p) => p.alpha));
        }"""
    )
    assert max_alpha_low < order_info["maxAlpha"]
    assert max_alpha_low <= 0.21

    # Changing spacing to 2 Å updates step and reduces interior line count.
    spacing_input = page.locator(
        "[data-control='view.grid-spacing'] input[type='number']"
    )
    spacing_input.fill("2")
    spacing_input.dispatch_event("change")
    page.wait_for_function("() => currentPage.panels[0].scene.grid.step === 2")
    inner_after = page.evaluate(
        "() => currentPage.panels[0].scene.grid.inner.length"
    )
    assert inner_after < grid_info["innerCount"]

    # Toggling axis tick labels off hides tick labels.
    labels_check = page.locator(
        "[data-control='view.grid-labels'] input[type='checkbox']"
    )
    assert labels_check.is_checked()
    labels_check.uncheck()
    page.wait_for_function(
        "() => currentPage.panels[0].scene.grid.axisTicks.length === 0"
    )

    # SVG export renders grid lines with stroke-opacity cleanly.
    svg = page.evaluate("() => panelsToSvg(currentPage.panels)")
    assert "stroke-opacity=" in svg


def test_selected_atom_trajectory_trail(
    page: Any, traj_site: dict[str, Any]
) -> None:
    # Open frame 2 (index 2 of 4) inside the trajectory aggregation.
    sid2 = traj_site["ids"][2]
    agg_id = traj_site["agg_id"]
    page.goto(f"{traj_site['url']}#/structures/{sid2}?from={agg_id}")
    page.wait_for_function(
        "() => Boolean(currentPage?.panels?.[0]?.scene) && (currentPage?.stepList?.list?.length ?? 0) === 4"
    )

    # Trail is off by default.
    assert (
        page.evaluate("() => currentPage.panels[0].scene.trails.length") == 0
    )

    # Open Select tab, select atom 1 (O), and enable trajectory trail.
    page.get_by_role("tab", name="Select").click()
    page.evaluate(
        """() => {
          const s = currentPage.structures[0];
          paintState.selected = [{ index: 1, symbol: s.symbols[1], count: s.symbols.length }];
          currentPage.panels[0].rebuild();
        }"""
    )
    trail_check = page.locator(
        "[data-control='highlight.trail'] input[type='checkbox']"
    )
    assert not trail_check.is_checked()
    trail_check.check()

    # Wait for frames to load and trail to appear with 3 past points (frames 0, 1, 2) and 0 future points.
    page.wait_for_function(
        "() => currentPage.panels[0].scene.trails.length === 1"
    )
    trail = page.evaluate("() => currentPage.panels[0].scene.trails[0]")
    assert trail["index"] == 1
    assert len(trail["past"]) == 3
    assert len(trail["future"]) == 0

    # Verify periodic unwrapping: consecutive steps are +0.4 Å along x (no 7.6 Å wrap jump!).
    for a, b in zip(trail["past"], trail["past"][1:], strict=False):
        dx = b[0] - a[0]
        assert dx == pytest.approx(0.4, abs=1e-5)

    # Enable "Include future frames": adds frame 3 as a future point (+0.4 Å along x).
    full_check = page.locator(
        "[data-control='highlight.trail-full'] input[type='checkbox']"
    )
    full_check.check()
    page.wait_for_function(
        "() => currentPage.panels[0].scene.trails[0].future.length === 1"
    )
    trail_full = page.evaluate("() => currentPage.panels[0].scene.trails[0]")
    assert len(trail_full["future"]) == 1
    assert trail_full["future"][0][0] - trail_full["past"][-1][
        0
    ] == pytest.approx(0.4, abs=1e-5)
