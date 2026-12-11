"""Molecular orbital and volumetric scalar-field visualization (.molden, .cube)."""

from __future__ import annotations

import base64
import json
import math
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

import numpy as np
import pytest

from stoms.atomsledger import AtomsLedger
from stoms.web.orbitals import (
    BOHR_TO_ANG,
    OrbitalInputError,
    OrbitalModel,
    is_orbital_file,
    load_orbitals,
)
from stoms.web.server import create_server

ORCA_FIXTURE = (
    Path(__file__).parent / "data" / "orbitals" / "ts_NEB_TS.molden.input.gz"
)


def _synthetic_pz_molden() -> str:
    """Minimal single-atom Molden file with a pure 2p_z orbital at the origin."""
    return """[Molden Format]
[Title]
 Synthetic 2pz orbital
[Atoms] AU
C  1  6   0.000000   0.000000   0.000000
[GTO]
  1 0
p   1 1.0
     0.5000000000   1.0000000000

[MO]
 Sym= 1a
 Ene= -0.500000
 Spin= Alpha
 Occup= 2.000000
  1  0.000000
  2  0.000000
  3  1.000000
 Sym= 2a
 Ene= 0.100000
 Spin= Alpha
 Occup= 0.000000
  1  1.000000
  2  0.000000
  3  0.000000
"""


def _synthetic_cube(
    *,
    signed: bool = True,
    multi: bool = False,
    non_orthogonal: bool = False,
) -> str:
    """Small Gaussian .cube file with an analytic z*exp(-r^2) or exp(-r^2) field."""
    n = 15
    step = 0.5  # Bohr
    origin = -0.5 * (n - 1) * step
    axes = (
        [[step, 0.0, 0.0], [0.1, step, 0.0], [0.0, 0.0, step]]
        if non_orthogonal
        else [[step, 0.0, 0.0], [0.0, step, 0.0], [0.0, 0.0, step]]
    )
    natoms = -1 if multi else 1
    lines = [
        "Synthetic cube",
        "Analytic test field",
        f"{natoms:5d} {origin:12.6f} {origin:12.6f} {origin:12.6f}",
        f"{n:5d} {axes[0][0]:12.6f} {axes[0][1]:12.6f} {axes[0][2]:12.6f}",
        f"{n:5d} {axes[1][0]:12.6f} {axes[1][1]:12.6f} {axes[1][2]:12.6f}",
        f"{n:5d} {axes[2][0]:12.6f} {axes[2][1]:12.6f} {axes[2][2]:12.6f}",
        "    6     6.000000     0.000000     0.000000     0.000000",
    ]
    if multi:
        lines.append("    2    10    11")
    vals: list[str] = []
    for ix in range(n):
        for iy in range(n):
            for iz in range(n):
                x = (
                    origin
                    + ix * axes[0][0]
                    + iy * axes[1][0]
                    + iz * axes[2][0]
                )
                y = (
                    origin
                    + ix * axes[0][1]
                    + iy * axes[1][1]
                    + iz * axes[2][1]
                )
                z = (
                    origin
                    + ix * axes[0][2]
                    + iy * axes[1][2]
                    + iz * axes[2][2]
                )
                r2 = x * x + y * y + z * z
                g = math.exp(-0.6 * r2)
                v1 = z * g if signed else g
                if multi:
                    v2 = x * g
                    vals.append(f"{v1:.6e} {v2:.6e}")
                else:
                    vals.append(f"{v1:.6e}")
    lines.append(" ".join(vals))
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ Unit tests


def test_orca_molden_fixture_parse_and_surface() -> None:
    assert is_orbital_file(ORCA_FIXTURE)
    model = OrbitalModel.from_path(ORCA_FIXTURE)
    assert model.source_kind == "molden"
    assert len(model.atoms) == 20
    assert model.atoms.get_chemical_formula() == "C4H11O3S2"
    assert len(model.orbitals) == 459

    meta = model.metadata()
    assert meta["available"] is True
    assert meta["default_index"] == 45
    assert model.orbitals[45].tag == "HOMO"
    assert model.orbitals[46].tag == "LUMO"

    surf_lo = model.surface(45, isovalue=0.03, resolution="coarse")
    assert len(surf_lo["positive"]["faces"]) > 0
    assert len(surf_lo["negative"]["faces"]) > 0
    assert len(surf_lo["positive"]["vertices"]) == len(
        surf_lo["positive"]["normals"]
    )
    # Cached grid at a higher isovalue yields fewer triangles
    surf_hi = model.surface(45, isovalue=0.06, resolution="coarse")
    assert len(surf_hi["positive"]["faces"]) < len(
        surf_lo["positive"]["faces"]
    )


