"""Playwright browser tests for the interactive frame-range picker dialog.

Verifies:
- Uploading a trajectory exceeding MAX_FRAMES opens the accessible modal dialog
  showing the full CLI hint (`--frames`) and live frame-count preview.
- Selecting an invalid range (> MAX_FRAMES or 0 frames) disables Load frames
  with an inline warning.
- Pressing Escape dismisses the modal cleanly and restores the upload UI.
- Clicking a preset or entering a custom range and clicking Load frames loads
  the chosen subset into the viewer with zero console or page errors.
- The desktop hook `window.STOMS_PROMPT_FRAME_RANGE` calls
  `window.pywebview.api.open_path_with_frames` cleanly.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ase import Atoms
from ase.io import write
from web_access_helpers import TEST_TOKEN

from stoms.web import AccessOptions, extxyz
from stoms.web.server import create_empty_server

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


def _write_trajectory(path: Path, count: int) -> Path:
    frames = [
        Atoms(
            "H2",
            positions=[[0.0, 0.0, 0.0], [0.0, 0.0, 0.74 + 0.05 * i]],
            cell=[6.0, 6.0, 6.0],
            pbc=True,
        )
        for i in range(count)
    ]
    write(path, frames, format="extxyz")
    return path


def test_frame_range_dialog_upload_presets_custom_and_cancel(
    browser: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extxyz, "MAX_FRAMES", 5)
    traj_file = _write_trajectory(tmp_path / "md_run.extxyz", 8)

    server = create_empty_server(
        host="127.0.0.1",
        port=0,
        access=AccessOptions(token=TEST_TOKEN, uploads=True),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    console_errors: list[str] = []
    page_errors: list[str] = []
    context = browser.new_context(viewport={"width": 1280, "height": 840})
    page = context.new_page()
    page.on(
        "console",
        lambda msg: (
            console_errors.append(msg.text) if msg.type == "error" else None
        ),
    )
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    try:
        page.goto(f"{base}/?token={TEST_TOKEN}", wait_until="networkidle")
        page.wait_for_selector("#empty-file-input", state="attached")

        # 1. Upload an 8-frame trajectory (> MAX_FRAMES=5): modal opens.
        page.locator("#empty-file-input").set_input_files(str(traj_file))
        dialog = page.locator('.frame-range-dialog[role="dialog"]')
        dialog.wait_for(state="visible")
        assert dialog.get_attribute("aria-modal") == "true"
        assert "md_run.extxyz" in dialog.locator("h2").inner_text()

        # Full CLI hint is preserved in the modal.
        cli_hint = dialog.locator(".frame-range-cli-hint").inner_text()
        assert "stoms --file md_run.extxyz serve --frames" in cli_hint

        # Default stride selects 4 frames (::2), within limit of 5.
        preview = dialog.locator(".frame-range-preview")
        assert "4 frames" in preview.inner_text()
        assert "::2" in preview.inner_text()
        load_btn = dialog.get_by_role("button", name="Load frames")
        assert not load_btn.is_disabled()

        # 2. Exceeding max_frames (step=1, all 8 frames) disables Load frames.
        dialog.get_by_label("Frame step").fill("1")
        assert load_btn.is_disabled()
        assert "exceeds" in preview.inner_text().lower()

        # Zero frames also disables Load frames.
        dialog.get_by_label("Start frame").fill("6")
        dialog.get_by_label("End frame").fill("3")
        assert load_btn.is_disabled()
        assert "0 frames" in preview.inner_text()

        # 3. Escape closes the modal cleanly and restores the empty-state UI.
        page.keyboard.press("Escape")
        dialog.wait_for(state="detached")
        assert not page.locator("#empty-open-btn").is_disabled()

        # 4. Upload again, click a preset, and load the chosen subset.
        page.locator("#empty-file-input").set_input_files(str(traj_file))
        dialog.wait_for(state="visible")
        dialog.locator('button[data-preset="first"]').click()
        assert "5 frames" in preview.inner_text()
        assert ":5" in preview.inner_text()

        # Narrow to a custom range (0:3) and submit.
        dialog.get_by_label("Start frame").fill("0")
        dialog.get_by_label("End frame").fill("3")
        dialog.get_by_label("Frame step").fill("1")
        assert "3 frames" in preview.inner_text()
        load_btn.click()

        dialog.wait_for(state="detached")
        page.wait_for_function(
            "() => location.hash.startsWith('#/structures/')"
        )
        page.wait_for_selector("canvas.viewer-canvas", state="visible")

        sidebar_text = page.locator("#agg-list").inner_text()
        assert "md_run.extxyz" in sidebar_text
        assert "3 members" in sidebar_text

        # Filter out expected 400 console messages from the initial too_many_frames
        # response; verify no JS/page errors occurred.
        unexpected_console = [
            msg
            for msg in console_errors
            if "400" not in msg and "Failed to load resource" not in msg
        ]
        assert unexpected_console == []
        assert page_errors == []
    finally:
        context.close()
        server.shutdown()
        server.server_close()


def test_frame_range_dialog_desktop_hook(
    browser: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extxyz, "MAX_FRAMES", 5)
    server = create_empty_server(
        host="127.0.0.1",
        port=0,
        access=AccessOptions(token=TEST_TOKEN, uploads=True),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    page_errors: list[str] = []
    context = browser.new_context(viewport={"width": 1280, "height": 840})
    page = context.new_page()
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    try:
        page.goto(f"{base}/?token={TEST_TOKEN}", wait_until="networkidle")
        page.evaluate(
            """() => {
                window.__desktopCalls = [];
                window.pywebview = {
                    api: {
                        open_path_with_frames: async (path, frames) => {
                            window.__desktopCalls.push({ path, frames });
                            return { ok: true, added: [] };
                        },
                    },
                };
                window.STOMS_PROMPT_FRAME_RANGE({
                    filename: "big.traj",
                    total_frames: 20,
                    max_frames: 5,
                    suggested_step: 4,
                    error: "big.traj has 20 frames, more than 5 at once; choose some with `stoms --file big.traj serve --frames ::4`",
                    path: "/tmp/big.traj",
                });
            }"""
        )
        dialog = page.locator('.frame-range-dialog[role="dialog"]')
        dialog.wait_for(state="visible")
        assert "big.traj" in dialog.locator("h2").inner_text()
        dialog.locator('button[data-preset="last"]').click()
        dialog.get_by_role("button", name="Load frames").click()
        dialog.wait_for(state="detached")

        calls = page.evaluate("() => window.__desktopCalls")
        assert calls == [{"path": "/tmp/big.traj", "frames": "-5:"}]
        assert page_errors == []
    finally:
        context.close()
        server.shutdown()
        server.server_close()
