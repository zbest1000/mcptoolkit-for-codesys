"""
Project lifecycle MCP tools. Thin shells around the watcher ops, with
host-side input validation in front (so bad paths fail fast with a
useful error rather than crossing the IPC boundary).
"""
from __future__ import annotations

from typing import Any, Callable

from . import REGISTRY, ToolContext, ToolSpec, format_result
from .._validation import (
    ValidationError,
    validate_object_path,
    validate_project_path,
    validate_template_name,
)


def _proj_arg() -> dict:
    return {
        "project_path": {
            "type": "string",
            "description": (
                "Path of an already-open project to target. Omit to use the "
                "active (primary) project."
            ),
        }
    }


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float = 60.0) -> str:
    result = await ctx.ipc.call(op, args, timeout_s=timeout)
    return format_result(result)


def _validation_error(message: str, *, field: str | None = None) -> str:
    """Render a validation error in the same shape watcher errors take, so
    the LLM client sees a consistent format whether the error is host- or
    watcher-side."""
    return format_result({
        "status": "error",
        "error": message,
        "error_kind": "ValidationError",
        "data": {"field": field} if field else {},
    })


def _validate_args(
    args: dict[str, Any],
    rules: list[tuple[str, Callable[[Any], Any], bool]],
) -> str | None:
    """Apply a list of (field, validator, required) rules to args.

    Returns None if all pass, or a rendered error response string on the
    first failure. Validators receive the raw arg value and either return
    the (possibly-normalized) value or raise ValidationError.

    A field is "absent" only when its value is `None` (or it's not in the
    dict). Empty strings reach the validator — they're typically invalid
    (e.g., `path=""` is not the same as "no path supplied")."""
    for field, validator, required in rules:
        val = args.get(field, None)
        if val is None:
            if required:
                return _validation_error(
                    "missing required field: {!r}".format(field), field=field
                )
            continue
        try:
            validator(val)
        except ValidationError as exc:
            return _validation_error(str(exc), field=field)
    return None


# ---------------------------------------------------------------------------

async def _open_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    err = _validate_args(args, [
        ("path", lambda p: validate_project_path(p, must_exist=True), True),
    ])
    if err is not None:
        return err
    return await _call(ctx, "project.open", args, timeout=120.0)


