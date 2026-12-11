"""Molecular orbital and volumetric scalar-field visualization (.molden, .cube).

Supported inputs:

- **Molden files** (``.molden``, ``.molden.input``, optionally ``.gz``),
  including ORCA ``orca_2mkl`` output with spherical harmonics
  (``[5D]``/``[7F]``/``[9G]``) as well as Cartesian basis sets.
- **Gaussian cube files** (``.cube``, ``.cub``, optionally ``.gz``), including
  non-orthogonal grids and multi-orbital cubes (``natoms < 0``).

The geometry becomes one temporary ledger structure; the orbital model stays
with the server (or notebook widget), which evaluates requested MOs on a 3D
grid and extracts isosurfaces via ``scikit-image`` (the ``stoms[orbitals]``
extra). Nothing about the orbitals is stored in the ledger.
"""

from __future__ import annotations

import gzip
import math
import re
import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from ase import Atoms

from ..atomsledger import (
    Aggregation,
    AggregationMemberInput,
    AtomsLedger,
    Provenance,
    StructureSourceSpec,
)
from .access import AccessOptions

CREATED_BY = "stoms serve"
BOHR_TO_ANG = 0.529177210903
HARTREE_TO_EV = 27.211386245988

ORBITALS_INSTALL = (
    "Orbital isosurface extraction needs scikit-image. "
    'Install the orbitals extra: pip install "stoms[orbitals]" '
    '(or uvx --from "stoms[orbitals]" stoms ...).'
)

# Grid spacing (in Bohr) and padding (in Bohr) for Molden MO evaluation.
RESOLUTIONS: dict[str, dict[str, float | str]] = {
    "coarse": {"label": "Coarse", "step_bohr": 0.60, "pad_bohr": 5.5},
    "medium": {"label": "Medium", "step_bohr": 0.42, "pad_bohr": 6.0},
    "fine": {"label": "Fine", "step_bohr": 0.28, "pad_bohr": 6.5},
}
DEFAULT_RESOLUTION = "medium"
DEFAULT_ISOVALUE = 0.03
MAX_CACHED_GRIDS = 16
MAX_GRID_AXIS = 160  # Guard against gigantic memory use on huge molecules.

MOLDEN_SUFFIXES = (".molden", ".molden.input")
CUBE_SUFFIXES = (".cube", ".cub")
GBW_SUFFIXES = (".gbw",)

GBW_INSTALL = (
    "Reading ORCA .gbw files directly requires 'orca_2mkl' on PATH. "
    "Add ORCA to PATH, or convert the file with "
    "'orca_2mkl <basename> -molden' and open the .molden.input file."
)


class OrbitalInputError(ValueError):
    """The orbital or cube file cannot be read, or scikit-image is missing."""


def orbitals_available() -> bool:
    """Whether ``scikit-image`` (the ``stoms[orbitals]`` extra) is installed."""
    try:
        from skimage import measure  # noqa: F401
    except ImportError:
        return False
    return True


def _strip_gz(name: str) -> str:
    lower = name.lower()
    return lower[:-3] if lower.endswith(".gz") else lower


def is_molden_name(name: str) -> bool:
    """Whether ``name`` looks like a Molden file (optionally gzipped)."""
    base = _strip_gz(name)
    return any(base.endswith(sfx) for sfx in MOLDEN_SUFFIXES)


def is_cube_name(name: str) -> bool:
    """Whether ``name`` looks like a Gaussian cube file (optionally gzipped)."""
    base = _strip_gz(name)
    return any(base.endswith(sfx) for sfx in CUBE_SUFFIXES)


def is_gbw_name(name: str) -> bool:
    """Whether ``name`` looks like an ORCA .gbw wavefunction file."""
    return name.lower().endswith(GBW_SUFFIXES)


def is_orbital_file(path: Path) -> bool:
    """Whether ``path`` names a supported orbital/volumetric file."""
    return path.is_file() and (
        is_molden_name(path.name)
        or is_cube_name(path.name)
        or is_gbw_name(path.name)
    )


def is_orbital_upload(name: str, data: bytes) -> bool:
    """Whether an uploaded file is a Molden, Cube, or ORCA .gbw orbital file."""
    if is_molden_name(name) or is_cube_name(name) or is_gbw_name(name):
        return True
    # Content sniff for Molden files with arbitrary extensions.
    head = data[:512]
    if head.startswith(b"\x1f\x8b"):
        try:
            head = gzip.decompress(data)[:512]
        except Exception:
            return False
    return b"[molden format]" in head.lower()


