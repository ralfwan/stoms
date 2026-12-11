"""Standalone desktop shell and on-demand plugin manager for STOMS."""

from .app import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    PYWEBVIEW_INSTALL_MSG,
    DesktopApp,
    DesktopAppError,
    build_desktop_server,
    launch_desktop_app,
    resolve_input_paths,
)
from .plugins import (
    PLUGINS,
    PluginError,
    PluginManager,
    PluginSpec,
    activate_plugin_paths,
    desktop_variant,
    find_uv,
    platform_data_dir,
    plugin_dir,
    python_abi_tag,
)

__all__ = [
    "DEFAULT_HEIGHT",
    "DEFAULT_WIDTH",
    "PLUGINS",
    "PYWEBVIEW_INSTALL_MSG",
    "DesktopApp",
    "DesktopAppError",
    "PluginError",
    "PluginManager",
    "PluginSpec",
    "activate_plugin_paths",
    "build_desktop_server",
    "desktop_variant",
    "find_uv",
    "launch_desktop_app",
    "platform_data_dir",
    "plugin_dir",
    "python_abi_tag",
    "resolve_input_paths",
]
