"""Unit and HTTP API tests for SMILES / .smi 3D structure generation."""

from __future__ import annotations

import base64
import json
import sys
import threading
import types
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

import numpy as np
import pytest
from ase import Atoms
from web_access_helpers import bare_opener

from stoms.atomsledger import AtomsLedger
from stoms.desktop.app import build_desktop_server
from stoms.desktop.plugins import PLUGINS
from stoms.web.access import AccessOptions
from stoms.web.extxyz import TooManyFramesError
from stoms.web.server import create_empty_server
from stoms.web.smiles import (
    SMILES_INSTALL,
    SmilesError,
    SmilesOptions,
    _align_reaction_atoms,
    _kabsch_align,
    _pack_fragments,
    is_reaction_smiles,
    is_smi_name,
    is_smi_path,
    load_smi_file,
    load_smiles_string,
    parse_reaction_smiles,
    parse_smi_file,
    reaction_smiles_to_atoms,
    smiles_available,
    smiles_to_atoms,
)


def _http_json(
    url: str,
    *,
    token: str | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"token {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers)
    try:
        with bare_opener().open(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _dummy_water(smiles: str = "O", conf_idx: int = 0) -> Atoms:
    atoms = Atoms(
        symbols=["O", "H", "H"],
        positions=[
            [0.0, 0.0, 0.0],
            [0.757, 0.586, 0.0],
            [-0.757, 0.586, 0.0],
        ],
    )
    atoms.info["smiles"] = smiles
    atoms.info["conformer_method"] = "RDKit ETKDGv3 + MMFF94"
    atoms.info["ff_energy_kcal_mol"] = -1.25 + conf_idx
    return atoms


# ------------------------------------------------------------------ Options


def test_smiles_options_defaults_and_from_mapping() -> None:
    opts = SmilesOptions()
    assert opts.add_hs is True
    assert opts.embedding == "ETKDGv3"
    assert opts.force_field == "MMFF94"
    assert opts.max_iters == 200
    assert opts.num_confs == 1
    assert opts.seed == 42
    assert opts.use_small_ring_torsions is True
    assert opts.use_macrocycle_torsions is True
    assert opts.separate_fragments is False

    parsed = SmilesOptions.from_mapping(
        {
            "add_hs": False,
            "embedding": "KDG",
            "force_field": "UFF",
            "max_iters": 500,
            "num_confs": 5,
            "seed": "",
            "use_small_ring_torsions": False,
            "use_macrocycle_torsions": False,
            "separate_fragments": True,
        }
    )
    assert parsed == SmilesOptions(
        add_hs=False,
        embedding="KDG",
        force_field="UFF",
        max_iters=500,
        num_confs=5,
        seed=None,
        use_small_ring_torsions=False,
        use_macrocycle_torsions=False,
        separate_fragments=True,
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"embedding": "BAD"},
        {"force_field": "DFT"},
        {"max_iters": 0},
        {"max_iters": 5001},
        {"num_confs": 0},
        {"num_confs": 101},
        {"seed": -1},
        {"add_hs": "yes"},
        {"separate_fragments": "yes"},
        {"max_iters": True},
        {"num_confs": False},
    ],
)
def test_smiles_options_validation_rejects_invalid(
    kwargs: dict[str, Any],
) -> None:
    with pytest.raises(SmilesError):
        SmilesOptions(**kwargs)


# ------------------------------------------------------------------ .smi parsing


def test_is_smi_path_and_parse_smi_file(tmp_path: Path) -> None:
    assert is_smi_path(Path("mols.smi"))
    assert is_smi_path(Path("mols.SMILES"))
    assert not is_smi_path(Path("mols.xyz"))
    assert is_smi_name("batch.smi")
    assert not is_smi_name("batch.cif")

    smi_file = tmp_path / "molecules.smi"
    smi_file.write_text(
        "# Comment line\n"
        "\n"
        "CCO ethanol\n"
        "O\n"
        "  CC(=O)Oc1ccccc1C(=O)O   aspirin molecule  \n"
        "   # indented comment\n",
        encoding="utf-8",
    )
    assert parse_smi_file(smi_file) == [
        ("CCO", "ethanol"),
        ("O", ""),
        ("CC(=O)Oc1ccccc1C(=O)O", "aspirin molecule"),
    ]


# ------------------------------------------------------------------ Mocked RDKit