def _gbw_to_molden_text(name: str, data: bytes) -> str:
    """Convert an ORCA ``.gbw`` file to Molden text via ``orca_2mkl``."""
    exe = shutil.which("orca_2mkl")
    if exe is None:
        raise OrbitalInputError(GBW_INSTALL)
    stem = Path(name).stem or "orca"
    with tempfile.TemporaryDirectory(prefix="stoms-gbw-") as tmp:
        tmp_dir = Path(tmp)
        gbw_path = tmp_dir / f"{stem}.gbw"
        gbw_path.write_bytes(data)
        proc = subprocess.run(
            [exe, stem, "-molden"],
            cwd=tmp_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        molden_path = tmp_dir / f"{stem}.molden.input"
        if proc.returncode != 0 or not molden_path.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()
            raise OrbitalInputError(
                f"orca_2mkl failed on {name}"
                + (f": {detail}" if detail else "")
            )
        return molden_path.read_text(encoding="utf-8", errors="replace")


def _decode_bytes(data: bytes) -> str:
    if data.startswith(b"\x1f\x8b"):
        try:
            data = gzip.decompress(data)
        except Exception as exc:
            raise OrbitalInputError(
                f"cannot decompress gzipped orbital file: {exc}"
            ) from exc
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


@dataclass(frozen=True)
class OrbitalInfo:
    """Metadata for one selectable orbital or scalar dataset."""

    index: int
    label: str
    energy_eh: float | None = None
    energy_ev: float | None = None
    occupation: float | None = None
    spin: str | None = None
    symmetry: str | None = None
    tag: str | None = None
    signed: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "label": self.label,
            "energy_eh": self.energy_eh,
            "energy_ev": self.energy_ev,
            "occupation": self.occupation,
            "spin": self.spin,
            "symmetry": self.symmetry,
            "tag": self.tag,
            "signed": self.signed,
        }


@dataclass(frozen=True)
class ScalarField:
    """A 3D scalar field on an arbitrary regular (possibly non-orthogonal) grid.

    ``origin_ang`` is the Cartesian position (Å) of voxel ``(0, 0, 0)``.
    ``axes_ang`` has shape ``(3, 3)`` where row ``k`` is the step vector (Å)
    for one voxel along axis ``k``.
    """

    values: np.ndarray  # shape (nx, ny, nz), float32
    origin_ang: np.ndarray  # shape (3,), float64
    axes_ang: np.ndarray  # shape (3, 3), float64


@dataclass(frozen=True)
class _GTOShell:
    atom_index: int
    angular: str  # 's', 'p', 'd', 'f', 'g'
    exponents: np.ndarray  # float32, shape (nprim,)
    coefficients: np.ndarray  # float32, shape (nprim,)


# ------------------------------------------------------------------ Molden I/O


def _double_factorial(n: int) -> int:
    result = 1
    for k in range(2 * n - 1, 0, -2):
        result *= k
    return result


def _shell_prim_norm(alpha: float, angular_l: int) -> float:
    """Normalization factor (2*alpha/pi)^(3/4) * (4*alpha)^(L/2) matching
    ORCA's ``orca_2mkl`` convention (and spherical solid harmonics normalized
    to unit Cartesian overlap)."""
    return (2.0 * alpha / math.pi) ** 0.75 * (4.0 * alpha) ** (0.5 * angular_l)


_ANG_L = {"s": 0, "p": 1, "d": 2, "f": 3, "g": 4}
_CART_COUNTS = {"s": 1, "p": 3, "d": 6, "f": 10, "g": 15}
_SPHER_COUNTS = {"s": 1, "p": 3, "d": 5, "f": 7, "g": 9}


def _detect_pre_normalized(
    title: str, raw_shells: list[tuple[int, str, list[tuple[float, float]]]]
) -> bool:
    """Whether the Molden [GTO] contraction coefficients already include
    primitive Gaussian normalization (as ``orca_2mkl`` writes them)."""
    if "orca" in title.lower():
        return True
    # Heuristic fallback: check the first s-shell's raw overlap.
    for _, ang, prims in raw_shells:
        if ang == "s" and prims:
            ov_raw = sum(
                c1 * c2 * (math.pi / (a1 + a2)) ** 1.5
                for a1, c1 in prims
                for a2, c2 in prims
            )
            ov_norm = sum(
                c1
                * _shell_prim_norm(a1, 0)
                * c2
                * _shell_prim_norm(a2, 0)
                * (math.pi / (a1 + a2)) ** 1.5
                for a1, c1 in prims
                for a2, c2 in prims
            )
            return bool(0.5 < ov_raw < 2.0 and ov_norm > 4.0)
    return False


