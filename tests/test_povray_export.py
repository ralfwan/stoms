"""POV-Ray (atomic-povray) .zip bundle export: unit and browser tests."""

from __future__ import annotations

import ast
import base64
import io
import json
import os
import shutil
import subprocess
import threading
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from ase import Atoms
from ase.build import bulk
from ase.io import read as ase_read

from stoms.viewer import view
from stoms.viewer.document import SCRIPTS
from stoms.web import AccessOptions, create_server
from stoms.web.server import STATIC_FILES

ROOT = Path(__file__).parents[1]
POVRAY_JS = ROOT / "src" / "stoms" / "web" / "static" / "povray.js"
VIEWER_JS = ROOT / "src" / "stoms" / "web" / "static" / "viewer.js"
INDEX_HTML = ROOT / "src" / "stoms" / "web" / "static" / "index.html"
CONTROLS_JSON = ROOT / "src" / "stoms" / "viewer" / "controls.json"


_NODE_RUNNER = """
const vm = require("vm"), fs = require("fs");
const context = vm.createContext({
  localStorage: { getItem: () => null, setItem() {} },
  console,
  Buffer,
  TextEncoder,
  Uint8Array,
  Uint32Array,
  DataView,
  Date,
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), context);
const result = vm.runInContext(process.argv[3], context);
process.stdout.write(JSON.stringify(result));
"""


