"""Generate 3D molecular structures from SMILES strings and ``.smi`` files.

Uses RDKit (the optional ``stoms[smiles]`` extra) to embed 3D conformers and
optionally relax them with MMFF94, MMFF94s, or UFF. Generated structures are
stored with clean RDKit provenance metadata and never disguised as DFT
evaluations.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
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
from .extxyz import MAX_FRAMES, _chosen, _too_many, frame_selection

CREATED_BY = "stoms serve"
SMI_SUFFIXES = (".smi", ".smiles")

EMBEDDING_METHODS = ("ETKDGv3", "ETKDGv2", "ETKDG", "KDG", "DG")
FORCE_FIELDS = ("MMFF94", "MMFF94s", "UFF", "none")
MAX_CONFS = 100
MAX_ITERS = 5000

SMILES_INSTALL = (
    "SMILES 3D structure generation requires RDKit. "
    'Install the smiles extra: pip install "stoms[smiles]" '
    "(or activate SMILES (RDKit) via Features -> Activate SMILES (RDKit)… "
    "in the desktop app)."
)


class SmilesError(ValueError):
    """Raised when a SMILES string/file or option is invalid, or RDKit is missing."""


def smiles_available() -> bool:
    """Whether RDKit (the ``stoms[smiles]`` extra) is installed."""
    try:
        from rdkit import Chem  # noqa: F401
        from rdkit.Chem import AllChem  # noqa: F401
    except ImportError:
        return False
    return True


def is_smi_name(name: str) -> bool:
    """Whether ``name`` ends with a SMILES file extension (``.smi`` / ``.smiles``)."""
    return Path(name).suffix.lower() in SMI_SUFFIXES


def is_smi_path(path: Path) -> bool:
    """Whether ``path`` has a SMILES file extension (``.smi`` / ``.smiles``)."""
    return path.suffix.lower() in SMI_SUFFIXES


def _parse_bool(value: Any, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise SmilesError(f"{field_name} must be a boolean")


def _parse_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SmilesError(f"{field_name} must be an integer")
    return value


@dataclass(frozen=True)
class SmilesOptions:
    """RDKit 3D conformer generation and force-field relaxation options."""

    add_hs: bool = True
    embedding: str = "ETKDGv3"
    force_field: str = "MMFF94"
    max_iters: int = 200
    num_confs: int = 1
    seed: int | None = 42
    use_small_ring_torsions: bool = True
    use_macrocycle_torsions: bool = True
    separate_fragments: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.add_hs, bool):
            raise SmilesError("add_hs must be a boolean")
        if self.embedding not in EMBEDDING_METHODS:
            allowed = ", ".join(EMBEDDING_METHODS)
            raise SmilesError(
                f"Unsupported embedding {self.embedding!r}; "
                f"expected one of: {allowed}"
            )
        if self.force_field not in FORCE_FIELDS:
            allowed = ", ".join(FORCE_FIELDS)
            raise SmilesError(
                f"Unsupported force_field {self.force_field!r}; "
                f"expected one of: {allowed}"
            )
        if (
            isinstance(self.max_iters, bool)
            or not isinstance(self.max_iters, int)
            or not (1 <= self.max_iters <= MAX_ITERS)
        ):
            raise SmilesError(
                f"max_iters must be an integer between 1 and {MAX_ITERS}"
            )
        if (
            isinstance(self.num_confs, bool)
            or not isinstance(self.num_confs, int)
            or not (1 <= self.num_confs <= MAX_CONFS)
        ):
            raise SmilesError(
                f"num_confs must be an integer between 1 and {MAX_CONFS}"
            )
        if self.seed is not None and (
            isinstance(self.seed, bool)
            or not isinstance(self.seed, int)
            or self.seed < 0
        ):
            raise SmilesError("seed must be a non-negative integer or None")
        if not isinstance(self.use_small_ring_torsions, bool):
            raise SmilesError("use_small_ring_torsions must be a boolean")
        if not isinstance(self.use_macrocycle_torsions, bool):
            raise SmilesError("use_macrocycle_torsions must be a boolean")
        if not isinstance(self.separate_fragments, bool):
            raise SmilesError("separate_fragments must be a boolean")

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> SmilesOptions:
        """Build validated :class:`SmilesOptions` from a JSON request mapping."""
        kwargs: dict[str, Any] = {}
        for bool_field in (
            "add_hs",
            "use_small_ring_torsions",
            "use_macrocycle_torsions",
            "separate_fragments",
        ):
            if bool_field in data and data[bool_field] is not None:
                kwargs[bool_field] = _parse_bool(data[bool_field], bool_field)
        if "embedding" in data and data["embedding"] is not None:
            if not isinstance(data["embedding"], str):
                raise SmilesError("embedding must be a string")
            kwargs["embedding"] = data["embedding"].strip()
        if "force_field" in data and data["force_field"] is not None:
            if not isinstance(data["force_field"], str):
                raise SmilesError("force_field must be a string")
            kwargs["force_field"] = data["force_field"].strip()
        if "max_iters" in data and data["max_iters"] is not None:
            kwargs["max_iters"] = _parse_int(data["max_iters"], "max_iters")
        if "num_confs" in data and data["num_confs"] is not None:
            kwargs["num_confs"] = _parse_int(data["num_confs"], "num_confs")
        if "seed" in data:
            raw_seed = data["seed"]
            if raw_seed is None or (
                isinstance(raw_seed, str) and not raw_seed.strip()
            ):
                kwargs["seed"] = None
            else:
                kwargs["seed"] = _parse_int(raw_seed, "seed")
        return cls(**kwargs)


def _embed_params(allchem: Any, opts: SmilesOptions) -> Any:
    if opts.embedding == "DG":
        factory = getattr(allchem, "EmbedParameters", None)
        params = factory() if factory is not None else allchem.ETKDG()
    else:
        factory = getattr(allchem, opts.embedding, None)
        if factory is None:
            raise SmilesError(
                f"Installed RDKit build does not support embedding {opts.embedding!r}"
            )
        params = factory()
    params.randomSeed = -1 if opts.seed is None else opts.seed
    if hasattr(params, "useSmallRingTorsions"):
        params.useSmallRingTorsions = opts.use_small_ring_torsions
    if hasattr(params, "useMacrocycleTorsions"):
        params.useMacrocycleTorsions = opts.use_macrocycle_torsions
    return params


def _optimize_conformer(
    allchem: Any,
    mol: Any,
    cid: int,
    opts: SmilesOptions,
) -> tuple[float | None, str]:
    """Optimize conformer ``cid`` and return ``(energy_kcal_mol, method_used)``."""
    if opts.force_field == "none":
        return None, "none"

    if opts.force_field in ("MMFF94", "MMFF94s"):
        has_mmff = bool(allchem.MMFFHasAllMoleculeParams(mol))
        if has_mmff:
            props = allchem.MMFFGetMoleculeProperties(
                mol, mmffVariant=opts.force_field
            )
            ff = (
                allchem.MMFFGetMoleculeForceField(mol, props, confId=cid)
                if props is not None
                else None
            )
            if ff is not None:
                ff.Minimize(maxIts=opts.max_iters)
                return float(ff.CalcEnergy()), opts.force_field
        # Automatic UFF fallback when MMFF94/MMFF94s lacks atom parameters.
        uff = allchem.UFFGetMoleculeForceField(mol, confId=cid)
        if uff is not None:
            uff.Minimize(maxIts=opts.max_iters)
            return float(
                uff.CalcEnergy()
            ), f"UFF (fallback from {opts.force_field})"
        return None, "none"

    if opts.force_field == "UFF":
        uff = allchem.UFFGetMoleculeForceField(mol, confId=cid)
        if uff is not None:
            uff.Minimize(maxIts=opts.max_iters)
            return float(uff.CalcEnergy()), "UFF"
        return None, "none"

    return None, "none"


def _pack_fragments(fragments: Sequence[Atoms], gap: float = 3.0) -> Atoms:
    """Pack disconnected fragments along the x-axis with a bounding-box gap.

    Each fragment's y and z centroids are centered at 0, and fragments are
    placed left-to-right along x with ``gap`` Angstrom between consecutive
    x bounding-box extents. Preserves ``atom_map_num`` arrays when present.
    """
    if not fragments:
        return Atoms()

    all_symbols: list[str] = []
    pos_blocks: list[np.ndarray] = []
    has_map_nums = any("atom_map_num" in frag.arrays for frag in fragments)
    map_blocks: list[np.ndarray] = []

    cursor_x = 0.0
    placed_any = False
    for frag in fragments:
        n_atoms = len(frag)
        all_symbols.extend(frag.get_chemical_symbols())
        if has_map_nums:
            if "atom_map_num" in frag.arrays:
                map_blocks.append(
                    np.asarray(frag.arrays["atom_map_num"], dtype=int)
                )
            else:
                map_blocks.append(np.zeros(n_atoms, dtype=int))
        if n_atoms == 0:
            continue
        pos = np.asarray(frag.get_positions(), dtype=float).copy()
        pos[:, 1] -= float(pos[:, 1].mean())
        pos[:, 2] -= float(pos[:, 2].mean())
        min_x = float(pos[:, 0].min())
        max_x = float(pos[:, 0].max())
        shift_x = cursor_x - min_x
        pos[:, 0] += shift_x
        pos_blocks.append(pos)
        cursor_x = (max_x + shift_x) + float(gap)
        placed_any = True

    if placed_any:
        positions = np.vstack(pos_blocks)
        positions[:, 0] -= float(positions[:, 0].mean())
    else:
        positions = np.zeros((0, 3), dtype=float)

    combined = Atoms(symbols=all_symbols, positions=positions)
    if has_map_nums:
        combined.set_array(
            "atom_map_num",
            np.concatenate(map_blocks)
            if map_blocks
            else np.zeros(0, dtype=int),
        )
    return combined


def _kabsch_transform(
    mobile: np.ndarray, target: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return ``(R, c_mobile, c_target)`` for a proper Kabsch alignment.

    ``R`` is a 3x3 orthogonal matrix with ``det(R) = +1`` minimizing
    ``||((mobile - c_mobile) @ R + c_target) - target||_F^2``.
    """
    mob = np.asarray(mobile, dtype=float)
    tgt = np.asarray(target, dtype=float)
    if (
        mob.ndim != 2
        or tgt.ndim != 2
        or mob.shape != tgt.shape
        or mob.shape[1] != 3
    ):
        raise ValueError("mobile and target must have identical (N, 3) shapes")
    if len(mob) == 0:
        return (
            np.eye(3, dtype=float),
            np.zeros(3, dtype=float),
            np.zeros(3, dtype=float),
        )

    c_mob = mob.mean(axis=0)
    c_tgt = tgt.mean(axis=0)
    p = mob - c_mob
    q = tgt - c_tgt

    h = p.T @ q
    u, _s, vt = np.linalg.svd(h)
    r = u @ vt
    if np.linalg.det(r) < 0.0:
        d = np.diag([1.0, 1.0, -1.0])
        r = u @ d @ vt
    return r, c_mob, c_tgt