def _parse_molden(
    text: str, source_name: str
) -> tuple[
    Atoms,
    np.ndarray,
    tuple[_GTOShell, ...],
    np.ndarray,
    tuple[OrbitalInfo, ...],
    int,
    dict[str, bool],
]:
    lines = text.splitlines()
    sections: dict[str, int] = {}
    section_flags: set[str] = set()
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("["):
            key = stripped.split("]")[0].lstrip("[").strip().lower()
            if key not in sections:
                sections[key] = idx
            section_flags.add(key)

    if "molden format" not in sections:
        raise OrbitalInputError(
            f"{source_name}: missing [Molden Format] header"
        )
    if (
        "atoms" not in sections
        or "gto" not in sections
        or "mo" not in sections
    ):
        raise OrbitalInputError(
            f"{source_name}: Molden file must contain [Atoms], [GTO], and [MO]"
        )

    # Title
    title = ""
    if "title" in sections:
        t_lines = []
        for line in lines[sections["title"] + 1 :]:
            if line.strip().startswith("["):
                break
            if line.strip():
                t_lines.append(line.strip())
        title = " ".join(t_lines)

    # Atoms
    atoms_header = lines[sections["atoms"]].strip()
    is_angs = "angs" in atoms_header.lower()
    symbols: list[str] = []
    coords_bohr_list: list[list[float]] = []
    for line in lines[sections["atoms"] + 1 :]:
        s = line.strip()
        if s.startswith("["):
            break
        if not s:
            continue
        parts = s.split()
        if len(parts) < 6:
            raise OrbitalInputError(
                f"{source_name}: malformed [Atoms] line: {line!r}"
            )
        symbols.append(parts[0])
        xyz = [float(parts[3]), float(parts[4]), float(parts[5])]
        if is_angs:
            xyz = [v / BOHR_TO_ANG for v in xyz]
        coords_bohr_list.append(xyz)

    if not symbols:
        raise OrbitalInputError(f"{source_name}: no atoms in [Atoms] section")

    coords_bohr = np.array(coords_bohr_list, dtype=np.float64)
    atoms = Atoms(symbols=symbols, positions=coords_bohr * BOHR_TO_ANG)

    # Spherical vs Cartesian flags
    use_5d = any(f in section_flags for f in ("5d", "5d7f", "5d10f"))
    use_7f = any(f in section_flags for f in ("7f", "5d7f", "6d7f"))
    use_9g = "9g" in section_flags
    spherical = {"d": use_5d, "f": use_7f, "g": use_9g}

    # GTO shells
    raw_shells: list[tuple[int, str, list[tuple[float, float]]]] = []
    i = sections["gto"] + 1
    cur_atom: int | None = None
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("["):
            break
        if not s:
            i += 1
            continue
        m_atom = re.match(r"^(\d+)\s+0(?:\s|$)", s)
        if m_atom:
            cur_atom = int(m_atom.group(1)) - 1
            if not (0 <= cur_atom < len(symbols)):
                raise OrbitalInputError(
                    f"{source_name}: [GTO] atom index {cur_atom + 1} out of range"
                )
            i += 1
            continue
        m_sh = re.match(r"^([spdfghi])\s+(\d+)\s+", s, re.IGNORECASE)
        if m_sh:
            if cur_atom is None:
                raise OrbitalInputError(
                    f"{source_name}: [GTO] shell before atom index"
                )
            ang = m_sh.group(1).lower()
            if ang not in _ANG_L:
                raise OrbitalInputError(
                    f"{source_name}: angular momentum '{ang}' is not supported yet"
                )
            nprim = int(m_sh.group(2))
            prims: list[tuple[float, float]] = []
            for _ in range(nprim):
                i += 1
                if i >= len(lines):
                    raise OrbitalInputError(
                        f"{source_name}: unexpected EOF in [GTO]"
                    )
                p_parts = lines[i].replace("D", "E").replace("d", "e").split()
                if len(p_parts) < 2:
                    raise OrbitalInputError(
                        f"{source_name}: malformed [GTO] primitive: {lines[i]!r}"
                    )
                prims.append((float(p_parts[0]), float(p_parts[1])))
            raw_shells.append((cur_atom, ang, prims))
            i += 1
            continue
        i += 1

    if not raw_shells:
        raise OrbitalInputError(f"{source_name}: no shells in [GTO] section")

    pre_norm = _detect_pre_normalized(title, raw_shells)
    shells: list[_GTOShell] = []
    n_basis = 0
    for atom_idx, ang, prims in raw_shells:
        ang_l = _ANG_L[ang]
        al = np.array([a for a, _ in prims], dtype=np.float64)
        co = np.array([c for _, c in prims], dtype=np.float64)
        if not pre_norm:
            # Multiply each primitive by shell norm and normalize contracted shell.
            norms = np.array(
                [_shell_prim_norm(float(a), ang_l) for a in al],
                dtype=np.float64,
            )
            co = co * norms
            # Normalize contracted shell using Cartesian z^L / spherical overlap
            # <g(a1)|g(a2)> = (pi/(a1+a2))^(3/2) * (2L-1)!! / (2*(a1+a2))^L
            # With spherical prefactor 1/sqrt((2L-1)!!), overlap omits (2L-1)!!:
            ov = 0.0
            for a1, c1 in zip(al, co, strict=True):
                for a2, c2 in zip(al, co, strict=True):
                    ov += (
                        c1
                        * c2
                        * (math.pi / (a1 + a2)) ** 1.5
                        / ((2.0 * (a1 + a2)) ** ang_l)
                    )
            if ov > 0.0:
                co = co / math.sqrt(ov)
        shells.append(
            _GTOShell(
                atom_index=atom_idx,
                angular=ang,
                exponents=al.astype(np.float32),
                coefficients=co.astype(np.float32),
            )
        )
        is_sph = spherical.get(ang, False)
        n_basis += _SPHER_COUNTS[ang] if is_sph else _CART_COUNTS[ang]

    # Parse [MO]
    mo_metas: list[dict[str, str]] = []
    mo_coeffs: list[np.ndarray] = []
    cur_meta: dict[str, str] | None = None
    cur_vec: np.ndarray | None = None

    def _flush_mo() -> None:
        if cur_meta is not None and cur_vec is not None:
            mo_metas.append(cur_meta)
            mo_coeffs.append(cur_vec)

    for line in lines[sections["mo"] + 1 :]:
        s = line.strip()
        if not s:
            continue
        if s.startswith("["):
            break
        if "=" in s:
            k, v = (part.strip() for part in s.split("=", 1))
            kl = k.lower()
            # A new MO starts when we see Sym= or a repeated header key after coeffs.
            if (
                cur_meta is None
                or kl == "sym"
                or (kl in cur_meta and cur_vec is not None)
            ):
                if cur_meta is not None and (kl == "sym" or kl in cur_meta):
                    _flush_mo()
                    cur_meta = {}
                    cur_vec = np.zeros(n_basis, dtype=np.float32)
                elif cur_meta is None:
                    cur_meta = {}
                    cur_vec = np.zeros(n_basis, dtype=np.float32)
            cur_meta[kl] = v
        else:
            if cur_vec is None:
                cur_meta = {}
                cur_vec = np.zeros(n_basis, dtype=np.float32)
            parts = s.replace("D", "E").replace("d", "e").split()
            if len(parts) >= 2:
                ao_i = int(parts[0]) - 1
                if 0 <= ao_i < n_basis:
                    cur_vec[ao_i] = float(parts[1])
    _flush_mo()

    if not mo_coeffs:
        raise OrbitalInputError(f"{source_name}: no orbitals in [MO] section")

    coeff_matrix = np.column_stack(mo_coeffs)  # (n_basis, n_mo), float32

    # Build OrbitalInfo list and HOMO/LUMO tags
    spins = {m.get("spin", "Alpha").capitalize() for m in mo_metas}
    unrestricted = len(spins) > 1

    # Find HOMO index per spin channel
    homo_by_spin: dict[str, int] = {}
    lumo_by_spin: dict[str, int] = {}
    by_spin: dict[str, list[int]] = {}
    for idx, meta in enumerate(mo_metas):
        sp = meta.get("spin", "Alpha").capitalize()
        by_spin.setdefault(sp, []).append(idx)
    for sp, idxs in by_spin.items():
        occ_idxs = [
            idx
            for idx in idxs
            if float(mo_metas[idx].get("occup", "0") or "0") > 1e-6
        ]
        if occ_idxs:
            homo_pos = idxs.index(occ_idxs[-1])
            homo_by_spin[sp] = idxs[homo_pos]
            if homo_pos + 1 < len(idxs):
                lumo_by_spin[sp] = idxs[homo_pos + 1]

    orbitals: list[OrbitalInfo] = []
    for idx, meta in enumerate(mo_metas):
        sp = meta.get("spin", "Alpha").capitalize()
        ene_eh = float(meta["ene"]) if "ene" in meta else None
        ene_ev = (
            round(ene_eh * HARTREE_TO_EV, 4) if ene_eh is not None else None
        )
        occ = float(meta["occup"]) if "occup" in meta else None
        sym = meta.get("sym")

        tag: str | None = None
        sp_idxs = by_spin[sp]
        pos = sp_idxs.index(idx)
        suffix = f" ({'α' if sp == 'Alpha' else 'β'})" if unrestricted else ""
        if sp in homo_by_spin:
            h_pos = sp_idxs.index(homo_by_spin[sp])
            diff = pos - h_pos
            if diff == 0:
                tag = f"HOMO{suffix}"
            elif -5 <= diff < 0:
                tag = f"HOMO{diff}{suffix}"
            elif diff == 1:
                tag = f"LUMO{suffix}"
            elif 1 < diff <= 6:
                tag = f"LUMO+{diff - 1}{suffix}"

        label = f"MO {idx + 1}" + (f" · {tag}" if tag else "")
        orbitals.append(
            OrbitalInfo(
                index=idx,
                label=label,
                energy_eh=round(ene_eh, 6) if ene_eh is not None else None,
                energy_ev=ene_ev,
                occupation=round(occ, 4) if occ is not None else None,
                spin=sp if unrestricted else None,
                symmetry=sym,
                tag=tag,
                signed=True,
            )
        )

    default_index = homo_by_spin.get(
        "Alpha", next(iter(homo_by_spin.values()), 0)
    )
    return (
        atoms,
        coords_bohr,
        tuple(shells),
        coeff_matrix,
        tuple(orbitals),
        default_index,
        spherical,
    )