def test_synthetic_pz_molden_lobe_geometry() -> None:
    model = OrbitalModel.from_bytes(
        "pz.molden", _synthetic_pz_molden().encode("utf-8")
    )
    assert model.default_index == 0
    assert model.orbitals[0].tag == "HOMO"
    assert model.orbitals[1].tag == "LUMO"

    surf = model.surface(0, isovalue=0.05, resolution="coarse")
    pos_v = np.array(surf["positive"]["vertices"]).reshape(-1, 3)
    neg_v = np.array(surf["negative"]["vertices"]).reshape(-1, 3)
    assert len(pos_v) > 20
    assert len(neg_v) > 20
    # Positive lobe must lie in z > 0, negative lobe in z < 0
    assert float(pos_v[:, 2].mean()) > 0.2
    assert float(neg_v[:, 2].mean()) < -0.2
    # Outward unit normals
    pos_n = np.array(surf["positive"]["normals"]).reshape(-1, 3)
    norms = np.linalg.norm(pos_n, axis=1)
    assert np.allclose(norms, 1.0, atol=0.02)


def test_cube_signed_unsigned_and_multi_orbital() -> None:
    # Signed single-field cube
    m_signed = OrbitalModel.from_bytes(
        "orb.cube", _synthetic_cube(signed=True).encode("utf-8")
    )
    assert m_signed.source_kind == "cube"
    assert len(m_signed.orbitals) == 1
    assert m_signed.orbitals[0].signed is True
    s = m_signed.surface(0, isovalue=0.1)
    pos_v = np.array(s["positive"]["vertices"]).reshape(-1, 3)
    neg_v = np.array(s["negative"]["vertices"]).reshape(-1, 3)
    assert float(pos_v[:, 2].mean()) > 0.1 * BOHR_TO_ANG
    assert float(neg_v[:, 2].mean()) < -0.1 * BOHR_TO_ANG

    # Non-negative density cube
    m_dens = OrbitalModel.from_bytes(
        "density.cube", _synthetic_cube(signed=False).encode("utf-8")
    )
    assert m_dens.orbitals[0].signed is False
    sd = m_dens.surface(0, isovalue=0.2)
    assert len(sd["positive"]["faces"]) > 0
    assert sd["negative"]["faces"] == []

    # Multi-orbital non-orthogonal cube
    m_multi = OrbitalModel.from_bytes(
        "multi.cube",
        _synthetic_cube(signed=True, multi=True, non_orthogonal=True).encode(
            "utf-8"
        ),
    )
    assert len(m_multi.orbitals) == 2
    assert m_multi.orbitals[0].label == "Orbital 10"
    assert m_multi.orbitals[1].label == "Orbital 11"
    s1 = m_multi.surface(1, isovalue=0.1)
    assert len(s1["positive"]["faces"]) > 0


def test_orbital_input_validation_and_missing_skimage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = OrbitalModel.from_bytes(
        "pz.molden", _synthetic_pz_molden().encode("utf-8")
    )
    with pytest.raises(OrbitalInputError, match="out of range"):
        model.surface(99, isovalue=0.05)
    with pytest.raises(OrbitalInputError, match="positive"):
        model.surface(0, isovalue=-0.01)
    with pytest.raises(OrbitalInputError, match="unknown resolution"):
        model.surface(0, isovalue=0.05, resolution="ultra")

    import builtins

    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("skimage"):
            raise ImportError("no skimage")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    meta = model.metadata()
    assert meta["available"] is False
    assert "stoms[orbitals]" in (meta["install_hint"] or "")
    with pytest.raises(OrbitalInputError, match="stoms\\[orbitals\\]"):
        model.surface(0, isovalue=0.05, resolution="coarse")