def _install_fake_rdkit(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mmff_has_params: bool = True,
    conf_energies: dict[int, float] | None = None,
) -> dict[str, Any]:
    """Install a lightweight fake `rdkit` module into `sys.modules`."""
    calls: dict[str, Any] = {"params": None, "minimized_ff": []}
    energies = conf_energies or {0: 12.5, 1: 4.2, 2: 8.9}

    class FakePos:
        def __init__(self, x: float, y: float, z: float) -> None:
            self.x, self.y, self.z = x, y, z

    class FakeAtom:
        def __init__(self, sym: str) -> None:
            self._sym = sym

        def GetSymbol(self) -> str:
            return self._sym

    class FakeConf:
        def __init__(self, cid: int) -> None:
            self.cid = cid

        def GetAtomPosition(self, idx: int) -> FakePos:
            return FakePos(float(idx) + self.cid * 0.1, 0.0, 0.0)

    class FakeMol:
        def __init__(self, smiles: str) -> None:
            self.smiles = smiles
            self.atoms = [FakeAtom("O")]

        def GetAtoms(self) -> list[FakeAtom]:
            return self.atoms

        def GetNumAtoms(self) -> int:
            return len(self.atoms)

        def GetConformer(self, cid: int) -> FakeConf:
            return FakeConf(cid)

    class FakeParams:
        def __init__(self, name: str) -> None:
            self.name = name
            self.randomSeed = -1
            self.useSmallRingTorsions = True
            self.useMacrocycleTorsions = True
            self.useRandomCoords = False

    class FakeFF:
        def __init__(self, name: str, cid: int) -> None:
            self.name = name
            self.cid = cid

        def Minimize(self, maxIts: int = 200) -> int:
            calls["minimized_ff"].append((self.name, self.cid, maxIts))
            return 0

        def CalcEnergy(self) -> float:
            return energies.get(self.cid, 1.0)

    chem = types.ModuleType("rdkit.Chem")
    allchem = types.ModuleType("rdkit.Chem.AllChem")

    def mol_from_smiles(s: str) -> FakeMol | None:
        if s == "INVALID":
            return None
        return FakeMol(s)

    def add_hs(mol: FakeMol) -> FakeMol:
        mol.atoms.extend([FakeAtom("H"), FakeAtom("H")])
        return mol

    chem.MolFromSmiles = mol_from_smiles  # type: ignore[attr-defined]
    chem.AddHs = add_hs  # type: ignore[attr-defined]

    for emb in ("ETKDGv3", "ETKDGv2", "ETKDG", "KDG", "EmbedParameters"):
        setattr(allchem, emb, lambda name=emb: FakeParams(name))

    def embed_molecule(mol: FakeMol, params: FakeParams) -> int:
        calls["params"] = params
        return 0

    def embed_multiple(
        mol: FakeMol, numConfs: int, params: FakeParams
    ) -> list[int]:
        calls["params"] = params
        return list(range(numConfs))

    allchem.EmbedMolecule = embed_molecule  # type: ignore[attr-defined]
    allchem.EmbedMultipleConfs = embed_multiple  # type: ignore[attr-defined]
    allchem.MMFFHasAllMoleculeParams = lambda mol: mmff_has_params  # type: ignore[attr-defined]
    allchem.MMFFGetMoleculeProperties = (  # type: ignore[attr-defined]
        lambda mol, mmffVariant="MMFF94": {"variant": mmffVariant}
    )
    allchem.MMFFGetMoleculeForceField = (  # type: ignore[attr-defined]
        lambda mol, props, confId=0: FakeFF(props["variant"], confId)
    )
    allchem.UFFGetMoleculeForceField = (  # type: ignore[attr-defined]
        lambda mol, confId=0: FakeFF("UFF", confId)
    )

    rdkit_pkg = types.ModuleType("rdkit")
    rdkit_pkg.Chem = chem  # type: ignore[attr-defined]
    chem.AllChem = allchem  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "rdkit", rdkit_pkg)
    monkeypatch.setitem(sys.modules, "rdkit.Chem", chem)
    monkeypatch.setitem(sys.modules, "rdkit.Chem.AllChem", allchem)
    return calls


def test_smiles_to_atoms_missing_rdkit_gives_install_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "rdkit", None)  # type: ignore[arg-type]
    assert not smiles_available()
    with pytest.raises(SmilesError) as exc:
        smiles_to_atoms("CCO")
    assert SMILES_INSTALL in str(exc.value)


