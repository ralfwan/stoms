"""Unit tests for the STOMS standalone desktop launcher (`stoms app`)."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.request import Request, urlopen

import pytest
from ase import Atoms
from ase.io import write

from stoms.atomsledger import AtomsLedger, Provenance, StructureSourceSpec
from stoms.cli import main as cli_main
from stoms.desktop.app import (
    PYWEBVIEW_INSTALL_MSG,
    DesktopApp,
    DesktopAppError,
    build_desktop_server,
    launch_desktop_app,
    resolve_input_paths,
)
from stoms.desktop.app import (
    main as desktop_main,
)
from stoms.desktop.plugins import PluginManager


class _FakeEvents:
    def __init__(self) -> None:
        self.closed = _EventList()


class _EventList:
    def __init__(self) -> None:
        self.handlers: list[Any] = []

    def __iadd__(self, fn: Any) -> _EventList:
        self.handlers.append(fn)
        return self


class _FakeWindow:
    def __init__(
        self,
        title: str,
        url: str,
        width: int,
        height: int,
        *,
        js_api: Any = None,
        dialog_result: Any = None,
    ) -> None:
        self.title = title
        self.url = url
        self.width = width
        self.height = height
        self.js_api = js_api
        self.dialog_result = dialog_result
        self.events = _FakeEvents()
        self.loaded_urls: list[str] = []
        self.titles: list[str] = [title]
        self.js_calls: list[str] = []
        self.dialog_calls: list[tuple[Any, bool]] = []
        self.save_dialog_calls: list[dict[str, Any]] = []
        self.destroyed = False

    def load_url(self, url: str) -> None:
        self.url = url
        self.loaded_urls.append(url)

    def set_title(self, title: str) -> None:
        self.title = title
        self.titles.append(title)

    def evaluate_js(self, script: str) -> None:
        self.js_calls.append(script)

    def create_file_dialog(
        self,
        dialog_type: Any,
        *,
        allow_multiple: bool = False,
        directory: str = "",
        save_filename: str = "",
    ) -> Any:
        self.dialog_calls.append((dialog_type, allow_multiple))
        if directory or save_filename:
            self.save_dialog_calls.append(
                {
                    "dialog_type": dialog_type,
                    "directory": directory,
                    "save_filename": save_filename,
                }
            )
        return self.dialog_result

    def destroy(self) -> None:
        self.destroyed = True


class _FakeMenu:
    def __init__(self, title: str, items: list[Any]) -> None:
        self.title = title
        self.items = items


class _FakeMenuAction:
    def __init__(self, title: str, callback: Any) -> None:
        self.title = title
        self.callback = callback


class _FakeMenuSeparator:
    pass


def _make_fake_webview(*, on_start: Any = None) -> SimpleNamespace:
    created: list[_FakeWindow] = []
    started: list[dict[str, Any]] = []

    def create_window(
        title: str,
        url: str,
        *,
        width: int = 1280,
        height: int = 840,
        js_api: Any = None,
    ) -> _FakeWindow:
        win = _FakeWindow(title, url, width, height, js_api=js_api)
        created.append(win)
        return win

    def start(**kwargs: Any) -> None:
        started.append(kwargs)
        if on_start is not None:
            on_start(created[-1], kwargs)

    return SimpleNamespace(
        OPEN_DIALOG=10,
        create_window=create_window,
        start=start,
        created=created,
        started=started,
        menu=SimpleNamespace(
            Menu=_FakeMenu,
            MenuAction=_FakeMenuAction,
            MenuSeparator=_FakeMenuSeparator,
        ),
    )


def _write_xyz(path: Path, symbol: str = "H2") -> Path:
    atoms = Atoms(symbol, positions=[(0, 0, 0), (0, 0, 0.74)])
    write(str(path), atoms, format="extxyz")
    return path


def test_build_desktop_server_zero_files_opens_empty_session(
    tmp_path: Path,
) -> None:
    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server((), plugin_manager=mgr)
    try:
        assert server.bind_host == "127.0.0.1"
        assert server.server_port > 0
        assert page == ""
        assert title == "STOMS"
        assert server.view is not None
        assert server.view.overview()["empty"] is True
    finally:
        server.server_close()


def test_build_desktop_server_single_structure_file(tmp_path: Path) -> None:
    xyz = _write_xyz(tmp_path / "h2.extxyz")
    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server([xyz], plugin_manager=mgr)
    try:
        assert server.bind_host == "127.0.0.1"
        assert title == "STOMS — h2.extxyz"
        assert page.startswith("#/structures/")
        assert server.view is not None
        assert len(server.view.aggregations()) == 1
    finally:
        server.server_close()


def test_build_desktop_server_single_ledger_file(tmp_path: Path) -> None:
    ledger_path = tmp_path / "study.ledger"
    ledger = AtomsLedger(ledger_path)
    ledger.add_structure(
        Atoms("He"),
        StructureSourceSpec(kind="direct", name="test"),
        Provenance(created_by="test", purpose="desktop"),
    )
    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server(
        [ledger_path], plugin_manager=mgr
    )
    try:
        assert title == "STOMS — study.ledger"
        assert page == ""
        assert server.view is not None
        assert server.view.overview()["ledger"] == str(ledger_path)
        assert server.view.overview()["empty"] is False
        assert (
            server.view.main.ledger.repository.record_counts()["structures"]
            == 1
        )
    finally:
        server.server_close()


def test_build_desktop_server_multiple_files_and_directory(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "structures"
    folder.mkdir()
    _write_xyz(folder / "a.extxyz", "H2")
    _write_xyz(folder / "b.extxyz", "O2")
    (folder / ".hidden.xyz").write_text("ignored", encoding="utf-8")

    resolved = resolve_input_paths([folder])
    assert [p.name for p in resolved] == ["a.extxyz", "b.extxyz"]

    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server([folder], plugin_manager=mgr)
    try:
        assert title == "STOMS — 2 files"
        assert page.startswith("#/structures/")
        assert server.view is not None
        assert len(server.view.aggregations()) == 2
    finally:
        server.server_close()


def test_resolve_input_paths_rejects_missing_and_empty_dir(
    tmp_path: Path,
) -> None:
    with pytest.raises(DesktopAppError, match="does not exist"):
        resolve_input_paths([tmp_path / "nope.xyz"])

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(DesktopAppError, match="no readable files"):
        resolve_input_paths([empty])


def test_desktop_app_lifecycle_serves_and_cleans_up_on_close(
    tmp_path: Path,
) -> None:
    observed: dict[str, Any] = {}

    def on_start(window: _FakeWindow, kwargs: dict[str, Any]) -> None:
        observed["url"] = window.url
        observed["js_api"] = window.js_api
        observed["menu_titles"] = [m.title for m in kwargs.get("menu", [])]
        # Verify the local server is actively responding while the window is open.
        base = window.url.split("/?")[0]
        token = window.url.split("?token=")[1].split("#")[0]
        req = Request(
            f"{base}/api/ledger",
            headers={"Authorization": f"token {token}"},
        )
        with urlopen(req) as resp:
            observed["ledger_status"] = resp.status
            observed["ledger_body"] = json.loads(resp.read().decode("utf-8"))

    fake_webview = _make_fake_webview(on_start=on_start)
    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")

    code = launch_desktop_app(
        (),
        plugin_manager=mgr,
        webview_module=fake_webview,
    )
    assert code == 0
    assert observed["url"].startswith("http://127.0.0.1:")
    assert observed["ledger_status"] == 200
    assert observed["ledger_body"]["empty"] is True
    assert observed["ledger_body"]["desktop"] is True
    assert observed["ledger_body"]["desktop_variant"] == "lite"
    assert observed["js_api"] is not None
    assert callable(observed["js_api"].open_file)
    assert callable(observed["js_api"].quit)
    expected_menus = ["File"] if sys.platform == "darwin" else []
    assert observed["menu_titles"] == expected_menus


def test_desktop_app_shuts_down_server_even_when_webview_raises(
    tmp_path: Path,
) -> None:
    closed_flag = False

    def boom(window: _FakeWindow, kwargs: dict[str, Any]) -> None:
        raise RuntimeError("gui crash")

    fake_webview = _make_fake_webview(on_start=boom)
    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server((), plugin_manager=mgr)
    orig_close = server.server_close

    def tracked_close() -> None:
        nonlocal closed_flag
        closed_flag = True
        orig_close()

    server.server_close = tracked_close  # type: ignore[method-assign]
    app = DesktopApp(server, plugin_manager=mgr, start_page=page, title=title)
    with pytest.raises(RuntimeError, match="gui crash"):
        app.run(webview_module=fake_webview)
    assert closed_flag is True


def test_desktop_app_open_paths_and_menus(tmp_path: Path) -> None:
    xyz = _write_xyz(tmp_path / "extra.extxyz")
    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="full")
    server, page, title = build_desktop_server((), plugin_manager=mgr)
    fake_webview = _make_fake_webview()
    try:
        app = DesktopApp(
            server, plugin_manager=mgr, start_page=page, title=title
        )
        app.window = _FakeWindow(title, app.url, 1280, 840)

        # macOS gets a minimal native File menu (Open File… and Quit);
        # Linux and Windows get [] so the in-app menu bar is not duplicated.
        mac_menus = app.build_menu(fake_webview, platform="darwin")
        assert [m.title for m in mac_menus] == ["File"]
        file_action_titles = [
            item.title for item in mac_menus[0].items if hasattr(item, "title")
        ]
        assert file_action_titles == ["Open File…", "Quit"]
        assert app.build_menu(fake_webview, platform="linux") == []
        assert app.build_menu(fake_webview, platform="win32") == []

        results = app.open_paths([xyz])
        assert len(results) == 1
        assert app.window.loaded_urls
        assert "#/structures/" in app.window.loaded_urls[-1]
        assert app.window.title == "STOMS — extra.extxyz"
    finally:
        server.server_close()


def test_desktop_js_api_open_file_and_quit(tmp_path: Path) -> None:
    xyz = _write_xyz(tmp_path / "picked.extxyz")
    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server((), plugin_manager=mgr)
    fake_webview = _make_fake_webview()
    try:
        app = DesktopApp(
            server, plugin_manager=mgr, start_page=page, title=title
        )
        app.window = _FakeWindow(
            title, app.url, 1280, 840, dialog_result=[str(xyz)]
        )
        js_api = app.build_js_api(fake_webview)

        opened = js_api.open_file()
        assert len(opened) == 1
        assert app.window.dialog_calls == [(fake_webview.OPEN_DIALOG, True)]
        assert app.window.loaded_urls
        assert "#/structures/" in app.window.loaded_urls[-1]
        assert app.window.title == "STOMS — picked.extxyz"

        assert app.window.destroyed is False
        js_api.quit()
        assert app.window.destroyed is True
    finally:
        server.server_close()


def test_desktop_flag_false_for_standard_web_server(tmp_path: Path) -> None:
    from stoms.web.server import create_empty_server

    web_server = create_empty_server(host="127.0.0.1", port=0)
    try:
        assert web_server.view is not None
        overview = web_server.view.overview()
        assert overview["desktop"] is False
        assert "desktop_variant" not in overview
    finally:
        web_server.server_close()

    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="full")
    desktop_server = create_empty_server(
        host="127.0.0.1", port=0, plugin_manager=mgr
    )
    try:
        assert desktop_server.view is not None
        overview = desktop_server.view.overview()
        assert overview["desktop"] is True
        assert overview["desktop_variant"] == "full"
    finally:
        desktop_server.server_close()


def test_cli_app_missing_pywebview_shows_actionable_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "webview", None)
    code = cli_main(["app"])
    assert code == 1
    stderr = capsys.readouterr().err
    assert "pywebview" in stderr
    assert "stoms[desktop]" in stderr
    assert PYWEBVIEW_INSTALL_MSG.splitlines()[0] in stderr


def test_cli_app_dispatches_files_and_rejects_ledger_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xyz = _write_xyz(tmp_path / "mol.extxyz")
    captured: dict[str, Any] = {}

    def fake_launch(paths: Any, **kwargs: Any) -> int:
        captured["paths"] = list(paths)
        captured["kwargs"] = kwargs
        return 0

    monkeypatch.setattr("stoms.desktop.app.launch_desktop_app", fake_launch)
    assert (
        cli_main(["app", str(xyz), "--title", "Custom", "--width", "900"]) == 0
    )
    assert captured["paths"] == [xyz]
    assert captured["kwargs"]["title"] == "Custom"
    assert captured["kwargs"]["width"] == 900

    with pytest.raises(SystemExit) as exc:
        cli_main(["--ledger", str(xyz), "app"])
    assert exc.value.code == 2


def test_frozen_main_filters_macos_psn_argument(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xyz = _write_xyz(tmp_path / "mol.extxyz")
    captured: list[Path] = []

    def fake_launch(paths: Any, **kwargs: Any) -> int:
        captured.extend(paths)
        return 0

    monkeypatch.setattr("stoms.desktop.app.launch_desktop_app", fake_launch)
    assert desktop_main(["-psn_0_123456", str(xyz)]) == 0
    assert captured == [xyz]


def test_js_api_save_file_writes_bytes_and_persists_last_export_dir(
    tmp_path: Path,
) -> None:
    initial_dir = tmp_path / "project"
    initial_dir.mkdir()
    export_dir_1 = tmp_path / "exports_1"
    export_dir_1.mkdir()
    export_dir_2 = tmp_path / "exports_2"
    export_dir_2.mkdir()
    prefs_path = tmp_path / "app_data" / "desktop_prefs.json"

    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server([], plugin_manager=mgr)
    fake_webview = _make_fake_webview()
    fake_webview.FileDialog = SimpleNamespace(OPEN=10, SAVE=30)

    try:
        app = DesktopApp(
            server,
            plugin_manager=mgr,
            start_page=page,
            title=title,
            initial_dir=initial_dir,
            prefs_path=prefs_path,
        )
        js_api = app.build_js_api(fake_webview)
        dest1 = export_dir_1 / "figure.png"
        app.window = _FakeWindow(
            title,
            app.url,
            1280,
            840,
            js_api=js_api,
            dialog_result=str(dest1),
        )

        payload = b"\x89PNG\r\n\x1a\nfake-png-bytes"
        res1 = js_api.save_file(
            "figure.png", base64.b64encode(payload).decode("ascii")
        )
        assert res1 == {"ok": True, "path": str(dest1)}
        assert dest1.read_bytes() == payload
        assert app.window.save_dialog_calls[-1] == {
            "dialog_type": 30,
            "directory": str(initial_dir),
            "save_filename": "figure.png",
        }
        assert json.loads(prefs_path.read_text(encoding="utf-8")) == {
            "last_export_dir": str(export_dir_1)
        }

        # Subsequent save starts in last_export_dir and supports tuple returns.
        dest2 = export_dir_2 / "bundle.zip"
        app.window.dialog_result = (str(dest2),)
        zip_bytes = b"PK\x03\x04fake-zip"
        res2 = js_api.save_file(
            "bundle.zip", base64.b64encode(zip_bytes).decode("ascii")
        )
        assert res2 == {"ok": True, "path": str(dest2)}
        assert dest2.read_bytes() == zip_bytes
        assert app.window.save_dialog_calls[-1]["directory"] == str(
            export_dir_1
        )
        assert json.loads(prefs_path.read_text(encoding="utf-8")) == {
            "last_export_dir": str(export_dir_2)
        }
    finally:
        server.server_close()


def test_js_api_save_file_cancellation_and_filename_sanitization(
    tmp_path: Path,
) -> None:
    prefs_path = tmp_path / "prefs.json"
    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server([], plugin_manager=mgr)
    fake_webview = _make_fake_webview()
    fake_webview.FileDialog = SimpleNamespace(OPEN=10, SAVE=30)

    try:
        app = DesktopApp(
            server,
            plugin_manager=mgr,
            start_page=page,
            title=title,
            initial_dir=tmp_path,
            prefs_path=prefs_path,
        )
        js_api = app.build_js_api(fake_webview)
        app.window = _FakeWindow(
            title,
            app.url,
            1280,
            840,
            js_api=js_api,
            dialog_result=None,
        )

        # Cancelled dialog (None and empty tuple)
        cancelled = js_api.save_file(
            "../../secret/nested.svg",
            base64.b64encode(b"<svg/>").decode("ascii"),
        )
        assert cancelled == {"ok": False, "cancelled": True}
        assert (
            app.window.save_dialog_calls[-1]["save_filename"] == "nested.svg"
        )
        assert not prefs_path.exists()

        app.window.dialog_result = ()
        assert js_api.save_file(
            r"C:\Users\alice\out.cif",
            base64.b64encode(b"data_x").decode("ascii"),
        ) == {"ok": False, "cancelled": True}
        assert app.window.save_dialog_calls[-1]["save_filename"] == "out.cif"

        # Fallback filename for empty / dot names
        assert js_api.save_file(
            "..", base64.b64encode(b"abc").decode("ascii")
        ) == {"ok": False, "cancelled": True}
        assert app.window.save_dialog_calls[-1]["save_filename"] == "export"
    finally:
        server.server_close()


def test_desktop_server_csp_allows_pywebview_js_api_only_in_desktop_mode(
    tmp_path: Path,
) -> None:
    """pywebview's JS API bridge uses new Function(...); allow unsafe-eval
    only when desktop=True while keeping stoms web strictly script-src 'self'.
    """
    import threading
    import urllib.request

    from stoms.web.server import AccessOptions, create_server

    ledger = AtomsLedger(tmp_path / "csp.ledger")
    web_server = create_server(
        ledger,
        "web",
        port=0,
        access=AccessOptions(token=None, uploads=True),
        desktop=False,
    )
    desktop_server = create_server(
        ledger,
        "desktop",
        port=0,
        access=AccessOptions(token=None, uploads=True),
        desktop=True,
    )
    t_web = threading.Thread(target=web_server.serve_forever, daemon=True)
    t_desk = threading.Thread(target=desktop_server.serve_forever, daemon=True)
    t_web.start()
    t_desk.start()
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{web_server.server_address[1]}/"
        ) as resp:
            web_csp = resp.headers.get("Content-Security-Policy", "")
        with urllib.request.urlopen(
            f"http://127.0.0.1:{desktop_server.server_address[1]}/"
        ) as resp:
            desk_csp = resp.headers.get("Content-Security-Policy", "")
        assert "script-src 'self';" in web_csp
        assert "'unsafe-eval'" not in web_csp
        assert "script-src 'self' 'unsafe-eval';" in desk_csp
    finally:
        web_server.shutdown()
        web_server.server_close()
        desktop_server.shutdown()
        desktop_server.server_close()


def test_desktop_too_many_frames_prompts_and_loads_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stoms.web import extxyz

    monkeypatch.setattr(extxyz, "MAX_FRAMES", 5)
    traj_path = tmp_path / "md.extxyz"
    frames = [
        Atoms(
            "H2",
            positions=[[0, 0, 0], [0, 0, 0.74 + 0.05 * i]],
            cell=[5] * 3,
            pbc=True,
        )
        for i in range(8)
    ]
    write(traj_path, frames, format="extxyz")

    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    server, page, title = build_desktop_server((), plugin_manager=mgr)
    fake_webview = _make_fake_webview()
    try:
        app = DesktopApp(
            server, plugin_manager=mgr, start_page=page, title=title
        )
        app.window = _FakeWindow(title, app.url, 1280, 840)
        js_api = app.build_js_api(fake_webview)

        # Opening without frames invokes the frontend frame-range prompt hook.
        opened = app.open_paths([traj_path])
        assert opened == []
        assert len(app.window.js_calls) == 1
        call = app.window.js_calls[0]
        assert "STOMS_PROMPT_FRAME_RANGE" in call
        payload_start = call.index("{")
        payload_end = call.rindex("}") + 1
        info = json.loads(call[payload_start:payload_end])
        assert info["filename"] == "md.extxyz"
        assert info["total_frames"] == 8
        assert info["max_frames"] == 5
        assert info["path"] == str(traj_path)
        assert "--frames" in info["error"]

        # Retrying with an explicit slice via DesktopJsApi loads the subset.
        res = js_api.open_path_with_frames(str(traj_path), "::2")
        assert res["ok"] is True
        assert len(res["added"]) == 1
        assert res["added"][0]["member_count"] == 4
        assert app.window.loaded_urls
        assert "#/aggregations/" in app.window.loaded_urls[-1]

        # A slice still exceeding MAX_FRAMES returns ok=False with an error.
        too_big = js_api.open_path_with_frames(str(traj_path), ":7")
        assert too_big["ok"] is False
        assert "more than 5" in too_big["error"]
    finally:
        server.server_close()


def test_window_closed_does_not_block_gui_thread(tmp_path: Path) -> None:
    """_on_window_closed must return immediately even if shutdown stalls."""
    import threading
    import time

    release = threading.Event()
    shutdown_started = threading.Event()
    closed = threading.Event()

    class _SlowServer:
        def browser_url(self, page: str = "") -> str:
            return f"http://127.0.0.1:9999/{page}"

        def shutdown(self) -> None:
            shutdown_started.set()
            release.wait(timeout=5.0)

        def server_close(self) -> None:
            closed.set()

    mgr = PluginManager(base_dir=tmp_path / "plugins", variant="lite")
    app = DesktopApp(
        _SlowServer(),  # type: ignore[arg-type]
        plugin_manager=mgr,
    )
    t0 = time.monotonic()
    app._on_window_closed()
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5
    assert shutdown_started.wait(timeout=1.0)

    # stop_server respects its timeout instead of deadlocking forever.
    t1 = time.monotonic()
    app.stop_server(timeout=0.05)
    assert time.monotonic() - t1 < 0.5

    # Once unblocked, server_close completes cleanly.
    release.set()
    assert closed.wait(timeout=1.0)


def test_macos_quit_hook_routes_terminate_to_on_quit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    from stoms.desktop import app as desktop_app

    class _FakeDelegate:
        def applicationShouldTerminate_(self, ns_app: object) -> int:
            return 1

    class _FakeBrowserView:
        AppDelegate = _FakeDelegate

    fake_appkit = types.SimpleNamespace(NSTerminateCancel=0)
    fake_cocoa = types.SimpleNamespace(BrowserView=_FakeBrowserView)
    fake_platforms = types.SimpleNamespace(cocoa=fake_cocoa)

    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setitem(sys.modules, "webview.platforms", fake_platforms)
    monkeypatch.setitem(sys.modules, "webview.platforms.cocoa", fake_cocoa)

    called: list[bool] = []
    ok = desktop_app._install_macos_quit_hook(lambda: called.append(True))
    assert ok is True
    ret = _FakeDelegate().applicationShouldTerminate_(object())
    assert ret == 0
    assert called == [True]


def test_exit_if_stray_non_daemon_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import threading

    from stoms.desktop import app as desktop_app

    exit_codes: list[int] = []
    monkeypatch.setattr(os, "_exit", lambda code: exit_codes.append(code))

    # No stray non-daemon threads -> does not call os._exit.
    desktop_app._exit_if_stray_non_daemon_threads(0)
    assert exit_codes == []

    # With a live non-daemon thread -> flushes and calls os._exit(0).
    release = threading.Event()
    stray = threading.Thread(
        target=lambda: release.wait(timeout=5.0), daemon=False
    )
    stray.start()
    try:
        desktop_app._exit_if_stray_non_daemon_threads(0)
        assert exit_codes == [0]
    finally:
        release.set()
        stray.join(timeout=2.0)
