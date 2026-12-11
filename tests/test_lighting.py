"""Lighting of the 2D renderer (viewer.js, run in Node; and its Python
settings): ambient occlusion, shadows and atom outlines."""

import re
from typing import Any

import pytest
from ase.build import bulk
from test_bond_search import _payload
from test_drawing_styles import THEME
from test_web_viewer import _evaluate

from stoms.viewer import view


def _copper() -> dict[str, Any]:
    return _payload(bulk("Cu", "fcc", a=3.6, cubic=True).repeat(2), "cu")


# The scene and display list of `structure` with these settings (JS
# assignments), top view at 20 px/Å, and its SVG.
def _lit(settings: str) -> str:
    return (
        " sharedView.R = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], sharedView.scale = 20,"
        f" {settings},"
        " (() => { const scene = buildScene(structure, { colour: (i, s) => elementColor(s) }, null);"
        f"   const list = displayList(scene, 400, 400, {THEME}, {{ tripod: false }});"
        "   const svg = panelsToSvg([{ stage: { clientWidth: 400, clientHeight: 400 }, scene }],"
        "     { transparent: true, tripod: false });"
        "   return { ao: scene.atoms.map((a) => a.ao ?? null),"
        "     kinds: list.map((p) => p.kind),"
        "     colours: list.filter((p) => p.kind === 'sphere').map((p) => p.colour),"
        "     base: scene.atoms.map((a) => a.colour),"
        "     shaded: scene.atoms.map((a) => occludedColour(a.colour, a.ao ?? 0,"
        "       viewerPrefs.appearance.occlusion)),"
        "     shadows: list.filter((p) => p.kind === 'shadow').map((p) => p.alpha),"
        "     outlines: list.filter((p) => p.kind === 'sphere').map((p) => p.outline),"
        "     svg }; })()"
    )


def _darkness(colour: str) -> int:
    return -sum(int(colour[k : k + 2], 16) for k in (1, 3, 5))


def test_default_drawing_is_unchanged() -> None:
    [drawn] = _evaluate(
        (_lit("viewerPrefs.style = 'space-filling'"), _copper())
    )
    assert set(drawn["ao"]) == {None}
    assert "shadow" not in drawn["kinds"]
    assert not any(drawn["outlines"])
    assert drawn["colours"] == [c for c in drawn["base"]]
    assert "stoms-shadow" not in drawn["svg"]


def test_occlusion_darkens_buried_atoms_most() -> None:
    [drawn] = _evaluate(
        (
            _lit(
                "viewerPrefs.style = 'space-filling',"
                " viewerPrefs.appearance.occlusion = 1"
            ),
            _copper(),
        )
    )
    ao = drawn["ao"]
    # Relative to the scene: the most open atom 0, the most buried 1.
    assert min(ao) == 0 and max(ao) == 1
    assert all(0 <= v <= 1 for v in ao)
    # The more buried, the darker; the most open keeps its element colour.
    pairs = sorted(zip(ao, drawn["shaded"], drawn["base"], strict=True))
    assert pairs[0][1] == pairs[0][2]
    assert _darkness(pairs[0][1]) < _darkness(pairs[-1][1])
    assert sorted(drawn["colours"]) == sorted(drawn["shaded"])
    # The SVG uses the same colours (one gradient per shade).
    assert drawn["svg"].count("<radialGradient") == len(set(drawn["colours"]))


def test_a_lone_layer_has_no_contrast_and_stays_unshaded() -> None:
    from ase import Atoms

    sheet = Atoms(
        "Cu4",
        positions=[[0, 0, 0], [2.5, 0, 0], [0, 2.5, 0], [2.5, 2.5, 0]],
        cell=[10, 10, 10],
    )
    [drawn] = _evaluate(
        (
            _lit("viewerPrefs.appearance.occlusion = 1"),
            _payload(sheet, "sheet"),
        )
    )
    assert drawn["ao"] == [0, 0, 0, 0]


def test_shadows_come_just_before_their_atoms() -> None:
    [drawn] = _evaluate(
        (
            _lit(
                "viewerPrefs.style = 'space-filling',"
                " viewerPrefs.appearance.shadows = 0.5"
            ),
            _copper(),
        )
    )
    kinds = drawn["kinds"]
    spheres = kinds.count("sphere")
    assert kinds.count("shadow") == spheres
    assert all(
        kinds[k + 1] == "sphere"
        for k, kind in enumerate(kinds)
        if kind == "shadow"
    )
    assert all(a == pytest.approx(0.55 * 0.5) for a in drawn["shadows"])
    svg = drawn["svg"]
    assert 'id="stoms-shadow"' in svg
    assert len(re.findall(r'fill="url\(#stoms-shadow\)"', svg)) == spheres


def test_outlines_in_canvas_and_svg() -> None:
    [drawn] = _evaluate(
        (
            _lit(
                "viewerPrefs.style = 'space-filling',"
                " viewerPrefs.appearance.outlines = true"
            ),
            _copper(),
        )
    )
    assert all(drawn["outlines"])
    assert drawn["svg"].count('stroke-width="1.6"') == len(drawn["outlines"])


def test_settings_files_keep_lighting_within_range() -> None:
    [prefs] = _evaluate(
        (
            "normalizePrefs({ appearance: { occlusion: 3, shadows: -1,"
            " outlines: 'yes' } }).appearance",
            {},
        )
    )
    assert prefs["occlusion"] == 0 and prefs["shadows"] == 0
    assert prefs["outlines"] is False


def test_python_lighting_settings() -> None:
    from ase.build import molecule

    viewer = view(molecule("H2O"), static=True)
    viewer.ambient_occlusion = 0.4
    viewer.shadows = 1
    viewer.outlines = True
    appearance = viewer.settings["appearance"]
    assert appearance["occlusion"] == 0.4 and appearance["shadows"] == 1
    assert appearance["outlines"] is True
    with pytest.raises(ValueError):
        viewer.ambient_occlusion = 1.5
    with pytest.raises(ValueError):
        viewer.shadows = -0.1
    with pytest.raises(TypeError):
        viewer.outlines = "yes"