def test_smiles_to_atoms_single_and_multiconf_sorting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_fake_rdkit(
        monkeypatch,
        mmff_has_params=True,
        conf_energies={0: 15.0, 1: 3.5, 2: 9.2},
    )
    assert smiles_available()

    frames = smiles_to_atoms(
        "O",
        SmilesOptions(
            num_confs=3,
            embedding="ETKDGv3",
            force_field="MMFF94",
            max_iters=300,
            seed=7,
        ),
    )
    assert len(frames) == 3
    assert [f.info["ff_energy_kcal_mol"] for f in frames] == [3.5, 9.2, 15.0]
    assert [f.info["conformer_index"] for f in frames] == [0, 1, 2]
    assert all(f.calc is None for f in frames)
    assert frames[0].info["smiles"] == "O"
    assert frames[0].info["conformer_method"] == "RDKit ETKDGv3 + MMFF94"
    assert calls["params"].randomSeed == 7

    # Invalid SMILES raises SmilesError.
    with pytest.raises(SmilesError, match="Invalid SMILES"):
        smiles_to_atoms("INVALID")


def test_smiles_to_atoms_mmff94_falls_back_to_uff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_rdkit(monkeypatch, mmff_has_params=False)
    frames = smiles_to_atoms("O", SmilesOptions(force_field="MMFF94"))
    assert len(frames) == 1
    assert "UFF (fallback from MMFF94)" in frames[0].info["conformer_method"]


def test_smiles_to_atoms_no_force_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_rdkit(monkeypatch)
    frames = smiles_to_atoms("O", SmilesOptions(force_field="none"))
    assert len(frames) == 1
    assert "ff_energy_kcal_mol" not in frames[0].info
    assert frames[0].info["conformer_method"] == "RDKit ETKDGv3"


@pytest.mark.skipif(not smiles_available(), reason="rdkit is not installed")
def test_smiles_to_atoms_real_rdkit() -> None:
    frames = smiles_to_atoms("CCO", SmilesOptions(num_confs=2, seed=42))
    assert len(frames) == 2
    assert frames[0].get_chemical_formula() == "C2H6O"
    assert (
        frames[0].info["ff_energy_kcal_mol"]
        <= frames[1].info["ff_energy_kcal_mol"]
    )
    assert frames[0].calc is None


# ------------------------------------------------------------------ load_smi_file


def test_load_smi_file_slice_and_too_many_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    smi_file = tmp_path / "batch.smi"
    smi_file.write_text(
        "# header\nO water\nCCO ethanol\nC methane\nCC ethane\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "stoms.web.smiles.smiles_to_atoms",
        lambda smi, opts=None: [_dummy_water(smi)],
    )
    monkeypatch.setattr("stoms.web.smiles.MAX_FRAMES", 3)
    monkeypatch.setattr("stoms.web.extxyz.MAX_FRAMES", 3)

    ledger = AtomsLedger(tmp_path / "test.ledger")
    with pytest.raises(TooManyFramesError) as exc:
        load_smi_file(ledger, smi_file)
    assert exc.value.total_frames == 4
    assert exc.value.max_frames == 3

    agg = load_smi_file(ledger, smi_file, frames="::2")
    assert len(agg.members) == 2
    assert all(m.evaluation_id is None for m in agg.members)


def test_load_smiles_string_no_fake_evaluations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "stoms.web.smiles.smiles_to_atoms",
        lambda smi, opts=None: [_dummy_water(smi, 0), _dummy_water(smi, 1)],
    )
    ledger = AtomsLedger(tmp_path / "test.ledger")
    agg = load_smiles_string(
        ledger, "O", options=SmilesOptions(num_confs=2), name="water"
    )
    assert agg.name == "water"
    assert len(agg.members) == 2
    assert all(m.evaluation_id is None for m in agg.members)


# ------------------------------------------------------------------ HTTP API & Desktop