# -------------------------------------------------------------------- Cube I/O


def _parse_cube(
    text: str, source_name: str
) -> tuple[Atoms, tuple[OrbitalInfo, ...], list[ScalarField]]:
    lines = text.splitlines()
    if len(lines) < 7:
        raise OrbitalInputError(f"{source_name}: truncated cube file")

    comment1 = lines[0].strip()
    comment2 = lines[1].strip()

    try:
        hdr = lines[2].split()
        raw_natoms = int(hdr[0])
        origin_raw = np.array(
            [float(hdr[1]), float(hdr[2]), float(hdr[3])], dtype=np.float64
        )
        nval = int(hdr[4]) if len(hdr) >= 5 else 1
    except (IndexError, ValueError) as exc:
        raise OrbitalInputError(
            f"{source_name}: malformed cube origin line: {lines[2]!r}"
        ) from exc

    multi_dset = raw_natoms < 0
    natoms = abs(raw_natoms)
    if natoms == 0:
        raise OrbitalInputError(f"{source_name}: cube file has zero atoms")

    counts: list[int] = []
    axes_raw: list[list[float]] = []
    units_scale = BOHR_TO_ANG
    for k in range(3):
        parts = lines[3 + k].split()
        if len(parts) < 4:
            raise OrbitalInputError(
                f"{source_name}: malformed cube axis line {k + 1}"
            )
        nk = int(parts[0])
        if nk == 0:
            raise OrbitalInputError(
                f"{source_name}: zero grid count on axis {k + 1}"
            )
        if nk < 0:
            units_scale = 1.0  # Gaussian convention: negative n => Ångström
        counts.append(abs(nk))
        axes_raw.append([float(parts[1]), float(parts[2]), float(parts[3])])

    origin_ang = origin_raw * units_scale
    axes_ang = np.array(axes_raw, dtype=np.float64) * units_scale

    line_idx = 6
    if line_idx + natoms > len(lines):
        raise OrbitalInputError(f"{source_name}: truncated cube atom block")

    numbers: list[int] = []
    positions_ang: list[list[float]] = []
    for _ in range(natoms):
        parts = lines[line_idx].split()
        line_idx += 1
        if len(parts) < 5:
            raise OrbitalInputError(
                f"{source_name}: malformed cube atom line: {parts!r}"
            )
        numbers.append(int(parts[0]))
        positions_ang.append(
            [
                float(parts[2]) * units_scale,
                float(parts[3]) * units_scale,
                float(parts[4]) * units_scale,
            ]
        )

    atoms = Atoms(numbers=numbers, positions=positions_ang)

    dset_ids: list[int] = []
    if multi_dset:
        # Read DSET_IDS: first int is m, followed by m orbital indices (may wrap lines)
        tokens: list[int] = []
        while line_idx < len(lines):
            parts = lines[line_idx].split()
            line_idx += 1
            tokens.extend(int(t) for t in parts)
            if tokens and len(tokens) >= 1 + tokens[0]:
                break
        if not tokens or len(tokens) < 1 + tokens[0]:
            raise OrbitalInputError(
                f"{source_name}: malformed cube DSET_IDS header"
            )
        nval = tokens[0]
        dset_ids = tokens[1 : 1 + nval]

    # Parse volumetric floats
    nx, ny, nz = counts
    expected = nx * ny * nz * nval
    flat = np.fromstring(" ".join(lines[line_idx:]), sep=" ", dtype=np.float32)
    if flat.size < expected:
        raise OrbitalInputError(
            f"{source_name}: expected {expected} grid values, found {flat.size}"
        )
    data = flat[:expected].reshape((nx, ny, nz, nval))

    orbitals: list[OrbitalInfo] = []
    fields: list[ScalarField] = []
    base_title = comment2 or comment1 or Path(source_name).stem
    for k in range(nval):
        vol = np.ascontiguousarray(data[:, :, :, k])
        vmin = float(vol.min())
        vmax = float(vol.max())
        signed = vmin < -1e-7 and vmax > 1e-7
        label = (
            f"Orbital {dset_ids[k]}"
            if k < len(dset_ids)
            else (base_title if nval == 1 else f"{base_title} #{k + 1}")
        )
        orbitals.append(OrbitalInfo(index=k, label=label, signed=signed))
        fields.append(
            ScalarField(values=vol, origin_ang=origin_ang, axes_ang=axes_ang)
        )

    return atoms, tuple(orbitals), fields