REGISTRY.register(ToolSpec(
    name="codesys.project.open",
    description=(
        "Open a CODESYS .project file. Returns project metadata. The opened "
        "project becomes the primary project unless one was already primary. "
        "If the project references libraries the local install doesn't have, "
        "the response includes a `library_diagnostics` block listing the "
        "missing names (parsed from the IDE's Library Manager error messages). "
        "Use `diagnose_libraries=false` to suppress that side-channel."
    ),
    input_schema={
        "type": "object",
        "required": ["path"],
        "properties": {
            "path": {"type": "string", "description": "Absolute path to the .project file."},
            "update_storage_format": {
                "type": "boolean",
                "description": (
                    "Accepted for compatibility; has no effect. CODESYS has "
                    "no such option when opening by script. If it asks to "
                    "upgrade the storage format, that prompt is confirmed "
                    "automatically."
                ),
                "default": False,
            },
            "password": {
                "type": "string",
                "description": "Project password if the file is encrypted.",
            },
            "diagnose_libraries": {
                "type": "boolean",
                "default": True,
                "description": (
                    "When true (default), surface a `library_diagnostics` "
                    "block in the response IF the project has unresolved "
                    "library references. Set false to skip that scan."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=_open_handler,
))


async def _create_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    err = _validate_args(args, [
        ("path", validate_project_path, True),
    ])
    if err is not None:
        return err
    return await _call(ctx, "project.create", args, timeout=60.0)


REGISTRY.register(ToolSpec(
    name="codesys.project.create",
    description="Create a new empty .project at the given path.",
    input_schema={
        "type": "object",
        "required": ["path"],
        "properties": {
            "path": {"type": "string"},
            "overwrite": {"type": "boolean", "default": False},
        },
        "additionalProperties": False,
    },
    handler=_create_handler,
))


async def _create_standard_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Validates path + template name, auto-injects `templates_dir` from
    the host's install metadata so the watcher doesn't have to derive it
    (CODESYS's `system.executable_filename` only returns the basename)."""
    err = _validate_args(args, [
        ("path", validate_project_path, True),
        ("template", validate_template_name, False),
    ])
    if err is not None:
        return err
    args = dict(args or {})
    templates_dir = str(ctx.install.install_dir / "Templates")
    args.setdefault("templates_dir", templates_dir)
    return await _call(ctx, "project.create_standard", args, timeout=120.0)


REGISTRY.register(ToolSpec(
    name="codesys.project.create_standard",
    description=(
        "Create a new project from the CODESYS Standard.project template "
        "(Device + Application + MainTask + PLC_PRG). This is what the IDE's "
        "New Project wizard produces; use this instead of `project.create` "
        "when you want a project that can actually compile. The project that "
        "is open is closed first; if it has unsaved changes the call is "
        "refused unless `discard_changes: true` (save it first with "
        "`project.save`). Optionally specify "
        "`template=\"Empty\"` for the bare template, or any other .project "
        "filename present in `<install>/CODESYS/Templates/`."
    ),
    input_schema={
        "type": "object",
        "required": ["path"],
        "properties": {
            "path": {
                "type": "string",
                "description": "Destination .project path.",
            },
            "overwrite": {
                "type": "boolean",
                "default": False,
                "description": "Replace any existing file at `path`.",
            },
            "discard_changes": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Close the open project even if it has unsaved changes, "
                    "throwing them away. Without it the call is refused "
                    "when there are any."
                ),
            },
            "template": {
                "type": "string",
                "default": "Standard",
                "description": (
                    "Template basename (without .project extension). "
                    "Defaults to 'Standard'. Other valid values depend on what "
                    "ships with the CODESYS install. Typically 'Empty' is "
                    "also available."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=_create_standard_handler,
))


REGISTRY.register(ToolSpec(
    name="codesys.project.save",
    description="Save the targeted project (or the primary project).",
    input_schema={
        "type": "object",
        "properties": _proj_arg(),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.save", args, timeout=60.0),
))


async def _save_as_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    err = _validate_args(args, [
        ("new_path", validate_project_path, True),
    ])
    if err is not None:
        return err
    return await _call(ctx, "project.save_as", args, timeout=120.0)


REGISTRY.register(ToolSpec(
    name="codesys.project.save_as",
    description="Save the targeted project to a new path.",
    input_schema={
        "type": "object",
        "required": ["new_path"],
        "properties": {
            "new_path": {"type": "string"},
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=_save_as_handler,
))


async def _save_archive_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    err = _validate_args(args, [
        ("path", lambda p: validate_project_path(p, extension=".projectarchive"), True),
    ])
    if err is not None:
        return err
    return await _call(ctx, "project.save_archive", args, timeout=180.0)


REGISTRY.register(ToolSpec(
    name="codesys.project.save_archive",
    description="Save a .projectarchive (bundles libraries / device descriptions / compile info).",
    input_schema={
        "type": "object",
        "required": ["path"],
        "properties": {
            "path": {
                "type": "string",
                "description": "Output path for the .projectarchive.",
            },
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=_save_archive_handler,
))


REGISTRY.register(ToolSpec(
    name="codesys.project.close",
    description=(
        "Close the targeted project (or the primary project). Closing throws "
        "unsaved changes away, so the call is refused when there are any, "
        "or when that cannot be read, unless `discard_changes: true`; call "
        "`project.save` first to keep them."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "discard_changes": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Close the open project even if it has unsaved changes, "
                    "throwing them away. Without it the call is refused "
                    "when there are any."
                ),
            },
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.close", args, timeout=30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.project.list_open",
    description="List all currently-open projects in the IDE.",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "project.list_open", args, timeout=10.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.project.info",
    description="Return metadata (title, author, version, ...) for the targeted project.",
    input_schema={
        "type": "object",
        "properties": _proj_arg(),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.info", args, timeout=10.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.project.tree",
    description=(
        "Walk the project tree and return objects up to `max_depth`. Use this "
        "to discover names/paths before calling `pou.set_text` etc."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "max_depth": {"type": "integer", "minimum": 1, "default": 3},
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.tree", args, timeout=30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.project.set_info",
    description=(
        "Update Project Information fields (title, version, author, company, "
        "description). Only the fields you supply are updated. Others are "
        "preserved. Useful for CI bump-version workflows."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "version": {
                "type": "string",
                "description": "Free-form version string, e.g. '1.2.3'.",
            },
            "author": {"type": "string"},
            "company": {"type": "string"},
            "description": {"type": "string"},
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.set_info", args, timeout=15.0),
))


async def _mirror_export_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Validates the out_dir path is absolute + safe before forwarding."""
    out_dir = args.get("out_dir")
    if not out_dir:
        return _validation_error("missing required field: 'out_dir'", field="out_dir")
    if not isinstance(out_dir, str):
        return _validation_error("'out_dir' must be a string", field="out_dir")
    if "\x00" in out_dir:
        return _validation_error("'out_dir' contains null byte", field="out_dir")
    from pathlib import Path as _P
    p = _P(out_dir)
    if not p.is_absolute():
        return _validation_error(
            "'out_dir' must be absolute (got {!r})".format(out_dir), field="out_dir"
        )
    return await _call(ctx, "project.mirror_export", args, timeout=120.0)


async def _export_xml_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Validates the output path; objects/recursive pass through."""
    path_str = args.get("path")
    if not path_str or not isinstance(path_str, str):
        return _validation_error("'path' is required and must be a string", field="path")
    if "\x00" in path_str:
        return _validation_error("'path' contains null byte", field="path")
    from pathlib import Path as _P
    p = _P(path_str)
    if not p.is_absolute():
        return _validation_error("'path' must be absolute", field="path")
    if not p.parent.exists():
        return _validation_error(
            "parent directory does not exist: {}".format(p.parent), field="path"
        )
    return await _call(ctx, "project.export_xml", args, timeout=120.0)


REGISTRY.register(ToolSpec(
    name="codesys.project.export_xml",
    description=(
        "Export tree objects to a PLCopenXML file. The complement to "
        "`project.import_xml`. Useful for building snippet libraries "
        "of device templates, application skeletons, library reference "
        "sets. Export from a working project once, save the .xml next "
        "to your CI, then re-import into target projects. Default "
        "exports the whole project; pass `objects` (list of names or "
        "paths) to scope."
    ),
    input_schema={
        "type": "object",
        "required": ["path"],
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute output .xml path.",
            },
            "objects": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "List of tree-object names/paths to export. Empty or "
                    "omitted = whole project."
                ),
            },
            "recursive": {
                "type": "boolean",
                "default": True,
                "description": "Include children of selected objects.",
            },
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=_export_xml_handler,
))


async def _import_xml_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Validates path (must exist + .xml extension) and optional parent path."""
    err = _validate_args(args, [
        ("path", lambda p: validate_project_path(p, must_exist=True, extension=".xml"), True),
        ("parent", validate_object_path, False),
    ])
    if err is not None:
        return err
    return await _call(ctx, "project.import_xml", args, timeout=120.0)


REGISTRY.register(ToolSpec(
    name="codesys.project.import_xml",
    description=(
        "Import objects from a PLCopenXML file. The canonical way to add "
        "devices, POU trees, GVLs, or whole subsystems programmatically "
        "without invoking interactive IDE wizards. Most production CODESYS "
        "workflows keep a small library of pre-baked PLCopenXML snippets "
        "and feed them through here. Pass `parent` to scope the import to "
        "a specific tree node (e.g. 'Application'); omit for project root."
    ),
    input_schema={
        "type": "object",
        "required": ["path"],
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute path to the .xml file to import.",
            },
            "parent": {
                "type": "string",
                "description": (
                    "Optional tree path of the object to import INTO. "
                    "Default: project root."
                ),
            },
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=_import_xml_handler,
))


REGISTRY.register(ToolSpec(
    name="codesys.project.mirror_export",
    description=(
        "Walk the project tree and write one source file per code-bearing "
        "object to a filesystem mirror. Output is git-friendly: each POU/DUT/"
        "GVL becomes a `<name>.st` file containing the declaration and "
        "implementation joined by `(* === DECLARATION === *)` / "
        "`(* === IMPLEMENTATION === *)` separators. Function-Block children "
        "(methods, properties) are written under a `<FB>/` subdirectory with "
        "the FB's own body in `__self__.st`. Use to feed CI/code-review "
        "tooling that operates on text. Files are UTF-8. When two devices or "
        "applications hold an object of the same name, the later one is "
        "written under its full tree path and listed in `relocated`. Pass "
        "`clean=true` to remove the `.st` files of an earlier export first "
        "(other files and any `.git` are kept); `dryrun=true` to see the "
        "file list without writing."
    ),
    input_schema={
        "type": "object",
        "required": ["out_dir"],
        "properties": {
            "out_dir": {
                "type": "string",
                "description": "Absolute output directory. Created if missing.",
            },
            "clean": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Afterwards, remove the files an earlier export wrote "
                    "and this one did not, and the directories that leaves "
                    "empty. Only files listed in that export's record "
                    "(.codesys_mirror.json in out_dir) are removed, so files "
                    "put there by hand stay. A folder without a record is "
                    "not cleaned the first time."
                ),
            },
            "dryrun": {
                "type": "boolean",
                "default": False,
                "description": "If true, returns the file list without writing.",
            },
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=_mirror_export_handler,
))


# ---------------------------------------------------------------------------
# Host-side structured diff of two mirror_export snapshots. Pure filesystem +
# difflib — no CODESYS involvement, so it's instant and never touches the IDE.
# ---------------------------------------------------------------------------
import os as _os
import difflib as _difflib
from pathlib import Path as _Path


def _collect_st(root: _Path) -> dict[str, _Path]:
    out: dict[str, _Path] = {}
    if not root.exists():
        return out
    for p in root.rglob("*.st"):
        out[p.relative_to(root).as_posix()] = p
    return out


def _line_delta(a_text: str, b_text: str) -> tuple[int, int]:
    added = removed = 0
    for ln in _difflib.unified_diff(a_text.splitlines(), b_text.splitlines(), n=0):
        if ln.startswith("+") and not ln.startswith("+++"):
            added += 1
        elif ln.startswith("-") and not ln.startswith("---"):
            removed += 1
    return added, removed


async def _diff_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    base = _Path(args.get("base_dir", ""))
    head = _Path(args.get("compare_dir", ""))
    if not args.get("base_dir") or not args.get("compare_dir"):
        return _validation_error("base_dir and compare_dir are required")
    if not base.exists():
        return _validation_error(f"base_dir does not exist: {base}", field="base_dir")
    if not head.exists():
        return _validation_error(f"compare_dir does not exist: {head}", field="compare_dir")
    if not base.is_dir():
        return _validation_error(f"base_dir is a file, not a folder: {base}", field="base_dir")
    if not head.is_dir():
        return _validation_error(f"compare_dir is a file, not a folder: {head}",
                                 field="compare_dir")
    include_diff = bool(args.get("include_diff", False))

    a = _collect_st(base)
    b = _collect_st(head)
    a_keys, b_keys = set(a), set(b)
    added = sorted(b_keys - a_keys)
    removed = sorted(a_keys - b_keys)
    changed = []
    for k in sorted(a_keys & b_keys):
        at = a[k].read_text(encoding="utf-8", errors="replace")
        bt = b[k].read_text(encoding="utf-8", errors="replace")
        if at != bt:
            la, lr = _line_delta(at, bt)
            entry = {"path": k, "added_lines": la, "removed_lines": lr}
            if include_diff:
                entry["diff"] = "".join(_difflib.unified_diff(
                    at.splitlines(keepends=True), bt.splitlines(keepends=True),
                    fromfile="base/" + k, tofile="head/" + k,
                ))[:4000]
            changed.append(entry)
    return format_result({
        "status": "ok",
        "base_dir": str(base),
        "compare_dir": str(head),
        "summary": {
            "added": len(added), "removed": len(removed),
            "changed": len(changed), "unchanged": len(a_keys & b_keys) - len(changed),
        },
        "added": added,
        "removed": removed,
        "changed": changed,
    })


REGISTRY.register(ToolSpec(
    name="codesys.project.diff",
    description=(
        "Diff two `mirror_export` snapshots (directories of `.st` files) into a "
        "structured change report: added / removed / changed objects with "
        "per-file line +/- counts. Pure host-side: it does not start or wait "
        "for CODESYS. "
        "Workflow: `mirror_export` a baseline, make changes, `mirror_export` "
        "again, then `diff` the two dirs to see exactly what changed. Pass "
        "`include_diff=true` for unified-diff text per changed file."
    ),
    input_schema={
        "type": "object",
        "required": ["base_dir", "compare_dir"],
        "properties": {
            "base_dir": {"type": "string", "description": "Baseline mirror dir."},
            "compare_dir": {"type": "string", "description": "Newer mirror dir to compare."},
            "include_diff": {
                "type": "boolean",
                "default": False,
                "description": "Include unified-diff text (capped) per changed file.",
            },
        },
        "additionalProperties": False,
    },
    handler=_diff_handler,
    needs_watcher=False,
))


REGISTRY.register(ToolSpec(
    name="codesys.project.find_references",
    description=(
        "Find where a variable, POU or type name is used across the project: "
        "each hit with its object, declaration or implementation, line, "
        "column, the line of code, and `kind` (declaration / write / read). "
        "Whole names only, case-insensitive, comments and strings skipped. "
        "`name` may be qualified (`GVL.xRun`). `target` limits the search to "
        "one object and its children. This is a text search, not the "
        "compiler's cross reference: an unqualified name also matches a "
        "same-named variable of another POU. Run it before renaming or "
        "deleting something."
    ),
    input_schema={
        "type": "object",
        "required": ["name"],
        "properties": {
            "name": {"type": "string"},
            "target": {"type": "string", "description": "Limit to this object and its children."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 200},
            "project_path": {"type": "string"},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.find_references", args, 120.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.project.search",
    description=(
        "Search the project's code with a regular expression. Returns the "
        "matching lines grouped by object, with line and column. Comments and "
        "strings are searched too (use `project.find_references` for the "
        "uses of one identifier). `target` limits the search to one object "
        "and what is below it; `path` is a glob on object paths, e.g. "
        "`**/FB_*` or `*/Application/**`."
    ),
    input_schema={
        "type": "object",
        "required": ["pattern"],
        "properties": {
            "pattern": {"type": "string", "description": "Regular expression, matched per line."},
            "ignore_case": {"type": "boolean", "default": False},
            "target": {"type": "string", "description": "Object name or path to search below."},
            "path": {"type": "string", "description": "Glob on object paths."},
            "limit": {"type": "integer", "default": 200, "minimum": 1, "maximum": 2000},
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.search", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.project.find_objects",
    description=(
        "Find objects of the project tree by a glob on their path: `*` stays "
        "inside one level, `**` crosses levels, `?` is one character. A "
        "pattern without `/` matches the object's name anywhere in the tree "
        "(`FB_*`). Returns each object's full path, for use as `target` in "
        "the other tools."
    ),
    input_schema={
        "type": "object",
        "required": ["pattern"],
        "properties": {
            "pattern": {"type": "string"},
            "limit": {"type": "integer", "default": 200, "minimum": 1, "maximum": 2000},
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.find_objects", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.project.selection",
    description=(
        "What the person has selected in the IDE: the objects selected in "
        "the Devices and POUs trees, the editor in front and the open "
        "editors. For \"this block\" or \"the one I have open\". Not "
        "available when CODESYS runs without a window."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "project.selection", args, 30.0),
))


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------

REGISTRY.register(ToolSpec(
    name="codesys.project.checkpoint",
    description=(
        "Remember the code of every object as it is now. Afterwards "
        "`project.changes` shows what was added, removed or changed since, "
        "and `project.revert_object` puts one object's text back. Take one "
        "before a larger change. One checkpoint is kept per project; a new "
        "one replaces it. It holds text only (not devices, tasks or "
        "libraries) and is not part of the project file."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "label": {"type": "string", "description": "A note on why it was taken."},
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.checkpoint", args, 120.0),
))


def _unified(before: str, after: str, name: str, limit: int) -> tuple[str, int, int]:
    import difflib
    lines = list(difflib.unified_diff(
        before.split("\n"), after.split("\n"), name + " (checkpoint)", name + " (now)",
        lineterm="", n=2))
    added = sum(1 for x in lines[2:] if x.startswith("+"))
    removed = sum(1 for x in lines[2:] if x.startswith("-"))
    text = "\n".join(lines)
    if len(text) > limit:
        text = text[:limit] + "\n... (cut)"
    return text, added, removed


async def _changes(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    include_diff = bool(args.pop("include_diff", True))
    result = await ctx.ipc.call("project.changes", args, timeout_s=120.0)
    if result.status != "ok":
        return format_result(result)
    data = dict(result.data or {})
    rows = []
    for change in data.get("changes", []):
        row = {"change": change["change"], "object": change["object"]}
        if "was" in change:
            row["was"] = change["was"]
        before, after = change.get("before") or {}, change.get("after") or {}
        parts = {}
        for part in change.get("parts") or []:
            diff, added, removed = _unified(
                before.get(part, ""), after.get(part, ""), part, 4000)
            parts[part] = {"lines_added": added, "lines_removed": removed}
            if include_diff:
                parts[part]["diff"] = diff
        if parts:
            row["parts"] = parts
        rows.append(row)
    data["changes"] = rows
    summary: dict[str, int] = {}
    for row in rows:
        summary[row["change"]] = summary.get(row["change"], 0) + 1
    data["summary"] = summary
    return format_result({"status": "ok", "data": data})


REGISTRY.register(ToolSpec(
    name="codesys.project.changes",
    description=(
        "What changed in the project's code since `project.checkpoint`: the "
        "objects added, removed, renamed and changed, with a line diff of "
        "each changed text (`include_diff: false` for counts only)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "include_diff": {"type": "boolean", "default": True},
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=_changes,
))


REGISTRY.register(ToolSpec(
    name="codesys.project.revert_object",
    description=(
        "Put one object's declaration and implementation back to what they "
        "were at `project.checkpoint`. Changes made to it since are lost. "
        "An object that was added since has nothing to go back to (delete "
        "it with `pou.delete`); one that was deleted cannot be brought back "
        "this way."
    ),
    input_schema={
        "type": "object",
        "required": ["target"],
        "properties": {"target": {"type": "string"}, **_proj_arg()},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "project.revert_object", args, 60.0),
))