def test_http_from_smiles_and_smi_upload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = create_empty_server(host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"

        # /api/ledger reports smiles_available bool.
        status, overview = _http_json(f"{base}/api/ledger", token=server.token)
        assert status == 200
        assert isinstance(overview["smiles_available"], bool)

        # Missing RDKit returns HTTP 400 with install hint.
        monkeypatch.setitem(sys.modules, "rdkit", None)  # type: ignore[arg-type]
        status, err = _http_json(
            f"{base}/api/structures/from-smiles",
            token=server.token,
            payload={"smiles": "CCO"},
        )
        assert status == 400
        assert "stoms[smiles]" in err["error"]

        # With mocked smiles_to_atoms, POST /api/structures/from-smiles succeeds.
        monkeypatch.setattr(
            "stoms.web.smiles.smiles_to_atoms",
            lambda smi, opts=None: [_dummy_water(smi)],
        )
        status, added = _http_json(
            f"{base}/api/structures/from-smiles",
            token=server.token,
            payload={
                "smiles": "O",
                "name": "Water",
                "embedding": "ETKDGv3",
                "force_field": "MMFF94",
                "num_confs": 1,
                "seed": 42,
            },
        )
        assert status == 200
        assert added["name"] == "Water"
        assert added["member_count"] == 1
        assert len(added["structure_ids"]) == 1

        sid = added["structure_ids"][0]
        status, struct = _http_json(
            f"{base}/api/structures/{sid}", token=server.token
        )
        assert status == 200
        assert struct["formula"] == "H2O"
        assert struct["evaluations"] == []

        # Uploading a .smi file via /api/structures/add works too.
        smi_bytes = b"# test\nO water\nCCO ethanol\n"
        status, uploaded = _http_json(
            f"{base}/api/structures/add",
            token=server.token,
            payload={
                "name": "batch.smi",
                "data": base64.b64encode(smi_bytes).decode("ascii"),
            },
        )
        assert status == 200
        assert uploaded["member_count"] == 2
        assert len(uploaded["structure_ids"]) == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_from_smiles_respects_can_add_false() -> None:
    server = create_empty_server(
        host="127.0.0.1",
        port=0,
        access=AccessOptions(uploads=False),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        status, body = _http_json(
            f"{base}/api/structures/from-smiles",
            token=server.token,
            payload={"smiles": "O"},
        )
        assert status == 403
        assert "off" in body["error"].lower()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_desktop_plugin_registry_and_smi_single_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "smiles" in PLUGINS
    spec = PLUGINS["smiles"]
    assert spec.packages == ("rdkit",)
    assert spec.probe_modules == ("rdkit.Chem",)

    smi_file = tmp_path / "water.smi"
    smi_file.write_text("O water\n", encoding="utf-8")
    monkeypatch.setattr(
        "stoms.web.smiles.smiles_to_atoms",
        lambda smi, opts=None: [_dummy_water(smi)],
    )
    server, page, title = build_desktop_server([smi_file])
    try:
        assert page.startswith("#/structures/")
        assert "water.smi" in title
    finally:
        server.server_close()


# ------------------------------------------------------------------ Multi-fragment & Reactions


def test_pack_fragments_spacing_and_atom_map_preservation() -> None:
    frag_a = Atoms(
        symbols=["C", "O"],
        positions=[[10.0, 5.0, -3.0], [11.4, 7.0, -1.0]],
    )
    frag_a.set_array("atom_map_num", np.array([1, 4], dtype=int))

    frag_b = Atoms(
        symbols=["S", "H"],
        positions=[[-2.0, 10.0, 8.0], [-0.5, 10.0, 8.0]],
    )
    frag_b.set_array("atom_map_num", np.array([2, 3], dtype=int))

    packed = _pack_fragments([frag_a, frag_b], gap=3.0)
    assert packed.get_chemical_symbols() == ["C", "O", "S", "H"]
    assert list(packed.arrays["atom_map_num"]) == [1, 4, 2, 3]

    pos = packed.get_positions()
    # Non-overlapping x bounding-box gap of 3.0 Å between frag_a and frag_b.
    max_x_a = float(pos[:2, 0].max())
    min_x_b = float(pos[2:, 0].min())
    assert min_x_b - max_x_a == pytest.approx(3.0, abs=1e-9)

    # Each fragment's y/z centroid is centered at 0.
    assert np.allclose(pos[:2, 1:].mean(axis=0), [0.0, 0.0], atol=1e-9)
    assert np.allclose(pos[2:, 1:].mean(axis=0), [0.0, 0.0], atol=1e-9)

    # Empty sequence returns empty Atoms.
    assert len(_pack_fragments([])) == 0


def test_kabsch_align_proper_rotation_preserves_chirality() -> None:
    # Asymmetric chiral tetrahedron (4 non-coplanar points).
    target = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.5, 0.0, 0.0],
            [0.3, 1.4, 0.0],
            [0.2, 0.4, 1.3],
        ],
        dtype=float,
    )

    # Apply a known proper rotation (det = +1) and translation.
    theta = np.deg2rad(73.0)
    rot_z = np.array(
        [
            [np.cos(theta), -np.sin(theta), 0.0],
            [np.sin(theta), np.cos(theta), 0.0],
            [0.0, 0.0, 1.0],
        ]
    )
    phi = np.deg2rad(41.0)
    rot_x = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, np.cos(phi), -np.sin(phi)],
            [0.0, np.sin(phi), np.cos(phi)],
        ]
    )
    proper_rot = rot_z @ rot_x
    assert np.linalg.det(proper_rot) == pytest.approx(1.0)

    mobile = target @ proper_rot.T + np.array([12.0, -7.5, 3.2])
    aligned = _kabsch_align(mobile, target)
    rmsd = float(np.sqrt(np.mean(np.sum((aligned - target) ** 2, axis=1))))
    assert rmsd == pytest.approx(0.0, abs=1e-10)

    # Mirror-reflected (opposite enantiomer) MUST NOT be reflected back to 0 RMSD!
    mirror = target.copy()
    mirror[:, 2] *= -1.0

    def _signed_volume(pts: np.ndarray) -> float:
        return float(
            np.linalg.det(
                np.vstack([pts[1] - pts[0], pts[2] - pts[0], pts[3] - pts[0]])
            )
        )

    assert _signed_volume(mirror) == pytest.approx(-_signed_volume(target))
    aligned_mirror = _kabsch_align(mirror, target)
    # Chirality (sign of signed volume) is strictly preserved (det(R) = +1).
    assert _signed_volume(aligned_mirror) == pytest.approx(
        _signed_volume(mirror), rel=1e-6
    )
    mirror_rmsd = float(
        np.sqrt(np.mean(np.sum((aligned_mirror - target) ** 2, axis=1)))
    )
    assert mirror_rmsd > 0.3