# ------------------------------------------------------------ GTO Grid Eval


def _eval_molden_mo(
    coords_bohr: np.ndarray,
    shells: tuple[_GTOShell, ...],
    mo_coeffs: np.ndarray,
    spherical: dict[str, bool],
    resolution: str,
) -> ScalarField:
    spec = RESOLUTIONS.get(resolution)
    if spec is None:
        raise OrbitalInputError(
            f"unknown resolution {resolution!r}; expected one of "
            f"{', '.join(RESOLUTIONS)}"
        )
    step = float(spec["step_bohr"])
    pad = float(spec["pad_bohr"])

    lo = coords_bohr.min(axis=0) - pad
    hi = coords_bohr.max(axis=0) + pad
    span = hi - lo
    # Cap grid dimensions for very large molecules so memory stays bounded.
    effective_step = max(step, float(np.max(span)) / (MAX_GRID_AXIS - 1))

    xs = np.arange(
        lo[0], hi[0] + effective_step * 0.5, effective_step, dtype=np.float32
    )
    ys = np.arange(
        lo[1], hi[1] + effective_step * 0.5, effective_step, dtype=np.float32
    )
    zs = np.arange(
        lo[2], hi[2] + effective_step * 0.5, effective_step, dtype=np.float32
    )
    nx, ny, nz = len(xs), len(ys), len(zs)
    psi = np.zeros((nx, ny, nz), dtype=np.float32)

    coords_f32 = coords_bohr.astype(np.float32)
    inv_2sqrt3 = np.float32(0.5 / math.sqrt(3.0))
    inv_2sqrt15 = np.float32(0.5 / math.sqrt(15.0))
    inv_2sqrt10 = np.float32(0.5 / math.sqrt(10.0))
    inv_2sqrt6 = np.float32(0.5 / math.sqrt(6.0))

    ao_idx = 0
    for shell in shells:
        ang = shell.angular
        is_sph = spherical.get(ang, False)
        n_ao = _SPHER_COUNTS[ang] if is_sph else _CART_COUNTS[ang]
        cs = mo_coeffs[ao_idx : ao_idx + n_ao]
        ao_idx += n_ao
        if float(np.max(np.abs(cs))) < 1e-6:
            continue

        ax, ay, az = coords_f32[shell.atom_index]
        a_min = float(np.min(shell.exponents))
        r_cut = math.sqrt(-math.log(1e-7) / max(a_min, 1e-6))
        x0 = int(np.searchsorted(xs, ax - r_cut, "left"))
        x1 = int(np.searchsorted(xs, ax + r_cut, "right"))
        y0 = int(np.searchsorted(ys, ay - r_cut, "left"))
        y1 = int(np.searchsorted(ys, ay + r_cut, "right"))
        z0 = int(np.searchsorted(zs, az - r_cut, "left"))
        z1 = int(np.searchsorted(zs, az + r_cut, "right"))
        if x0 >= x1 or y0 >= y1 or z0 >= z1:
            continue

        sx = slice(x0, x1)
        sy = slice(y0, y1)
        sz = slice(z0, z1)
        dx = xs[sx] - ax
        dy = ys[sy] - ay
        dz = zs[sz] - az
        dx2 = dx * dx
        dy2 = dy * dy
        dz2 = dz * dz

        # Separable radial contraction via BLAS matmul:
        # R[x,y,z] = sum_p c_p * exp(-a_p dx^2) * exp(-a_p dy^2) * exp(-a_p dz^2)
        al = shell.exponents
        ex = np.exp(-al[:, None] * dx2[None, :]) * shell.coefficients[:, None]
        ey = np.exp(-al[:, None] * dy2[None, :])
        ez = np.exp(-al[:, None] * dz2[None, :])
        exy = (ex[:, :, None] * ey[:, None, :]).reshape(len(al), -1)
        radial = (exy.T @ ez).reshape(x1 - x0, y1 - y0, z1 - z0)

        if ang == "s":
            psi[sx, sy, sz] += cs[0] * radial
            continue

        x = dx[:, None, None]
        y = dy[None, :, None]
        z = dz[None, None, :]
        if ang == "p":
            ang_val = cs[0] * x + cs[1] * y + cs[2] * z
            psi[sx, sy, sz] += radial * ang_val
            continue

        x2 = dx2[:, None, None]
        y2 = dy2[None, :, None]
        z2 = dz2[None, None, :]
        if ang == "d":
            if is_sph:
                # Molden [5D]: 0, +1, -1, +2, -2
                ang_val = (
                    cs[0] * (2.0 * z2 - x2 - y2) * inv_2sqrt3
                    + cs[1] * (x * z)
                    + cs[2] * (y * z)
                    + cs[3] * np.float32(0.5) * (x2 - y2)
                    + cs[4] * (x * y)
                )
            else:
                # Molden 6D Cartesian: xx, yy, zz, xy, xz, yz
                inv_s3 = np.float32(1.0 / math.sqrt(3.0))
                ang_val = (
                    cs[0] * x2 * inv_s3
                    + cs[1] * y2 * inv_s3
                    + cs[2] * z2 * inv_s3
                    + cs[3] * (x * y)
                    + cs[4] * (x * z)
                    + cs[5] * (y * z)
                )
            psi[sx, sy, sz] += radial * ang_val
            continue

        if ang == "f":
            if is_sph:
                # Molden [7F]: 0, +1, -1, +2, -2, +3, -3
                ang_val = (
                    cs[0] * z * (2.0 * z2 - 3.0 * x2 - 3.0 * y2) * inv_2sqrt15
                    + cs[1] * x * (4.0 * z2 - x2 - y2) * inv_2sqrt10
                    + cs[2] * y * (4.0 * z2 - x2 - y2) * inv_2sqrt10
                    + cs[3] * np.float32(0.5) * z * (x2 - y2)
                    + cs[4] * (x * y * z)
                    + cs[5] * x * (x2 - 3.0 * y2) * inv_2sqrt6
                    + cs[6] * y * (3.0 * x2 - y2) * inv_2sqrt6
                )
            else:
                # Molden 10F: xxx, yyy, zzz, xyy, xxy, xxz, xzz, yzz, yyz, xyz
                c15 = np.float32(1.0 / math.sqrt(15.0))
                c3 = np.float32(1.0 / math.sqrt(3.0))
                ang_val = (
                    cs[0] * (x2 * x) * c15
                    + cs[1] * (y2 * y) * c15
                    + cs[2] * (z2 * z) * c15
                    + cs[3] * (x * y2) * c3
                    + cs[4] * (x2 * y) * c3
                    + cs[5] * (x2 * z) * c3
                    + cs[6] * (x * z2) * c3
                    + cs[7] * (y * z2) * c3
                    + cs[8] * (y2 * z) * c3
                    + cs[9] * (x * y * z)
                )
            psi[sx, sy, sz] += radial * ang_val
            continue

        if ang == "g" and is_sph:
            # Molden [9G]: 0, +1, -1, +2, -2, +3, -3, +4, -4
            r2 = x2 + y2 + z2
            ang_val = (
                cs[0]
                * (35.0 * z2 * z2 - 30.0 * z2 * r2 + 3.0 * r2 * r2)
                * np.float32(1.0 / (8.0 * math.sqrt(105.0)))
                + cs[1]
                * x
                * z
                * (7.0 * z2 - 3.0 * r2)
                * np.float32(1.0 / (2.0 * math.sqrt(21.0)))
                + cs[2]
                * y
                * z
                * (7.0 * z2 - 3.0 * r2)
                * np.float32(1.0 / (2.0 * math.sqrt(21.0)))
                + cs[3]
                * (x2 - y2)
                * (7.0 * z2 - r2)
                * np.float32(1.0 / (4.0 * math.sqrt(21.0)))
                + cs[4]
                * (x * y)
                * (7.0 * z2 - r2)
                * np.float32(1.0 / (2.0 * math.sqrt(21.0)))
                + cs[5]
                * x
                * z
                * (x2 - 3.0 * y2)
                * np.float32(1.0 / (2.0 * math.sqrt(6.0)))
                + cs[6]
                * y
                * z
                * (3.0 * x2 - y2)
                * np.float32(1.0 / (2.0 * math.sqrt(6.0)))
                + cs[7]
                * (x2 * x2 - 6.0 * x2 * y2 + y2 * y2)
                * np.float32(1.0 / (8.0 * math.sqrt(3.0)))
                + cs[8]
                * x
                * y
                * (x2 - y2)
                * np.float32(1.0 / (2.0 * math.sqrt(3.0)))
            )
            psi[sx, sy, sz] += radial * ang_val

    step_ang = effective_step * BOHR_TO_ANG
    origin_ang = (
        np.array([float(xs[0]), float(ys[0]), float(zs[0])]) * BOHR_TO_ANG
    )
    axes_ang = np.diag([step_ang, step_ang, step_ang])
    return ScalarField(values=psi, origin_ang=origin_ang, axes_ang=axes_ang)


