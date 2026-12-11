# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for STOMS standalone desktop builds.

Build variants are controlled via ``STOMS_DESKTOP_VARIANT``:

- ``lite`` (default): core (``ase``, ``numpy``) + ``symmetry`` (``spglib``)
  + ``pywebview`` + embedded ``uv`` binary for on-demand activation of
  ``orbitals``, ``phonopy``, and ``smiles``.
- ``full``: additionally bundles ``orbitals`` (``scikit-image``),
  ``phonopy`` (``phonopy``, ``pyyaml``, ``seekpath``), and ``smiles``
  (``rdkit``) for 100% offline use.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (  # type: ignore[import-not-found]
    collect_all,
    collect_data_files,
    collect_submodules,
    copy_metadata,
)

REPO_ROOT = Path(SPECPATH).resolve().parents[1]  # noqa: F821
VARIANT = os.environ.get("STOMS_DESKTOP_VARIANT", "lite").strip().lower()
if VARIANT not in ("lite", "full"):
    raise ValueError(
        f"STOMS_DESKTOP_VARIANT must be 'lite' or 'full', got {VARIANT!r}"
    )

APP_NAME = "STOMS" if sys.platform == "darwin" else "stoms"
BLOCK_CIPHER = None

# Write build-variant marker and third-party license notices bundled into _MEIPASS.
BUILD_META_DIR = Path(workpath) / "stoms_meta"  # noqa: F821
BUILD_META_DIR.mkdir(parents=True, exist_ok=True)
VARIANT_MARKER = BUILD_META_DIR / "_stoms_variant.txt"
VARIANT_MARKER.write_text(f"{VARIANT}\n", encoding="utf-8")

sys.path.insert(0, str(REPO_ROOT / "packaging" / "desktop"))
from generate_third_party_licenses import (  # noqa: E402
    generate_text as _generate_third_party_licenses,
)

THIRD_PARTY_LICENSES = BUILD_META_DIR / "THIRD_PARTY_LICENSES.txt"
THIRD_PARTY_LICENSES.write_text(
    _generate_third_party_licenses(VARIANT), encoding="utf-8"
)

datas: list[tuple[str, str]] = [
    (str(VARIANT_MARKER), "."),
    (str(REPO_ROOT / "LICENSE"), "."),
    (str(REPO_ROOT / "packaging" / "desktop" / "licenses" / "LGPL-2.1.txt"), "."),
    (str(THIRD_PARTY_LICENSES), "."),
    (str(REPO_ROOT / "src" / "stoms" / "web" / "static"), "stoms/web/static"),
    (
        str(REPO_ROOT / "src" / "stoms" / "viewer" / "controls.json"),
        "stoms/viewer",
    ),
    *copy_metadata("stoms"),
]
binaries: list[tuple[str, str]] = []
hiddenimports: list[str] = [
    "stoms.desktop.app",
    "stoms.desktop.plugins",
    "stoms.web.server",
    "stoms.web.extxyz",
    "stoms.web.orbitals",
    "stoms.web.phonons",
    "stoms.web.smiles",
    "stoms.web.v_sim",
    "stoms.analysis.symmetry",
    "stoms.analysis.rings",
]

