"""Top-level package for the stoms project."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version

try:
    __version__ = _package_version("stoms")
except PackageNotFoundError:
    # A source tree that is not installed.
    __version__ = "unknown"
