# Use cases and boundaries

This page describes behavior implemented by STOMS 1.0.2.

## Good fits

### Local and shared research ledgers

Use a SQLite ledger for a portable local experiment, project, or research
collection — the file can be backed up, transferred, and copied to node-local
scratch after writes complete. For shared multi-user projects, use the
PostgreSQL operational backend (`stoms[postgres]`, PostgreSQL 16+); see
[PostgreSQL operational ledger](postgres.md).

### Provenance-aware structure and label ingestion

Ingest ASE structures with a `StructureSourceSpec` and `Provenance`, then add
DFT, MLIP, or other evaluations for their exact structure IDs. Standard
`energy`, `forces`, and `node_energy` are shape-validated; additional properties
may also be stored.

### Duplicate-aware collection

Default ingestion detects equivalent calculator-free ASE content. Exact repeats
reuse a record; changed immutable provenance or source specification is reported
as a conflict. Distinct equivalent records require explicit opt-in.

### Dataset preparation

Discover data by formula, purpose, time, method metadata, property availability,
and effective tags. Strictly select one evaluator per structure before export.
Use a stored query for a reusable dynamic definition and an aggregation for
stable ordered workflow membership.

### Traceable export and transfer

Export strict selections to extxyz with labels and traceability metadata.
Transfer complete ledgers additively between SQLite and PostgreSQL while
preserving IDs, timestamps, and post-ingestion tags.

### VASP evaluation adaptation

With the optional `vasp` extra, parse a VASP directory into properties, units,
`MethodSpec`, and `Provenance`. The caller supplies and validates the matching
ASE structure before ingestion.

### Local browsing, building, and notebooks

`stoms --ledger my.ledger serve` opens a read-only homepage on the local
machine: aggregation members, evaluation coverage and property histograms,
grouped extxyz export, and a structure viewer with slicing, Miller and
symmetry-equivalent planes, force/displacement arrows, ring analysis,
side-by-side comparison, and an interactive `Build` tab (which edits an
in-memory copy and never touches source files or ledgers). `stoms --file
frames.extxyz serve` shows structure files, trajectories, phonopy output,
molecular orbitals (`.molden`, `.cube`, `.gbw`), or `.smi` files without
creating a ledger; `stoms web` / `stoms --open` starts empty with a
drag-and-drop screen, `stoms app` runs the same viewer as a standalone desktop
app, and `stoms.viewer.view()` embeds it inline in Jupyter.

## Not provided

- A database server, connection pool, or backup service of its own. PostgreSQL
  provides multi-user concurrency and access control natively; `stoms serve` is
  a local, read-only viewer by default (with optional token/CIDR/HTTPS sharing
  when explicitly configured).
- A workflow scheduler, job submission system, retry engine, or workflow store.
- Analysis, metrics, model training, or scientific-equivalence inference. The
  homepage's histograms are a quick overview, not an analysis toolkit.
- Mutation/deletion of structures, evaluations, trajectories, or aggregation
  membership. Stored queries can be hidden/deleted; tags can only be added.
- Queries over numerical values, atom counts, array contents, or geometry.
- Unit conversion.
- A general input/output artifact store or automatic VASP ingestion.
- HDF5 support, including transfer or import/export.

## Operational constraints

Coordinate writers externally and never copy an active SQLite database. The
default `DELETE` journal mode leaves a quiescent database in one file. If using
WAL mode, call `SQLiteRepository.checkpoint()` and coordinate access before
copying. Broad structure, evaluation, and catalog iteration is cursor-backed;
trajectory, stored-query, and aggregation listing materializes results in memory.
