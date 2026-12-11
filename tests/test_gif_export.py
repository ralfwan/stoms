"""Trajectory GIF export: encoder, packaging, and real-browser verification."""

from __future__ import annotations

import base64
import json
import shutil
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from ase.build import fcc111

from stoms.viewer import view
from stoms.viewer.document import SCRIPTS, document, embed_data
from stoms.web.server import STATIC_FILES

ROOT = Path(__file__).parents[1]
GIF_JS = ROOT / "src" / "stoms" / "web" / "static" / "gif.js"
INDEX_HTML = ROOT / "src" / "stoms" / "web" / "static" / "index.html"
CONTROLS_JSON = ROOT / "src" / "stoms" / "viewer" / "controls.json"


# ---------------------------------------------------------------- GIF89a decoder


@dataclass
class DecodedGifFrame:
    width: int
    height: int
    delay_cs: int
    rgb: np.ndarray  # shape (height, width, 3), uint8


@dataclass
class DecodedGif:
    width: int
    height: int
    loop: int | None
    frames: list[DecodedGifFrame]


def _lzw_decode(
    data: bytes, min_code_size: int, expected_pixels: int
) -> bytes:
    clear_code = 1 << min_code_size
    eoi_code = clear_code + 1
    code_size = min_code_size + 1
    next_code = eoi_code + 1
    table: dict[int, bytes] = {i: bytes([i]) for i in range(clear_code)}

    bit_pos = 0
    total_bits = len(data) * 8

    def read_code() -> int | None:
        nonlocal bit_pos
        if bit_pos + code_size > total_bits:
            return None
        val = 0
        for b in range(code_size):
            byte_idx = (bit_pos + b) >> 3
            bit_idx = (bit_pos + b) & 7
            if (data[byte_idx] >> bit_idx) & 1:
                val |= 1 << b
        bit_pos += code_size
        return val

    out = bytearray()
    prev: bytes | None = None
    while True:
        code = read_code()
        if code is None or code == eoi_code:
            break
        if code == clear_code:
            code_size = min_code_size + 1
            next_code = eoi_code + 1
            table = {i: bytes([i]) for i in range(clear_code)}
            prev = None
            continue
        if code in table:
            entry = table[code]
        elif code == next_code and prev is not None:
            entry = prev + prev[:1]
        else:
            raise ValueError(f"Invalid LZW code {code} (next={next_code})")
        out.extend(entry)
        if prev is not None and next_code < 4096:
            table[next_code] = prev + entry[:1]
            next_code += 1
            if next_code == (1 << code_size) and code_size < 12:
                code_size += 1
        prev = entry
        if len(out) >= expected_pixels:
            break
    return bytes(out[:expected_pixels])


