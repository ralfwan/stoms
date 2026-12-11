[![Documentation](https://img.shields.io/badge/docs-online-blue.svg)](https://ralfwan.github.io/stoms/)

# STOMS

STOMS (Storage Tool Of Minor Significance) has two parts:

- **A structure viewer and builder** for atomistic data: STOMS ledgers, extxyz and other structure files, SMILES and reaction SMILES, vibrational modes and phonons from phonopy, and molecular orbitals from Molden, Cube and ORCA files. It runs as a standalone desktop app (`stoms app`), in your browser on your own computer with nothing to set up but [uv](https://docs.astral.sh/uv/), or inline in Jupyter, where a Python interface (`stoms.viewer`) controls it: every setting is a property, and figures are saved from code.
- **An immutable, provenance-first ledger** (`stoms.atomsledger`): a Python library that stores ASE structures and their numerical evaluations (energies, forces, …) with required provenance, in SQLite or PostgreSQL.

## View structures

Start the viewer with `uvx`, which runs STOMS in its own environment (or download the zero-CLI [Standalone desktop app](https://ralfwan.github.io/stoms/desktop-app/) for Windows, macOS or Linux):

> [!IMPORTANT]
> **Standalone desktop app (unsigned builds):**
> - **Windows:** Prefer the `.exe` installer. If you use the portable `.zip`, right-click it → **Properties → Unblock** *before* extracting (or run `Get-ChildItem <extracted-folder> -Recurse | Unblock-File` in PowerShell), and extract all files before running `stoms.exe` — otherwise Windows blocks `.NET` from loading `Python.Runtime.dll`.
> - **macOS:** After dragging `STOMS.app` to Applications, allow it in **System Settings → Privacy & Security → Open Anyway** (or run `xattr -dr com.apple.quarantine /Applications/STOMS.app`).

```bash
# start empty and drag-and-drop structure files (or launch with `stoms web`)
uvx stoms --open

# a STOMS ledger
uvx stoms --ledger data.ledger serve --open

# an extxyz file (each frame with its energies and forces)
uvx stoms --file frames.extxyz serve --open

# vibrational modes and phonons from phonopy
uvx --from "stoms[phonopy]" stoms --file phonopy_params.yaml serve --open

# molecular orbitals from Molden, Gaussian Cube or ORCA (.gbw via orca_2mkl)
uvx --from "stoms[orbitals]" stoms --file molecule.molden.input serve --open

# 3D structures and reactions from SMILES strings or .smi files
uvx --from "stoms[smiles]" stoms --file molecules.smi serve --open
```

The terminal prints the viewer's address with its access token, for example `http://127.0.0.1:8765/?token=…`, and `--open` opens it in your browser. Where no browser opens (for example under WSL), copy that whole address into a browser window yourself.

- **Ledgers:** aggregations with property histograms and member tables; export as extxyz, VASP POSCAR or CIF.
- **Structures:** rotate, zoom and repeat the cell; bonds and coordination polyhedra; slicing, Miller planes and symmetry-equivalent planes; 3D grid and atom trajectory trails; distances (with fractional cell vectors), angles and dihedrals; atoms coloured by element, height, forces or any per-atom property; ring analysis of networks; step through a series, play them as a movie (with deterministic GIF export), or export publication figures (SVG, PNG, or `atomic-povray` bundles).
- **Side-by-side Compare:** compare two structures with per-panel overrides (measurements, labels, colouring, slice), optional camera unlock, automatic index or nearest-neighbour (MIC) matching, displacement heatmaps, added/removed/substituted highlights, dimmed unchanged atoms, delta summary, and scaled displacement arrows.
- **Interactive structure builder (`Build` tab):** edit a safe in-memory copy (original files untouched, evaluations stripped) — delete, move (numeric or axis-locked 3D drag with live neighbour-distance and steric-clash guides), change species, add with click-to-place ghost preview, duplicate, lasso-select, undo/redo, export geometry, or save the copy back into the session.
- **SMILES & reactions:** generate 3D structures from SMILES strings or `.smi`/`.smiles` files via RDKit (`stoms[smiles]`), including multi-fragment and atom-mapped reaction SMILES with side-by-side Compare integration.
- **Vibrations and phonons:** animate modes from phonopy v_sim files or a phonopy calculation, at any q, with the band structure, DOS and LO-TO splitting; show the wave vector (in the first Brillouin zone) and the mode's group velocity on the axes; record a video.
- **Molecular orbitals:** visualize signed isosurfaces from Molden (`.molden`, `.molden.input`), Gaussian `.cube` and ORCA `.gbw` (via `orca_2mkl`) files; browse frontier or all MOs, filter α/β spin channels for unrestricted calculations, overlay multiple orbitals at once with occupied (blue/red) and virtual (green/yellow) colour conventions, adjust isovalue, opacity and grid resolution, and export as SVG or PNG.
- **Your own files:** drop or add extxyz, POSCAR, CIF, OUTCAR, `.molden.input`, `.cube`, `.smi`, … files in the browser or desktop app to view and compare them next to a ledger.

### In Jupyter

`pip install "stoms[jupyter]"`, then view any ASE `Atoms`, list of them or trajectory inline, with no ledger:

```python
from ase.build import bulk
from stoms.viewer import view

viewer = view(bulk("Si", "diamond", a=5.43))
viewer                        # rotate, set cell, bonds, size, view; ⧉ opens a browser tab
```

The viewer is linked to Python both ways: a change in the viewer shows up in its properties, and setting a property redraws the viewer.

```python
viewer.show_bonds = True      # settings from Python, synced with the viewer
viewer.repeat = (2, 2, 1)
viewer.cell_style = "dashed"  # also cell_width, cell_colour, atom_scale, bond_radius, …
viewer.element_colours = {"Si": "#3a6ea5"}
viewer.add_plane(1, 1, 1)     # Miller planes; also slice, hidden_elements, bond_cutoffs
viewer.colour_by("charges")   # colour by a per-atom property (calculator results, arrays, …)
viewer.set_view("side-a")     # or "top", or along an axis: "a", "-c", "x", …
viewer.frame = -1             # the shown frame of a trajectory
viewer.measurements           # distances, angles and dihedrals measured in the viewer
viewer.save("si.svg")         # in a later cell: the view as vector graphics (or .html)
view([a1, a2, a3], settings=viewer.get_settings())   # the same look for other structures

from stoms.viewer import view_phonons     # with stoms[jupyter,phonopy]
view_phonons("phonopy_params.yaml")       # modes at any q, band structure and DOS, computed by phonopy in the kernel

from stoms.viewer import view_orbitals    # with stoms[jupyter,orbitals]
view_orbitals("molecule.molden.input")    # .molden, .molden.input, .cube or .gbw (via orca_2mkl)
```

See [Viewing ASE structures in Jupyter](https://ralfwan.github.io/stoms/jupyter/).

The viewer never modifies source files or ledgers (edits in the `Build` tab work on an in-memory copy). See [Viewing a ledger](https://ralfwan.github.io/stoms/viewing-a-ledger/) for the full guide, including its Security section.

## Store structures and evaluations

Add STOMS to a project:

```bash
uv add stoms
# or
pip install stoms
```

Optional extras: `stoms[jupyter]` (the notebook viewer, linked to Python), `stoms[vasp]` (a `vasprun.xml` parser), `stoms[postgres]` (the PostgreSQL backend), `stoms[symmetry]` (spglib: space groups, Wyckoff letters and equivalent sites in the viewers), `stoms[orbitals]` (scikit-image: molecular orbital and volumetric isosurfaces from Molden, Cube and ORCA `.gbw` files), `stoms[smiles]` (RDKit: 3D structure and reaction generation from SMILES strings and `.smi`/`.smiles` files), `stoms[desktop]` (pywebview: standalone native desktop window via `stoms app`), and `stoms[phonopy]` (phonopy input for the viewer; needs phonopy 4.7 or newer). If your environment has to stay at phonopy 4.0–4.6, use `stoms[phonopy-legacy]` instead: it also pins `phonors<0.5`, which those phonopy releases need but do not declare.

```python
import numpy as np
from ase import Atoms
from stoms.atomsledger import AtomsLedger, MethodSpec, Provenance, StructureSourceSpec

ledger = AtomsLedger("study.ledger")
structure_id = ledger.add_structure(
    Atoms("H2", positions=[(0, 0, 0), (0, 0, 0.74)]),
    StructureSourceSpec(kind="direct", name="manual-build"),
    Provenance(created_by="researcher", purpose="reference structure"),
)
ledger.add_evaluation(
    structure_id,
    method=MethodSpec(method_identifier="vasp-r2scan", family="DFT", name="VASP-r2SCAN"),
    properties={"energy": -1.0, "forces": np.zeros((2, 3))},
    provenance=Provenance(created_by="researcher", purpose="reference label"),
)
```

Structures and evaluations are immutable records; tags added later are append-only annotations. One structure can carry evaluations from several methods. Queries select training sets with exactly one evaluation per structure, aggregations freeze them in a fixed order, and extxyz exports keep the structure and evaluation IDs. SQLite is the portable archive format; PostgreSQL 16 or newer is an operational backend for shared projects.

## Documentation

- [Overview](https://ralfwan.github.io/stoms/)
- [Standalone desktop app](https://ralfwan.github.io/stoms/desktop-app/)
- [Viewing a ledger](https://ralfwan.github.io/stoms/viewing-a-ledger/)
- [Viewing ASE structures in Jupyter](https://ralfwan.github.io/stoms/jupyter/)
- [Researcher quick start](https://ralfwan.github.io/stoms/researcher-guide/)
- [Getting started](https://ralfwan.github.io/stoms/getting-started/)
- [PostgreSQL operational ledger](https://ralfwan.github.io/stoms/postgres/)
- [Use cases and boundaries](https://ralfwan.github.io/stoms/use-cases/)
- [Public API](https://ralfwan.github.io/stoms/api/)
- [VASP parser](https://ralfwan.github.io/stoms/vasp-parser/)
- [Limitations](https://ralfwan.github.io/stoms/limitations/)

## Coming soon (`1.1+`)

Planned features after `1.0.0`:

- **MCP server (`stoms mcp`):** let AI coding and research agents inspect
  ledgers and structures, run symmetry/polyhedra/ring analyses, drive a live
  viewer session, and export publication figures.
- **VS Code extension:** open structure, trajectory, orbital, and phonon files
  directly inside VS Code (including over Remote-SSH).
- **Interactive trajectory & reaction profile charts:** clickable energy,
  force, and RMSD charts synced to trajectory/NEB/IRC frames.
- **Overlay layers & alignment:** superpose multiple structures in one viewport
  with per-layer opacity/tint and Kabsch/MIC RMSD alignment.
- **`Build` tab v2 & richer volumetric fields:** direct bond/angle/dihedral
  editing, custom fragment libraries, and ESP-mapped / spin-density surfaces.

## Development

To work on STOMS itself:

```bash
uv sync --dev
uv run pytest
```

Optional parts have their own extras and groups:

```bash
uv sync --dev --extra vasp --extra phonopy   # VASP parser, phonopy input
uv sync --group docs                         # documentation
uv run --group docs mkdocs serve
```

The structure viewer's browser tests are skipped unless Playwright and Chromium are installed:

```bash
uv sync --dev --group browser
uv run playwright install chromium
uv run pytest tests/test_viewer_browser.py
```

The PostgreSQL tests read `STOMS_POSTGRES_TEST_DSN`, which must name a disposable database (each test creates and drops its own schema). Start the local PostgreSQL 16 test service with Docker (Engine and the Compose plugin):

```bash
uv sync --dev --extra postgres
docker compose up -d postgres
export STOMS_POSTGRES_TEST_DSN='postgresql://stoms:stoms@localhost:54329/stoms_test'
uv run pytest tests/postgres
```

If that fails with a permission error on the Docker socket, add yourself to the `docker` group (`sudo usermod -aG docker $USER`, then log out and in again), or run `sudo docker compose up -d postgres`. The Compose database keeps its data in memory and uses test-only credentials; stop it with `docker compose down`.

## Acknowledgments

STOMS is designed, directed, and maintained by Ralf Wanzenböck, with
substantial implementation, testing, and documentation assistance from AI
coding agents (primarily Claude Opus 5.5 and Gemini 4 Neon).

## License

Copyright 2026 Ralf Wanzenböck.

STOMS is licensed under the Apache License 2.0; see [LICENSE](https://github.com/ralfwan/stoms/blob/main/LICENSE).

The structure viewer of `stoms serve` uses the
[Jmol element colours](https://jmol.sourceforge.net/jscolors/#Atoms), the
covalent radii of B. Cordero et al., "Covalent radii revisited",
*Dalton Trans.* (2008) 2832–2838,
[doi:10.1039/B801115J](https://doi.org/10.1039/B801115J), the van der Waals
radii of S. Alvarez, "A cartography of the van der Waals territories",
*Dalton Trans.* (2013) 8617–8636,
[doi:10.1039/C3DT50599E](https://doi.org/10.1039/C3DT50599E), and the ionic
radii of R. D. Shannon, "Revised effective ionic radii and systematic studies
of interatomic distances in halides and chalcogenides",
*Acta Cryst.* A32 (1976) 751–767,
[doi:10.1107/S0567739476001551](https://doi.org/10.1107/S0567739476001551).
