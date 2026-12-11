# Changelog

All notable changes to STOMS are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and from `1.0.0` onward this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.2] - 2026-12-11

### Fixed

- **Standalone desktop app (`stoms app`):** Fixed `Cmd+Q` / `File → Quit`
  hangs on macOS and Linux by routing macOS `terminate:` through
  `window.destroy()`, waking AppKit's `NSApplication.run()` loop with an
  application-defined event, and bypassing CPython's `_Py_Finalize`
  thread-join deadlock when `pywebview` leaves non-daemon callback threads
  behind after shutdown.

## [1.0.1] - 2026-12-11

### Fixed

- **Standalone desktop app (`stoms app`):** Offloaded local HTTP server
  shutdown from the GUI window-close callback onto a bounded daemon thread,
  fixing a `Cmd+Q` freeze (rainbow beachball) on macOS and preventing
  blocking shutdowns on Windows and Linux.

## [1.0.0] - 2026-12-11

### Added

- **Standalone desktop app (`stoms app`, `stoms[desktop]`):** Zero-CLI native
  desktop wrapper (`pywebview` + PyInstaller) hosting a local `127.0.0.1:0`
  STOMS server, with live in-app menu bar, native save dialog, sidebar toggle
  (`Ctrl+B`), OS "Open With" file support, Full and Lite variants (with
  per-user embedded-`uv` plugin activation), and cross-platform GitHub Actions
  release builds (Windows `.zip`/`.exe`, macOS `.dmg` arm64/x64, Linux
  `.AppImage`).
- **Interactive structure builder (`Build` tab / `btoms`):** Safe copy-editing
  workflow (original files untouched, evaluations stripped) with delete,
  numeric and axis-locked 3D drag (including end-on fallback and rail guide),
  live neighbour-distance and steric-clash guides, periodic-table species
  picker, add atom with click-to-place ghost preview, duplicate, lasso
  selection, undo/redo, geometry-only export, and save-copy-to-session.
- **Molecular orbital & volumetric visualization (`stoms[orbitals]`):** Signed
  isosurfaces from Molden (`.molden`, `.molden.input`), Gaussian `.cube`, and
  ORCA `.gbw` (via `orca_2mkl`) files in both the web viewer and Jupyter
  (`stoms.viewer.view_orbitals`), with frontier/all MO browsing, UHF α/β spin
  filter, multi-orbital overlays, occupied/virtual colour conventions, legend,
  configurable isovalue/opacity/grid resolution, and SVG/PNG/GIF export.
- **SMILES & reaction SMILES 3D visualization (`stoms[smiles]`):** Generate 3D
  structures from SMILES strings ("From SMILES…" modal with advanced RDKit
  options) or `.smi`/`.smiles` files, including multi-fragment and atom-mapped
  reaction SMILES with side-by-side Compare integration.
- **Upgraded side-by-side Compare:** Per-panel overrides (measurements, labels,
  colouring, slice), optional camera unlock, auto-detected index vs.
  nearest-neighbour (MIC) atom matching with manual override, displacement
  heatmaps, added/removed/substituted accents, dimmed unchanged atoms, compact
  delta summary, and scaled displacement arrows.
- **Viewer & workflow upgrades:**
  - Empty-start web viewer (`stoms web` / `stoms --open`) with drag-and-drop
    landing screen.
  - 3D reference grid (foreground, configurable line thickness) and atom
    trajectory trails.
  - Symmetry-equivalent planes (full structure or selection/slice) for Miller
    and atom-defined planes.
  - Self-contained `atomic-povray` `.zip` bundle export in the Save tab.
  - Fractional cell vector display and optional arrow for distance
    measurements.
  - Interactive frame-range picker dialog when a trajectory exceeds
    `MAX_FRAMES`.
  - Viewer theme toggle, HKL/orientation controls, undo, collapsible sections
    with active-tab Collapse All, file removal, and notebook ring analysis.

### Changed

- Default `flatBonds` to `true` for better interactive rendering performance.
- Prefer explicit file suffixes over filename-prefix format heuristics and
  show clearer, human-readable errors for unsupported or misidentified
  structure files.
- Surface displacement arrows and arrow scale slider in the Simple GUI profile.

### Removed

- **Breaking (pre-1.0 cleanup):** Removed the unused `MethodSpec.model_id`
  field (use `method_identifier` and `parameters`) and the unused
  `report_equivalent_content` keyword argument on
  `AtomsLedger.add_structure()`.

### Fixed

- Safari clicks on favorite star buttons inside labels.
- Side-by-side Compare displacement arrow directions and scale slider updates.
- Notebook browser test snapshot race in `Link.receive()`.
- Python viewer settings compatibility with the ledger viewer's `"value"` atom
  label mode.

## [0.12.0] - 2026-11-26

- **★ Favorites & shareable profiles:** Pin frequently used controls into a
  dedicated Favorites tab (web) / `★` panel (Jupyter), with cross-tab Customize
  mode, JSON profile export/import, Python `favorites=[...]` API, and
  `~/.config/stoms/viewer.json` persistence.
- **Deterministic trajectory GIF export:** Client-side pure-JS GIF encoder in
  web and notebook viewers with range/stride, FPS, resolution, ping-pong
  looping, and frame-number overlay.
- Wider, drag-resizable web settings sidebar.

## [0.11.0] - 2026-11-17

- Simple / Advanced GUI profiles, auto-reveal of active advanced settings, and
  control search (`/`).
- VESTA-inspired viewer features: displacement arrows, coordination polyhedron
  analysis, spglib symmetry info & Wyckoff sites (`stoms[symmetry]`), bond
  search & per-acceptor H-bonds, drawing styles & radius types, 3×3
  transformation matrix, planes through atoms, single-cell-only mode, wave
  vector & group velocity arrows, and atom-position measurements.