def decode_gif(data: bytes) -> DecodedGif:
    """Decode a GIF89a byte stream into dimensions, loop count, and RGB frames."""
    assert data[:6] == b"GIF89a", f"Bad GIF header: {data[:6]!r}"
    width, height, packed, _bg, _aspect = struct.unpack_from("<HHBBB", data, 6)
    pos = 13
    gct: bytes | None = None
    if packed & 0x80:
        gct_size = 3 * (1 << ((packed & 0x07) + 1))
        gct = data[pos : pos + gct_size]
        pos += gct_size

    loop: int | None = None
    delay_cs = 0
    frames: list[DecodedGifFrame] = []

    def read_subblocks(offset: int) -> tuple[bytes, int]:
        chunks = bytearray()
        while True:
            size = data[offset]
            offset += 1
            if size == 0:
                break
            chunks.extend(data[offset : offset + size])
            offset += size
        return bytes(chunks), offset

    while pos < len(data):
        intro = data[pos]
        pos += 1
        if intro == 0x3B:  # trailer
            break
        if intro == 0x21:  # extension
            label = data[pos]
            pos += 1
            if label == 0xF9:  # Graphic Control Extension
                block_size = data[pos]
                assert block_size == 4
                _gce_packed, delay_cs, _trans = struct.unpack_from(
                    "<BHB", data, pos + 1
                )
                pos += 1 + block_size
                assert data[pos] == 0
                pos += 1
            elif label == 0xFF:  # Application Extension
                block_size = data[pos]
                app_id = data[pos + 1 : pos + 1 + block_size]
                pos += 1 + block_size
                payload, pos = read_subblocks(pos)
                if app_id == b"NETSCAPE2.0" and len(payload) >= 3:
                    assert payload[0] == 1
                    loop = struct.unpack_from("<H", payload, 1)[0]
            else:
                _payload, pos = read_subblocks(pos)
        elif intro == 0x2C:  # Image Descriptor
            _left, _top, fw, fh, img_packed = struct.unpack_from(
                "<HHHHB", data, pos
            )
            pos += 9
            if img_packed & 0x80:
                lct_size = 3 * (1 << ((img_packed & 0x07) + 1))
                palette = data[pos : pos + lct_size]
                pos += lct_size
            else:
                assert gct is not None
                palette = gct
            min_code_size = data[pos]
            pos += 1
            compressed, pos = read_subblocks(pos)
            indices = _lzw_decode(compressed, min_code_size, fw * fh)
            assert len(indices) == fw * fh
            pal = np.frombuffer(palette, dtype=np.uint8).reshape(-1, 3)
            idx_arr = np.frombuffer(indices, dtype=np.uint8)
            rgb = pal[idx_arr].reshape(fh, fw, 3)
            frames.append(
                DecodedGifFrame(
                    width=fw, height=fh, delay_cs=delay_cs, rgb=rgb
                )
            )
            delay_cs = 0
        else:
            raise ValueError(f"Unexpected GIF block introducer 0x{intro:02x}")

    return DecodedGif(width=width, height=height, loop=loop, frames=frames)


# ---------------------------------------------------------------- packaging & registry


def test_gif_js_is_packaged_for_web_and_notebook() -> None:
    assert GIF_JS.is_file()
    assert "gif.js" in STATIC_FILES
    assert "gif.js" in SCRIPTS
    assert SCRIPTS.index("gif.js") < SCRIPTS.index("viewer.js")
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert '<script src="gif.js"></script>' in html
    assert html.index('src="gif.js"') < html.index('src="viewer.js"')

    doc = document(embed_data([]))
    assert "function createGifEncoder" in doc
    assert "function gifSequence" in doc


def test_controls_json_includes_gif_controls() -> None:
    reg = json.loads(CONTROLS_JSON.read_text(encoding="utf-8"))
    for cid in (
        "save.gif",
        "save.gif-range",
        "save.gif-fps",
        "save.gif-size",
        "save.gif-ping-pong",
        "save.gif-overlay",
    ):
        assert cid in reg["ids"]


# ---------------------------------------------------------------- encoder unit tests (Node)


def _run_gif_js(expr: str) -> Any:
    if shutil.which("node") is None:
        pytest.skip("needs node")
    runner = (
        'const vm = require("vm"), fs = require("fs");'
        "const ctx = vm.createContext({ console, Uint8Array, Uint32Array, Int32Array, Int16Array, Float32Array, Float64Array, Math, Number, Buffer });"
        'vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);'
        "process.stdout.write(JSON.stringify(vm.runInContext(process.argv[2], ctx)));"
    )
    try:
        res = subprocess.run(
            ["node", "-e", runner, str(GIF_JS), expr],
            capture_output=True,
            text=True,
            check=True,
        )
    except PermissionError as exc:
        pytest.skip(f"node cannot be executed in this sandbox: {exc}")
    return json.loads(res.stdout)


def test_gif_sequence_and_delays_in_js() -> None:
    out = _run_gif_js(
        """({
          basic: gifSequence(5, { start: 0, end: 4, stride: 1, pingPong: false }),
          stride: gifSequence(6, { start: 1, end: 5, stride: 2, pingPong: false }),
          pingPong3: gifSequence(3, { start: 0, end: 2, stride: 1, pingPong: true }),
          pingPong2: gifSequence(2, { start: 0, end: 1, stride: 1, pingPong: true }),
          pingPong1: gifSequence(1, { start: 0, end: 0, stride: 1, pingPong: true }),
          delays10: gifDelaysCs(4, 10),
          delays12: gifDelaysCs(12, 12),
        })"""
    )
    assert out["basic"] == [0, 1, 2, 3, 4]
    assert out["stride"] == [1, 3, 5]
    assert out["pingPong3"] == [0, 1, 2, 1]
    assert out["pingPong2"] == [0, 1]
    assert out["pingPong1"] == [0]
    assert out["delays10"] == [10, 10, 10, 10]
    assert sum(out["delays12"]) == 100