def _kabsch_align(mobile: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Rigidly rotate and translate ``mobile`` onto ``target`` with ``det(R) = +1``."""
    mob = np.asarray(mobile, dtype=float)
    r, c_mob, c_tgt = _kabsch_transform(mob, target)
    if len(mob) == 0:
        return mob.copy()
    return (mob - c_mob) @ r + c_tgt


def is_reaction_smiles(text: str) -> bool:
    """Whether ``text`` contains a reaction SMILES separator (``>``)."""
    return ">" in str(text or "").strip()


def parse_reaction_smiles(text: str) -> tuple[str, str, str]:
    """Parse ``Reactants>>Products`` or ``Reactants>Agents>Products``.

    Raises :class:`SmilesError` if there are not exactly two ``>`` separators
    or if reactants or products are empty.
    """
    cleaned = str(text or "").strip()
    parts = cleaned.split(">")
    if len(parts) != 3:
        raise SmilesError(
            "Reaction SMILES must have the form 'Reactants>>Products' "
            "or 'Reactants>Agents>Products'"
        )
    reactants, agents, products = (part.strip() for part in parts)
    if not reactants:
        raise SmilesError("Reaction SMILES is missing reactants")
    if not products:
        raise SmilesError("Reaction SMILES is missing products")
    return reactants, agents, products


def _reorder_atoms(atoms: Atoms, order: Sequence[int]) -> Atoms:
    """Return a copy of ``atoms`` reordered by ``order``, preserving info and arrays."""
    reordered = atoms[list(order)]
    reordered.info = dict(atoms.info)
    return reordered


def _align_reaction_atoms(
    reactants: Atoms, products: Atoms
) -> tuple[Atoms, Atoms]:
    """Atom-map reorder and rigidly Kabsch-align ``products`` onto ``reactants``."""
    r_maps_raw = reactants.arrays.get("atom_map_num")
    p_maps_raw = products.arrays.get("atom_map_num")
    if r_maps_raw is None or p_maps_raw is None:
        return reactants, products

    r_maps = np.asarray(r_maps_raw, dtype=int)
    p_maps = np.asarray(p_maps_raw, dtype=int)
    if not (np.any(r_maps > 0) and np.any(p_maps > 0)):
        return reactants, products

    common_maps = set(int(m) for m in r_maps if m > 0) & set(
        int(m) for m in p_maps if m > 0
    )

    def _sort_order(maps: np.ndarray) -> list[int]:
        common = [i for i, m in enumerate(maps) if int(m) in common_maps]
        common.sort(key=lambda i: (int(maps[i]), i))
        other_mapped = [
            i
            for i, m in enumerate(maps)
            if int(m) > 0 and int(m) not in common_maps
        ]
        other_mapped.sort(key=lambda i: (int(maps[i]), i))
        unmapped = [i for i, m in enumerate(maps) if int(m) <= 0]
        return common + other_mapped + unmapped

    reactants = _reorder_atoms(reactants, _sort_order(r_maps))
    products = _reorder_atoms(products, _sort_order(p_maps))

    r_maps_sorted = np.asarray(reactants.arrays["atom_map_num"], dtype=int)
    p_maps_sorted = np.asarray(products.arrays["atom_map_num"], dtype=int)
    r_syms = reactants.get_chemical_symbols()
    p_syms = products.get_chemical_symbols()

    r_first: dict[int, int] = {}
    for idx, m in enumerate(r_maps_sorted):
        mi = int(m)
        if mi > 0 and mi not in r_first:
            r_first[mi] = idx
    p_first: dict[int, int] = {}
    for idx, m in enumerate(p_maps_sorted):
        mi = int(m)
        if mi > 0 and mi not in p_first:
            p_first[mi] = idx

    matched_r: list[int] = []
    matched_p: list[int] = []
    for mi in sorted(common_maps):
        ri = r_first[mi]
        pi = p_first[mi]
        if r_syms[ri] == p_syms[pi]:
            matched_r.append(ri)
            matched_p.append(pi)

    if len(matched_r) >= 3:
        r_pos = reactants.get_positions()
        p_pos = products.get_positions()
        rot, c_mob, c_tgt = _kabsch_transform(
            p_pos[matched_p], r_pos[matched_r]
        )
        aligned_p = (p_pos - c_mob) @ rot + c_tgt
        products = products.copy()
        products.set_positions(aligned_p)

    return reactants, products


def _parse_rdkit_mol(chem: Any, smiles: str, *, keep_explicit_hs: bool) -> Any:
    """Parse ``smiles`` into an RDKit Mol, preserving explicit mapped Hs when requested."""
    parser_params_cls = getattr(chem, "SmilesParserParams", None)
    if keep_explicit_hs and parser_params_cls is not None:
        parser_params = parser_params_cls()
        parser_params.removeHs = False
        return chem.MolFromSmiles(smiles, parser_params)
    return chem.MolFromSmiles(smiles)


def _embed_single_mol(
    chem: Any,
    allchem: Any,
    mol: Any,
    smiles_label: str,
    opts: SmilesOptions,
) -> list[Atoms]:
    """Embed and optionally optimize one connected RDKit molecule."""
    if opts.add_hs:
        mol = chem.AddHs(mol)

    params = _embed_params(allchem, opts)
    if opts.num_confs == 1:
        cid = allchem.EmbedMolecule(mol, params)
        if cid < 0:
            if hasattr(params, "useRandomCoords"):
                params.useRandomCoords = True
            cid = allchem.EmbedMolecule(mol, params)
        if cid < 0:
            raise SmilesError(
                f"RDKit could not generate 3D coordinates for SMILES {smiles_label!r}"
            )
        conf_ids = [int(cid)]
    else:
        conf_ids = [
            int(c)
            for c in allchem.EmbedMultipleConfs(
                mol, numConfs=opts.num_confs, params=params
            )
        ]
        if not conf_ids:
            if hasattr(params, "useRandomCoords"):
                params.useRandomCoords = True
            conf_ids = [
                int(c)
                for c in allchem.EmbedMultipleConfs(
                    mol, numConfs=opts.num_confs, params=params
                )
            ]
        if not conf_ids:
            raise SmilesError(
                f"RDKit could not generate 3D conformers for SMILES {smiles_label!r}"
            )

    evaluated: list[tuple[int, float | None, str]] = []
    for cid in conf_ids:
        energy, used_ff = _optimize_conformer(allchem, mol, cid, opts)
        evaluated.append((cid, energy, used_ff))

    if len(evaluated) > 1:
        evaluated.sort(
            key=lambda item: (
                item[1] is None,
                item[1] if item[1] is not None else 0.0,
                item[0],
            )
        )

    mol_atoms = list(mol.GetAtoms())
    symbols = [atom.GetSymbol() for atom in mol_atoms]
    map_nums = [
        int(atom.GetAtomMapNum()) if hasattr(atom, "GetAtomMapNum") else 0
        for atom in mol_atoms
    ]
    has_maps = any(m > 0 for m in map_nums)
    natoms = mol.GetNumAtoms()
    frames: list[Atoms] = []
    for rank, (cid, energy, used_ff) in enumerate(evaluated):
        conf = mol.GetConformer(cid)
        positions = []
        for idx in range(natoms):
            pos = conf.GetAtomPosition(idx)
            positions.append([float(pos.x), float(pos.y), float(pos.z)])
        atoms = Atoms(symbols=symbols, positions=positions)
        if has_maps:
            atoms.set_array("atom_map_num", np.asarray(map_nums, dtype=int))
        method_label = (
            f"RDKit {opts.embedding} + {used_ff}"
            if used_ff != "none"
            else f"RDKit {opts.embedding}"
        )
        atoms.info["smiles"] = smiles_label
        atoms.info["conformer_method"] = method_label
        if energy is not None:
            atoms.info["ff_energy_kcal_mol"] = round(energy, 4)
        if len(evaluated) > 1:
            atoms.info["conformer_index"] = rank
        frames.append(atoms)
    return frames


def smiles_to_atoms(
    smiles: str,
    options: SmilesOptions | None = None,
) -> list[Atoms]:
    """Convert one SMILES string (single or dot-separated mixture) into 3D ASE ``Atoms``.

    When ``smiles`` contains multiple disconnected fragments (``A.B``), each
    fragment is embedded and optimized independently. With
    ``separate_fragments=False`` (default), fragments are packed along the
    x-axis with a 3.0 Å bounding-box gap into one ``Atoms`` object per
    conformer. With ``separate_fragments=True``, each fragment is returned as
    its own ``Atoms`` frame.
    """
    cleaned = str(smiles or "").strip()
    if not cleaned:
        raise SmilesError("SMILES string is empty")
    opts = options if options is not None else SmilesOptions()

    try:
        from rdkit import Chem
        from rdkit.Chem import AllChem
    except ImportError as error:
        raise SmilesError(SMILES_INSTALL) from error

    mol = _parse_rdkit_mol(Chem, cleaned, keep_explicit_hs=opts.add_hs)
    if mol is None:
        raise SmilesError(f"Invalid SMILES string: {cleaned!r}")

    get_frags = getattr(Chem, "GetMolFrags", None)
    if get_frags is not None:
        frags = list(get_frags(mol, asMols=True, sanitizeFrags=True))
    else:
        frags = [mol]

    if len(frags) <= 1:
        return _embed_single_mol(Chem, AllChem, mol, cleaned, opts)

    mol_to_smiles = getattr(Chem, "MolToSmiles", None)
    frag_results: list[tuple[str, list[Atoms]]] = []
    for frag in frags:
        frag_smi = (
            mol_to_smiles(frag) if mol_to_smiles is not None else cleaned
        )
        frag_frames = _embed_single_mol(Chem, AllChem, frag, frag_smi, opts)
        frag_results.append((frag_smi, frag_frames))

    if opts.separate_fragments:
        separate: list[Atoms] = []
        n_frags = len(frag_results)
        for frag_idx, (frag_smi, frag_frames) in enumerate(frag_results):
            for atoms in frag_frames:
                atoms.info["smiles"] = frag_smi
                atoms.info["parent_smiles"] = cleaned
                atoms.info["fragment_index"] = frag_idx
                atoms.info["fragment_count"] = n_frags
                separate.append(atoms)
        return separate

    max_confs = max(len(frag_frames) for _, frag_frames in frag_results)
    packed_frames: list[Atoms] = []
    for conf_idx in range(max_confs):
        chosen = [
            frag_frames[min(conf_idx, len(frag_frames) - 1)]
            for _, frag_frames in frag_results
        ]
        packed = _pack_fragments(chosen, gap=3.0)
        methods = list(
            dict.fromkeys(
                str(
                    frag.info.get(
                        "conformer_method", f"RDKit {opts.embedding}"
                    )
                )
                for frag in chosen
            )
        )
        packed.info["smiles"] = cleaned
        packed.info["conformer_method"] = (
            methods[0] if len(methods) == 1 else "; ".join(methods)
        )
        packed.info["fragment_count"] = len(chosen)
        energies = [frag.info.get("ff_energy_kcal_mol") for frag in chosen]
        if all(e is not None for e in energies):
            packed.info["ff_energy_kcal_mol"] = round(
                sum(float(e) for e in energies), 4
            )
        if max_confs > 1:
            packed.info["conformer_index"] = conf_idx
        packed_frames.append(packed)
    return packed_frames


def reaction_smiles_to_atoms(
    rxn_smiles: str,
    options: SmilesOptions | None = None,
) -> list[tuple[str, Atoms]]:
    """Convert a reaction SMILES into ``[("reactants", Atoms), ("products", Atoms)]``.

    If agents are present (``Reactants>Agents>Products``), also includes
    ``("agents", Atoms)``. Reactants and products are embedded and packed
    independently, atom-map reordered so mapped atoms share leading indices,
    and products are rigidly Kabsch-aligned (``det(R) = +1``) onto reactants.
    """
    cleaned = str(rxn_smiles or "").strip()
    reactants_smi, agents_smi, products_smi = parse_reaction_smiles(cleaned)
    opts = options if options is not None else SmilesOptions()
    side_opts = replace(opts, separate_fragments=False)

    reactants = smiles_to_atoms(reactants_smi, side_opts)[0]
    products = smiles_to_atoms(products_smi, side_opts)[0]
    reactants, products = _align_reaction_atoms(reactants, products)

    def _stamp(atoms: Atoms, role: str, side_smi: str) -> Atoms:
        base_method = str(
            atoms.info.get("conformer_method", f"RDKit {opts.embedding}")
        )
        atoms.info["reaction_role"] = role
        atoms.info["smiles"] = side_smi
        atoms.info["reaction_smiles"] = cleaned
        atoms.info["conformer_method"] = (
            f"{base_method} (RDKit reaction {role} conformer, not DFT/NEB)"
        )
        return atoms

    result: list[tuple[str, Atoms]] = [
        ("reactants", _stamp(reactants, "reactants", reactants_smi)),
        ("products", _stamp(products, "products", products_smi)),
    ]
    if agents_smi:
        agents = smiles_to_atoms(agents_smi, side_opts)[0]
        result.append(("agents", _stamp(agents, "agents", agents_smi)))
    return result


def parse_smi_file(path: Path) -> list[tuple[str, str]]:
    """Parse a ``.smi`` / ``.smiles`` file into ``[(smiles, name), ...]``.

    Ignores blank lines and ``#`` comment lines. Each non-empty line is split
    into ``SMILES`` and an optional whitespace-separated name.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise SmilesError(f"cannot read {path.name}: {error}") from error

    entries: list[tuple[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        smi = parts[0]
        entry_name = parts[1].strip() if len(parts) > 1 else ""
        entries.append((smi, entry_name))
    return entries


def _options_dict(opts: SmilesOptions) -> dict[str, Any]:
    return {
        "add_hs": opts.add_hs,
        "embedding": opts.embedding,
        "force_field": opts.force_field,
        "max_iters": opts.max_iters,
        "num_confs": opts.num_confs,
        "seed": opts.seed,
        "use_small_ring_torsions": opts.use_small_ring_torsions,
        "use_macrocycle_torsions": opts.use_macrocycle_torsions,
        "separate_fragments": opts.separate_fragments,
    }


def load_smiles_string(
    ledger: AtomsLedger,
    smiles: str,
    *,
    options: SmilesOptions | None = None,
    name: str | None = None,
) -> Aggregation:
    """Generate 3D conformer(s) from ``smiles`` (single, mixture, or reaction) into ``ledger``."""
    cleaned = str(smiles or "").strip()
    opts = options if options is not None else SmilesOptions()
    label = (name or "").strip() or (
        cleaned if len(cleaned) <= 48 else f"{cleaned[:45]}..."
    )
    source = StructureSourceSpec(kind="smiles", name=label, tool="rdkit")

    if is_reaction_smiles(cleaned):
        role_frames = reaction_smiles_to_atoms(cleaned, opts)
        records = []
        for role, atoms in role_frames:
            metadata: dict[str, Any] = {
                "smiles": atoms.info.get("smiles", cleaned),
                "reaction_smiles": cleaned,
                "reaction_role": role,
                "conformer_method": atoms.info.get("conformer_method"),
            }
            if "ff_energy_kcal_mol" in atoms.info:
                metadata["ff_energy_kcal_mol"] = atoms.info[
                    "ff_energy_kcal_mol"
                ]
            provenance = Provenance(
                created_by=CREATED_BY,
                purpose=f"RDKit 3D {role} conformer generated from reaction SMILES",
                tags=(f"reaction:{role}",),
                metadata=metadata,
            )
            records.append({"atoms": atoms, "provenance": provenance})

        structure_ids = ledger.add_structures(
            records, source_spec=source, allow_equivalent_atoms=True
        )
        members = [AggregationMemberInput(sid, None) for sid in structure_ids]
        role_to_id = {
            role: sid
            for (role, _), sid in zip(role_frames, structure_ids, strict=True)
        }
        method_desc = role_frames[0][1].info.get(
            "conformer_method", f"RDKit {opts.embedding}"
        )
        agg_metadata: dict[str, Any] = {
            "smiles": cleaned,
            "is_reaction": True,
            "reactants_id": role_to_id["reactants"],
            "products_id": role_to_id["products"],
            "conformer_method": method_desc,
            "conformer_count": len(role_frames),
            "rdkit_options": _options_dict(opts),
        }
        if "agents" in role_to_id:
            agg_metadata["agents_id"] = role_to_id["agents"]
        return ledger.create_aggregation(
            name=label,
            description=(
                f"RDKit 3D reaction conformers ({method_desc}) from SMILES: {cleaned}"
            ),
            members=members,
            metadata=agg_metadata,
        )

    frames = smiles_to_atoms(cleaned, opts)
    records = []
    for idx, atoms in enumerate(frames):
        tags_list: list[str] = []
        if "fragment_index" in atoms.info:
            tags_list.append(f"fragment:{atoms.info['fragment_index']}")
        if len(frames) > 1 and "fragment_index" not in atoms.info:
            tags_list.append(f"conformer:{idx}")
        elif "conformer_index" in atoms.info:
            tags_list.append(f"conformer:{atoms.info['conformer_index']}")
        metadata = {
            "smiles": atoms.info.get("smiles", cleaned),
            "conformer_method": atoms.info.get("conformer_method"),
            "conformer_index": idx,
        }
        if "fragment_index" in atoms.info:
            metadata["fragment_index"] = atoms.info["fragment_index"]
        if "ff_energy_kcal_mol" in atoms.info:
            metadata["ff_energy_kcal_mol"] = atoms.info["ff_energy_kcal_mol"]
        provenance = Provenance(
            created_by=CREATED_BY,
            purpose=(
                f"RDKit 3D fragment {atoms.info['fragment_index'] + 1} of "
                f"{atoms.info.get('fragment_count', len(frames))} from SMILES"
                if "fragment_index" in atoms.info
                else (
                    f"RDKit 3D conformer {idx + 1} of {len(frames)} from SMILES"
                    if len(frames) > 1
                    else "RDKit 3D conformer generated from SMILES"
                )
            ),
            tags=tuple(tags_list),
            metadata=metadata,
        )
        records.append({"atoms": atoms, "provenance": provenance})

    structure_ids = ledger.add_structures(
        records, source_spec=source, allow_equivalent_atoms=True
    )
    members = [AggregationMemberInput(sid, None) for sid in structure_ids]
    method_desc = frames[0].info.get(
        "conformer_method", f"RDKit {opts.embedding}"
    )
    description = (
        f"RDKit 3D conformers ({len(frames)}, {method_desc}) from SMILES: {cleaned}"
        if len(frames) > 1
        else f"RDKit 3D conformer ({method_desc}) from SMILES: {cleaned}"
    )
    return ledger.create_aggregation(
        name=label,
        description=description,
        members=members,
        metadata={
            "smiles": cleaned,
            "conformer_method": method_desc,
            "conformer_count": len(frames),
            "rdkit_options": _options_dict(opts),
        },
    )


def load_smi_file(
    ledger: AtomsLedger,
    path: Path,
    *,
    options: SmilesOptions | None = None,
    frames: str | None = None,
    name: str | None = None,
) -> Aggregation:
    """Load a ``.smi`` / ``.smiles`` file into ``ledger`` via RDKit 3D embedding.

    Respects ``MAX_FRAMES`` (raising :class:`TooManyFramesError`) and ASE's
    ``frames`` slice syntax via :func:`frame_selection`.
    """
    entries = parse_smi_file(path)
    if not entries:
        raise SmilesError(f"{path.name} contains no SMILES entries")

    total = len(entries)
    selection = frame_selection(frames) if frames is not None else None
    if selection is None and total > MAX_FRAMES:
        raise _too_many(path, total)
    if selection is not None:
        chosen = _chosen(total, selection)
        if len(chosen) > MAX_FRAMES:
            raise _too_many(path, total)
        selected = [(idx, entries[idx]) for idx in chosen]
    else:
        selected = list(enumerate(entries))

    if not selected:
        raise SmilesError(
            f"--frames {frames} picks none of the {total} entries of {path.name}"
        )

    opts = options if options is not None else SmilesOptions()

    source = StructureSourceSpec(
        kind="file", name=name or path.name, tool="rdkit"
    )
    records = []
    for line_idx, (smi, entry_name) in selected:
        try:
            if is_reaction_smiles(smi):
                generated = [
                    atoms for _, atoms in reaction_smiles_to_atoms(smi, opts)
                ]
            else:
                generated = smiles_to_atoms(smi, opts)
        except SmilesError as error:
            if str(error) == SMILES_INSTALL:
                raise
            raise SmilesError(
                f"{path.name} entry {line_idx + 1}: {error}"
            ) from error
        for conf_idx, atoms in enumerate(generated):
            if entry_name:
                atoms.info["name"] = entry_name
            tags: list[str] = []
            if selection is not None:
                tags.append(f"frame:{line_idx}")
            if len(generated) > 1:
                tags.append(f"conformer:{conf_idx}")
            metadata: dict[str, Any] = {
                "file": str(path),
                "frame": line_idx,
                "smiles": smi,
                "conformer_method": atoms.info.get("conformer_method"),
            }
            if entry_name:
                metadata["name"] = entry_name
            if "ff_energy_kcal_mol" in atoms.info:
                metadata["ff_energy_kcal_mol"] = atoms.info[
                    "ff_energy_kcal_mol"
                ]
            provenance = Provenance(
                created_by=CREATED_BY,
                purpose=(
                    f"entry {line_idx + 1} ({entry_name}) of {path.name}"
                    if entry_name
                    else f"entry {line_idx + 1} of {path.name}"
                ),
                tags=tuple(tags),
                metadata=metadata,
            )
            records.append({"atoms": atoms, "provenance": provenance})

    structure_ids = ledger.add_structures(
        records, source_spec=source, allow_equivalent_atoms=True
    )
    members = [AggregationMemberInput(sid, None) for sid in structure_ids]
    picked = (
        f"Entries {frames} of {total}" if selection is not None else "Entries"
    )
    return ledger.create_aggregation(
        name=name or path.name,
        description=f"{picked} of {path}, generated with RDKit",
        members=members,
        metadata={
            "file": str(path),
            "frames": len(records),
            **(
                {"selection": frames, "file_frames": total}
                if selection is not None
                else {}
            ),
        },
    )