# ----------------------------------------------------------- Isosurface Mesh


def _extract_lobe(
    field: ScalarField, level: float, *, negate: bool = False
) -> dict[str, Any]:
    """Extract one signed isosurface lobe via ``skimage.measure.marching_cubes``.

    When ``negate`` is True, extracts ``-field.values == level`` (i.e.
    ``field.values == -level``) so both positive and negative lobes have
    consistent outward-pointing normals and front-face winding.
    """
    try:
        from skimage.measure import marching_cubes
    except ImportError as exc:
        raise OrbitalInputError(ORBITALS_INSTALL) from exc

    vol = -field.values if negate else field.values
    vmin = float(vol.min())
    vmax = float(vol.max())
    if not (vmin < level < vmax):
        return {"vertices": [], "faces": [], "normals": []}

    verts_vox, faces, normals_vox, _ = marching_cubes(
        vol, level=level, gradient_direction="descent"
    )
    # Map voxel indices -> Cartesian Ångström
    verts_ang = field.origin_ang[None, :] + verts_vox @ field.axes_ang
    # Transform normals by (axes^-1)^T and normalize
    inv_t = np.linalg.inv(field.axes_ang).T
    normals = normals_vox @ inv_t
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(
        normals, norms, out=np.zeros_like(normals), where=norms > 1e-12
    )

    return {
        "vertices": np.round(verts_ang, 4).ravel().tolist(),
        "faces": faces.astype(np.int32).ravel().tolist(),
        "normals": np.round(normals, 3).ravel().tolist(),
    }


