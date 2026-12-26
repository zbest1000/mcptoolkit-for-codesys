"""MCP toolkit for CODESYS.

`__version__` is read from the installed package metadata rather than kept as a
literal here. `pyproject.toml` is the single source of version truth (see
RELEASING.md), and a second copy in this file goes stale the moment a release
bumps one and not the other -- which is exactly what happened: this said
"0.1.0" while the project was at 0.2.2.

Note for development: this reports the version of the INSTALLED distribution,
which for an editable install is whatever `pip install -e .` recorded, not
what `pyproject.toml` says right now. If it lags the source tree, the editable
install is stale and wants reinstalling. That is information, not a bug.
"""

from importlib.metadata import PackageNotFoundError, version as _version

try:
    __version__ = _version("mcptoolkit-for-codesys")
except PackageNotFoundError:  # running from a source tree, never installed
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
