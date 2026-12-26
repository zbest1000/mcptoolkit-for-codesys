"""`__version__` must stay derived from the installed metadata.

`pyproject.toml` is the single source of version truth (RELEASING.md). A
literal in `__init__.py` is a second source, and it went stale exactly as you
would expect: it read "0.1.0" for several releases while the project was at
0.2.2, so anyone checking `m.__version__` after an install got a wrong answer.

These tests pin the mechanism, not a number, so they stay green across
releases. They deliberately do NOT assert that `__version__` equals the
version in `pyproject.toml`: for an editable install the metadata records what
`pip install -e .` saw, which legitimately lags the source tree.
"""
from __future__ import annotations

import re
import tomllib
from importlib.metadata import version as dist_version
from pathlib import Path

import mcptoolkit_for_codesys

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"

# PEP 440 enough for our purposes: a release number, optional pre/post/dev
# suffix, optional local segment.
UNKNOWN_VERSION = "0.0.0+unknown"

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[.-]?[A-Za-z0-9]+)*(?:\+[A-Za-z0-9.]+)?$")


class TestPackageVersion:
    def test_version_is_a_version_string(self):
        assert VERSION_RE.match(mcptoolkit_for_codesys.__version__)

    def test_version_comes_from_the_installed_metadata(self):
        """The regression guard: a hardcoded literal would drift from this."""
        assert mcptoolkit_for_codesys.__version__ == dist_version(
            "mcptoolkit-for-codesys"
        )

    def test_version_is_not_the_stale_literal(self):
        """0.1.0 was wrong for every release from 0.2.0 onwards."""
        assert mcptoolkit_for_codesys.__version__ != "0.1.0"


class TestPyprojectVersion:
    def test_pyproject_declares_a_valid_version(self):
        data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        assert VERSION_RE.match(data["project"]["version"])

    def test_pyproject_is_the_only_hardcoded_version(self):
        """Nothing under the package may pin a version literal of its own.

        The not-installed sentinel is exempt: it is deliberately not a real
        version, which is the point of it.
        """
        pkg = PYPROJECT.parent / "mcptoolkit_for_codesys"
        offenders = []
        for path in pkg.rglob("*.py"):
            for n, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                match = re.search(r"""__version__\s*=\s*["'](\d[^"']*)["']""", line)
                if match and match.group(1) != UNKNOWN_VERSION:
                    offenders.append(f"{path.name}:{n} -> {match.group(1)}")
        assert offenders == []