# -------------------------------------------------------------- OrbitalModel


class OrbitalModel:
    """In-memory orbital/volumetric source attached to one viewer structure."""

    def __init__(
        self,
        *,
        atoms: Atoms,
        orbitals: tuple[OrbitalInfo, ...],
        default_index: int,
        source_kind: str,
        source_name: str,
        molden_data: tuple[
            np.ndarray, tuple[_GTOShell, ...], np.ndarray, dict[str, bool]
        ]
        | None = None,
        cube_fields: list[ScalarField] | None = None,
    ) -> None:
        self.atoms = atoms
        self.orbitals = orbitals
        self.default_index = default_index
        self.source_kind = source_kind
        self.source_name = source_name
        self._molden = molden_data
        self._cube_fields = cube_fields
        self._lock = threading.Lock()
        self._grid_cache: OrderedDict[tuple[int, str], ScalarField] = (
            OrderedDict()
        )

    @classmethod
    def from_bytes(cls, name: str, data: bytes) -> OrbitalModel:
        if is_gbw_name(name):
            text = _gbw_to_molden_text(name, data)
            (
                atoms,
                coords_bohr,
                shells,
                coeff_matrix,
                orbitals,
                default_index,
                spherical,
            ) = _parse_molden(text, name)
            return cls(
                atoms=atoms,
                orbitals=orbitals,
                default_index=default_index,
                source_kind="molden",
                source_name=name,
                molden_data=(coords_bohr, shells, coeff_matrix, spherical),
            )
        text = _decode_bytes(data)
        if is_molden_name(name) or "[molden format]" in text[:512].lower():
            (
                atoms,
                coords_bohr,
                shells,
                coeff_matrix,
                orbitals,
                default_index,
                spherical,
            ) = _parse_molden(text, name)
            return cls(
                atoms=atoms,
                orbitals=orbitals,
                default_index=default_index,
                source_kind="molden",
                source_name=name,
                molden_data=(coords_bohr, shells, coeff_matrix, spherical),
            )
        if is_cube_name(name):
            atoms, orbitals, fields = _parse_cube(text, name)
            return cls(
                atoms=atoms,
                orbitals=orbitals,
                default_index=0,
                source_kind="cube",
                source_name=name,
                cube_fields=fields,
            )
        raise OrbitalInputError(
            f"{name}: unsupported orbital file format (expected .molden, "
            ".molden.input, or .cube)"
        )

    @classmethod
    def from_path(cls, path: Path) -> OrbitalModel:
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise OrbitalInputError(f"cannot read {path}: {exc}") from exc
        return cls.from_bytes(path.name, data)

    def metadata(self) -> dict[str, Any]:
        return {
            "source_kind": self.source_kind,
            "source_name": self.source_name,
            "available": orbitals_available(),
            "install_hint": None if orbitals_available() else ORBITALS_INSTALL,
            "default_index": self.default_index,
            "default_isovalue": DEFAULT_ISOVALUE,
            "default_resolution": DEFAULT_RESOLUTION,
            "has_resolution": self.source_kind == "molden",
            "unrestricted": any(orb.spin is not None for orb in self.orbitals),
            "resolutions": [
                {"id": key, "label": str(spec["label"])}
                for key, spec in RESOLUTIONS.items()
            ],
            "orbitals": [orb.to_dict() for orb in self.orbitals],
        }

    def evaluate_field(
        self, index: int, resolution: str = DEFAULT_RESOLUTION
    ) -> ScalarField:
        if not (0 <= index < len(self.orbitals)):
            raise OrbitalInputError(
                f"orbital index {index} out of range (0..{len(self.orbitals) - 1})"
            )
        if self._cube_fields is not None:
            return self._cube_fields[index]
        assert self._molden is not None
        if resolution not in RESOLUTIONS:
            raise OrbitalInputError(
                f"unknown resolution {resolution!r}; expected one of "
                f"{', '.join(RESOLUTIONS)}"
            )
        key = (index, resolution)
        with self._lock:
            cached = self._grid_cache.get(key)
            if cached is not None:
                self._grid_cache.move_to_end(key)
                return cached
        coords_bohr, shells, coeff_matrix, spherical = self._molden
        field = _eval_molden_mo(
            coords_bohr, shells, coeff_matrix[:, index], spherical, resolution
        )
        with self._lock:
            self._grid_cache[key] = field
            self._grid_cache.move_to_end(key)
            while len(self._grid_cache) > MAX_CACHED_GRIDS:
                self._grid_cache.popitem(last=False)
        return field

    def surface(
        self,
        index: int,
        isovalue: float = DEFAULT_ISOVALUE,
        resolution: str = DEFAULT_RESOLUTION,
    ) -> dict[str, Any]:
        if not math.isfinite(isovalue) or isovalue <= 0.0:
            raise OrbitalInputError(
                f"isovalue must be a positive number, got {isovalue!r}"
            )
        field = self.evaluate_field(index, resolution)
        info = self.orbitals[index]
        positive = _extract_lobe(field, isovalue, negate=False)
        negative = (
            _extract_lobe(field, isovalue, negate=True)
            if info.signed
            else {"vertices": [], "faces": [], "normals": []}
        )
        return {
            "index": index,
            "label": info.label,
            "isovalue": isovalue,
            "resolution": resolution
            if self.source_kind == "molden"
            else "fixed",
            "signed": info.signed,
            "value_range": [
                round(float(field.values.min()), 6),
                round(float(field.values.max()), 6),
            ],
            "positive": positive,
            "negative": negative,
        }


