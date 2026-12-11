"""Standalone native desktop shell for STOMS (``stoms app``).

Hosts a strictly local STOMS HTTP server on ``127.0.0.1:0`` and displays it
inside a native ``pywebview`` window (WebKit on macOS/Linux, Edge WebView2 on
Windows). Never starts or connects to a remote server.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..atomsledger import AtomsLedger, IntegrityError
from ..web.server import (
    BadRequest,
    ViewerServer,
    create_empty_server,
    create_server,
)
from .plugins import (
    PluginError,
    PluginManager,
    activate_plugin_paths,
    platform_data_dir,
)

PYWEBVIEW_INSTALL_MSG = (
    "The standalone desktop window requires pywebview, which is not "
    "installed in this Python environment.\n"
    'Install the desktop extra: pip install "stoms[desktop]" '
    '(or uvx --from "stoms[desktop]" stoms app).\n'
    "Alternatively, use the browser viewer with: stoms serve --open"
)

DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 840


class DesktopAppError(RuntimeError):
    """Raised when the desktop application cannot start or open an input."""


def _import_webview(webview_module: Any = None) -> Any:
    if webview_module is not None:
        return webview_module
    try:
        import webview  # type: ignore[import-not-found]
    except ImportError as error:
        raise DesktopAppError(PYWEBVIEW_INSTALL_MSG) from error
    return webview


def _is_sqlite_ledger(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            return stream.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def resolve_input_paths(paths: Sequence[Path]) -> list[Path]:
    """Validate and expand file/directory arguments passed to ``stoms app``."""
    resolved: list[Path] = []
    for raw in paths:
        path = Path(raw).expanduser()
        if not path.exists():
            raise DesktopAppError(f"path does not exist: {path}")
        if path.is_dir():
            children = sorted(
                child
                for child in path.iterdir()
                if child.is_file()
                and not child.name.startswith(".")
                and os.access(child, os.R_OK)
            )
            if not children:
                raise DesktopAppError(
                    f"directory contains no readable files: {path}"
                )
            resolved.extend(children)
        elif path.is_file():
            if not os.access(path, os.R_OK):
                raise DesktopAppError(f"file is not readable: {path}")
            resolved.append(path)
        else:
            raise DesktopAppError(f"not a regular file or directory: {path}")
    return resolved


def _start_page_for_aggregation(aggregation: Any) -> str:
    if len(aggregation.members) == 1:
        return f"#/structures/{aggregation.members[0].structure_id}"
    return f"#/aggregations/{aggregation.id}"


def _build_single_file_server(
    path: Path,
    *,
    plugin_manager: PluginManager,
) -> tuple[ViewerServer, str, str]:
    title = f"STOMS — {path.name}"

    if _is_sqlite_ledger(path):
        try:
            ledger = AtomsLedger.open(path, read_only=True)
            server = create_server(
                ledger,
                str(path),
                host="127.0.0.1",
                port=0,
                plugin_manager=plugin_manager,
            )
        except (IntegrityError, sqlite3.DatabaseError) as error:
            raise DesktopAppError(str(error)) from error
        return server, "", title

    from ..parsers.v_sim import VSimParseError
    from ..web.extxyz import ExtxyzLoadError, load_extxyz
    from ..web.orbitals import (
        OrbitalInputError,
        is_orbital_file,
        load_orbitals,
    )
    from ..web.phonons import PhononInputError, is_phonopy, load_phonons
    from ..web.smiles import SmilesError, is_smi_path, load_smi_file
    from ..web.v_sim import is_v_sim, load_v_sim

    directory = tempfile.TemporaryDirectory(prefix="stoms-desktop-")
    try:
        ledger = AtomsLedger(Path(directory.name) / "session.ledger")
        if is_phonopy(path):
            aggregation, phonons = load_phonons(ledger, path)
            server = create_server(
                ledger,
                str(path),
                host="127.0.0.1",
                port=0,
                phonons=phonons,
                on_close=directory.cleanup,
                plugin_manager=plugin_manager,
            )
            page = _start_page_for_aggregation(aggregation)
        elif is_v_sim(path):
            aggregation, modes = load_v_sim(ledger, path)
            server = create_server(
                ledger,
                str(path),
                host="127.0.0.1",
                port=0,
                modes=modes,
                on_close=directory.cleanup,
                plugin_manager=plugin_manager,
            )
            page = _start_page_for_aggregation(aggregation)
        elif is_orbital_file(path):
            aggregation, orbitals = load_orbitals(ledger, path)
            server = create_server(
                ledger,
                str(path),
                host="127.0.0.1",
                port=0,
                orbitals=orbitals,
                on_close=directory.cleanup,
                plugin_manager=plugin_manager,
            )
            page = _start_page_for_aggregation(aggregation)
        elif is_smi_path(path):
            aggregation = load_smi_file(ledger, path)
            server = create_server(
                ledger,
                str(path),
                host="127.0.0.1",
                port=0,
                on_close=directory.cleanup,
                plugin_manager=plugin_manager,
            )
            page = _start_page_for_aggregation(aggregation)
        else:
            aggregation = load_extxyz(ledger, path, file_format=None)
            server = create_server(
                ledger,
                str(path),
                host="127.0.0.1",
                port=0,
                on_close=directory.cleanup,
                plugin_manager=plugin_manager,
            )
            page = _start_page_for_aggregation(aggregation)
    except (
        ExtxyzLoadError,
        OrbitalInputError,
        PhononInputError,
        SmilesError,
        VSimParseError,
        OSError,
        ValueError,
    ) as error:
        directory.cleanup()
        raise DesktopAppError(str(error)) from error
    except BaseException:
        directory.cleanup()
        raise
    return server, page, title


def build_desktop_server(
    paths: Sequence[Path] = (),
    *,
    plugin_manager: PluginManager | None = None,
) -> tuple[ViewerServer, str, str]:
    """Create a strictly local ``127.0.0.1:0`` server for the desktop app.

    - 0 paths: empty drop-zone session via :func:`create_empty_server`.
    - 1 path: direct single-file session (structure, orbital, phonon, v_sim,
      or SQLite ledger).
    - 2+ paths: multi-file session loading every file into an interactive
      session.

    Returns ``(server, start_page_fragment, default_window_title)``.
    """
    manager = plugin_manager or PluginManager()
    resolved = resolve_input_paths(paths)

    if not resolved:
        server = create_empty_server(
            host="127.0.0.1",
            port=0,
            plugin_manager=manager,
        )
        return server, "", "STOMS"

    if len(resolved) == 1:
        return _build_single_file_server(resolved[0], plugin_manager=manager)

    server = create_empty_server(
        host="127.0.0.1",
        port=0,
        label=f"{len(resolved)} files",
        plugin_manager=manager,
    )
    first_result: dict[str, Any] | None = None
    try:
        assert server.view is not None
        for path in resolved:
            added = server.view.add_file(path.name, path.read_bytes())
            if first_result is None:
                first_result = added
    except (BadRequest, OSError) as error:
        server.server_close()
        raise DesktopAppError(str(error)) from error
    except BaseException:
        server.server_close()
        raise

    page = ""
    if first_result is not None:
        structure_ids = first_result.get("structure_ids") or []
        if len(structure_ids) == 1:
            page = f"#/structures/{structure_ids[0]}"
        elif first_result.get("id"):
            page = f"#/aggregations/{first_result['id']}"
    return server, page, f"STOMS — {len(resolved)} files"


def desktop_prefs_path() -> Path:
    """Return the path to the persistent desktop preferences JSON file."""
    return platform_data_dir() / "stoms" / "desktop_prefs.json"


def _load_desktop_prefs(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _save_desktop_prefs(path: Path, prefs: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(prefs, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass


def _sanitize_filename(filename: str) -> str:
    """Return a safe basename for the native Save File dialog."""
    raw = str(filename or "")
    base = raw.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in base if ord(ch) >= 32).strip()
    if not cleaned or cleaned in {".", ".."}:
        return "export"
    return cleaned


def _wake_macos_event_loop() -> None:
    """Post a dummy NSEvent so AppKit's ``NSApplication.run()`` exits after ``stop:``.

    Per Apple's AppKit docs, ``NSApplication.stop:`` only exits ``run()`` once
    the next ``NSEvent`` is dequeued. Calling ``window.destroy()`` via
    ``AppHelper.callAfter`` (e.g., ``File -> Quit`` or ``Cmd+Q``) happens
    outside a window-close event, which can leave ``pywebview``'s Cocoa loop
    stalled until a dummy event wakes it.
    """
    try:
        import AppKit  # type: ignore[import-not-found]
        import Foundation  # type: ignore[import-not-found]
        from PyObjCTools import AppHelper  # type: ignore[import-not-found]
    except Exception:
        return

    def _post() -> None:
        with contextlib.suppress(Exception):
            ns_app = AppKit.NSApplication.sharedApplication()
            event_type = getattr(
                AppKit,
                "NSEventTypeApplicationDefined",
                getattr(AppKit, "NSApplicationDefined", 15),
            )
            event = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                event_type,
                Foundation.NSMakePoint(0.0, 0.0),
                0,
                0.0,
                0,
                None,
                0,
                0,
                0,
            )
            if event is not None:
                ns_app.postEvent_atStart_(event, True)

    with contextlib.suppress(Exception):
        AppHelper.callAfter(_post)


def _install_macos_quit_hook(on_quit: Any) -> bool:
    """Route macOS ``Cmd+Q`` / ``terminate:`` through ``window.destroy()``.

    ``pywebview``'s Cocoa ``AppDelegate.applicationShouldTerminate_`` returns
    ``YES``, letting AppKit call ``terminate:`` without running
    ``windowWillClose_``. Replacing it to trigger ``on_quit()`` (which closes
    the window via the same path as the red close button and wakes the event
    loop) and returning ``NSTerminateCancel`` (0) lets ``webview.start()``
    return cleanly to Python.
    """
    try:
        import AppKit  # type: ignore[import-not-found]
        from webview.platforms import cocoa  # type: ignore[import-not-found]
    except Exception:
        return False

    delegate_cls = getattr(
        getattr(cocoa, "BrowserView", None), "AppDelegate", None
    )
    if delegate_cls is None:
        return False

    cancel = getattr(AppKit, "NSTerminateCancel", 0)

    def _application_should_terminate(self: Any, app: Any) -> Any:
        with contextlib.suppress(Exception):
            on_quit()
        return cancel

    with contextlib.suppress(Exception):
        delegate_cls.applicationShouldTerminate_ = (
            _application_should_terminate
        )
        return True
    return False


def _has_stray_non_daemon_threads() -> bool:
    """Return True if any non-daemon worker thread is still alive."""
    main_t = threading.main_thread()
    return any(
        t.is_alive() and not t.daemon and t is not main_t
        for t in threading.enumerate()
    )


def _exit_if_stray_non_daemon_threads(code: int) -> None:
    """Bypass ``_Py_Finalize`` thread-join deadlocks on ``pywebview`` exit.

    ``pywebview`` spawns non-daemon callback threads (for JS API calls, menu
    actions, and window events on macOS, Linux, and Windows) that can remain
    blocked waiting on the GUI main thread after ``webview.start()`` returns,
    causing ``Py_Exit`` -> ``wait_for_thread_shutdown`` to hang indefinitely.
    Once ``app.run()`` has finished and stopped the local server, flushing
    stdio and calling ``os._exit(code)`` exits cleanly without hanging.
    """
    if not _has_stray_non_daemon_threads():
        return
    with contextlib.suppress(Exception):
        sys.stdout.flush()
    with contextlib.suppress(Exception):
        sys.stderr.flush()
    os._exit(code)


class DesktopJsApi:
    """Lightweight JS bridge exposed to the webview as ``window.pywebview.api``."""

    def __init__(self, app: DesktopApp, webview_module: Any) -> None:
        self._app = app
        self._webview_module = webview_module

    def open_file(self) -> list[dict[str, Any]]:
        """Open a native file dialog and load chosen file(s) into the session."""
        return self._app._handle_open_file_menu(self._webview_module)

    def open_path_with_frames(self, path: str, frames: str) -> dict[str, Any]:
        """Open a file directly from disk using an explicit ASE frame slice."""
        try:
            results = self._app.open_paths([Path(path)], frames=frames)
        except DesktopAppError as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True, "added": results}

    def save_file(self, filename: str, data_base64: str) -> dict[str, Any]:
        """Open a native Save File dialog and write base64-encoded bytes."""
        return self._app._handle_save_file(
            self._webview_module, filename, data_base64
        )

    def quit(self) -> None:
        """Close the desktop window and exit cleanly."""
        self._app._handle_quit_menu()


class DesktopApp:
    """Controller for the native ``pywebview`` window and local STOMS server."""

    def __init__(
        self,
        server: ViewerServer,
        *,
        plugin_manager: PluginManager,
        start_page: str = "",
        title: str = "STOMS",
        initial_dir: Path | None = None,
        prefs_path: Path | None = None,
    ) -> None:
        self.server = server
        self.plugin_manager = plugin_manager
        self.start_page = start_page
        self.title = title
        self.initial_dir = initial_dir
        self._prefs_path = (
            prefs_path if prefs_path is not None else desktop_prefs_path()
        )
        self.window: Any = None
        self.js_api: DesktopJsApi | None = None
        self._thread: threading.Thread | None = None
        self._shutdown_thread: threading.Thread | None = None
        self._stop_lock = threading.Lock()
        self._stopped = False

    @property
    def url(self) -> str:
        return self.server.browser_url(self.start_page)

    def start_server(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self.server.serve_forever,
            name="stoms-desktop-server",
            daemon=True,
        )
        self._thread.start()

    def _shutdown_server_worker(self) -> None:
        with contextlib.suppress(Exception):
            self.server.shutdown()
        with contextlib.suppress(Exception):
            self.server.server_close()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _start_shutdown_thread(self) -> threading.Thread | None:
        with self._stop_lock:
            if self._stopped:
                return self._shutdown_thread
            self._stopped = True
            worker = threading.Thread(
                target=self._shutdown_server_worker,
                name="stoms-desktop-shutdown",
                daemon=True,
            )
            self._shutdown_thread = worker
            worker.start()
            return worker

    def stop_server(self, *, timeout: float = 2.0) -> None:
        """Stop the local HTTP server without ever hanging indefinitely."""
        worker = self._start_shutdown_thread()
        if worker is not None and worker.is_alive():
            worker.join(timeout=timeout)

    def _on_window_closed(self) -> None:
        # Never block the GUI main thread (especially macOS Cocoa during Cmd+Q):
        # kick off server teardown on a daemon thread and return immediately.
        self._start_shutdown_thread()
        if sys.platform == "darwin":
            _wake_macos_event_loop()

    def _notify_user(self, message: str) -> None:
        """Show a short status/error notice in the webview (or stderr)."""
        if self.window is not None and hasattr(self.window, "evaluate_js"):
            with contextlib.suppress(Exception):
                self.window.evaluate_js(f"window.alert({json.dumps(message)})")
                return
        print(message, file=sys.stderr, flush=True)

    def _prompt_frame_range(
        self, path: Path, message: str, payload: dict[str, Any]
    ) -> bool:
        """Ask the frontend to open the interactive frame-range dialog."""
        if self.window is None or not hasattr(self.window, "evaluate_js"):
            return False
        info = {
            "filename": payload.get("filename", path.name),
            "total_frames": payload.get("total_frames"),
            "max_frames": payload.get("max_frames"),
            "suggested_step": payload.get("suggested_step"),
            "error": message,
            "path": str(path),
        }
        js = (
            "window.STOMS_PROMPT_FRAME_RANGE && "
            f"window.STOMS_PROMPT_FRAME_RANGE({json.dumps(info)})"
        )
        try:
            self.window.evaluate_js(js)
            return True
        except Exception:
            return False

    def open_paths(
        self,
        paths: Sequence[str | Path],
        *,
        frames: str | None = None,
    ) -> list[dict[str, Any]]:
        """Open additional file(s) in the running session.

        Used by the native **File → Open File…** menu, macOS ``openFile``
        runtime events, and the interactive frame-range dialog.
        """
        if self.server.view is None:
            raise DesktopAppError(
                "Server session does not support adding files"
            )
        resolved = resolve_input_paths([Path(p) for p in paths])
        results: list[dict[str, Any]] = []
        loaded_paths: list[Path] = []
        for path in resolved:
            try:
                added = self.server.view.add_file(
                    path.name, path.read_bytes(), frames=frames
                )
            except BadRequest as error:
                if (
                    frames is None
                    and isinstance(error.payload, dict)
                    and error.payload.get("code") == "too_many_frames"
                    and self._prompt_frame_range(
                        path, str(error), error.payload
                    )
                ):
                    continue
                raise DesktopAppError(str(error)) from error
            except OSError as error:
                raise DesktopAppError(str(error)) from error
            results.append(added)
            loaded_paths.append(path)
        if results and self.window is not None:
            last = results[-1]
            structure_ids = last.get("structure_ids") or []
            if len(structure_ids) == 1:
                fragment = f"#/structures/{structure_ids[0]}"
            else:
                fragment = f"#/aggregations/{last['id']}"
            with contextlib.suppress(Exception):
                self.window.load_url(self.server.browser_url(fragment))
            if hasattr(self.window, "set_title"):
                new_title = (
                    f"STOMS — {loaded_paths[-1].name}"
                    if len(loaded_paths) == 1
                    else f"STOMS — {len(loaded_paths)} files"
                )
                with contextlib.suppress(Exception):
                    self.window.set_title(new_title)
        return results

    def _handle_open_file_menu(
        self, webview_module: Any
    ) -> list[dict[str, Any]]:
        if self.window is None or not hasattr(
            self.window, "create_file_dialog"
        ):
            return []
        dialog_type = getattr(webview_module, "OPEN_DIALOG", 10)
        selected = self.window.create_file_dialog(
            dialog_type, allow_multiple=True
        )
        if not selected:
            return []
        try:
            return self.open_paths(selected)
        except DesktopAppError as error:
            self._notify_user(f"Could not open file: {error}")
            return []

    def _default_export_dir(self) -> str:
        """Choose the initial directory for the native Save File dialog."""
        prefs = _load_desktop_prefs(self._prefs_path)
        last_dir = prefs.get("last_export_dir")
        if isinstance(last_dir, str) and last_dir:
            candidate = Path(last_dir).expanduser()
            if candidate.is_dir():
                return str(candidate)
        if self.initial_dir is not None and self.initial_dir.is_dir():
            return str(self.initial_dir)
        downloads = Path.home() / "Downloads"
        if downloads.is_dir():
            return str(downloads)
        return str(Path.home())

    def _record_export_dir(self, directory: Path) -> None:
        prefs = _load_desktop_prefs(self._prefs_path)
        prefs["last_export_dir"] = str(directory)
        _save_desktop_prefs(self._prefs_path, prefs)

    def _handle_save_file(
        self,
        webview_module: Any,
        filename: str,
        data_base64: str,
    ) -> dict[str, Any]:
        if self.window is None or not hasattr(
            self.window, "create_file_dialog"
        ):
            return {
                "ok": False,
                "error": "Desktop window does not support file dialogs",
            }
        safe_name = _sanitize_filename(filename)
        file_dialog_enum = getattr(webview_module, "FileDialog", None)
        dialog_type = (
            getattr(file_dialog_enum, "SAVE", None)
            if file_dialog_enum is not None
            else None
        )
        if dialog_type is None:
            dialog_type = getattr(webview_module, "SAVE_DIALOG", 30)
        directory = self._default_export_dir()
        try:
            selected = self.window.create_file_dialog(
                dialog_type,
                directory=directory,
                save_filename=safe_name,
            )
        except Exception as error:
            return {"ok": False, "error": str(error)}

        if not selected:
            return {"ok": False, "cancelled": True}
        if isinstance(selected, (list, tuple)):
            selected = selected[0] if selected else None
            if not selected:
                return {"ok": False, "cancelled": True}

        try:
            raw = base64.b64decode(data_base64)
        except (binascii.Error, ValueError, TypeError) as error:
            return {"ok": False, "error": f"Invalid export payload: {error}"}

        dest = Path(str(selected))
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
        except OSError as error:
            return {"ok": False, "error": str(error)}

        self._record_export_dir(dest.parent)
        return {"ok": True, "path": str(dest)}

    def _handle_quit_menu(self) -> None:
        if self.window is not None and hasattr(self.window, "destroy"):
            with contextlib.suppress(Exception):
                self.window.destroy()
        if sys.platform == "darwin":
            _wake_macos_event_loop()

    def build_js_api(self, webview_module: Any) -> DesktopJsApi:
        """Build the ``window.pywebview.api`` bridge for the in-app menu bar."""
        return DesktopJsApi(self, webview_module)

    def _handle_plugin_action(
        self, name: str, action: str
    ) -> threading.Thread:
        """Run a plugin install/update/uninstall action off the GUI thread."""

        def worker() -> None:
            try:
                if action == "install":
                    result = self.plugin_manager.install(name, upgrade=False)
                    self._notify_user(
                        f"{result['label']} activated ({result['status']})."
                    )
                elif action == "update":
                    result = self.plugin_manager.install(name, upgrade=True)
                    self._notify_user(f"{result['label']} updated.")
                elif action == "uninstall":
                    result = self.plugin_manager.uninstall(name)
                    self._notify_user(f"{result['label']} removed.")
                elif action == "info":
                    result = self.plugin_manager.status(name)
                    self._notify_user(
                        f"{result['label']}: {result['status']}."
                    )
            except PluginError as error:
                self._notify_user(str(error))

        thread = threading.Thread(
            target=worker,
            name=f"stoms-plugin-{name}-{action}",
            daemon=True,
        )
        thread.start()
        return thread

    def build_menu(
        self, webview_module: Any, *, platform: str | None = None
    ) -> list[Any]:
        """Build a minimal native ``File`` menu on macOS only.

        On Windows and Linux the live in-app menu bar sits at the top of the
        window, so returning ``[]`` avoids duplicate menu bars. On macOS the
        system bar sits at the top of the screen, so we keep a minimal ``File``
        menu (``Open File…`` and ``Quit``).
        """
        plat = sys.platform if platform is None else platform
        if plat != "darwin":
            return []

        menu_mod = getattr(webview_module, "menu", None)
        if menu_mod is None or not all(
            hasattr(menu_mod, attr) for attr in ("Menu", "MenuAction")
        ):
            return []

        menu_cls = menu_mod.Menu
        action_cls = menu_mod.MenuAction
        sep_cls = getattr(menu_mod, "MenuSeparator", None)

        file_items: list[Any] = [
            action_cls(
                "Open File…",
                lambda: self._handle_open_file_menu(webview_module),
            ),
        ]
        if sep_cls is not None:
            file_items.append(sep_cls())
        file_items.append(action_cls("Quit", self._handle_quit_menu))

        return [menu_cls("File", file_items)]

    def run(
        self,
        *,
        webview_module: Any = None,
        width: int = DEFAULT_WIDTH,
        height: int = DEFAULT_HEIGHT,
        debug: bool = False,
    ) -> None:
        """Start the local server, open the native window, and clean up on close."""
        webview = _import_webview(webview_module)
        self.start_server()
        try:
            self.js_api = self.build_js_api(webview)
            self.window = webview.create_window(
                self.title,
                self.url,
                width=width,
                height=height,
                js_api=self.js_api,
            )
            events = getattr(self.window, "events", None)
            if events is not None and hasattr(events, "closed"):
                with contextlib.suppress(Exception):
                    events.closed += self._on_window_closed
            settings = getattr(webview, "settings", None)
            if isinstance(settings, dict):
                settings["ALLOW_DOWNLOADS"] = True
            menu = self.build_menu(webview)
            start_kwargs: dict[str, Any] = {"debug": debug}
            if menu:
                start_kwargs["menu"] = menu
            if (
                sys.platform.startswith("linux")
                and not os.environ.get("PYWEBVIEW_GUI")
                and importlib.util.find_spec("gi") is None
                and importlib.util.find_spec("qtpy") is not None
            ):
                start_kwargs["gui"] = "qt"
            if sys.platform == "darwin":
                _install_macos_quit_hook(self._handle_quit_menu)
            webview.start(**start_kwargs)
        finally:
            self.stop_server()


def launch_desktop_app(
    paths: Sequence[Path] = (),
    *,
    title: str | None = None,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    debug: bool = False,
    plugin_manager: PluginManager | None = None,
    webview_module: Any = None,
) -> int:
    """Entry point for ``stoms app`` and frozen PyInstaller desktop builds."""
    manager = plugin_manager or PluginManager()
    manager.activate_paths()

    try:
        webview = _import_webview(webview_module)
        server, start_page, default_title = build_desktop_server(
            paths,
            plugin_manager=manager,
        )
    except DesktopAppError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"error: cannot start local server: {error}", file=sys.stderr)
        return 1

    initial_dir: Path | None = None
    if paths:
        first_input = Path(paths[0]).expanduser()
        initial_dir = (
            first_input if first_input.is_dir() else first_input.parent
        )

    app = DesktopApp(
        server,
        plugin_manager=manager,
        start_page=start_page,
        title=title or default_title,
        initial_dir=initial_dir,
    )
    try:
        app.run(
            webview_module=webview,
            width=width,
            height=height,
            debug=debug,
        )
    except DesktopAppError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if webview_module is None:
        _exit_if_stray_non_daemon_threads(0)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Standalone entry point for frozen PyInstaller desktop executables."""
    activate_plugin_paths()
    raw = list(sys.argv[1:] if argv is None else argv)
    debug = False
    file_args: list[Path] = []
    for arg in raw:
        # Filter out macOS Finder's automatic Process Serial Number argument.
        if arg.startswith("-psn_"):
            continue
        if arg == "--debug":
            debug = True
            continue
        file_args.append(Path(arg))
    return launch_desktop_app(file_args, debug=debug)
