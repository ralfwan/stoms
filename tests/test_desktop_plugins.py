"""Unit tests for the STOMS desktop on-demand plugin manager and /api/plugins."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

import pytest
from web_access_helpers import bare_opener

from stoms.desktop.plugins import (
    PLUGINS,
    PluginError,
    PluginManager,
    activate_plugin_paths,
    desktop_variant,
    find_uv,
    platform_data_dir,
    plugin_dir,
    python_abi_tag,
)
from stoms.web.server import create_empty_server


def test_platform_data_dir_resolves_per_os(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert (
        platform_data_dir(
            platform="win32",
            env={"LOCALAPPDATA": str(tmp_path / "LocalAppData")},
            home=home,
        )
        == tmp_path / "LocalAppData"
    )
    assert (
        platform_data_dir(platform="win32", env={}, home=home)
        == home / "AppData" / "Local"
    )
    assert (
        platform_data_dir(platform="darwin", env={}, home=home)
        == home / "Library" / "Application Support"
    )
    assert (
        platform_data_dir(
            platform="linux",
            env={"XDG_DATA_HOME": str(tmp_path / "xdg")},
            home=home,
        )
        == tmp_path / "xdg"
    )
    assert (
        platform_data_dir(platform="linux", env={}, home=home)
        == home / ".local" / "share"
    )


def test_plugin_dir_scopes_by_python_version_and_honors_override(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    scoped = plugin_dir(
        python_version=(3, 12),
        platform="linux",
        env={},
        home=home,
    )
    assert scoped == home / ".local" / "share" / "stoms" / "plugins" / "py3.12"
    assert python_abi_tag((3, 11)) == "py3.11"

    override = plugin_dir(
        python_version=(3, 12),
        platform="linux",
        env={"STOMS_PLUGIN_DIR": str(tmp_path / "custom")},
        home=home,
    )
    assert override == tmp_path / "custom"


def test_activate_plugin_paths_adds_sys_path_and_allows_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    orbitals_dir = tmp_path / "orbitals"
    orbitals_dir.mkdir()
    mod_name = "_stoms_test_dummy_plugin_mod"
    (orbitals_dir / f"{mod_name}.py").write_text(
        "VALUE = 42\n", encoding="utf-8"
    )

    added = activate_plugin_paths(tmp_path)
    assert added == [orbitals_dir]
    assert str(orbitals_dir) in sys.path

    # Second call is a no-op (no duplicate sys.path entries).
    assert activate_plugin_paths(tmp_path) == []

    imported = importlib.import_module(mod_name)
    assert imported.VALUE == 42
    sys.modules.pop(mod_name, None)


def test_desktop_variant_env_and_meipass_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert desktop_variant(env={"STOMS_DESKTOP_VARIANT": "full"}) == "full"
    assert desktop_variant(env={"STOMS_DESKTOP_VARIANT": "lite"}) == "lite"

    marker = tmp_path / "_stoms_variant.txt"
    marker.write_text("lite\n", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert desktop_variant(env={}) == "lite"

    marker.write_text("full\n", encoding="utf-8")
    assert desktop_variant(env={}) == "full"


def test_find_uv_env_and_bundled_meipass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("#!/bin/sh\n", encoding="utf-8")
    assert (
        find_uv(env={"STOMS_UV_BINARY": str(fake_uv)}, platform="linux")
        == fake_uv
    )
    assert (
        find_uv(
            env={"STOMS_UV_BINARY": str(tmp_path / "missing")},
            platform="linux",
        )
        is None
    )

    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert find_uv(env={}, platform="linux") == fake_uv


def test_plugin_manager_lite_install_update_uninstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake_uv = tmp_path / "bin" / "uv"
    fake_uv.parent.mkdir()
    fake_uv.write_text("", encoding="utf-8")

    calls: list[list[str]] = []

    def fake_runner(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        target_idx = cmd.index("--target") + 1
        target = Path(cmd[target_idx])
        (target / "marker.py").write_text("OK = True\n", encoding="utf-8")
        return subprocess.CompletedProcess(
            cmd, 0, stdout="Installed", stderr=""
        )

    manager = PluginManager(
        base_dir=tmp_path / "plugins",
        python_version=(3, 11),
        uv_binary=fake_uv,
        variant="lite",
        runner=fake_runner,
    )

    initial = manager.status("orbitals")
    assert initial["status"] == "available"
    assert initial["path"] is None

    progress: list[str] = []
    installed = manager.install("orbitals", on_progress=progress.append)
    assert installed["status"] == "installed"
    assert installed["path"] == str(tmp_path / "plugins" / "orbitals")
    assert str(tmp_path / "plugins" / "orbitals") in sys.path
    assert len(progress) == 2

    assert calls[0] == [
        str(fake_uv),
        "pip",
        "install",
        "--target",
        str(tmp_path / "plugins" / "orbitals"),
        "--python-version",
        "3.11",
        *PLUGINS["orbitals"].packages,
    ]

    # Update passes --upgrade.
    updated = manager.install("orbitals", upgrade=True)
    assert updated["status"] == "installed"
    assert "--upgrade" in calls[1]

    # Uninstall removes directory and sys.path entry.
    removed = manager.uninstall("orbitals")
    assert removed["status"] == "available"
    assert not (tmp_path / "plugins" / "orbitals").exists()
    assert str(tmp_path / "plugins" / "orbitals") not in sys.path


def test_plugin_manager_full_variant_reports_builtin(tmp_path: Path) -> None:
    manager = PluginManager(
        base_dir=tmp_path / "plugins",
        python_version=(3, 11),
        variant="full",
    )
    summary = manager.all_statuses()
    assert summary["variant"] == "full"
    assert {p["name"]: p["status"] for p in summary["plugins"]} == {
        "orbitals": "built-in",
        "phonopy": "built-in",
        "smiles": "built-in",
    }

    # Installing a built-in feature is a safe no-op.
    assert manager.install("phonopy")["status"] == "built-in"

    # Uninstalling a built-in feature raises PluginError(code="builtin").
    with pytest.raises(PluginError) as exc:
        manager.uninstall("phonopy")
    assert exc.value.code == "builtin"


def test_plugin_manager_error_handling(tmp_path: Path) -> None:
    # Missing uv binary.
    no_uv = PluginManager(
        base_dir=tmp_path / "plugins",
        python_version=(3, 11),
        variant="lite",
    )
    no_uv._uv_override = None
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("stoms.desktop.plugins.find_uv", lambda: None)
        with pytest.raises(PluginError) as exc:
            no_uv.install("orbitals")
        assert exc.value.code == "uv_missing"

    # Unknown plugin name.
    with pytest.raises(PluginError) as exc:
        no_uv.status("nonexistent")
    assert exc.value.code == "unknown_plugin"

    # Offline error detection.
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")

    def offline_runner(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr="error: Failed to fetch: https://pypi.org/simple/phonopy/ (dns error)",
        )

    offline_mgr = PluginManager(
        base_dir=tmp_path / "plugins",
        python_version=(3, 11),
        uv_binary=fake_uv,
        variant="lite",
        runner=offline_runner,
    )
    with pytest.raises(PluginError) as exc:
        offline_mgr.install("phonopy")
    assert exc.value.code == "offline"
    assert "internet" in str(exc.value).lower()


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


def test_api_plugins_disabled_without_plugin_manager() -> None:
    server = create_empty_server(host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        status, _ = _http_json(f"{base}/api/plugins", token=server.token)
        assert status == 404
        status, _ = _http_json(
            f"{base}/api/plugins/install",
            token=server.token,
            payload={"name": "orbitals"},
        )
        assert status == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_api_plugins_endpoints_in_desktop_mode(tmp_path: Path) -> None:
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")

    def fake_runner(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        target = Path(cmd[cmd.index("--target") + 1])
        (target / "ok.py").write_text("", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    manager = PluginManager(
        base_dir=tmp_path / "plugins",
        python_version=(3, 11),
        uv_binary=fake_uv,
        variant="lite",
        runner=fake_runner,
    )
    server = create_empty_server(
        host="127.0.0.1", port=0, plugin_manager=manager
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"

        # Unauthenticated request is still rejected.
        status, _ = _http_json(f"{base}/api/plugins")
        assert status == 401

        # GET /api/plugins lists available plugins.
        status, body = _http_json(f"{base}/api/plugins", token=server.token)
        assert status == 200
        assert body["variant"] == "lite"
        assert {p["name"]: p["status"] for p in body["plugins"]} == {
            "orbitals": "available",
            "phonopy": "available",
            "smiles": "available",
        }

        # POST /api/plugins/install installs orbitals.
        status, body = _http_json(
            f"{base}/api/plugins/install",
            token=server.token,
            payload={"name": "orbitals"},
        )
        assert status == 200
        assert body["status"] == "installed"

        # POST /api/plugins/uninstall removes orbitals.
        status, body = _http_json(
            f"{base}/api/plugins/uninstall",
            token=server.token,
            payload={"name": "orbitals"},
        )
        assert status == 200
        assert body["status"] == "available"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
