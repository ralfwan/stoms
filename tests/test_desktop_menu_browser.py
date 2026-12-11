"""Playwright browser tests for the live in-app desktop menu bar (`stoms app`).

Covers:
- Menu bar is hidden in non-desktop `stoms web` servers.
- Menu bar is visible in desktop-mode servers (`plugin_manager` supplied).
- Hover-to-switch when a menu is open, click-outside and Escape dismissal.
- Live View checkmarks (Show Bonds, Show Unit Cell, Model) and Tools tab switching.
- Live Edit states (Start Editing a Copy, Select All Shown, Delete Selected, Undo, Discard Copy).
- Live Features menu populated from `/api/plugins` + Help -> About STOMS modal.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from ase import Atoms
from web_access_helpers import TEST_TOKEN

from stoms.atomsledger import (
    AggregationMemberInput,
    AtomsLedger,
    Provenance,
    StructureSourceSpec,
)
from stoms.desktop.plugins import PluginManager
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
    desktop: bool,
    variant: str = "lite",
) -> Iterator[dict[str, Any]]:
    root = tmp_path_factory.mktemp("desktop_menu")
    path = root / "menu.ledger"
    ledger = AtomsLedger(path)
    source = StructureSourceSpec(kind="file", name="slab.extxyz")
    prov = Provenance(created_by="test", purpose="desktop-menu")

    atoms = Atoms(
        symbols=["Pt", "Pt", "O"],
        positions=[[1.0, 1.0, 2.0], [3.6, 1.0, 2.0], [2.3, 2.3, 4.0]],
        cell=[[8.0, 0.0, 0.0], [0.0, 8.0, 0.0], [0.0, 0.0, 12.0]],
        pbc=[True, True, True],
    )
    s_id = ledger.add_structure(atoms, source_spec=source, provenance=prov)
    ledger.create_aggregation(
        name="slab",
        members=[AggregationMemberInput(structure_id=s_id)],
    )

    plugin_manager = (
        PluginManager(base_dir=root / "plugins", variant=variant)
        if desktop
        else None
    )
    server = create_server(
        ledger,
        str(path),
        host="127.0.0.1",
        port=0,
        access=AccessOptions(token=TEST_TOKEN),
        plugin_manager=plugin_manager,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {
            "url": server.browser_url(f"#/structures/{s_id}"),
            "structure_id": s_id,
            "server": server,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def web_site(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[dict[str, Any]]:
    yield from _make_site(tmp_path_factory, desktop=False)


@pytest.fixture(scope="module")
def desktop_site(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[dict[str, Any]]:
    yield from _make_site(tmp_path_factory, desktop=True, variant="lite")


def _open_page(browser: Any, url: str) -> tuple[Any, Any]:
    context = browser.new_context(viewport={"width": 1280, "height": 860})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function("() => Boolean(window.STOMS_VIEWER_BRIDGE)")
    return context, page


def test_desktop_menubar_hidden_in_standard_web_server(
    browser: Any, web_site: dict[str, Any]
) -> None:
    context, page = _open_page(browser, web_site["url"])
    try:
        assert page.locator("#desktop-menubar").count() == 0
        assert not page.evaluate(
            "() => document.body.classList.contains('desktop-mode')"
        )
    finally:
        context.close()


def test_desktop_menubar_visible_view_checkmarks_and_tools_tabs(
    browser: Any, desktop_site: dict[str, Any]
) -> None:
    context, page = _open_page(browser, desktop_site["url"])
    try:
        menubar = page.locator("#desktop-menubar")
        assert menubar.is_visible()
        assert menubar.get_attribute("role") == "menubar"

        # Hover-to-switch & Escape dismissal.
        menubar.locator('[data-menu="file"]').click()
        assert menubar.locator(
            '[data-menu="file"] + .desktop-menu-dropdown'
        ).is_visible()
        menubar.locator('[data-menu="view"]').hover()
        assert menubar.locator(
            '[data-menu="view"] + .desktop-menu-dropdown'
        ).is_visible()
        page.keyboard.press("Escape")
        assert not menubar.locator(
            '[data-menu="view"] + .desktop-menu-dropdown'
        ).is_visible()

        # Live View checkmarks: Show Bonds, Show Unit Cell, Model.
        menubar.locator('[data-menu="view"]').click()
        bonds_item = menubar.locator('[data-menu-item="view.bonds"]')
        cell_item = menubar.locator('[data-menu-item="view.cell"]')
        assert bonds_item.get_attribute("aria-checked") == "false"
        assert cell_item.get_attribute("aria-checked") == "true"

        bonds_item.click()
        menubar.locator('[data-menu="view"]').click()
        assert (
            menubar.locator('[data-menu-item="view.bonds"]').get_attribute(
                "aria-checked"
            )
            == "true"
        )

        # Toggle Show Unit Cell off.
        menubar.locator('[data-menu-item="view.cell"]').click()
        menubar.locator('[data-menu="view"]').click()
        assert (
            menubar.locator('[data-menu-item="view.cell"]').get_attribute(
                "aria-checked"
            )
            == "false"
        )

        # Switch model to Spacefill and verify live checkmark.
        menubar.locator('[data-menu-item="view.model.space-filling"]').click()
        menubar.locator('[data-menu="view"]').click()
        assert (
            menubar.locator(
                '[data-menu-item="view.model.space-filling"]'
            ).get_attribute("aria-checked")
            == "true"
        )
        assert (
            menubar.locator(
                '[data-menu-item="view.model.ball-and-stick"]'
            ).get_attribute("aria-checked")
            == "false"
        )
        page.keyboard.press("Escape")

        # Tools tab switching.
        menubar.locator('[data-menu="tools"]').click()
        menubar.locator('[data-menu-item="tools.measure"]').click()
        assert (
            page.locator("#tab-measure").get_attribute("aria-selected")
            == "true"
        )

        menubar.locator('[data-menu="tools"]').click()
        assert (
            menubar.locator('[data-menu-item="tools.measure"]').get_attribute(
                "aria-checked"
            )
            == "true"
        )
        menubar.locator('[data-menu-item="tools.build"]').click()
        assert (
            page.locator("#tab-build").get_attribute("aria-selected") == "true"
        )
    finally:
        context.close()


def test_desktop_menubar_edit_states_undo_and_delete(
    browser: Any, desktop_site: dict[str, Any]
) -> None:
    context, page = _open_page(browser, desktop_site["url"])
    try:
        menubar = page.locator("#desktop-menubar")

        # Initially read-only: Start Editing enabled, Undo & Delete Selected disabled.
        menubar.locator('[data-menu="edit"]').click()
        assert menubar.locator('[data-menu-item="edit.start"]').is_enabled()
        assert menubar.locator('[data-menu-item="edit.undo"]').is_disabled()
        assert menubar.locator(
            '[data-menu-item="edit.delete-selected"]'
        ).is_disabled()

        # Start editing a copy via menu.
        menubar.locator('[data-menu-item="edit.start"]').click()
        assert page.locator(".build-banner").is_visible()

        # Select All Shown -> Delete Selected becomes enabled.
        menubar.locator('[data-menu="edit"]').click()
        assert menubar.locator('[data-menu-item="edit.discard"]').is_enabled()
        menubar.locator('[data-menu-item="edit.select-all"]').click()

        menubar.locator('[data-menu="edit"]').click()
        delete_item = menubar.locator(
            '[data-menu-item="edit.delete-selected"]'
        )
        assert delete_item.is_enabled()
        delete_item.click()

        # After deleting, Undo is enabled; clicking Undo restores the atoms.
        menubar.locator('[data-menu="edit"]').click()
        undo_item = menubar.locator('[data-menu-item="edit.undo"]')
        assert undo_item.is_enabled()
        undo_item.click()

        menubar.locator('[data-menu="edit"]').click()
        assert menubar.locator('[data-menu-item="edit.undo"]').is_disabled()
        assert menubar.locator('[data-menu-item="edit.redo"]').is_enabled()

        # Discard copy returns to read-only.
        menubar.locator('[data-menu-item="edit.discard"]').click()
        assert not page.locator(".build-banner").is_visible()
    finally:
        context.close()


def test_desktop_menubar_features_and_about_modal(
    browser: Any, desktop_site: dict[str, Any]
) -> None:
    context, page = _open_page(browser, desktop_site["url"])
    try:
        menubar = page.locator("#desktop-menubar")

        # Wait until /api/plugins has populated the Features menu.
        menubar.locator('[data-menu="features"]').click()
        page.wait_for_function(
            "() => !document.querySelector('[data-menu-item=\"features.loading\"]')"
        )
        features_text = menubar.locator(
            '[data-menu="features"] + .desktop-menu-dropdown'
        ).inner_text()
        assert "Molecular orbitals" in features_text
        assert "Phonons (phonopy)" in features_text
        assert "SMILES (RDKit)" in features_text
        page.keyboard.press("Escape")

        # Help -> About STOMS modal.
        menubar.locator('[data-menu="help"]').click()
        menubar.locator('[data-menu-item="help.about"]').click()
        dialog = page.locator(".desktop-about-dialog")
        assert dialog.is_visible()
        dialog_text = dialog.inner_text()
        assert "About STOMS" in dialog_text
        assert "Lite" in dialog_text
        assert "http://127.0.0.1:" in dialog_text

        # Dismiss via Escape.
        page.keyboard.press("Escape")
        assert page.locator(".desktop-about-dialog").count() == 0
    finally:
        context.close()


def test_desktop_native_save_file_used_for_all_exports(
    browser: Any, desktop_site: dict[str, Any]
) -> None:
    """In `stoms app`, PNG/SVG/HTML/POV-Ray/structure exports invoke `window.pywebview.api.save_file`."""
    context, page = _open_page(browser, desktop_site["url"])
    try:
        page.evaluate(
            """() => {
              window.__savedExports = [];
              window.pywebview = {
                api: {
                  save_file: async (filename, dataBase64) => {
                    window.__savedExports.push({
                      filename,
                      bytes: atob(dataBase64).length,
                    });
                    return { ok: true, path: `/mock/${filename}` };
                  },
                },
              };
            }"""
        )

        # Open Save tab and trigger structure, SVG, PNG, POV-Ray, and HTML exports.
        # Switch to Advanced profile so Save HTML is visible alongside Simple controls.
        page.locator('.profile-switch label:has-text("Advanced")').click()
        page.locator("#tab-save").click()

        page.locator('[data-control="save.structure"]').click()
        page.wait_for_function("() => window.__savedExports.length >= 1")

        page.locator('[data-control="save.svg"]').click()
        page.wait_for_function("() => window.__savedExports.length >= 2")

        page.locator('[data-control="save.png"]').click()
        page.wait_for_function("() => window.__savedExports.length >= 3")

        page.locator('[data-control="save.povray"]').click()
        page.wait_for_function("() => window.__savedExports.length >= 4")

        page.locator('[data-control="save.html"]').click()
        page.wait_for_function("() => window.__savedExports.length >= 5")

        saved = page.evaluate("() => window.__savedExports")
        filenames = [entry["filename"] for entry in saved]
        assert any(name.endswith(".extxyz") for name in filenames), filenames
        assert any(name.endswith(".svg") for name in filenames), filenames
        assert any(name.endswith(".png") for name in filenames), filenames
        assert any(name.endswith(".zip") for name in filenames), filenames
        assert any(name.endswith(".html") for name in filenames), filenames
        assert all(entry["bytes"] > 0 for entry in saved), saved
    finally:
        context.close()
