"""Which folders the tools may read and write.

Off by default: with no folder configured, every path the tools were given
before still works. With `--allow-dir` (or MCPTOOLKIT_ALLOWED_DIRS) set, a
tool argument that names a file or folder has to be inside one of them.

Independent of that, the tools that create files never write into the
Windows folder or into a CODESYS installation.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable

# Tool -> the arguments that are file or folder paths. A new tool with such
# an argument has to be added here; tests/test_file_access.py checks that.
FILE_ARGS: dict[str, tuple[str, ...]] = {
    "codesys.project.open": ("path",),
    "codesys.project.create": ("path",),
    "codesys.project.create_standard": ("path",),
    "codesys.project.save_as": ("new_path",),
    "codesys.project.save_archive": ("path",),
    "codesys.project.export_xml": ("path",),
    "codesys.project.import_xml": ("path",),
    "codesys.project.mirror_export": ("out_dir",),
    "codesys.project.diff": ("base_dir", "compare_dir"),
    "codesys.visu.preview": ("path",),
    "codesys.visu.screenshot": ("path",),
    "codesys.hmi.symbols": ("path",),
    "codesys.hmi.build": ("render_dir",),
    "codesys.imagepool.set_image": ("file",),
    "codesys.library.find_on_disk": ("search_paths",),
    "codesys.library.install_missing": ("search_paths",),
    "codesys.library.create_repository": ("folder",),
    "codesys.library.install": ("path",),
    "codesys.library.contents": ("search_paths",),
    "codesys.library.search": ("search_paths",),
    "codesys.device.io_export_csv": ("path",),
    "codesys.device.io_import_csv": ("path",),
    "codesys.device.install_description": ("files",),
    "codesys.system.install_package": ("path",),
}

# Tools that create or replace files at the path they are given.
WRITES: frozenset[str] = frozenset({
    "codesys.project.create", "codesys.project.create_standard",
    "codesys.project.save_as", "codesys.project.save_archive",
    "codesys.project.export_xml", "codesys.project.mirror_export",
    "codesys.library.create_repository", "codesys.device.io_export_csv",
    "codesys.visu.preview", "codesys.visu.screenshot",
    "codesys.hmi.symbols", "codesys.hmi.build",
})

# Tools that refuse a path that is not absolute. It is left as it is, so
# that they still do: the folder this server runs in is nobody's choice.
ABSOLUTE_ONLY: frozenset[str] = frozenset({
    "codesys.project.export_xml", "codesys.project.mirror_export",
    "codesys.library.create_repository", "codesys.system.install_package",
})

# Arguments that are not file paths although their name looks like one.
NOT_FILE_ARGS: frozenset[tuple[str, str]] = frozenset({
    ("codesys.project.search", "path"),               # a glob on object paths
    ("codesys.library.find_on_disk", "include_install_dir"),
})


def _norm(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.path.expandvars(str(path))))


def _full(path: str) -> str:
    try:
        return os.path.abspath(os.path.expandvars(path))
    except (OSError, ValueError):
        return path             # not a path at all: the tool says so


def _inside(path: str, folder: str) -> bool:
    folder = folder.rstrip("\\/")
    return path == folder or path.startswith(folder + os.sep)


def _mark(path: str):
    """What the system says a path leads to, or None when nothing is there."""
    try:
        return os.stat(path)
    except (OSError, ValueError):
        return None


def _reaches(path: str, folders: list[str]) -> int | None:
    """The index of the first of `folders` that `path` is, or is inside
    of, by what the paths lead to and not by how they are spelled. A short
    8.3 name, a \\\\?\\ prefix, a share name of this computer, a link and
    another case all lead to the same file. `path` may name a file that
    does not exist yet: the folders above it are compared. None when it
    reaches none of them."""
    marks = [_mark(f) for f in folders]
    if not any(m is not None for m in marks):
        return None
    at = path
    while True:
        here = _mark(at)
        if here is not None:
            for i, mark in enumerate(marks):
                if mark is not None and os.path.samestat(here, mark):
                    return i
        above = os.path.dirname(at)
        if not above or above == at:
            return None
        at = above


def _names_a_stream(path: str) -> bool:
    """True on Windows for `file:stream`, which writes into another stream
    of `file`. Elsewhere a colon is a character like any other."""
    return os.name == "nt" and ":" in os.path.splitdrive(path)[1]


def parse_allowed(values: Iterable[str] | None, env: str | None = None) -> list[Path]:
    """Folders from repeated --allow-dir values and the environment variable
    (separated like PATH)."""
    out: list[Path] = []
    raw = list(values or [])
    if env:
        raw.extend(p for p in env.split(os.pathsep) if p.strip())
    seen = set()
    for item in raw:
        key = _norm(item.strip().strip('"'))
        if key and key not in seen:
            seen.add(key)
            out.append(Path(os.path.abspath(os.path.expandvars(item.strip().strip('"')))))
    return out


class FileAccess:
    def __init__(self, allowed: Iterable[Path] | None = None,
                 protected: Iterable[Path | str] | None = None):
        self.allowed = [Path(p) for p in (allowed or [])]
        self._allowed = [_norm(p) for p in self.allowed]
        base = [os.environ.get("SystemRoot") or os.environ.get("WINDIR") or ""]
        self._protected = [_norm(p) for p in list(protected or []) + base if str(p)]
        # As given, for the comparison by file identity.
        self._protected_as_given = [os.path.abspath(os.path.expandvars(str(p)))
                                    for p in list(protected or []) + base if str(p)]

    @property
    def restricted(self) -> bool:
        return bool(self._allowed)

    def _paths(self, tool: str, args: dict[str, Any]) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        for name in FILE_ARGS.get(tool, ()):
            value = args.get(name)
            if value is None or value == "":
                continue
            values = value if isinstance(value, (list, tuple)) else [value]
            for item in values:
                if isinstance(item, str) and item:
                    found.append((name, item))
        return found

    def resolved(self, tool: str, args: dict[str, Any] | None) -> dict[str, Any]:
        """The arguments with every file path written out: variables such as
        %TEMP% put in, and made absolute. The server checks this form and
        hands the same one to the tool, so that no other file than the one
        that was checked is reached."""
        out = dict(args or {})

        def full(value: Any) -> Any:
            if not isinstance(value, str) or not value:
                return value
            if tool in ABSOLUTE_ONLY and not Path(os.path.expandvars(value)).is_absolute():
                return value
            return _full(value)
        for name in FILE_ARGS.get(tool, ()):
            value = out.get(name)
            if isinstance(value, (list, tuple)):
                out[name] = [full(v) for v in value]
            elif value is not None:
                out[name] = full(value)
        return out

    def check(self, tool: str, args: dict[str, Any] | None) -> str | None:
        """Why this call is refused, or None."""
        for name, raw in self._paths(tool, args or {}):
            refused = self._check_one(f"`{name}`", raw, tool in WRITES)
            if refused:
                return refused
        return None

    def check_write(self, raw: str, what: str) -> str | None:
        """Why a tool may not write the file `raw`, or None. For a file a
        tool writes of its own accord, where no argument names it: `what`
        says what the file is, such as "The record of the build"."""
        return self._check_one(what, raw, True)

    def _check_one(self, name: str, raw: str, writes: bool) -> str | None:
        path = _norm(raw)
        if writes:
            full = os.path.abspath(os.path.expandvars(raw))
            if _names_a_stream(full):
                # name:stream writes into another stream of the file `name`.
                return (f"{name} ({raw}) has a colon after the drive, which "
                        f"names a stream inside a file. These tools do not "
                        f"write there. Give a plain file path.")
            # By spelling, which also covers what does not exist yet,
            # and by what the path leads to.
            hit = next((f for f in self._protected if _inside(path, f)), None)
            if hit is None:
                reached = _reaches(full, self._protected_as_given)
                hit = None if reached is None else self._protected[reached]
            if hit is not None:
                return (f"{name} points into {hit}, where these tools "
                        f"do not write. Choose a folder of your own.")
        if self._allowed and not any(_inside(path, a) for a in self._allowed):
            return (f"{name} ({raw}) is outside the folders this server may "
                    f"use: {', '.join(str(p) for p in self.allowed)}. The person "
                    f"running the server sets them with --allow-dir.")
        return None