def test_parse_reaction_smiles_valid_and_invalid() -> None:
    assert is_reaction_smiles("CBr.[OH-]>>CO.[Br-]")
    assert is_reaction_smiles("A>B>C")
    assert not is_reaction_smiles("CCO")
    assert not is_reaction_smiles("Na+.Cl-")

    assert parse_reaction_smiles("CBr.[OH-]>>CO.[Br-]") == (
        "CBr.[OH-]",
        "",
        "CO.[Br-]",
    )
    assert parse_reaction_smiles(" A . B > [Na+] > C . D ") == (
        "A . B",
        "[Na+]",
        "C . D",
    )

    for bad in ("", "CCO", "A>B", "A>>>B", "A>B>C>D", ">>CO", "CBr>>", ">>"):
        with pytest.raises(SmilesError):
            parse_reaction_smiles(bad)


def test_reaction_atom_map_reordering_and_kabsch_alignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Reactants have atom maps [3, 1, 2, 0] (scrambled + one unmapped H).
    reactants = Atoms(
        symbols=["O", "C", "S", "H"],
        positions=[
            [0.0, 0.0, 0.0],
            [1.4, 0.0, 0.0],
            [0.2, 1.5, 0.0],
            [0.3, 0.4, 1.2],
        ],
    )
    reactants.set_array("atom_map_num", np.array([3, 1, 2, 0], dtype=int))

    # Products have atom maps [2, 3, 1, 0] and are rotated + translated.
    theta = np.deg2rad(90.0)
    rot = np.array(
        [
            [np.cos(theta), -np.sin(theta), 0.0],
            [np.sin(theta), np.cos(theta), 0.0],
            [0.0, 0.0, 1.0],
        ]
    )
    shift = np.array([5.0, -4.0, 2.0])
    # Positions ordered as [S(map 2), O(map 3), C(map 1), H(unmapped)]
    p_orig = np.array(
        [
            [0.2, 1.5, 0.0],
            [0.0, 0.0, 0.0],
            [1.4, 0.0, 0.0],
            [0.3, 0.4, 1.2],
        ]
    )
    products = Atoms(
        symbols=["S", "O", "C", "H"],
        positions=p_orig @ rot.T + shift,
    )
    products.set_array("atom_map_num", np.array([2, 3, 1, 0], dtype=int))

    aligned_r, aligned_p = _align_reaction_atoms(reactants, products)
    # Both reordered to map order [1, 2, 3, 0] -> symbols [C, S, O, H].
    assert list(aligned_r.arrays["atom_map_num"]) == [1, 2, 3, 0]
    assert list(aligned_p.arrays["atom_map_num"]) == [1, 2, 3, 0]
    assert aligned_r.get_chemical_symbols() == ["C", "S", "O", "H"]
    assert aligned_p.get_chemical_symbols() == ["C", "S", "O", "H"]
    assert np.allclose(
        aligned_p.get_positions(), aligned_r.get_positions(), atol=1e-9
    )

    # Also test reaction_smiles_to_atoms with mocked smiles_to_atoms (including agents).
    def fake_smiles_to_atoms(smi: str, opts: Any = None) -> list[Atoms]:
        if smi == "R":
            a = reactants.copy()
            a.info["conformer_method"] = "RDKit ETKDGv3 + MMFF94"
            return [a]
        if smi == "P":
            a = products.copy()
            a.info["conformer_method"] = "RDKit ETKDGv3 + MMFF94"
            return [a]
        return [_dummy_water(smi)]

    monkeypatch.setattr(
        "stoms.web.smiles.smiles_to_atoms", fake_smiles_to_atoms
    )
    out = reaction_smiles_to_atoms("R>O>P")
    assert [role for role, _ in out] == ["reactants", "products", "agents"]
    r_out, p_out = out[0][1], out[1][1]
    assert r_out.info["reaction_role"] == "reactants"
    assert p_out.info["reaction_role"] == "products"
    assert "not DFT/NEB" in r_out.info["conformer_method"]
    assert r_out.get_chemical_symbols() == p_out.get_chemical_symbols()
    assert np.allclose(p_out.get_positions(), r_out.get_positions(), atol=1e-9)