def test_unrestricted_molden_alpha_beta_tags() -> None:
    uhf_molden = """[Molden Format]
[Title]
 Synthetic UHF
[Atoms] AU
C  1  6   0.000000   0.000000   0.000000
[GTO]
  1 0
p   1 1.0
     0.5000000000   1.0000000000

[MO]
 Sym= 1a
 Ene= -0.500000
 Spin= Alpha
 Occup= 1.000000
  1  0.0
  2  0.0
  3  1.0
 Sym= 2a
 Ene= 0.100000
 Spin= Alpha
 Occup= 0.000000
  1  1.0
  2  0.0
  3  0.0
 Sym= 1b
 Ene= -0.450000
 Spin= Beta
 Occup= 1.000000
  1  0.0
  2  1.0
  3  0.0
 Sym= 2b
 Ene= 0.150000
 Spin= Beta
 Occup= 0.000000
  1  0.0
  2  0.0
  3  1.0
"""
    model = OrbitalModel.from_bytes("rad.molden", uhf_molden.encode("utf-8"))
    meta = model.metadata()
    assert meta["unrestricted"] is True
    tags = [o.tag for o in model.orbitals]
    assert tags == ["HOMO (α)", "LUMO (α)", "HOMO (β)", "LUMO (β)"]
    assert [o.spin for o in model.orbitals] == [
        "Alpha",
        "Alpha",
        "Beta",
        "Beta",
    ]
    surf_beta = model.surface(2, isovalue=0.05, resolution="coarse")
    assert len(surf_beta["positive"]["faces"]) > 0