# Core packages always bundled in both Lite and Full variants.
for pkg in ("ase", "spglib", "webview"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas.extend(pkg_datas)
    binaries.extend(pkg_binaries)
    hiddenimports.extend(pkg_hidden)

# On Linux, pywebview requires either PyGObject (GTK/WebKitGTK) or Qt
# (qtpy + PyQt6/PySide6) in the build environment. Fail fast if missing so we
# never silently produce an unlaunchable bundle.
if sys.platform.startswith("linux"):
    import importlib.util

    _has_gi = importlib.util.find_spec("gi") is not None
    _has_qtpy = importlib.util.find_spec("qtpy") is not None
    if not (_has_gi or _has_qtpy):
        raise SystemExit(
            "Linux desktop builds require a pywebview GUI backend in the build "
            "environment. Install either PyGObject (recommended, lighter; "
            "requires system gir1.2-gtk-3.0 and gir1.2-webkit2-4.1) or Qt "
            "(qtpy + PyQt6 + PyQt6-WebEngine). See docs/desktop-app.md."
        )
    if _has_gi:
        # Collect all of PyGObject including gi.overrides (e.g. gi.overrides.GLib
        # for GLib.idle_add(fn, *args), Gtk, Gdk, GObject, Gio).
        gi_datas, gi_binaries, gi_hidden = collect_all("gi")
        datas.extend(gi_datas)
        binaries.extend(gi_binaries)
        hiddenimports.extend(gi_hidden)
        hiddenimports.extend(
            ["gi", "gi.overrides.GLib", "gi.repository.Gtk", "gi.repository.WebKit2"]
        )
    if _has_qtpy:
        hiddenimports.append("qtpy")

hiddenimports.extend(collect_submodules("stoms"))

# Lite variant embeds the uv binary for on-demand plugin activation.
if VARIANT == "lite":
    uv_override = os.environ.get("STOMS_UV_BINARY")
    uv_name = "uv.exe" if sys.platform == "win32" else "uv"
    uv_path = uv_override or shutil.which(uv_name) or shutil.which("uv")
    if uv_path and Path(uv_path).is_file():
        binaries.append((str(Path(uv_path).resolve()), "."))

# Full variant bundles orbitals + phonopy + smiles extras for 100% offline use.
if VARIANT == "full":
    for pkg in ("skimage", "phonopy", "yaml", "seekpath", "rdkit"):
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
        if pkg == "rdkit":
            # Exclude RDKit 2D drawing fonts (notably Amadeus.ttf, which has no
            # redistribution grant); STOMS only uses RDKit 3D conformers.
            pkg_datas = [
                item
                for item in pkg_datas
                if "data/fonts" not in str(item[0]).replace("\\", "/").lower()
                and "data/fonts" not in str(item[1]).replace("\\", "/").lower()
            ]
        datas.extend(pkg_datas)
        binaries.extend(pkg_binaries)
        hiddenimports.extend(pkg_hidden)
    datas.extend(collect_data_files("scipy", includes=["**/*.dat"]))

a = Analysis(  # noqa: F821
    [str(REPO_ROOT / "packaging" / "desktop" / "entrypoint.py")],
    pathex=[str(REPO_ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "playwright", "ipykernel", "jupyterlab"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=BLOCK_CIPHER,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=BLOCK_CIPHER)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=(sys.platform == "darwin"),
    target_arch=os.environ.get("STOMS_MACOS_TARGET_ARCH") or None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)

if sys.platform == "darwin":
    STRUCTURE_EXTENSIONS = [
        "xyz",
        "extxyz",
        "cif",
        "traj",
        "vasp",
        "poscar",
        "contcar",
        "pdb",
        "mol",
        "sdf",
        "smi",
        "smiles",
        "molden",
        "input",
        "cube",
        "cub",
        "gbw",
        "yaml",
        "yml",
        "ascii",
        "ledger",
    ]
    app = BUNDLE(  # noqa: F821
        coll,
        name="STOMS.app",
        icon=None,
        bundle_identifier="at.ac.tuwien.theochem.stoms",
        info_plist={
            "CFBundleName": "STOMS",
            "CFBundleDisplayName": "STOMS",
            "CFBundleShortVersionString": os.environ.get(
                "STOMS_VERSION", "1.0.2"
            ),
            "NSHighResolutionCapable": True,
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "Atomistic Structure / Orbital / Phonon File",
                    "CFBundleTypeRole": "Viewer",
                    "LSHandlerRank": "Alternate",
                    "CFBundleTypeExtensions": STRUCTURE_EXTENSIONS,
                }
            ],
        },
    )