def test_http_from_smiles_reaction_returns_compare_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    r_atoms = _dummy_water("R")
    r_atoms.info["reaction_role"] = "reactants"
    p_atoms = _dummy_water("P")
    p_atoms.info["reaction_role"] = "products"

    monkeypatch.setattr(
        "stoms.web.smiles.reaction_smiles_to_atoms",
        lambda smi, opts=None: [("reactants", r_atoms), ("products", p_atoms)],
    )

    server = create_empty_server(host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        status, added = _http_json(
            f"{base}/api/structures/from-smiles",
            token=server.token,
            payload={"smiles": "R>>P", "name": "SN2 Reaction"},
        )
        assert status == 200
        assert added["is_reaction"] is True
        assert added["member_count"] == 2
        assert added["reactants_id"] == added["structure_ids"][0]
        assert added["products_id"] == added["structure_ids"][1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(not smiles_available(), reason="rdkit is not installed")
def test_multifragment_and_sn2_reaction_real_rdkit() -> None:
    # 1. Multi-fragment SMILES: packed vs separate frames.
    packed = smiles_to_atoms("CCO.O", SmilesOptions(seed=42))
    assert len(packed) == 1
    assert packed[0].get_chemical_formula() == "C2H8O2"

    separate = smiles_to_atoms(
        "CCO.O", SmilesOptions(seed=42, separate_fragments=True)
    )
    assert len(separate) == 2
    assert {f.get_chemical_formula() for f in separate} == {"C2H6O", "H2O"}

    # 2. User's exact S_N2 reaction SMILES with stereochemical inversion.
    sn2_smiles = (
        "[C@:1](-[C:12](-[H:13])(-[H:14])-[C:15](-[H:16])(-[H:17])-[H:18])"
        "(-[H:19])(-[H:20])-[O:4]-[S:5](=[O:6])(=[O:7])-[C:8](-[F:9])(-[F:10])-[F:11]"
        ".[S-:2]-[H:3]"
        ">>"
        "[C@@:1](-[C:12](-[H:13])(-[H:14])-[C:15](-[H:16])(-[H:17])-[H:18])"
        "(-[H:19])(-[H:20])-[S:2]-[H:3]"
        ".[O-:4]-[S:5](=[O:6])(=[O:7])-[C:8](-[F:9])(-[F:10])-[F:11]"
    )
    result = reaction_smiles_to_atoms(sn2_smiles, SmilesOptions(seed=42))
    assert [role for role, _ in result] == ["reactants", "products"]
    reactants, products = result[0][1], result[1][1]

    # All 20 mapped atoms preserved and aligned in exact 1..20 index order.
    assert len(reactants) == 20
    assert len(products) == 20
    assert list(reactants.arrays["atom_map_num"]) == list(range(1, 21))
    assert list(products.arrays["atom_map_num"]) == list(range(1, 21))
    assert reactants.get_chemical_symbols() == products.get_chemical_symbols()
    assert np.all(np.isfinite(reactants.get_positions()))
    assert np.all(np.isfinite(products.get_positions()))
    assert reactants.calc is None
    assert products.calc is None
    assert reactants.info["reaction_role"] == "reactants"
    assert products.info["reaction_role"] == "products"
    assert "not DFT/NEB" in reactants.info["conformer_method"]