def test_gbw_via_orca_2mkl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil
    import subprocess

    gbw_path = tmp_path / "calc.gbw"
    gbw_path.write_bytes(b"fake-gbw-binary")
    assert is_orbital_file(gbw_path)

    # Missing orca_2mkl -> clear hint
    monkeypatch.setattr(shutil, "which", lambda cmd: None)
    with pytest.raises(OrbitalInputError, match="orca_2mkl"):
        OrbitalModel.from_path(gbw_path)

    # Available orca_2mkl -> converts into temp .molden.input and loads cleanly
    monkeypatch.setattr(shutil, "which", lambda cmd: "/fake/bin/orca_2mkl")

    def fake_run(cmd: list[str], cwd: Path, **kwargs: Any) -> Any:
        stem = cmd[1]
        (Path(cwd) / f"{stem}.molden.input").write_text(
            _synthetic_pz_molden(), encoding="utf-8"
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    model = OrbitalModel.from_path(gbw_path)
    assert model.source_kind == "molden"
    assert len(model.orbitals) == 2
    assert (
        len(
            model.surface(0, isovalue=0.05, resolution="coarse")["positive"][
                "faces"
            ]
        )
        > 0
    )


# --------------------------------------------------------------- HTTP API tests


def _make_client(base: str, token: str):
    """Return a helper that logs in with ``token`` and sends JSON requests."""
    from http.cookiejar import CookieJar
    from urllib.request import HTTPCookieProcessor, build_opener

    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    opener.open(f"{base}/?token={token}", timeout=15).read()

    def request_json(
        path: str, *, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        headers: dict[str, str] = {}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = Request(f"{base}{path}", data=data, headers=headers)
        with opener.open(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    return request_json


def test_server_orbitals_api_and_upload(tmp_path: Path) -> None:
    molden_path = tmp_path / "pz.molden.input"
    molden_path.write_text(_synthetic_pz_molden(), encoding="utf-8")
    ledger = AtomsLedger(tmp_path / "view.ledger")
    _, orbitals = load_orbitals(ledger, molden_path)
    [structure_id] = orbitals

    server = create_server(
        ledger, "pz.molden.input", port=0, orbitals=orbitals
    )
    base = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = _make_client(base, server.gate.token)
        struct = client(f"/api/structures/{structure_id}")
        assert struct["has_orbitals"] is True

        meta = client(f"/api/structures/{structure_id}/orbitals")
        assert meta["source_kind"] == "molden"
        assert len(meta["orbitals"]) == 2

        surf = client(
            f"/api/structures/{structure_id}/orbitals/surface"
            "?index=0&isovalue=0.05&resolution=coarse"
        )
        assert len(surf["positive"]["faces"]) > 0
        assert len(surf["negative"]["faces"]) > 0

        # Invalid isovalue -> 400
        with pytest.raises(HTTPError) as exc:
            client(
                f"/api/structures/{structure_id}/orbitals/surface"
                "?index=0&isovalue=-1"
            )
        assert exc.value.code == 400

        # Upload a .cube via "+ Add structures" (POST /api/structures)
        cube_b64 = base64.b64encode(
            _synthetic_cube(signed=True).encode("utf-8")
        ).decode("ascii")
        added = client(
            "/api/structures",
            payload={"name": "uploaded.cube", "data": cube_b64},
        )
        added_id = added["structure_ids"][0]
        added_struct = client(f"/api/structures/{added_id}")
        assert added_struct["has_orbitals"] is True
        added_surf = client(
            f"/api/structures/{added_id}/orbitals/surface?index=0&isovalue=0.1"
        )
        assert len(added_surf["positive"]["faces"]) > 0
    finally:
        server.shutdown()
        server.server_close()


# ------------------------------------------------------------ Notebook viewer


def test_notebook_view_orbitals_live_and_static(tmp_path: Path) -> None:
    from stoms.viewer import StaticView, view_orbitals

    molden_path = tmp_path / "pz.molden"
    molden_path.write_text(_synthetic_pz_molden(), encoding="utf-8")

    # StaticView embeds metadata + initial surface
    static_v = view_orbitals(molden_path, static=True)
    assert isinstance(static_v, StaticView)
    html = static_v.to_html()
    assert "has_orbitals" in html
    assert "structures/frame-0/orbitals" in html

    # Live Viewer widget handles API messages for switching orbitals
    live_v = view_orbitals(molden_path)
    assert live_v.orbitals is not None
    replies: list[dict[str, Any]] = []
    live_v.send = lambda msg, buffers=None: replies.append(msg)  # type: ignore[method-assign]
    live_v._on_message(
        None,
        {
            "type": "api",
            "id": 1,
            "path": "structures/frame-0/orbitals/surface?index=1&isovalue=0.05&resolution=coarse",
        },
        None,
    )
    assert len(replies) == 1
    assert "error" not in replies[0]
    assert replies[0]["data"]["index"] == 1
    assert len(replies[0]["data"]["positive"]["faces"]) > 0


# ----------------------------------------------------------- Browser E2E tests


def test_browser_orbitals_web_and_embed(tmp_path: Path) -> None:
    playwright = pytest.importorskip("playwright.sync_api")

    ledger = AtomsLedger(tmp_path / "view.ledger")
    agg, orbitals = load_orbitals(ledger, ORCA_FIXTURE)
    [structure_id] = orbitals
    server = create_server(
        ledger, ORCA_FIXTURE.name, port=0, orbitals=orbitals
    )
    url = (
        f"http://127.0.0.1:{server.server_port}/?token={server.gate.token}"
        f"#/structures/{structure_id}?from={agg.id}"
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            page.goto(url, wait_until="domcontentloaded")
            # Orbitals tab opens automatically and computes HOMO
            page.wait_for_selector(".orbital-row.selected", timeout=15000)
            page.wait_for_function(
                "() => (document.querySelector('.orbital-status')?.textContent || '').includes('1 orbital shown')",
                timeout=20000,
            )

            # Multi-select: check LUMO checkbox (index 46) to overlay 2 orbitals
            lumo_check = page.locator(
                '.orbital-row[data-orbital-index="46"] input[type="checkbox"]'
            )
            lumo_check.click()
            page.wait_for_function(
                "() => (document.querySelector('.orbital-status')?.textContent || '').includes('2 orbitals shown')",
                timeout=20000,
            )

            # Solo-click MO 45 row body -> back to 1 orbital
            page.locator('.orbital-row[data-orbital-index="45"]').click()
            page.wait_for_function(
                "() => (document.querySelector('.orbital-status')?.textContent || '').includes('1 orbital shown')",
                timeout=10000,
            )

            # Also verify static notebook embed HTML renders cleanly
            from stoms.viewer import view_orbitals

            pz_path = tmp_path / "pz.molden"
            pz_path.write_text(_synthetic_pz_molden(), encoding="utf-8")
            html_path = tmp_path / "embed.html"
            view_orbitals(pz_path, static=True).save(html_path)

            embed_page = browser.new_page(
                viewport={"width": 900, "height": 700}
            )
            embed_page.on("pageerror", lambda e: errors.append(str(e)))
            embed_page.goto(html_path.as_uri(), wait_until="domcontentloaded")
            embed_page.wait_for_selector(
                ".embed-orbitals .orbital-row.selected", timeout=10000
            )
            embed_page.wait_for_function(
                "() => (document.querySelector('.embed-orbitals .orbital-status')?.textContent || '').includes('1 orbital shown')",
                timeout=10000,
            )

            browser.close()
            assert errors == []
    finally:
        server.shutdown()
        server.server_close()