def _run_node(expression: str) -> Any:
    if shutil.which("node") is None:
        pytest.skip("needs node")
    completed = subprocess.run(
        [
            "node",
            "-e",
            _NODE_RUNNER,
            str(POVRAY_JS),
            str(VIEWER_JS),
            expression,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(completed.stdout)


def _launch_chromium(playwright: Any) -> Any:
    args = os.environ.get("STOMS_TEST_CHROMIUM_ARGS", "").split()
    return playwright.chromium.launch(args=args)


def _extract_assignments(source: str) -> dict[str, ast.expr]:
    tree = ast.parse(source)
    return {
        node.targets[0].id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
    }


# ------------------------------------------------------------ packaging checks


def test_povray_js_is_packaged_for_web_and_notebook() -> None:
    assert "povray.js" in STATIC_FILES
    assert "povray.js" in SCRIPTS
    assert SCRIPTS.index("povray.js") < SCRIPTS.index("viewer.js")
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert '<script src="povray.js"></script>' in html
    assert html.index("povray.js") < html.index("viewer.js")


def test_controls_json_includes_save_povray() -> None:
    controls = json.loads(CONTROLS_JSON.read_text(encoding="utf-8"))
    assert "save.povray" in controls["ids"]


# --------------------------------------------------------------- ZIP + script


def test_create_zip_archive_valid_crc_and_utf8() -> None:
    b64 = _run_node(
        """
        (() => {
          const bytes = createZipArchive([
            { name: "hello.txt", data: "Hello STOMS — Ångström!\\n" },
            { name: "sub/data.json", data: JSON.stringify({ ok: true }) },
          ]);
          return Buffer.from(bytes).toString("base64");
        })()
        """
    )
    raw = base64.b64decode(b64)
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        assert zf.testzip() is None
        assert zf.namelist() == ["hello.txt", "sub/data.json"]
        assert (
            zf.read("hello.txt").decode("utf-8") == "Hello STOMS — Ångström!\n"
        )
        assert json.loads(zf.read("sub/data.json").decode("utf-8")) == {
            "ok": True
        }


def test_povray_bundle_camera_colours_radii_bonds_polyhedra_and_planes() -> (
    None
):
    b64 = _run_node(
        """
        (() => {
          const structure = {
            id: "fe2o3-1",
            formula: "FeO4",
            symbols: ["Fe", "O", "O", "O", "O", "H"],
            positions: [
              [0, 0, 0],
              [1.9, 0, 0],
              [-1.9, 0, 0],
              [0, 1.9, 0],
              [0, -1.9, 0],
              [5.0, 5.0, 5.0],
            ],
            cell: [[10, 0, 0], [0, 10, 0], [0, 0, 10]],
            pbc: [true, true, true],
          };
          // Simulate repeat=2x1x1 + hidden element H + per-element overrides +
          // per-atom colour/radius override + polyhedra + plane + cell edges.
          const scene = {
            structure,
            style: "ball-and-stick",
            centre: [1.0, 2.0, 3.0],
            bondRadius: 0.11,
            appearance: { polyAlpha: 0.5, polyEdges: true, planeAlpha: 0.25, cellColour: "#223344" },
            atoms: [
              { index: 0, image: [0, 0, 0], position: [0, 0, 0], radius: 0.62, colour: "#c85a17" },
              { index: 1, image: [0, 0, 0], position: [1.9, 0, 0], radius: 0.34, colour: "#ff1122" },
              { index: 2, image: [0, 0, 0], position: [-1.9, 0, 0], radius: 0.34, colour: "#ff1122" },
              { index: 3, image: [0, 0, 0], position: [0, 1.9, 0], radius: 0.34, colour: "#ff1122" },
              { index: 4, image: [0, 0, 0], position: [0, -1.9, 0], radius: 0.45, colour: "#00aa88" },
              { index: 0, image: [1, 0, 0], position: [10, 0, 0], radius: 0.62, colour: "#c85a17", hiddenCentre: true },
            ],
            polyhedra: [{ colour: "#c85a17", faces: [] }],
            planes: [
              {
                colour: "#3366cc",
                polygon: [[0, 0, 0], [5, 0, 0], [5, 5, 0], [0, 5, 0]],
              },
            ],
            cellEdges: [[[0, 0, 0], [10, 0, 0]], [[0, 0, 0], [0, 10, 0]]],
            hbonds: [],
            arrows: [],
            rings: [],
          };
          // 90 deg rotation around Z: R[0]=(0,1,0), R[1]=(-1,0,0), R[2]=(0,0,1)
          const view = {
            R: [[0, 1, 0], [-1, 0, 0], [0, 0, 1]],
            scale: 40,
            pan: [20, -40],
          };
          const prefs = {
            style: "ball-and-stick",
            bonds: true,
            polyhedra: true,
            polyCenters: ["Fe"],
            cutoffs: { "Fe-O": 2.3, "O-O": 0.0 },
            bondMinimums: { "Fe-O": 0.5 },
            exportFrame: {},
          };
          const bundle = buildPovrayBundle(
            { scene },
            {
              view,
              prefs,
              viewport: { width: 800, height: 600 },
              background: { fill: "#fafafa", transparent: false },
              stem: "FeO4-test",
            },
          );
          return {
            filename: bundle.filename,
            b64: Buffer.from(bundle.bytes).toString("base64"),
          };
        })()
        """
    )

    assert b64["filename"] == "FeO4-test-povray.zip"
    raw = base64.b64decode(b64["b64"])
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        assert zf.testzip() is None
        assert set(zf.namelist()) == {
            "structure.extxyz",
            "render.py",
            "README.md",
        }
        extxyz_text = zf.read("structure.extxyz").decode("utf-8")
        script_text = zf.read("render.py").decode("utf-8")
        readme_text = zf.read("README.md").decode("utf-8")

    # 1. Structure readable by ASE and matches repeat/hidden state (6 atoms, no H).
    atoms = ase_read(io.StringIO(extxyz_text), format="extxyz")
    assert len(atoms) == 6
    assert atoms.get_chemical_symbols() == ["Fe", "O", "O", "O", "O", "Fe"]
    assert not any(atoms.pbc)
    np.testing.assert_allclose(atoms.positions[5], [10.0, 0.0, 0.0])

    # 2. Valid Python syntax in render.py.
    assigns = _extract_assignments(script_text)

    # 3. Camera math verification against atomic-povray convention:
    #    R[0]=(0,1,0), R[1]=(-1,0,0), R[2]=(0,0,1), s=40, pan=[20, -40], centre=[1,2,3]
    #    dx = -20/40 = -0.5 along R[0]=(0,1,0) -> (0, -0.5, 0)
    #    dy = -40/40 = -1.0 along R[1]=(-1,0,0) -> (1.0, 0, 0)
    #    target = (1+1, 2-0.5, 3) = (2.0, 1.5, 3.0)
    direction = np.array(
        ast.literal_eval(assigns["CAMERA_DIRECTION"]), dtype=float
    )
    target = np.array(ast.literal_eval(assigns["CAMERA_TARGET"]), dtype=float)
    up = np.array(ast.literal_eval(assigns["CAMERA_UP"]), dtype=float)
    width = float(ast.literal_eval(assigns["CAMERA_WIDTH"]))

    view_dir = direction / np.linalg.norm(direction)
    right = np.cross(view_dir, up)
    np.testing.assert_allclose(view_dir, [0.0, 0.0, -1.0], atol=1e-6)
    np.testing.assert_allclose(up, [-1.0, 0.0, 0.0], atol=1e-6)
    np.testing.assert_allclose(right, [0.0, 1.0, 0.0], atol=1e-6)  # == +R[0]
    np.testing.assert_allclose(target, [2.0, 1.5, 3.0], atol=1e-6)
    assert width == pytest.approx(800.0 / 40.0)
    assert ast.literal_eval(assigns["RENDER_WIDTH"]) == 1600
    assert ast.literal_eval(assigns["RENDER_HEIGHT"]) == 1200

    # 4. Element colours, radii, and per-atom overrides.
    assert 'Color.from_hex("#c85a17")' in script_text
    assert 'Color.from_hex("#ff1122")' in script_text
    assert "radius=0.62" in script_text
    assert "radius=0.34" in script_text
    # Atom 4 has custom colour + radius; atom 5 is a hidden polyhedron centre.
    assert (
        '4: AtomStyleOverride(color=Color.from_hex("#00aa88"), radius=0.45)'
        in script_text
    )
    assert "5: AtomStyleOverride(visible=False)" in script_text

    # 5. Bonds, polyhedra, planes, and cell edges.
    assert (
        'BondRule("Fe", "O", 0.5, 2.3, extension_mode="none")' in script_text
    )
    assert 'BondRule("O", "O"' not in script_text  # cutoff 0.0 excluded
    assert "BondStyle(radius=0.11, split_by_atom_color=True)" in script_text
    assert 'CoordinationPolyhedronRule(center_element="Fe"' in script_text
    assert "draw_polyhedra=True" in script_text
    assert (
        "PolyhedronStyle(alpha=0.5, edges=PolyhedronEdgeStyle(visible=True))"
        in script_text
    )
    assert "TriangleMeshPrimitive(" in script_text
    assert "two_sided_lighting=True" in script_text
    assert '("#3366cc", 0.25,' in script_text
    assert "CylinderPrimitive(" in script_text
    assert 'BACKGROUND_HEX = "#fafafa"' in script_text

    # 6. README documents usage and carried-over features.
    assert "atomic-povray" in readme_text
    assert "python render.py" in readme_text
    assert "6 visible atoms" in readme_text


# ----------------------------------------------------------- browser downloads


def test_notebook_viewer_exports_povray_bundle(tmp_path: Path) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    atoms = bulk("Cu", "fcc", a=3.6, cubic=True)
    html_path = view(atoms, profile="simple").save(tmp_path / "cu.html")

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
        page.wait_for_function(
            "() => document.querySelector('canvas')?.width > 0"
        )

        page.locator('[data-control="embed.settings-toggle"]').click()
        with page.expect_download() as dl_info:
            page.locator('[data-control="save.povray"]').click()
        dl = dl_info.value
        out_path = tmp_path / dl.suggested_filename
        dl.save_as(out_path)
        context.close()
        browser.close()

    assert out_path.name.endswith("-povray.zip")
    with zipfile.ZipFile(out_path) as zf:
        assert zf.testzip() is None
        assert set(zf.namelist()) == {
            "structure.extxyz",
            "render.py",
            "README.md",
        }
        exported = ase_read(
            io.StringIO(zf.read("structure.extxyz").decode("utf-8")),
            format="extxyz",
        )
        assert len(exported) == len(atoms)
        ast.parse(zf.read("render.py").decode("utf-8"))


def test_web_viewer_exports_povray_bundle_with_repeat_and_hidden(
    tmp_path: Path,
) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    from stoms.atomsledger import AtomsLedger, Provenance, StructureSourceSpec

    atoms = Atoms(
        symbols=["Fe", "O", "H"],
        positions=[[0.0, 0.0, 0.0], [1.9, 0.0, 0.0], [0.0, 0.0, 3.0]],
        cell=[6.0, 6.0, 6.0],
        pbc=True,
    )
    ledger = AtomsLedger(tmp_path / "sample.ledger")
    sid = ledger.add_structure(
        atoms,
        StructureSourceSpec(kind="generated", name="povray-test"),
        Provenance(created_by="t", purpose="povray"),
    )
    token = "povray-test-token-0123456789abcdef"
    server = create_server(
        ledger,
        "sample.ledger",
        host="127.0.0.1",
        port=0,
        access=AccessOptions(token=token),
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
                viewport={"width": 1100, "height": 760}, accept_downloads=True
            )
            page = context.new_page()
            page.goto(f"{base_url}/?token={token}#/structures/{sid}")
            page.wait_for_function(
                "() => document.querySelector('canvas')?.width > 0"
            )

            # Hide H via the element bar, then open Save tab and export POV-Ray bundle.
            page.locator(".element-chip", has_text="H").click()
            page.locator("#tab-save").click()
            with page.expect_download() as dl_info:
                page.locator('[data-control="save.povray"]').click()
            dl = dl_info.value
            out_path = tmp_path / dl.suggested_filename
            dl.save_as(out_path)
            context.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert out_path.name.endswith("-povray.zip")
    with zipfile.ZipFile(out_path) as zf:
        assert zf.testzip() is None
        assert set(zf.namelist()) == {
            "structure.extxyz",
            "render.py",
            "README.md",
        }
        exported = ase_read(
            io.StringIO(zf.read("structure.extxyz").decode("utf-8")),
            format="extxyz",
        )
        # H was hidden, leaving only Fe and O.
        assert exported.get_chemical_symbols() == ["Fe", "O"]
        script = zf.read("render.py").decode("utf-8")
        ast.parse(script)
        assert '"Fe": AtomStyle(' in script
        assert '"O": AtomStyle(' in script
        assert '"H": AtomStyle(' not in script