# ----------------------------------------------------------- Server & Ledger


def load_orbitals(
    ledger: AtomsLedger, path: Path, *, name: str | None = None
) -> tuple[Aggregation, dict[str, OrbitalModel]]:
    """Add the structure of ``path`` to ``ledger``; return it with its model."""
    model = OrbitalModel.from_path(path)
    label = name or path.name
    source = StructureSourceSpec(
        kind="file", name=label, tool=model.source_kind
    )
    [structure_id] = ledger.add_structures(
        [
            {
                "atoms": model.atoms,
                "provenance": Provenance(
                    created_by=CREATED_BY,
                    purpose=f"structure of {label}",
                    metadata={
                        "file": str(path),
                        "source_kind": model.source_kind,
                        "orbitals": len(model.orbitals),
                    },
                ),
            }
        ],
        source_spec=source,
        allow_equivalent_atoms=True,
    )
    aggregation = ledger.create_aggregation(
        name=label,
        description=f"Orbitals from {path}",
        members=[AggregationMemberInput(structure_id, None)],
        metadata={
            "file": str(path),
            "source_kind": model.source_kind,
            "orbitals": len(model.orbitals),
        },
    )
    return aggregation, {structure_id: model}


def serve_orbitals(
    path: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    access: AccessOptions | None = None,
) -> None:
    """Serve the viewer for one Molden or Cube orbital file."""
    from .server import create_server, run

    with tempfile.TemporaryDirectory(prefix="stoms-orbitals-") as directory:
        ledger = AtomsLedger(Path(directory) / "view.ledger")
        aggregation, orbitals = load_orbitals(ledger, path)
        [structure_id] = orbitals
        server = create_server(
            ledger,
            str(path),
            host=host,
            port=port,
            orbitals=orbitals,
            access=access,
        )
        run(
            server,
            path,
            open_browser=open_browser,
            page=f"#/structures/{structure_id}?from={aggregation.id}",
        )
