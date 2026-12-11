"""Frozen desktop entrypoint for PyInstaller bundles."""

from __future__ import annotations

import multiprocessing
import os
import sys


def _restore_linux_library_path() -> None:
    """Restore ``LD_LIBRARY_PATH`` before WebKitGTK spawns child processes.

    PyInstaller's bootloader prepends ``_internal/`` (with bundled GLib/GIO)
    to ``LD_LIBRARY_PATH``. System WebKitGTK helper binaries
    (``WebKitWebProcess`` / ``WebKitNetworkProcess``) inherit that environment
    and crash on startup if they load PyInstaller's bundled libraries instead
    of the system ones, leaving a blank white window.
    """
    if not (
        sys.platform.startswith("linux") and getattr(sys, "frozen", False)
    ):
        return
    orig = os.environ.get("LD_LIBRARY_PATH_ORIG")
    if orig is None:
        os.environ.pop("LD_LIBRARY_PATH", None)
    else:
        os.environ["LD_LIBRARY_PATH"] = orig


def _run() -> int:
    multiprocessing.freeze_support()
    _restore_linux_library_path()
    from stoms.desktop.app import main

    return main()


if __name__ == "__main__":
    raise SystemExit(_run())
