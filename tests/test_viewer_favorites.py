"""Tests for viewer Favorites: Python config persistence, web tab, and Jupyter panel."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from ase import Atoms
from ase.build import bulk

from stoms.viewer import StaticView, view
from stoms.viewer.favorites import (
    check_favorites,
    load_default_favorites,
    save_default_favorites,
)


def _silicon() -> Atoms:
    return bulk("Si", "diamond", a=5.43)


# ---------------------------------------------------------------- Python API & persistence


def test_check_favorites_validates_deduplicates_and_drops_unknown() -> None:
    assert check_favorites(
        ["cell.repeat", "style.model", "cell.repeat", "future.control"]
    ) == ["cell.repeat", "style.model"]
    with pytest.raises(ValueError, match="list of control IDs"):
        check_favorites("cell.repeat")
    with pytest.raises(ValueError, match="string"):
        check_favorites([123])  # type: ignore[list-item]


def test_default_favorites_persist_and_preserve_other_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "viewer.json"
    monkeypatch.setenv("STOMS_VIEWER_CONFIG", str(cfg))
    assert load_default_favorites() == []

    cfg.write_text(json.dumps({"otherKey": 42}), encoding="utf-8")
    save_default_favorites(["cell.repeat", "style.model"])
    stored = json.loads(cfg.read_text(encoding="utf-8"))
    assert stored == {
        "otherKey": 42,
        "favorites": ["cell.repeat", "style.model"],
    }
    assert load_default_favorites() == ["cell.repeat", "style.model"]


def test_static_view_favorites_and_settings_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "viewer.json"
    monkeypatch.setenv("STOMS_VIEWER_CONFIG", str(cfg))
    save_default_favorites(["style.model", "labels.mode"])

    # Defaults loaded when favorites=None
    sv = StaticView(_silicon())
    assert sv.favorites == ["style.model", "labels.mode"]
    assert "favorites" not in sv.get_settings()
    assert '"favorites":["style.model","labels.mode"]' in sv.to_html()

    # Explicit favorites override defaults for that instance without clobbering file
    sv2 = view(_silicon(), static=True, favorites=["cell.repeat"])
    assert sv2.favorites == ["cell.repeat"]
    assert load_default_favorites() == ["style.model", "labels.mode"]


def test_widget_favorites_sync_and_persist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("anywidget")
    cfg = tmp_path / "viewer.json"
    monkeypatch.setenv("STOMS_VIEWER_CONFIG", str(cfg))

    v = view(_silicon())
    assert v.favorites == []

    # Simulate browser edit message from widget.js
    v._on_message(
        None,
        {"type": "favorites", "favorites": ["style.model", "cell.repeat"]},
        None,
    )  # type: ignore[union-attr]
    assert v.favorites == ["style.model", "cell.repeat"]
    assert load_default_favorites() == ["style.model", "cell.repeat"]

    # Next viewer created without explicit favorites picks them up automatically
    v2 = view(_silicon())
    assert v2.favorites == ["style.model", "cell.repeat"]


# ---------------------------------------------------------------- Browser tests

playwright = pytest.importorskip("playwright.sync_api")

from test_viewer_browser import (  # noqa: E402,F401  (fixtures)
    _open,
    browser,
    page,
    rutiles,
    site,
)


def test_web_favorites_edit_mode_grouping_and_persistence(
    page: Any,  # noqa: F811
    site: dict[str, Any],  # noqa: F811
) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    _open(page, site, {})

    # Open Favorites tab: initially empty
    page.locator("#tab-favorites").click()
    assert page.locator(".fav-empty").is_visible()

    # Click "Edit favorites" -> switches to View tab in edit mode across all tabs
    page.locator("[data-fav-edit-start]").click()
    assert page.locator(".fav-edit-bar").is_visible()
    assert page.locator("#tab-view").get_attribute("aria-selected") == "true"

    # Orientation button-grid keeps its 3x2 layout in edit mode (stars do not take grid cells)
    assert page.locator("#tabpanel-view .button-grid > .fav-star").count() == 0
    orientation_rows = page.evaluate("""() => {
      const btns = [...document.querySelectorAll('#tabpanel-view .button-grid button:not(.fav-star)')];
      return btns.map((b) => Math.round(b.getBoundingClientRect().top));
    }""")
    assert len(orientation_rows) == 6
    assert len(set(orientation_rows[:3])) == 1
    assert len(set(orientation_rows[3:])) == 1
    assert orientation_rows[3] > orientation_rows[0]

    # Returning to Favorites tab without clicking Done exits edit mode cleanly
    page.locator("#tab-favorites").click()
    assert page.locator(".fav-edit-bar").is_hidden()
    edit_start = page.locator("#tabpanel-favorites [data-fav-edit-start]")
    assert edit_start.is_visible()
    assert edit_start.text_content() == "Customize"

    # Sidebar default width (~342px) and drag-resizable splitter
    default_width = page.evaluate(
        "() => Math.round(document.querySelector('.viewer-controls').getBoundingClientRect().width)"
    )
    assert 335 <= default_width <= 350
    splitter = page.locator(".viewer-splitter")
    box = splitter.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 40)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 - 60, box["y"] + 40)
    page.mouse.up()
    widened = page.evaluate(
        "() => Math.round(document.querySelector('.viewer-controls').getBoundingClientRect().width)"
    )
    assert widened >= default_width + 40
    splitter.dblclick()
    reset_width = page.evaluate(
        "() => Math.round(document.querySelector('.viewer-controls').getBoundingClientRect().width)"
    )
    assert abs(reset_width - default_width) <= 2

    # Re-enter edit mode and verify combined favorite units (e.g. Planes, Slice, Measure, Orientation)
    edit_start.click()
    assert page.locator(".fav-edit-bar").is_visible()
    assert (
        page.locator(
            "#tabpanel-view [data-fav-unit='view.preset'] button.fav-star"
        ).count()
        == 1
    )
    page.locator("#tab-planes").click()
    page.locator("[data-control='planes.add-miller']").click()
    page.wait_for_timeout(50)
    assert page.locator("#tabpanel-planes button.fav-star").count() == 1
    assert (
        page.locator(
            "#tabpanel-planes button.fav-star[data-fav-toggle='planes.add-miller']"
        ).count()
        == 1
    )
    assert page.evaluate(
        "() => document.querySelector('.viewer-controls').scrollWidth <= document.querySelector('.viewer-controls').clientWidth + 1"
    )
    page.locator("#tab-slice").click()
    assert page.locator("#tabpanel-slice button.fav-star").count() == 1
    page.locator("#tab-measure").click()
    assert (
        page.locator(
            "#tabpanel-measure [data-fav-unit='measure.mode'] button.fav-star"
        ).count()
        == 1
    )
    page.locator("#tab-view").click()

    # Star a control on View tab (cell.repeat)
    star_repeat = page.locator(
        "button.fav-star[data-fav-toggle='cell.repeat']"
    )
    assert star_repeat.is_visible()
    star_repeat.click()
    assert star_repeat.get_attribute("aria-pressed") == "true"

    # Switch to Style tab -> edit mode persists! Star style.model
    page.locator("#tab-style").click()
    assert page.locator(".fav-edit-bar").is_visible()
    star_model = page.locator("button.fav-star[data-fav-toggle='style.model']")
    assert star_model.is_visible()
    star_model.click()
    assert star_model.get_attribute("aria-pressed") == "true"

    # Exit edit mode via Done button
    page.locator(".fav-edit-bar button", has_text="Done").click()
    assert page.locator(".fav-edit-bar").is_hidden()

    # Open Favorites tab -> controls grouped by original tab (View, Style)
    page.locator("#tab-favorites").click()
    groups = page.locator(
        "#tabpanel-favorites .fav-group > h4"
    ).all_text_contents()
    assert groups == ["View", "Style"]
    assert page.locator(
        "#tabpanel-favorites [data-control='cell.repeat']"
    ).is_visible()
    assert page.locator(
        "#tabpanel-favorites [data-control='style.model']"
    ).is_visible()

    # Interacting with reparented control works live
    page.locator(
        "#tabpanel-favorites [data-control='style.model'] select"
    ).select_option("stick")
    assert page.evaluate("() => viewerPrefs.style") == "stick"

    # Leaving Favorites restores controls back to their original tabs
    page.locator("#tab-style").click()
    assert page.locator(
        "#tabpanel-style [data-control='style.model']"
    ).is_visible()
    assert (
        page.locator(
            "#tabpanel-style [data-control='style.model'] select"
        ).input_value()
        == "stick"
    )

    # Reload preserves favorites via localStorage
    page.reload()
    page.wait_for_function(
        "() => document.querySelector('#tab-favorites') !== null"
    )
    page.locator("#tab-favorites").click()
    assert page.locator(
        "#tabpanel-favorites [data-control='cell.repeat']"
    ).is_visible()
    assert page.locator(
        "#tabpanel-favorites [data-control='style.model']"
    ).is_visible()

    # Remove one favorite directly from Favorites tab
    page.locator(
        "#tabpanel-favorites button[data-fav-remove='cell.repeat']"
    ).click()
    assert (
        page.locator(
            "#tabpanel-favorites [data-control='cell.repeat']"
        ).count()
        == 0
    )
    assert page.locator(
        "#tabpanel-favorites [data-control='style.model']"
    ).is_visible()

    # Save profile downloads JSON, and Load profile replaces favorites from file
    with page.expect_download() as dl_info:
        page.locator("#tabpanel-favorites [data-fav-save]").click()
    saved_path = Path(dl_info.value.path())
    saved_payload = json.loads(saved_path.read_text(encoding="utf-8"))
    assert saved_payload == {
        "stoms_favorites_profile": 1,
        "favorites": ["style.model"],
    }

    profile_file = saved_path.with_name("teaching-profile.json")
    profile_file.write_text(
        json.dumps(
            {
                "stoms_favorites_profile": 1,
                "favorites": ["view.preset", "labels.mode"],
            }
        ),
        encoding="utf-8",
    )
    page.locator("#tabpanel-favorites input[type='file']").set_input_files(
        str(profile_file)
    )
    page.locator(
        "#tabpanel-favorites [data-control='view.preset']"
    ).first.wait_for(state="visible")
    assert page.locator(
        "#tabpanel-favorites [data-control='labels.mode']"
    ).is_visible()
    assert (
        page.locator(
            "#tabpanel-favorites [data-control='style.model']"
        ).count()
        == 0
    )

    # Clear removes all favorites and returns to the empty state
    page.locator("#tabpanel-favorites [data-fav-clear]").click()
    assert page.locator("#tabpanel-favorites .fav-empty").is_visible()
    assert errors == []


def test_jupyter_favorites_toolbar_edit_mode_and_grouping(
    browser: Any,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STOMS_VIEWER_CONFIG", str(tmp_path / "viewer.json"))
    html_file = tmp_path / "viewer.html"
    html_file.write_text(
        StaticView(_silicon(), favorites=["style.model"]).to_html(),
        encoding="utf-8",
    )
    context = browser.new_context(viewport={"width": 1200, "height": 900})
    nb_page = context.new_page()
    errors: list[str] = []
    nb_page.on("pageerror", lambda err: errors.append(str(err)))
    try:
        nb_page.goto(html_file.as_uri())
        nb_page.wait_for_function(
            "() => document.querySelector('.embed-bar') !== null"
        )
        fav_btn = nb_page.locator("[data-control='embed.favorites-toggle']")
        settings_btn = nb_page.locator(
            "[data-control='embed.settings-toggle']"
        )
        assert fav_btn.is_visible()

        # Open ★ Favorites panel: pre-populated control grouped under Structure
        fav_btn.click()
        assert nb_page.locator(".embed-favorites").is_visible()
        assert nb_page.locator(
            ".embed-favorites .fav-group > h4"
        ).all_text_contents() == ["Structure"]
        assert nb_page.locator(
            ".embed-favorites [data-control='style.model']"
        ).is_visible()

        # Click Edit favorites -> opens ⚙ in edit mode
        nb_page.locator(".embed-favorites [data-fav-edit-start]").click()
        assert nb_page.locator(
            ".embed-settings:not(.embed-favorites)"
        ).is_visible()
        assert nb_page.locator(".embed-settings .fav-edit-bar").is_visible()

        # Star labels.mode in ⚙, then click Done -> returns to ★ with both controls
        star_labels = nb_page.locator(
            "button.fav-star[data-fav-toggle='labels.mode']"
        )
        assert star_labels.is_visible()
        star_labels.click()
        nb_page.locator(
            ".embed-settings .fav-edit-bar button", has_text="Done"
        ).click()

        assert nb_page.locator(".embed-favorites").is_visible()
        assert nb_page.locator(
            ".embed-favorites [data-control='style.model']"
        ).is_visible()
        assert nb_page.locator(
            ".embed-favorites [data-control='labels.mode']"
        ).is_visible()

        # Load profile in Jupyter ★ panel replaces favorites from JSON file
        nb_profile = tmp_path / "course-profile.json"
        nb_profile.write_text(
            json.dumps(
                {
                    "stoms_favorites_profile": 1,
                    "favorites": ["cell.repeat"],
                }
            ),
            encoding="utf-8",
        )
        nb_page.locator(".embed-favorites input[type='file']").set_input_files(
            str(nb_profile)
        )
        nb_page.locator(
            ".embed-favorites [data-control='cell.repeat']"
        ).wait_for(state="visible")
        assert (
            nb_page.locator(
                ".embed-favorites [data-control='labels.mode']"
            ).count()
            == 0
        )

        # Opening ⚙ restores controls back to ⚙
        settings_btn.click()
        assert nb_page.locator(".embed-favorites").is_hidden()
        assert nb_page.locator(
            ".embed-settings:not(.embed-favorites) [data-control='cell.repeat']"
        ).is_visible()
        assert errors == []
    finally:
        context.close()