def test_gif_encoder_produces_decodable_gif89a() -> None:
    b64 = _run_gif_js(
        """(() => {
          const w = 12, h = 8;
          const enc = createGifEncoder(w, h, { loop: 0 });
          const fill = (r, g, b) => {
            const a = new Uint8Array(w * h * 4);
            for (let i = 0; i < w * h; i++) {
              a[i * 4] = r; a[i * 4 + 1] = g; a[i * 4 + 2] = b; a[i * 4 + 3] = 255;
            }
            return a;
          };
          enc.addFrame(fill(240, 20, 20), 10);
          enc.addFrame(fill(20, 200, 40), 15);
          enc.addFrame(fill(30, 60, 230), 20);
          return Buffer.from(enc.finish()).toString("base64");
        })()"""
    )
    decoded = decode_gif(base64.b64decode(b64))
    assert (decoded.width, decoded.height) == (12, 8)
    assert decoded.loop == 0
    assert [f.delay_cs for f in decoded.frames] == [10, 15, 20]
    assert np.allclose(decoded.frames[0].rgb[0, 0], [240, 20, 20], atol=8)
    assert np.allclose(decoded.frames[1].rgb[0, 0], [20, 200, 40], atol=8)
    assert np.allclose(decoded.frames[2].rgb[0, 0], [30, 60, 230], atol=8)


# ---------------------------------------------------------------- browser end-to-end tests


def _launch_chromium(playwright: Any) -> Any:
    import os

    args = os.environ.get("STOMS_TEST_CHROMIUM_ARGS", "").split()
    return playwright.chromium.launch(args=args)


def test_notebook_viewer_exports_decodable_gif(tmp_path: Path) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    images = []
    for i in range(3):
        atoms = fcc111("Pt", (2, 2, 3), vacuum=6.0)
        atoms.positions[-1, 0] += 1.2 * i
        images.append(atoms)

    viewer = view(images, profile="advanced")
    html_path = viewer.save(tmp_path / "traj.html")

    with playwright.sync_playwright() as p:
        try:
            browser = _launch_chromium(p)
        except Exception as exc:
            pytest.skip(f"Chromium is not available: {exc}")
        context = browser.new_context(
            viewport={"width": 900, "height": 700}, accept_downloads=True
        )
        page = context.new_page()
        page.goto(html_path.as_uri())
        page.wait_for_function("document.querySelector('canvas')?.width > 0")

        # Open ⚙ settings panel and enable back-and-forth + frame label overlay.
        page.locator('[data-control="embed.settings-toggle"]').click()
        page.locator('[data-control="save.gif-ping-pong"] input').check()
        page.locator('[data-control="save.gif-overlay"] input').check()

        with page.expect_download() as dl_info:
            page.locator('[data-control="save.gif"]').click()
        dl = dl_info.value
        out_path = tmp_path / dl.suggested_filename
        dl.save_as(out_path)
        context.close()
        browser.close()

    decoded = decode_gif(out_path.read_bytes())
    assert decoded.loop == 0
    # 3 frames with ping-pong -> A, B, C, B = 4 frames.
    assert len(decoded.frames) == 4
    assert all(f.delay_cs == 10 for f in decoded.frames)
    assert not np.array_equal(decoded.frames[0].rgb, decoded.frames[2].rgb)


