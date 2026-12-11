"""Generate THIRD_PARTY_LICENSES.txt for STOMS standalone desktop bundles.

Reads installed package metadata and license/NOTICE files from the active
Python environment (excluding build-only tools like PyInstaller) and writes a
consolidated attribution file for redistribution alongside ``LICENSE`` and
``LGPL-2.1.txt``.

Usage::

    python packaging/desktop/generate_third_party_licenses.py \
        --output build/THIRD_PARTY_LICENSES.txt \
        --variant lite
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import sys
from pathlib import Path

# Build/test tools present in the build venv that are NOT bundled into the app.
EXCLUDED_PACKAGES = frozenset(
    {
        "stoms",
        "pyinstaller",
        "pyinstaller-hooks-contrib",
        "altgraph",
        "macholib",
        "pefile",
        "pywin32-ctypes",
        "pip",
        "setuptools",
        "wheel",
        "hatchling",
        "pytest",
        "pytest-cov",
        "playwright",
        "ruff",
        "mypy",
        "pre-commit",
        "mkdocs",
        "ipykernel",
        "jupyterlab",
    }
)

# Upstream license corrections where PyPI metadata differs from the package's
# actual license file.
LICENSE_OVERRIDES: dict[str, tuple[str, str]] = {
    "proxy-tools": (
        "BSD-3-Clause",
        "Upstream source license is BSD (see https://github.com/jtushman/proxy_tools/blob/master/LICENSE.txt).",
    ),
}

_LICENSE_FILE_PREFIXES = (
    "license",
    "licence",
    "copying",
    "notice",
    "authors",
)

_LGPL_21_PATH = Path(__file__).resolve().parent / "licenses" / "LGPL-2.1.txt"


def _find_license_files(dist: md.Distribution) -> list[tuple[str, str]]:
    """Return ``(relative_name, text)`` pairs for license/notice files."""
    found: list[tuple[str, str]] = []
    files = dist.files or []
    seen: set[str] = set()
    for rel in files:
        rel_posix = str(rel).replace("\\", "/").lower()
        # RDKit's Data/Fonts directory is excluded from bundles in stoms.spec.
        if "rdkit/data/fonts/" in rel_posix:
            continue
        parts = [p.lower() for p in rel.parts]
        name_lower = rel.name.lower()
        if name_lower.endswith(
            (".pyc", ".pyo", ".so", ".dll", ".pyd", ".dylib", ".ttf", ".otf")
        ):
            continue
        is_dist_info_license = any(
            p.endswith(".dist-info") for p in parts
        ) and (
            "licenses" in parts
            or any(
                name_lower.startswith(pfx) for pfx in _LICENSE_FILE_PREFIXES
            )
        )
        is_pkg_license = any(
            name_lower.startswith(pfx)
            for pfx in ("license", "licence", "copying", "notice")
        ) and not name_lower.endswith(".py")
        if not (is_dist_info_license or is_pkg_license):
            continue
        key = str(rel)
        if key in seen:
            continue
        seen.add(key)
        try:
            text = rel.read_text(encoding="utf-8")
        except Exception:
            try:
                text = rel.locate().read_text(
                    encoding="utf-8", errors="replace"
                )
            except Exception:
                continue
        if text and text.strip():
            found.append((str(rel), text.strip()))
    return found


def _short_license(norm: str, meta: md.PackageMetadata) -> str:
    if norm in LICENSE_OVERRIDES:
        return LICENSE_OVERRIDES[norm][0]
    expr = (meta.get("License-Expression") or "").strip()
    if expr:
        return expr
    raw = (meta.get("License") or "").strip()
    if raw and "\n" not in raw and len(raw) <= 100:
        return raw
    classifiers = [
        c.split(" :: ")[-1]
        for c in (meta.get_all("Classifier") or [])
        if c.startswith("License ::")
    ]
    if classifiers:
        return ", ".join(dict.fromkeys(classifiers))
    if raw:
        return raw.splitlines()[0][:100]
    return "See package metadata"


def generate_text(variant: str, *, platform: str | None = None) -> str:
    plat = (platform or sys.platform).lower()
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

    lines: list[str] = [
        "THIRD-PARTY SOFTWARE NOTICES AND LICENSES",
        "=========================================",
        "",
        f"STOMS standalone desktop distribution (variant: {variant}).",
        "STOMS itself is licensed under the Apache License, Version 2.0",
        "(see the accompanying LICENSE file).",
        "",
        "This distribution bundles third-party open-source components.",
        "Their copyright notices, license texts, and source information are",
        "reproduced below and in the accompanying LGPL-2.1.txt file.",
        "",
        "---------------------------------------------------------------------",
        "LGPL-Licensed Components, Source Availability & Relinking",
        "---------------------------------------------------------------------",
        "",
        "This bundle includes components licensed under the GNU Lesser General",
        "Public License (LGPL), including:",
        "  - ASE (Atomic Simulation Environment) — LGPL-2.1-or-later",
        "    Source: https://gitlab.com/ase/ase",
    ]
    if plat.startswith("linux"):
        lines.extend(
            [
                "  - PyGObject (and dynamically linked system GTK/GLib/WebKitGTK)",
                "    — LGPL-2.1-or-later",
                "    Source: https://gitlab.gnome.org/GNOME/pygobject",
                "  - AppImage Type 2 Runtime (MIT) with statically linked libfuse",
                "    (LGPL-2.1) — Source: https://github.com/AppImage/type2-runtime",
            ]
        )
    lines.extend(
        [
            "",
            "The full text of the GNU Lesser General Public License v2.1 is",
            "shipped in the accompanying LGPL-2.1.txt file and appended at the",
            "end of this document. Because STOMS is open source (Apache-2.0) and",
            "packaged with PyInstaller in onedir mode, recipients may run STOMS",
            "with modified versions of any LGPL component by replacing the",
            "corresponding module/shared library in the unpacked directory or by",
            "rebuilding from STOMS source with `packaging/desktop/stoms.spec`",
            "(see https://github.com/ralfwan/stoms).",
            "",
            "---------------------------------------------------------------------",
            "Bundled Runtime, Packaging & Embedded JavaScript Components",
            "---------------------------------------------------------------------",
            "",
            f"CPython {py_ver}",
            "  License: PSF-2.0 (Python Software Foundation License Version 2)",
            "  Copyright (c) 2001-2026 Python Software Foundation.",
            f"  Full license stack: https://docs.python.org/{sys.version_info.major}.{sys.version_info.minor}/license.html",
            "",
            "PyInstaller Bootloader",
            "  License: GPL-2.0-or-later WITH Bootloader-exception",
            "  Note: The PyInstaller bootloader exception explicitly permits",
            "  distributing bundled applications under their own license terms.",
            "  Source: https://github.com/pyinstaller/pyinstaller",
            "",
            "pywebview embedded JavaScript helpers",
            "  pywebview bundles MIT-licensed JavaScript helpers:",
            "  - domJSON (MIT)",
            "  - Native Promise Only (MIT, Kyle Simpson)",
            "  - Symbol-ES6 (MIT)",
            "  Source: https://github.com/r0x0r/pywebview",
            "",
        ]
    )
    if variant == "lite":
        lines.extend(
            [
                "uv (embedded binary for on-demand optional feature installation)",
                "  Copyright (c) Astral Software Inc.",
                "  License: Apache-2.0 OR MIT",
                "  Permission is hereby granted, free of charge, to any person",
                "  obtaining a copy of this software and associated documentation",
                "  files, to deal in the Software under either the Apache License",
                "  Version 2.0 or the MIT License, at your option.",
                "  Source & bundled crate notices:",
                "    https://github.com/astral-sh/uv",
                "    https://github.com/astral-sh/uv/blob/main/docs/reference/policies/license.md",
                "",
            ]
        )
    if plat.startswith("linux"):
        lines.extend(
            [
                "AppImage Type 2 Runtime (appimagetool 1.9.1)",
                "  License: MIT (runtime), with statically linked libfuse (LGPL-2.1)",
                "  Source: https://github.com/AppImage/type2-runtime",
                "",
            ]
        )

    lines.extend(
        [
            "---------------------------------------------------------------------",
            "Bundled Python Packages",
            "---------------------------------------------------------------------",
            "",
        ]
    )

    dists_by_name: dict[str, md.Distribution] = {}
    for dist in md.distributions():
        name = (dist.metadata.get("Name") or "").strip()
        if not name:
            continue
        norm = name.lower().replace("_", "-")
        if norm in EXCLUDED_PACKAGES:
            continue
        dists_by_name.setdefault(norm, dist)

    for norm in sorted(dists_by_name):
        dist = dists_by_name[norm]
        meta = dist.metadata
        name = meta.get("Name") or norm
        version = meta.get("Version") or "unknown"
        lic = _short_license(norm, meta)
        homepage = meta.get("Home-page") or next(
            (
                u.split(",", 1)[1].strip()
                for u in (meta.get_all("Project-URL") or [])
                if "," in u
            ),
            "",
        )
        lines.append(f"=== {name} {version} ===")
        lines.append(f"License: {lic}")
        if homepage:
            lines.append(f"URL: {homepage}")
        if norm in LICENSE_OVERRIDES:
            lines.append(f"Note: {LICENSE_OVERRIDES[norm][1]}")

        lic_files = _find_license_files(dist)
        if lic_files:
            for fname, text in lic_files:
                lines.append(f"--- {fname} ---")
                lines.append(text)
                lines.append("")
        else:
            raw_lic = (meta.get("License") or "").strip()
            if raw_lic and ("\n" in raw_lic or len(raw_lic) > 100):
                lines.append(raw_lic)
                lines.append("")
            else:
                lines.append("")

    if _LGPL_21_PATH.is_file():
        lines.extend(
            [
                "---------------------------------------------------------------------",
                "GNU Lesser General Public License, Version 2.1 (Full Text)",
                "---------------------------------------------------------------------",
                "",
                _LGPL_21_PATH.read_text(encoding="utf-8").strip(),
                "",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate THIRD_PARTY_LICENSES.txt for desktop bundles."
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Destination path for THIRD_PARTY_LICENSES.txt",
    )
    parser.add_argument(
        "--variant",
        choices=("lite", "full"),
        default="lite",
        help="Desktop build variant (default: lite)",
    )
    parser.add_argument(
        "--platform",
        default=None,
        help="Override target platform string (default: sys.platform)",
    )
    args = parser.parse_args(argv)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        generate_text(args.variant, platform=args.platform), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
