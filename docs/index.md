# STOMS

STOMS (Storage Tool Of Minor Significance) has two parts: a structure viewer
and builder that runs as a standalone desktop app (`stoms app`), in your
browser (`stoms serve` / `stoms web`), or inline in Jupyter (`stoms.viewer`),
and an immutable, provenance-first ledger for atomistic research data, whose
public package is `stoms.atomsledger`.

To look at a ledger, an extxyz file, phonopy output, molecular orbitals, or
SMILES structures, start the viewer with `uvx stoms --open` (drag-and-drop),
`uvx stoms --ledger data.ledger serve --open`, or `--file frames.extxyz`; see
[Viewing a ledger](viewing-a-ledger.md) and
[Standalone desktop app](desktop-app.md). In a Jupyter notebook,
`stoms.viewer.view(atoms)` shows any ASE `Atoms`, list of them or trajectory
with the same viewer and SVG export, without a ledger; see
[ASE structures in Jupyter](jupyter.md).

The ledger stores calculator-free ASE `Atoms` snapshots separately from their
numerical evaluations. One structure can therefore receive multiple labels
without rewriting its immutable structure record.

## What it provides

- Portable, indexed SQLite storage and PostgreSQL operational storage for ASE
  structures and evaluations.
- Required provenance and content-aware structure ingestion.
- Metadata queries, a metadata-only catalog, and append-only tags.
- Strict one-structure/one-evaluation selections and numerical projections.
- Immutable stored query definitions and frozen ordered aggregations.
- Traceable extxyz export and additive verified SQLite/PostgreSQL transfer.
- An optional VASP `vasprun.xml` parser that produces evaluation inputs.
- A local web and standalone desktop viewer (`stoms serve`, `stoms web`,
  `stoms app`) for ledgers, extxyz and other structure files, SMILES and
  reaction SMILES (`stoms[smiles]`), phonopy output (`stoms[phonopy]`), and
  molecular orbitals from Molden, Cube and ORCA `.gbw` files
  (`stoms[orbitals]`): aggregation summaries and exports, a structure viewer
  with measurements, colouring by properties, ring analysis, upgraded
  side-by-side comparison, an interactive `Build` tab (in-memory copy editing
  that never modifies source files or ledgers), movies with deterministic GIF
  export, `atomic-povray` bundle export, and animated vibrational modes with
  phonon band structures and DOS.
- A notebook viewer for ASE structures (`stoms.viewer`, optional `jupyter`
  dependency): linked to Python, with vector SVG and GIF export, force arrows,
  measurements, colouring by per-atom properties, reproducible settings,
  molecular orbitals (`view_orbitals`), and phonopy modes, bands and DOS
  (`view_phonons`).

## Support boundary

SQLite and PostgreSQL are supported storage backends. SQLite is the sole
portable archive format; PostgreSQL is an operational server backend requiring
PostgreSQL 16 or newer and the optional `postgres` dependency. HDF5 is not a
supported public API or interchangeable format.

STOMS is a library and a local viewer, not a database server or workflow
engine. `stoms serve` never modifies a served ledger or source file (edits in
the `Build` tab work on an in-memory copy). Read
[Use cases and boundaries](use-cases.md) before adopting it.

## Install

From the `pyproject.toml` directory of the project where you will use STOMS,
add it as a dependency:

```bash
uv add stoms
```

This records STOMS in the project's `pyproject.toml`, updates its lockfile, and
creates or updates its virtual environment.

Add the optional VASP parser with:

```bash
uv add "stoms[vasp]"
```

Other optional extras are `jupyter`, `postgres`, `symmetry` (`spglib`),
`orbitals` (`scikit-image`), `smiles` (`rdkit`), `desktop` (`pywebview`),
`phonopy` (`phonopy>=4.7`), and `phonopy-legacy` (`phonopy 4.0–4.6`).

## Next steps

- [Standalone desktop app](desktop-app.md)
- [Viewing a ledger](viewing-a-ledger.md)
- [ASE structures in Jupyter](jupyter.md)
- [Researcher quick start](researcher-guide.md)
- [Getting started](getting-started.md)
- [PostgreSQL operational ledger](postgres.md)
- [Use cases and boundaries](use-cases.md)
- [Public API](api.md)
- [VASP parser](vasp-parser.md)
- [Limitations](limitations.md)