def test_web_viewer_gif_export_selection_slow_and_error(
    tmp_path: Path,
) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    import threading
    import time
    from typing import cast

    from web_access_helpers import TEST_TOKEN

    from stoms.atomsledger import (
        AggregationMemberInput,
        AtomsLedger,
        Provenance,
        StructureSourceSpec,
    )
    from stoms.web import AccessOptions, create_server

    ledger = AtomsLedger(tmp_path / "traj.ledger")
    source = StructureSourceSpec(kind="generated", name="gif-test")
    ids: list[str] = []
    for i in range(4):
        atoms = fcc111("Pt", (2, 2, 3), vacuum=6.0)
        atoms.positions[-1, 0] += 1.2 * i
        sid = cast(
            str,
            ledger.add_structure(
                atoms,
                source,
                Provenance(
                    created_by="t", purpose="gif", tags=(f"frame:{i * 10}",)
                ),
            ),
        )
        ids.append(sid)
    agg = ledger.create_aggregation(
        name="traj",
        members=[AggregationMemberInput(sid) for sid in ids],
    )
    server = create_server(
        ledger,
        "traj.ledger",
        host="127.0.0.1",
        port=0,
        access=AccessOptions(token=TEST_TOKEN),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        with playwright.sync_playwright() as p:
            try:
                browser = _launch_chromium(p)
            except Exception as exc:
                pytest.skip(f"Chromium is not available: {exc}")
            context = browser.new_context(
                viewport={"width": 1100, "height": 800}, accept_downloads=True
            )
            page = context.new_page()
            # Authenticate and select noncontiguous members (0-based ordinals 0, 2, 3).
            page.goto(f"{base_url}/?token={TEST_TOKEN}")
            page.evaluate(
                """([aggId, picks]) => {
                  sessionStorage.setItem(`stoms.picks.${aggId}`, JSON.stringify(picks));
                }""",
                [agg.id, [0, 2, 3]],
            )
            page.goto(
                f"{base_url}/#/structures/{ids[0]}?from={agg.id}&cycle=selected"
            )
            page.wait_for_function(
                "() => (document.querySelector('canvas')?.width ?? 0) > 0"
            )
            page.locator("#tab-save").click()
            page.wait_for_function(
                "() => !document.querySelector('[data-control=\"save.gif\"]')?.disabled"
            )

            # Artificially slow frame retrieval must still export all 3 frames at exact timing.
            def slow_route(route: Any) -> None:
                if f"/api/structures/{ids[2]}" in route.request.url:
                    time.sleep(0.15)
                route.continue_()

            page.route("**/api/structures/**", slow_route)
            with page.expect_download() as dl_info:
                page.locator('[data-control="save.gif"]').click()
            dl = dl_info.value
            gif_path = tmp_path / dl.suggested_filename
            dl.save_as(gif_path)
            page.unroute("**/api/structures/**", slow_route)

            decoded = decode_gif(gif_path.read_bytes())
            assert decoded.loop == 0
            assert len(decoded.frames) == 3
            assert [f.delay_cs for f in decoded.frames] == [10, 10, 10]
            assert not np.array_equal(
                decoded.frames[0].rgb, decoded.frames[2].rgb
            )

            # Frame-load failure must report error, download nothing, and leave viewer usable.
            def fail_route(route: Any) -> None:
                if f"/api/structures/{ids[3]}" in route.request.url:
                    route.fulfill(
                        status=500,
                        content_type="application/json",
                        body='{"error": "boom"}',
                    )
                else:
                    route.continue_()

            # Clear structureCache for ids[3] so the export actually fetches it.
            page.evaluate(
                "(id) => { structureCache.delete(id); }",
                ids[3],
            )
            page.route("**/api/structures/**", fail_route)
            page.locator('[data-control="save.gif"]').click()
            page.wait_for_function(
                "() => (document.querySelector('.gif-export [role=\"status\"]')?.textContent ?? '').includes('GIF export failed')"
            )
            page.unroute("**/api/structures/**", fail_route)

            # Viewer stays usable and a subsequent export succeeds.
            with page.expect_download() as dl2_info:
                page.locator('[data-control="save.gif"]').click()
            dl2 = dl2_info.value
            out2 = tmp_path / f"retry-{dl2.suggested_filename}"
            dl2.save_as(out2)
            assert len(decode_gif(out2.read_bytes()).frames) == 3

            context.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
