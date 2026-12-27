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
})

# Arguments that are not file paths although their name looks like one.
NOT_FILE_ARGS: frozenset[tuple[str, str]] = frozenset({
    ("codesys.project.search", "path"),               # a glob on object paths
    ("codesys.library.find_on_disk", "include_install_dir"),
})


def _norm(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.path.expandvars(str(path))))


def _inside(path: str, folder: str) -> bool:
    folder = folder.rstrip("\\/")
    return path == folder or path.startswith(folder + os.sep)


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

    def check(self, tool: str, args: dict[str, Any] | None) -> str | None:
        """Why this call is refused, or None."""
        for name, raw in self._paths(tool, args or {}):
            path = _norm(raw)
            if tool in WRITES:
                for folder in self._protected:
                    if _inside(path, folder):
                        return (f"`{name}` points into {folder}, where these tools "
                                f"do not write. Choose a folder of your own.")
            if self._allowed and not any(_inside(path, a) for a in self._allowed):
                return (f"`{name}` ({raw}) is outside the folders this server may "
                        f"use: {', '.join(str(p) for p in self.allowed)}. The person "
                        f"running the server sets them with --allow-dir.")
        return None
