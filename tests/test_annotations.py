"""Annotations of the 2D renderer (viewer.js, run in Node; and their Python
settings): text with a part of LaTeX, icons, images, the legend; changes
to selected atoms (size, hidden); the background of saved images."""

from typing import Any

import pytest
from ase.build import bulk, molecule
from test_bond_search import _payload
from test_drawing_styles import THEME
from test_web_viewer import _evaluate

from stoms.viewer import view


def _lines(source: str) -> list[list[dict[str, Any]]]:
    [lines] = _evaluate((f"latexLines({source!r})", {}))
    return lines


def test_latex_text_runs() -> None:
    [[e, ads, rest]] = _lines(r"$E_\mathrm{ads}$ = 2.5 \AA")
    # Maths: Latin letters italic; \mathrm upright; a subscript drops.
    assert e == {
        "text": "E",
        "italic": True,
        "bold": False,
        "scale": 1,
        "rise": 0,
    }
    assert ads["text"] == "ads" and not ads["italic"]
    assert ads["scale"] == pytest.approx(0.7) and ads["rise"] < 0
    assert rest["text"] == " = 2.5 Å" and not rest["italic"]
    # Superscripts rise; a command after ^ is one token; \frac is a/b.
    [[x, two]] = _lines("x^{2}")
    assert x["text"] == "x" and two["text"] == "2" and two["rise"] > 0
    [[delta, g, circ]] = _lines(r"$\Delta G^\circ$")
    assert delta["text"] == "Δ" and g["text"] == "G" and g["italic"]
    assert circ["text"] == "°" and circ["rise"] > 0
    assert "".join(r["text"] for r in _lines(r"\frac{a}{b}")[0]) == "a/b"
    # A new line, or \\, breaks the text; \textbf is bold.
    lines = _lines("first\nsecond \\\\ \\textbf{third}")
    assert [[r["text"] for r in line] for line in lines] == [
        ["first"],
        ["second "],
        [" ", "third"],
    ]
    assert lines[2][1]["bold"]


def test_settings_files_keep_annotations_valid() -> None:
    [notes] = _evaluate(
        (
            "normalizePrefs({ annotations: { items: ["
            " { kind: 'text', text: 'H$_2$O', x: 3, size: 500, font: 'comic' },"
            " { kind: 'icon', icon: 'unicorn', rotation: 45 },"
            " { kind: 'image', src: 'javascript:alert(1)' },"
            " { kind: 'image', src: 'data:image/png;base64,AAAA', width: 9 },"
            " { kind: 'video' }],"
            " legend: { show: true, place: 'middle', size: 2 } } }).annotations",
            {},
        )
    )
    # The legend of before (one setting) becomes a legend item.
    text, icon, image, legend = notes["items"]
    assert text["x"] == 1.5 and text["size"] == 120 and text["font"] == "sans"
    assert icon["icon"] == "arrow" and icon["rotation"] == 45
    assert image["src"].startswith("data:image/png") and image["width"] == 1.5
    assert legend["kind"] == "legend" and legend["place"] == "top-right"
    assert legend["size"] == 4 and legend["elements"] is True


def _drawn(settings: str, atoms: Any) -> dict[str, Any]:
    [drawn] = _evaluate(
        (
            " sharedView.R = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], sharedView.scale = 20,"
            f" {settings},"
            " (() => { const scene = buildScene(structure, { colour: (i, s) => elementColor(s) }, null);"
            f"   const list = displayList(scene, 400, 300, {THEME}, {{ tripod: false }});"
            "   const svg = panelsToSvg([{ stage: { clientWidth: 400, clientHeight: 300 }, scene }],"
            "     { tripod: false, background: { transparent: true, colour: '#102030', opacity: 0.4 } });"
            "   return { kinds: list.map((p) => p.kind), svg,"
            "     radii: scene.atoms.map((a) => a.radius), shown: scene.atoms.map((a) => a.index),"
            "     text: list.filter((p) => p.kind === 'richtext').map((p) => p.runs.map((r) => r.text).join('')) }; })()",
            atoms,
        )
    )
    return drawn


def test_text_icons_and_legend_are_drawn_in_canvas_and_svg() -> None:
    drawn = _drawn(
        "viewerPrefs.annotations = normalizeAnnotations({ items: ["
        " { kind: 'text', text: '$E_0$ on Cu', x: 0.5, y: 0.1, box: true },"
        " { kind: 'icon', icon: 'star', x: 0.2, y: 0.8, size: 30, rotation: 90 },"
        " { kind: 'line', style: 'double', x: 0.1, y: 0.5, x2: 0.4, y2: 0.5, width: 2 },"
        " { kind: 'scalebar', length: 2, x: 0.8, y: 0.9 },"
        " { kind: 'legend', place: 'bottom-right' }] })",
        _payload(bulk("Cu", "fcc", a=3.6, cubic=True), "cu"),
    )
    kinds = drawn["kinds"]
    # On top of the structure: the text, the icon, then the legend (its box,
    # the symbol and a ball per element).
    assert kinds.index("richtext") > max(
        i
        for i, k in enumerate(kinds)
        if k == "sphere" and i < kinds.index("richtext")
    )
    assert "icon" in kinds and "annoline" in kinds
    # The scale bar's label and the legend's symbol.
    assert drawn["text"] == ["E0 on Cu", "2 Å", "Cu"]
    svg = drawn["svg"]
    assert "<tspan" in svg and 'font-style="italic"' in svg
    assert "rotate(90)" in svg and "translate(-12 -12)" in svg
    # The double arrow: a line and two heads; the scale bar 2 Å × 20 px/Å.
    assert svg.count('stroke-width="2" stroke-linecap="round"') == 1
    assert 'x1="300" y1="270" x2="340" y2="270"' in svg
    # The background: the colour asked for, partly transparent.
    assert (
        '<rect width="400" height="300" fill="#102030" fill-opacity="0.4"/>'
        in svg
    )


