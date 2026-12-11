"""Playwright browser tests for the "From SMILES…" modal dialog.

Covers:
- Opening the modal from the empty landing screen, sidebar, and desktop menu.
- Expanding Advanced RDKit options and dismissing via Escape / Cancel.
- Submitting a SMILES string (with `smiles_to_atoms` mocked so RDKit is not
  required in the test venv) and verifying the generated molecule opens in
  the 3D viewer with zero console/page errors.
- Displaying a clear inline error when RDKit is unavailable.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ase import Atoms
from web_access_helpers import TEST_TOKEN

from stoms.desktop.plugins import PluginManager
from stoms.web import AccessOptions, create_empty_server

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


def _dummy_ethanol(smiles: str, options: Any = None) -> list[Atoms]:
    atoms = Atoms(
        symbols=["C", "C", "O", "H", "H", "H", "H", "H", "H"],
        positions=[
            [0.0, 0.0, 0.0],
            [1.52, 0.0, 0.0],
            [2.05, 1.32, 0.0],
            [-0.38, 1.02, 0.0],
            [-0.38, -0.51, 0.89],
            [-0.38, -0.51, -0.89],
            [1.90, -0.51, 0.89],
            [1.90, -0.51, -0.89],
            [3.01, 1.28, 0.0],
        ],
    )
    atoms.info["smiles"] = smiles
    atoms.info["conformer_method"] = "RDKit ETKDGv3 + MMFF94"
    atoms.info["ff_energy_kcal_mol"] = -2.1
    return [atoms]


def _start_empty_site(
    tmp_path: Path, *, desktop: bool = False
) -> tuple[Any, threading.Thread, str]:
    plugin_manager = (
        PluginManager(base_dir=tmp_path / "plugins", variant="lite")
        if desktop
        else None
    )
    server = create_empty_server(
        host="127.0.0.1",
        port=0,
        access=AccessOptions(token=TEST_TOKEN),
        plugin_manager=plugin_manager,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, server.browser_url()


def test_smiles_dialog_generate_and_open_in_viewer(
    browser: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[tuple[str, Any]] = []

    def fake_smiles_to_atoms(smiles: str, options: Any = None) -> list[Atoms]:
        captured.append((smiles, options))
        return _dummy_ethanol(smiles, options)

    monkeypatch.setattr(
        "stoms.web.smiles.smiles_to_atoms", fake_smiles_to_atoms
    )
    server, thread, url = _start_empty_site(tmp_path, desktop=True)
    context = browser.new_context(viewport={"width": 1280, "height": 860})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector("#empty-smiles-btn")

        # Open from empty state drop-zone, dismiss via Escape.
        page.locator("#empty-smiles-btn").click()
        assert page.locator(".smiles-dialog").is_visible()
        page.keyboard.press("Escape")
        assert page.locator(".smiles-dialog").count() == 0

        # Open from desktop File -> From SMILES… menu, dismiss via Cancel.
        page.locator('#desktop-menubar [data-menu="file"]').click()
        page.locator('[data-menu-item="file.from-smiles"]').click()
        assert page.locator(".smiles-dialog").is_visible()
        page.locator('.smiles-actions button:has-text("Cancel")').click()
        assert page.locator(".smiles-dialog").count() == 0

        # Open from sidebar button, expand Advanced RDKit options, and submit.
        page.locator("#from-smiles").click()
        dialog = page.locator(".smiles-dialog")
        assert dialog.is_visible()

        advanced = dialog.locator(".smiles-advanced")
        assert not advanced.evaluate("el => el.open")
        advanced.locator("summary").click()
        assert advanced.evaluate("el => el.open")

        dialog.locator("#smiles-input").fill("CCO")
        dialog.locator("#smiles-name").fill("Ethanol")
        dialog.locator("#smiles-embedding").select_option("ETKDGv2")
        dialog.locator("#smiles-force-field").select_option("UFF")
        dialog.locator("#smiles-max-iters").fill("300")
        dialog.locator("#smiles-seed").fill("7")
        dialog.locator('button[type="submit"]').click()

        # Modal closes and generated molecule opens in the 3D viewer.
        page.wait_for_function(
            "() => !document.querySelector('.smiles-dialog')"
        )
        page.wait_for_function(
            "() => Boolean(window.STOMS_VIEWER_BRIDGE) && location.hash.startsWith('#/structures/')"
        )
        assert page.locator("canvas.viewer-canvas").is_visible()
        assert "Ethanol" in page.locator("#agg-list").inner_text()

        assert len(captured) == 1
        smi, opts = captured[0]
        assert smi == "CCO"
        assert opts.embedding == "ETKDGv2"
        assert opts.force_field == "UFF"
        assert opts.max_iters == 300
        assert opts.seed == 7
        assert errors == []
    finally:
        context.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_smiles_dialog_missing_rdkit_error_display(
    browser: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "rdkit", None)  # type: ignore[arg-type]
    server, thread, url = _start_empty_site(tmp_path, desktop=False)
    context = browser.new_context(viewport={"width": 1280, "height": 860})
    page = context.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector("#empty-smiles-btn")
        page.locator("#empty-smiles-btn").click()

        dialog = page.locator(".smiles-dialog")
        dialog.locator("#smiles-input").fill("CCO")
        dialog.locator('button[type="submit"]').click()

        error_box = dialog.locator(".smiles-error")
        error_box.wait_for(state="visible")
        text = error_box.inner_text()
        assert "stoms[smiles]" in text
        assert "Activate SMILES (RDKit)" in text
        assert page_errors == []
    finally:
        context.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_smiles_dialog_reaction_opens_side_by_side_compare(
    browser: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_reaction_smiles_to_atoms(
        rxn_smiles: str, options: Any = None
    ) -> list[tuple[str, Atoms]]:
        reactants = _dummy_ethanol("CBr.[OH-]", options)[0]
        reactants.info["reaction_role"] = "reactants"
        products = _dummy_ethanol("CO.[Br-]", options)[0]
        products.positions[:, 0] += 0.25
        products.info["reaction_role"] = "products"
        return [("reactants", reactants), ("products", products)]

    monkeypatch.setattr(
        "stoms.web.smiles.reaction_smiles_to_atoms",
        fake_reaction_smiles_to_atoms,
    )

    server, thread, url = _start_empty_site(tmp_path, desktop=False)
    context = browser.new_context(viewport={"width": 1280, "height": 860})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector("#empty-smiles-btn")
        page.locator("#empty-smiles-btn").click()

        dialog = page.locator(".smiles-dialog")
        assert dialog.is_visible()

        # Verify separate_fragments checkbox is present in Advanced RDKit options.
        dialog.locator(".smiles-advanced summary").click()
        sep_box = dialog.locator("#smiles-separate-fragments")
        assert sep_box.is_visible()
        assert not sep_box.is_checked()

        dialog.locator("#smiles-input").fill("CBr.[OH-]>>CO.[Br-]")
        dialog.locator("#smiles-name").fill("SN2 Example")
        dialog.locator('button[type="submit"]').click()

        # Modal closes and navigates directly to Side-by-Side Compare mode (?compare=...).
        page.wait_for_function(
            "() => !document.querySelector('.smiles-dialog')"
        )
        page.wait_for_function(
            "() => location.hash.startsWith('#/structures/') && location.hash.includes('compare=')"
        )
        page.wait_for_function(
            "() => document.querySelectorAll('canvas.viewer-canvas').length === 2"
        )
        assert page.locator("canvas.viewer-canvas").count() == 2
        assert "SN2 Example" in page.locator("#agg-list").inner_text()
        assert errors == []
    finally:
        context.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
