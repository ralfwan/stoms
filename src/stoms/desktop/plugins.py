"""On-demand plugin manager for STOMS standalone desktop builds.

Lite desktop builds bundle STOMS core (``ase``, ``numpy``) and ``symmetry``
(``spglib``) together with an embedded ``uv`` binary. Optional features
(``orbitals`` and ``phonopy``) can be activated on demand into a persistent
per-user directory scoped by the Python ``major.minor`` version::

    <app-data>/stoms/plugins/py<major>.<minor>/<plugin-name>/

At startup, :func:`activate_plugin_paths` injects installed plugin directories
onto ``sys.path`` before any optional imports run, so activated features
persist across restarts and work offline after first activation.

In Full desktop builds (``stoms-full-*``), all optional features are bundled
directly and report status ``"built-in"``.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Indicators in uv stderr that point to a network/offline failure.
_OFFLINE_MARKERS = (
    "failed to fetch",
    "dns error",
    "connection refused",
    "connection reset",
    "timed out",
    "network is unreachable",
    "temporary failure in name resolution",
    "could not resolve",
    "no route to host",
    "offline",
)


class PluginError(RuntimeError):
    """Raised when a plugin operation cannot be completed."""

    def __init__(self, message: str, *, code: str = "plugin_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PluginSpec:
    """Metadata and package requirements for one optional desktop feature."""

    name: str
    label: str
    description: str
    packages: tuple[str, ...]
    probe_modules: tuple[str, ...]


PLUGINS: dict[str, PluginSpec] = {
    "orbitals": PluginSpec(
        name="orbitals",
        label="Molecular orbitals",
        description=(
            "Molecular orbital and volumetric isosurface visualization "
            "(.molden, .cube, .gbw)"
        ),
        packages=("scikit-image>=0.24",),
        probe_modules=("skimage.measure",),
    ),
    "phonopy": PluginSpec(
        name="phonopy",
        label="Phonons (phonopy)",
        description=(
            "Phonon band structures, DOS, and vibrational modes from phonopy"
        ),
        packages=(
            "phonopy>=4.7,<5",
            "pyyaml>=5.3",
            "seekpath>=2.1",
        ),
        probe_modules=("phonopy", "yaml", "seekpath"),
    ),
    "smiles": PluginSpec(
        name="smiles",
        label="SMILES (RDKit)",
        description=(
            "Generate 3D molecular structures from SMILES strings and "
            ".smi / .smiles files via RDKit"
        ),
        packages=("rdkit",),
        probe_modules=("rdkit.Chem",),
    ),
}


def python_abi_tag(python_version: tuple[int, int] | None = None) -> str:
    """Return the version tag used to scope plugin directories (e.g. ``py3.11``)."""
    major, minor = python_version or (
        sys.version_info.major,
        sys.version_info.minor,
    )
    return f"py{major}.{minor}"


def platform_data_dir(
    *,
    platform: str | None = None,
    env: dict[str, str] | os._Environ[str] | None = None,
    home: Path | None = None,
) -> Path:
    """Return the platform-specific per-user application data root."""
    plat = sys.platform if platform is None else platform
    environ = os.environ if env is None else env
    user_home = Path.home() if home is None else home

    if plat == "win32":
        local_app_data = environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data)
        return user_home / "AppData" / "Local"
    if plat == "darwin":
        return user_home / "Library" / "Application Support"
    xdg_data_home = environ.get("XDG_DATA_HOME")
    if xdg_data_home:
        return Path(xdg_data_home)
    return user_home / ".local" / "share"


def plugin_dir(
    *,
    python_version: tuple[int, int] | None = None,
    platform: str | None = None,
    env: dict[str, str] | os._Environ[str] | None = None,
    home: Path | None = None,
) -> Path:
    """Return the version-scoped STOMS desktop plugin directory.

    Honours ``STOMS_PLUGIN_DIR`` when set (useful for tests or portable setups).
    """
    environ = os.environ if env is None else env
    override = environ.get("STOMS_PLUGIN_DIR")
    if override:
        return Path(override).expanduser()
    root = platform_data_dir(platform=platform, env=environ, home=home)
    return root / "stoms" / "plugins" / python_abi_tag(python_version)


def activate_plugin_paths(base_dir: Path | None = None) -> list[Path]:
    """Add installed plugin target directories onto ``sys.path``.

    Safe to call repeatedly at startup before any optional imports run.
    Returns the list of paths newly added to ``sys.path``.
    """
    root = plugin_dir() if base_dir is None else base_dir
    added: list[Path] = []
    if not root.is_dir():
        return added
    for name in PLUGINS:
        target = root / name
        if not target.is_dir():
            continue
        text = str(target)
        if text not in sys.path:
            sys.path.insert(0, text)
            added.append(target)
    if added:
        importlib.invalidate_caches()
    return added


def find_uv(
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    platform: str | None = None,
) -> Path | None:
    """Locate the ``uv`` executable (env override, PyInstaller bundle, or PATH)."""
    environ = os.environ if env is None else env
    plat = sys.platform if platform is None else platform
    exe_name = "uv.exe" if plat == "win32" else "uv"

    override = environ.get("STOMS_UV_BINARY")
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate
        return None

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / exe_name
        if bundled.is_file():
            return bundled

    if getattr(sys, "frozen", False):
        sibling = Path(sys.executable).resolve().parent / exe_name
        if sibling.is_file():
            return sibling

    on_path = shutil.which(exe_name) or shutil.which("uv")
    return Path(on_path) if on_path else None


def desktop_variant(
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    base_dir: Path | None = None,
) -> str:
    """Return ``"full"`` or ``"lite"`` for the current STOMS desktop runtime."""
    environ = os.environ if env is None else env
    explicit = (environ.get("STOMS_DESKTOP_VARIANT") or "").strip().lower()
    if explicit in ("full", "lite"):
        return explicit

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        marker = Path(meipass) / "_stoms_variant.txt"
        if marker.is_file():
            text = marker.read_text(encoding="utf-8").strip().lower()
            if text in ("full", "lite"):
                return text

    root = plugin_dir() if base_dir is None else base_dir
    if all(_is_builtin_plugin(spec, root) for spec in PLUGINS.values()):
        return "full"
    return "lite"


def _path_is_within(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _module_origin(module_name: str) -> Path | None:
    """Find the filesystem origin of ``module_name`` without importing it."""
    try:
        spec = importlib.util.find_spec(module_name)
    except (ImportError, ValueError, ModuleNotFoundError):
        return None
    if spec is None:
        return None
    if spec.origin and spec.origin not in ("built-in", "frozen"):
        return Path(spec.origin)
    if spec.submodule_search_locations:
        for loc in spec.submodule_search_locations:
            return Path(loc)
    return None


def _is_builtin_plugin(spec: PluginSpec, root: Path) -> bool:
    """Whether all probe modules exist outside the user plugin directory."""
    for mod in spec.probe_modules:
        try:
            found = importlib.util.find_spec(mod)
        except (ImportError, ValueError, ModuleNotFoundError):
            return False
        if found is None:
            return False
        origin = _module_origin(mod)
        if origin is not None and _path_is_within(origin, root):
            return False
    return True


def _has_installed_files(target: Path) -> bool:
    """Whether ``target`` exists and contains installed package files."""
    if not target.is_dir():
        return False
    try:
        return any(target.iterdir())
    except OSError:
        return False


def _looks_offline(stderr: str) -> bool:
    lower = stderr.lower()
    return any(marker in lower for marker in _OFFLINE_MARKERS)


class PluginManager:
    """Manage on-demand installation, updates, and removal of desktop extras."""

    def __init__(
        self,
        *,
        base_dir: Path | None = None,
        python_version: tuple[int, int] | None = None,
        uv_binary: str | Path | None = None,
        variant: str | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.python_version = python_version or (
            sys.version_info.major,
            sys.version_info.minor,
        )
        self.base_dir = (
            plugin_dir(python_version=self.python_version)
            if base_dir is None
            else Path(base_dir)
        )
        self._uv_override = Path(uv_binary) if uv_binary is not None else None
        self._variant_override = variant
        self._runner = runner or subprocess.run
        self._lock = threading.Lock()
        self._busy: dict[str, str] = {}

    @property
    def variant(self) -> str:
        if self._variant_override in ("full", "lite"):
            return self._variant_override
        return desktop_variant(base_dir=self.base_dir)

    def resolve_uv(self) -> Path | None:
        if self._uv_override is not None:
            return self._uv_override
        return find_uv()

    def target_dir(self, name: str) -> Path:
        self._spec(name)
        return self.base_dir / name

    def _spec(self, name: str) -> PluginSpec:
        spec = PLUGINS.get(name)
        if spec is None:
            known = ", ".join(sorted(PLUGINS))
            raise PluginError(
                f"Unknown feature {name!r}; expected one of: {known}",
                code="unknown_plugin",
            )
        return spec

    def activate_paths(self) -> list[Path]:
        """Inject installed plugin directories into ``sys.path``."""
        return activate_plugin_paths(self.base_dir)

    def status(self, name: str) -> dict[str, Any]:
        """Return the current status payload for one plugin."""
        spec = self._spec(name)
        target = self.base_dir / spec.name
        busy = self._busy.get(spec.name)

        if self._variant_override == "full" or (
            self._variant_override != "lite"
            and _is_builtin_plugin(spec, self.base_dir)
        ):
            state = "built-in"
            location: str | None = None
        elif _has_installed_files(target):
            state = "installed"
            location = str(target)
        else:
            state = "available"
            location = None

        return {
            "name": spec.name,
            "label": spec.label,
            "description": spec.description,
            "status": state,
            "busy": busy,
            "packages": list(spec.packages),
            "path": location,
        }

    def all_statuses(self) -> dict[str, Any]:
        """Return overall plugin-manager state and all plugin statuses."""
        major, minor = self.python_version
        return {
            "variant": self.variant,
            "python_version": f"{major}.{minor}",
            "plugin_dir": str(self.base_dir),
            "uv_available": self.resolve_uv() is not None,
            "plugins": [self.status(name) for name in PLUGINS],
        }

    def build_install_command(
        self,
        name: str,
        *,
        upgrade: bool = False,
        target: Path | None = None,
    ) -> list[str]:
        """Construct the ``uv pip install`` command for ``name``."""
        spec = self._spec(name)
        uv_bin = self.resolve_uv()
        if uv_bin is None:
            raise PluginError(
                "Could not find the 'uv' executable needed to install "
                "optional features. Download the Full STOMS desktop build "
                "or install uv on PATH.",
                code="uv_missing",
            )
        major, minor = self.python_version
        dest = self.target_dir(name) if target is None else target
        cmd = [
            str(uv_bin),
            "pip",
            "install",
            "--target",
            str(dest),
            "--python-version",
            f"{major}.{minor}",
        ]
        if upgrade:
            cmd.append("--upgrade")
        cmd.extend(spec.packages)
        return cmd

    def install(
        self,
        name: str,
        *,
        upgrade: bool = False,
        on_progress: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Install or update optional feature ``name`` using ``uv``."""
        spec = self._spec(name)
        current = self.status(name)
        if current["status"] == "built-in":
            if on_progress:
                on_progress(f"{spec.label} is already built-in.")
            return current

        target = self.target_dir(name)
        cmd = self.build_install_command(name, upgrade=upgrade, target=target)

        with self._lock:
            self._busy[name] = "updating" if upgrade else "installing"
        try:
            if on_progress:
                verb = "Updating" if upgrade else "Installing"
                on_progress(f"{verb} {spec.label}…")
            target.mkdir(parents=True, exist_ok=True)
            try:
                result = self._runner(
                    cmd,
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except OSError as error:
                raise PluginError(
                    f"Failed to launch uv to install {spec.label}: {error}",
                    code="uv_launch_failed",
                ) from error

            if result.returncode != 0:
                stderr = (result.stderr or "").strip()
                stdout = (result.stdout or "").strip()
                detail = stderr or stdout or f"exit code {result.returncode}"
                if _looks_offline(detail):
                    raise PluginError(
                        f"Could not install {spec.label}: no internet "
                        "connection (or package registry unreachable). "
                        "Connect to the internet once to activate this "
                        "feature, or use the Full STOMS desktop build.",
                        code="offline",
                    )
                raise PluginError(
                    f"Failed to install {spec.label}: {detail}",
                    code="install_failed",
                )

            self.activate_paths()
            if on_progress:
                on_progress(f"{spec.label} is ready.")
            return self.status(name)
        finally:
            with self._lock:
                self._busy.pop(name, None)

    def uninstall(
        self,
        name: str,
        *,
        on_progress: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Remove an on-demand installed feature from the plugin directory."""
        spec = self._spec(name)
        current = self.status(name)
        if current["status"] == "built-in":
            raise PluginError(
                f"{spec.label} is built-in to this STOMS build and cannot "
                "be uninstalled.",
                code="builtin",
            )

        target = self.target_dir(name)
        with self._lock:
            self._busy[name] = "uninstalling"
        try:
            if on_progress:
                on_progress(f"Removing {spec.label}…")
            target_str = str(target)
            while target_str in sys.path:
                sys.path.remove(target_str)
            if target.exists():
                shutil.rmtree(target)
            importlib.invalidate_caches()
            if on_progress:
                on_progress(f"{spec.label} removed.")
            return self.status(name)
        finally:
            with self._lock:
                self._busy.pop(name, None)