def test_selected_atoms_can_be_resized_and_hidden() -> None:
    water = _payload(molecule("H2O"), "water")
    plain = _drawn("viewerPrefs.style = 'space-filling'", water)
    drawn = _drawn(
        "viewerPrefs.style = 'space-filling',"
        " paintState.groups = ["
        " { atoms: [{ index: 0, symbol: 'O', count: 3 }], colour: null, scale: 2, hidden: false },"
        " { atoms: [{ index: 2, symbol: 'H', count: 3 }], colour: null, scale: null, hidden: true }]",
        water,
    )
    assert drawn["shown"] == [0, 1]
    assert drawn["radii"][0] == pytest.approx(2 * plain["radii"][0])
    assert drawn["radii"][1] == pytest.approx(plain["radii"][1])


def test_python_annotations() -> None:
    viewer = view(molecule("H2O"), static=True)
    viewer.add_text(
        r"$E_\mathrm{ads}$", x=0.3, size=24, font="serif", box=True
    )
    viewer.add_icon("star", x=0.8, y=0.2, rotation=30, colour="#d6336c")
    viewer.add_arrow((0.1, 0.5), (0.4, 0.5), style="double", name="Hop")
    viewer.add_scale_bar(10)
    viewer.show_legend("bottom-left", arrows=False)
    # A second legend, of the named annotations only.
    viewer.show_legend("top-left", elements=False, annotations=True, new=True)
    notes = viewer.settings["annotations"]
    text, icon, arrow, bar, legend, second = notes["items"]
    assert text["text"] == r"$E_\mathrm{ads}$" and text["font"] == "serif"
    assert text["x"] == 0.3 and text["box"] is True and text["colour"] == ""
    assert icon["icon"] == "star" and icon["rotation"] == 30
    assert (
        arrow["style"] == "double"
        and arrow["x2"] == 0.4
        and arrow["name"] == "Hop"
    )
    assert bar["kind"] == "scalebar" and bar["length"] == 10
    assert legend["place"] == "bottom-left" and legend["arrows"] is False
    assert second["notes"] is True and second["elements"] is False
    # Changing the legend changes the first one.
    viewer.show_legend("top-right")
    assert viewer.settings["annotations"]["items"][4]["place"] == "top-right"
    viewer.clear_annotations()
    kinds = [i["kind"] for i in viewer.settings["annotations"]["items"]]
    assert kinds == ["legend", "legend"]
    viewer.show_legend(show=False)
    assert viewer.settings["annotations"]["items"] == []
    for call in (
        lambda: viewer.add_text("x", x=2),
        lambda: viewer.add_text("x", font="comic"),
        lambda: viewer.add_icon("unicorn"),
        lambda: viewer.add_icon(colour="red"),
        lambda: viewer.show_legend("middle"),
        lambda: viewer.add_arrow((0, 0), (1, 1), style="zigzag"),
    ):
        with pytest.raises(ValueError):
            call()
    with pytest.raises(TypeError):
        viewer.add_text("x", bold="yes")


def test_expressions_select_atoms() -> None:
    water = _payload(molecule("H2O"), "water")
    [found] = _evaluate(
        (
            "[selectByExpression(structure, 'element == O'),"
            " selectByExpression(structure, \"type = 'H' and y > 0\"),"
            " selectByExpression(structure, 'not (index < 1) || abs(z) > 10'),"
            " selectByExpression(structure, 'cn >= 2'),"
            " (() => { try { selectByExpression(structure, 'element ==') } catch (e) { return e.message; } })(),"
            " (() => { try { selectByExpression(structure, 'colour == 1') } catch (e) { return e.message; } })()]",
            water,
        )
    )
    assert found[:4] == [[0], [1], [1, 2], [0]]
    assert "ends too early" in found[4] and "unknown name colour" in found[5]

    # Exact-case element symbol Y (Yttrium) must not collide with variable y.
    from ase import Atoms

    y_o = _payload(Atoms("YO", positions=[(0, -5, 0), (3, 5, 0)]), "yo")
    [yo_found] = _evaluate(
        (
            "[selectByExpression(structure, 'element == Y'),"
            " selectByExpression(structure, 'y > 0')]",
            y_o,
        )
    )
    assert yo_found == [[0], [1]]
