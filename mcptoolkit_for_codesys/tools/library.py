"""Library Manager MCP tools.

System-wide library inventory (`list_installed`) and project-scoped
reference management (`list_project` / `add` / `remove`).
"""
from __future__ import annotations

from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, format_result


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float) -> str:
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


def _proj_arg() -> dict:
    return {
        "project_path": {
            "type": "string",
            "description": "Already-open project to target.",
        }
    }


REGISTRY.register(ToolSpec(
    name="codesys.library.list_installed",
    description=(
        "Enumerate libraries installed in the system-wide CODESYS library "
        "repositories. These are libraries the IDE knows about and can "
        "add to projects. Filter with `pattern` (case-insensitive substring "
        "match against the display name / namespace). Caps at 200 by "
        "default. Set `limit` higher for a full dump."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "Case-insensitive substring filter.",
            },
            "limit": {
                "type": "integer",
                "default": 200,
                "minimum": 1,
                "description": "Cap on returned entries.",
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.list_installed", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.list_project",
    description=(
        "List library references in the current project. Returns each "
        "reference's name, namespace, placeholder status, and the "
        "installed library it resolves to (`resolution`, empty with "
        "`resolved: false` when it resolves to nothing). The result also "
        "includes the Library Manager "
        "object's GUID for follow-up calls."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project_path": {
                "type": "string",
                "description": "Already-open project to target. Omit for primary.",
            },
            "application": {
                "type": "string",
                "description": (
                    "Which application's Library Manager, as "
                    "Device/Application. Needed only when the project has "
                    "several applications."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.list_project", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.add",
    description=(
        "Add a library reference to the project. `name` may be a short "
        "name ('Util'), which is looked up among the installed libraries "
        "and added as its newest version, or a full reference name "
        "('Util, * (System)'). Pass `version` to pin one installed "
        "version of a short name."
    ),
    input_schema={
        "type": "object",
        "required": ["name"],
        "properties": {
            "name": {
                "type": "string",
                "description": (
                    "Library title or namespace (e.g. 'Standard', 'Util', "
                    "'CAA Memory Block Manager'), or a full reference "
                    "name ('Util, * (System)')."
                ),
            },
            "version": {
                "type": "string",
                "description": (
                    "Optional version pin (e.g. '3.5.17.0'). Omit for latest."
                ),
            },
            "allow_unresolved": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Accepted for compatibility. It has no effect: CODESYS "
                    "decides whether the name can be added."
                ),
            },
            "project_path": {
                "type": "string",
                "description": "Already-open project to target.",
            },
            "application": {
                "type": "string",
                "description": (
                    "Which application's Library Manager, as "
                    "Device/Application. Needed only when the project has "
                    "several applications."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.add", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.remove",
    description=(
        "Remove a library reference from the project. Idempotent in spirit: "
        "raises if the reference isn't present, otherwise removes."
    ),
    input_schema={
        "type": "object",
        "required": ["name"],
        "properties": {
            "name": {
                "type": "string",
                "description": "Library name/namespace to remove.",
            },
            "project_path": {
                "type": "string",
                "description": "Already-open project to target.",
            },
            "application": {
                "type": "string",
                "description": (
                    "Which application's Library Manager, as "
                    "Device/Application. Needed only when the project has "
                    "several applications."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.remove", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.update",
    description=(
        "Bump a project library reference to the latest installed version by "
        "removing it and re-adding by namespace (CODESYS resolves to the "
        "highest installed). Pass `to` to pin a specific version string "
        "instead (e.g. \"Util, 3.5.17.0 (System)\"). Returns before/after "
        "reference names."
    ),
    input_schema={
        "type": "object",
        "required": ["name"],
        "properties": {
            "name": {
                "type": "string",
                "description": "Library name/namespace currently referenced.",
            },
            "to": {
                "type": "string",
                "description": "Optional exact version string to pin instead of latest.",
            },
            "project_path": {"type": "string", "description": "Already-open project to target."},
            "application": {
                "type": "string",
                "description": (
                    "Which application's Library Manager, as "
                    "Device/Application. Needed only when the project has "
                    "several applications."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.update", args, 30.0),
))


import json as _json
import os as _os
import re as _re
from pathlib import Path as _Path


# Standard locations CODESYS keeps libraries in. Probed and confirmed on
# SP22; the managed-libraries dir is where ~840 files live by default.
_LIB_SEARCH_DEFAULTS = [
    r"C:\ProgramData\CODESYS\Managed Libraries",
    r"C:\Program Files\CODESYS 3.5.22.10\CODESYS\Library",
]
_LIB_FILE_EXTS = (
    ".library",
    ".compiled-library",
    ".compiled-library-v3",
)


def _parse_library_filename(path: _Path) -> dict:
    """Extract {vendor, name, version} from the standard layout
    `<repo>/<Vendor>/<Name>/<Version>/<Name>.<ext>`. Falls back to just
    the filename stem when the layout doesn't match."""
    parts = list(path.parts)
    out = {"vendor": "", "name": "", "version": "", "path": str(path)}
    # Walk backwards from the file: file, version, name, vendor
    if len(parts) >= 4:
        out["version"] = parts[-2]
        out["name"] = parts[-3]
        out["vendor"] = parts[-4]
    # Sanitize: name might come with extension if filename mode failed
    stem = path.stem
    if not out["name"]:
        out["name"] = stem
    return out


def _scan_dir_for_libraries(root: _Path, max_depth: int = 6) -> list[dict]:
    """Walk `root` looking for .library / .compiled-library files. Returns
    a list of parsed entries. Capped at depth 6 to bound runtime."""
    found: list[dict] = []
    if not root.exists():
        return found
    try:
        root_str = str(root)
        for dirpath, _dirs, files in _os.walk(root_str):
            rel_depth = _os.path.relpath(dirpath, root_str).count(_os.sep)
            if rel_depth > max_depth:
                continue
            for fn in files:
                lower = fn.lower()
                if not any(lower.endswith(ext) for ext in _LIB_FILE_EXTS):
                    continue
                p = _Path(dirpath) / fn
                found.append(_parse_library_filename(p))
    except OSError:
        pass
    return found


def _normalize(name: str) -> str:
    """Library names sometimes ship with underscores instead of spaces, or
    have different case. Normalize for matching."""
    return _re.sub(r"[\s_-]+", "", (name or "").lower())


async def _find_on_disk_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Pure host-side: scan the filesystem for .library files matching a
    name pattern. No CODESYS involvement."""
    name = (args.get("name") or "").strip()
    version = (args.get("version") or "").strip()
    search_paths = args.get("search_paths") or _LIB_SEARCH_DEFAULTS
    include_install_dir = bool(args.get("include_install_dir", True))

    # Optionally include the actively-driven install's Library dir
    extra: list[str] = []
    if include_install_dir:
        for candidate in (ctx.install.install_dir / "Library",
                          ctx.install.install_dir.parent / "Library"):
            if candidate.exists():
                extra.append(str(candidate))

    seen_paths = set()
    matches: list[dict] = []
    for root in list(search_paths) + extra:
        root_path = _Path(root)
        for entry in _scan_dir_for_libraries(root_path):
            if entry["path"] in seen_paths:
                continue
            seen_paths.add(entry["path"])
            if name:
                if _normalize(name) not in _normalize(entry["name"]):
                    continue
            if version:
                if entry["version"] != version:
                    continue
            matches.append(entry)

    # Group by name + version
    by_name: dict[str, dict] = {}
    for m in matches:
        key = m["name"]
        by_name.setdefault(key, {"name": key, "versions": []})
        if m["version"] not in by_name[key]["versions"]:
            by_name[key]["versions"].append(m["version"])

    return format_result({
        "status": "ok",
        "search_paths": list(search_paths) + extra,
        "match_count": len(matches),
        "matches": matches[:200],
        "by_name": list(by_name.values()),
    })


REGISTRY.register(ToolSpec(
    name="codesys.library.find_on_disk",
    description=(
        "Scan known library locations (default: "
        "`C:\\ProgramData\\CODESYS\\Managed Libraries` and the driven "
        "install's `Library` subdir) for `.library` / `.compiled-library` "
        "files matching `name` (substring, case-insensitive, ignores "
        "whitespace/underscores) and/or exact `version`. Pure host-side "
        "filesystem walk without CODESYS. Use to confirm a "
        "specific library file exists before invoking `library.install`, "
        "or to discover what versions of a library are available."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Substring filter on library name (normalized).",
            },
            "version": {
                "type": "string",
                "description": "Exact version match (e.g. '3.5.22.0').",
            },
            "search_paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Override the default search roots. Each path is "
                    "walked recursively to depth 6."
                ),
            },
            "include_install_dir": {
                "type": "boolean",
                "default": True,
                "description": "Also scan `<install>/Library` if it exists.",
            },
        },
        "additionalProperties": False,
    },
    handler=_find_on_disk_handler,
    needs_watcher=False,
))


def _parse_version_tuple(v: str) -> tuple[int, ...]:
    """Parse '3.5.22.0' → (3, 5, 22, 0) for sortable comparison.
    Non-numeric segments collapse to 0 so we never crash on odd strings."""
    out = []
    for part in (v or "").split("."):
        try:
            out.append(int(part))
        except ValueError:
            out.append(0)
    return tuple(out)


async def _install_missing_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Orchestrator: diagnose → search disk → install / fix version pin.

    For each missing library reported by `library.diagnose`:
      1. Scan the filesystem for matching name (and optionally exact version).
      2. If an exact-version match is found AND it's not already in a
         managed location, call `library.install` to register it.
      3. If only different versions are on disk (the "version pin" case),
         AND `auto_fix_version=True` (default), remove the broken pinned
         reference and re-add at the highest available installed version.
         The project moves from "broken" → "compilable" in one round-trip.
      4. If no matches found, report 'not_found' with searched paths.

    Re-runs `library.diagnose` at the end to confirm what's now resolved.
    """
    # Which Library Manager, when the project has several.
    scope = {k: args[k] for k in ("application",) if args.get(k)}
    # Step 1: diagnose current state
    diag_result = await ctx.ipc.call("library.diagnose", dict(scope), timeout_s=30.0)
    if diag_result.status != "ok":
        return format_result({
            "status": "error",
            "error": "library.diagnose failed: " + (diag_result.error or "unknown"),
        })
    missing = (diag_result.data or {}).get("missing", [])
    if not missing:
        return format_result({
            "status": "ok",
            "outcome": "nothing_missing",
            "diagnostics": diag_result.data,
        })

    # Step 2: for each missing, scan disk
    search_paths = args.get("search_paths") or _LIB_SEARCH_DEFAULTS
    auto_install = bool(args.get("auto_install", True))
    auto_fix_version = bool(args.get("auto_fix_version", True))
    strict_version = bool(args.get("strict_version", False))
    save_after_fix = bool(args.get("save_after_fix", True))

    actions: list[dict] = []
    fixes_applied = 0
    fixes_failed = 0
    for entry in missing:
        name = entry.get("name", "")
        version = entry.get("version", "")
        raw = entry.get("raw", "")  # e.g. "IoStandard, 3.1.3.1 (System)"
        find_args = {"name": name, "search_paths": search_paths}
        if strict_version and version and version != "*":
            find_args["version"] = version
        find_result = _json.loads(
            await _find_on_disk_handler(ctx, find_args)
        )
        found = find_result.get("matches", [])
        # The disk search matches a substring, which is right for browsing
        # and wrong for acting: looking for "Standard" also finds
        # "Standard64", and that one used to be installed in its place.
        matches = [m for m in found if _normalize(m["name"]) == _normalize(name)]
        action: dict[str, Any] = {
            "missing_entry": entry,
            "matches_on_disk": len(matches),
            "search_paths": find_result.get("search_paths", []),
        }
        similar = sorted({m["name"] for m in found} - {m["name"] for m in matches})
        if similar:
            action["similar_names_ignored"] = similar[:20]
        if not matches:
            action["outcome"] = "not_found"
            actions.append(action)
            continue

        # The vendor is part of which library this is. A file of the same
        # name and version from another vendor is a different library.
        vendor = (entry.get("vendor") or "").strip()
        if vendor:
            same = [m for m in matches
                    if not _layout_vendor(m) or _same_vendor(_layout_vendor(m), vendor)]
            if not same:
                action["outcome"] = "vendor_mismatch"
                action["wanted_vendor"] = vendor
                action["found_vendors"] = sorted({_layout_vendor(m) for m in matches})
                action["candidates"] = [m["path"] for m in matches][:20]
                action["advice"] = (
                    "'{}' is on disk only from another vendor ({}), and the "
                    "project asks for the one from {}. Nothing was installed "
                    "or changed for it. If one of these files is the right "
                    "library, install it yourself with library.install."
                    .format(name, ", ".join(action["found_vendors"]), vendor))
                actions.append(action)
                continue
            if any(not _layout_vendor(m) for m in same):
                action["vendor_not_checked"] = (
                    "Some files are not in a Vendor/Name/Version folder, so "
                    "their vendor could not be read from the path.")
            matches = same

        # Prefer exact version match if available
        exact = [m for m in matches if m["version"] == version] if version else []
        candidate = exact[0] if exact else matches[0]
        action["selected_file"] = candidate
        action["exact_version_match"] = bool(exact)

        # If the file already lives in a known managed-libraries tree, the
        # library is already "installed" from CODESYS's perspective — the
        # real issue is the project's version pin pointing at a version
        # that's no longer on disk. The pragmatic fix is to drop the pinned
        # reference and re-add the library by name (CODESYS resolves the
        # name to the highest installed version automatically).
        is_already_managed = (
            "Managed Libraries" in candidate["path"]
            or "\\Library\\" in candidate["path"]
        )
        if is_already_managed and not exact:
            available = sorted(
                {m["version"] for m in matches},
                key=_parse_version_tuple,
            )
            action["outcome"] = "version_mismatch_on_disk"
            action["available_versions"] = available

            if not auto_fix_version:
                action["advice"] = (
                    "Library '{}' is installed but not at the pinned "
                    "version '{}'. Available: {}. Re-run with "
                    "`auto_fix_version=true` to auto-update the project's "
                    "reference pin, or do it manually via "
                    "`library.remove`/`library.add`.".format(
                        name, version, available
                    )
                )
                actions.append(action)
                continue

            # Auto-fix path: remove the broken pinned ref and re-add at
            # the library name (which CODESYS resolves to highest installed
            # version). The `raw` field holds the full display name needed
            # by remove_library; fall back to the parsed `name` if absent.
            best_version = available[-1] if available else ""
            action["target_version"] = best_version
            remove_target = raw or name
            # Added back with its vendor, so the name cannot resolve to a
            # library of the same name from somebody else.
            add_name = name
            if vendor and best_version and all(_layout_vendor(m) for m in matches):
                add_name = "{}, {} ({})".format(name, best_version, vendor)
            removed = False
            try:
                remove_result = await ctx.ipc.call(
                    "library.remove",
                    dict(scope, name=remove_target),
                    timeout_s=30.0,
                )
                action["remove_result"] = {
                    "status": remove_result.status,
                    "error": remove_result.error,
                }
                if remove_result.status != "ok":
                    action["outcome"] = "fix_failed_at_remove"
                    actions.append(action)
                    continue
                removed = True

                add_result = await ctx.ipc.call(
                    "library.add",
                    dict(scope, name=add_name),
                    timeout_s=30.0,
                )
                action["add_result"] = {
                    "status": add_result.status,
                    "error": add_result.error,
                    "data": add_result.data,
                }
                if add_result.status != "ok":
                    # The old reference is gone and the new one did not go
                    # in. Try to put the old one back, and never save a
                    # project in this state.
                    action["outcome"] = "fix_failed_at_add"
                    fixes_failed += 1
                    restore_args: dict[str, Any] = dict(scope, name=name)
                    if version and version != "*":
                        restore_args["version"] = version
                    try:
                        restore = await ctx.ipc.call(
                            "library.add", restore_args, timeout_s=30.0,
                        )
                        action["restore_result"] = {
                            "status": restore.status, "error": restore.error,
                        }
                    except Exception as exc:  # noqa: BLE001
                        action["restore_result"] = {
                            "status": "error", "error": repr(exc),
                        }
                    if action["restore_result"]["status"] != "ok":
                        action["warning"] = (
                            "The reference to '{}' was removed and could not "
                            "be put back. The project was NOT saved: close it "
                            "without saving to get the reference back."
                        ).format(raw or name)
                    actions.append(action)
                    continue

                action["outcome"] = "version_fixed"
                fixes_applied += 1
            except Exception as exc:  # noqa: BLE001
                # A call that raised (a timeout, say) may or may not have
                # taken effect. The project is not saved in a state nobody
                # has checked.
                fixes_failed += 1
                action["fix_error"] = repr(exc)
                action["outcome"] = (
                    "fix_uncertain_after_remove" if removed else "fix_failed_at_remove")
                present = await _reference_present(ctx, scope, remove_target, name)
                action["original_reference_present"] = present["original"]
                action["replacement_reference_present"] = present["replacement"]
                action["warning"] = (
                    "The call to {} '{}' did not come back ({}). The project "
                    "was NOT saved. {}".format(
                        "add" if removed else "remove", name, exc,
                        "Its references could not be listed, so whether the "
                        "reference is there is not known."
                        if present["original"] is None else
                        "The original reference is {} and a replacement is {}."
                        .format("still there" if present["original"] else "gone",
                                "there" if present["replacement"] else "not there")))
            actions.append(action)
            continue

        if not auto_install:
            action["outcome"] = "candidate_found_not_installed"
            actions.append(action)
            continue

        # Attempt install
        install_result = await ctx.ipc.call(
            "library.install",
            {"path": candidate["path"], "overwrite": False},
            timeout_s=60.0,
        )
        action["install_result"] = (
            install_result.model_dump() if hasattr(install_result, "model_dump")
            else install_result
        )
        action["outcome"] = (
            "installed" if install_result.status == "ok" else "install_failed"
        )
        actions.append(action)

    # Save the project if we fixed any version pins, so the project file on
    # disk reflects the new references.
    saved_after = False
    if fixes_applied > 0 and save_after_fix and fixes_failed == 0:
        save_result = await ctx.ipc.call("project.save", {}, timeout_s=30.0)
        saved_after = save_result.status == "ok"

    # Step 3: re-diagnose
    verify_error = None
    try:
        post_diag = await ctx.ipc.call("library.diagnose", dict(scope), timeout_s=30.0)
        if post_diag.status != "ok":
            verify_error = post_diag.error or "library.diagnose failed"
    except Exception as exc:  # noqa: BLE001
        post_diag = None
        verify_error = repr(exc)
    verified = verify_error is None
    post_missing = (post_diag.data or {}).get("missing", []) if verified else None

    installed_count = sum(1 for a in actions if a.get("outcome") == "installed")
    out: dict[str, Any] = {
        # Without the second diagnosis nobody has looked at the result, and
        # "0 missing" would be a guess.
        "status": "ok" if verified else "unverified",
        "before_missing_count": len(missing),
        "after_missing_count": len(post_missing) if verified else None,
        "installed_count": installed_count,
        "fixes_applied": fixes_applied,
        "saved_after_fix": saved_after,
        "actions": actions,
        "post_diagnostics": post_diag.data if verified else None,
    }
    if not verified:
        out["verify_error"] = verify_error
        out["note"] = (
            "The libraries could not be diagnosed again after the changes, so "
            "how many are still missing is not known. Run library.diagnose.")
    return format_result(out)


def _same_vendor(a: str, b: str) -> bool:
    """Two spellings of a vendor name, as a folder and as CODESYS shows it."""
    def squash(s: str) -> str:
        return _re.sub(r"[^a-z0-9]+", "", (s or "").lower())
    return squash(a) == squash(b)


def _layout_vendor(match: dict) -> str:
    """The vendor a file's path states, when the file lies in a
    Vendor/Name/Version folder as in a library repository. Elsewhere the
    folder above says nothing about the vendor, and this is ''."""
    parts = _Path(match.get("path") or "").parts
    if len(parts) < 4:
        return ""
    version, name, vendor = parts[-2], parts[-3], parts[-4]
    if not _re.match(r"^\d+(\.\d+)*$", version):
        return ""
    if _normalize(name) != _normalize(match.get("name") or ""):
        return ""
    return vendor


async def _reference_present(ctx: ToolContext, scope: dict, original: str,
                             name: str) -> dict[str, Any]:
    """Whether the project still lists `original`, and whether it lists any
    reference to `name`. Both None when the list cannot be had."""
    try:
        listed = await ctx.ipc.call("library.list_project", dict(scope), timeout_s=30.0)
    except Exception:  # noqa: BLE001
        return {"original": None, "replacement": None}
    if listed.status != "ok" or not isinstance(listed.data, dict):
        return {"original": None, "replacement": None}
    names = [str(r.get("name") or "") for r in (listed.data.get("references") or [])
             if isinstance(r, dict)]
    has_original = original in names
    others = [n for n in names if n != original
              and _normalize(n.split(",")[0]) == _normalize(name)]
    return {"original": has_original, "replacement": bool(others)}


REGISTRY.register(ToolSpec(
    name="codesys.library.install_missing",
    description=(
        "End-to-end remediation for missing library references. Workflow:\n"
        "  1. Calls `library.diagnose` to get the missing list.\n"
        "  2. For each missing entry, searches the filesystem for a "
        "matching `.library` / `.compiled-library` file.\n"
        "  3. If an exact-version file is found, installs it via "
        "`library.install` (unless `auto_install=false`).\n"
        "  4. If only different versions are on disk (the project pins a "
        "version that's no longer installed), and `auto_fix_version=true` "
        "(default), the broken reference is removed and re-added at the "
        "library's name. CODESYS resolves it to the highest installed "
        "version. The project is then saved (unless `save_after_fix=false`).\n"
        "  5. Re-runs diagnose to confirm what's now resolved.\n"
        "\n"
        "Returns per-entry actions so the caller can see exactly what "
        "happened: `installed`, `version_fixed`, `version_mismatch_on_disk`, "
        "`not_found`, `install_failed`, `fix_failed_at_remove`, "
        "`fix_failed_at_add`, `fix_uncertain_after_remove`, `vendor_mismatch`, "
        "`candidate_found_not_installed`. The summary "
        "fields `installed_count` and `fixes_applied` count those outcomes."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "auto_install": {
                "type": "boolean",
                "default": True,
                "description": (
                    "If false, only report what WOULD be installed from "
                    "disk. Does not affect version-fix behavior."
                ),
            },
            "auto_fix_version": {
                "type": "boolean",
                "default": True,
                "description": (
                    "If true (default), when a project pins a version of "
                    "an already-installed library that no longer exists on "
                    "disk, remove the broken pin and re-add the library by "
                    "name, letting CODESYS resolve to the highest "
                    "available installed version. The project is saved "
                    "afterwards. Set to false to keep the legacy "
                    "diagnostic-only behavior."
                ),
            },
            "save_after_fix": {
                "type": "boolean",
                "default": True,
                "description": (
                    "If true (default), call `project.save` after applying "
                    "any version fixes so the change persists on disk."
                ),
            },
            "strict_version": {
                "type": "boolean",
                "default": False,
                "description": (
                    "If true, only match exact version files on disk. "
                    "Default (false) finds any version of a named library."
                ),
            },
            "search_paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Override default library search paths.",
            },
            "application": {
                "type": "string",
                "description": (
                    "Which application's Library Manager, as "
                    "Device/Application. Needed only when the project has "
                    "several applications."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=_install_missing_handler,
))


REGISTRY.register(ToolSpec(
    name="codesys.library.create_repository",
    description=(
        "Create an editable library repository (a 'User repo'). Most "
        "fresh CODESYS installs only ship a read-only System repo, which "
        "prevents `library.install` from working until you add an "
        "editable one. The repo's `folder` is created if missing."
    ),
    input_schema={
        "type": "object",
        "required": ["name", "folder"],
        "properties": {
            "name": {
                "type": "string",
                "description": "Display name (e.g. 'User')."
            },
            "folder": {
                "type": "string",
                "description": "Absolute path where library files will live.",
            },
            "index": {
                "type": "integer",
                "default": 0,
                "description": "Insertion position (0 = highest priority).",
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.create_repository", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.diagnose",
    description=(
        "Identify unresolved / missing library references in the project. "
        "Reads the IDE's Library Manager message category for 'Could not "
        "open library ... has not been installed to the system' errors "
        "and cross-references each one against the project's lib refs. "
        "Returns a structured `missing` list with name/version/vendor "
        "parsed from the message. Feed each into `library.install` (if "
        "you have the .library file), `system.install_package` (if you "
        "have the .package), or `library.resolve_missing` (online fetch) "
        "to remediate. Call again after each install to confirm."
    ),
    input_schema={
        "type": "object",
        "properties": {
            **_proj_arg(),
            "application": {
                "type": "string",
                "description": (
                    "Which application's Library Manager, as "
                    "Device/Application. Needed only when the project has "
                    "several applications."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.diagnose", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.repositories",
    description=(
        "List library repositories known to the system. Each entry has "
        "`name`, `root_folder`, and `editable`. Most fresh CODESYS installs "
        "ship with only a read-only `System` repository. Adding an editable "
        "User repository is a one-time setup via the IDE Library Repository "
        "dialog (or APInstaller); after that, `library.install` can drop "
        ".library files into it."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "library.repositories", args, 10.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.install",
    description=(
        "Install a `.library` or `.compiled-library` file into a library "
        "repository. Requires at least one editable repository; defaults "
        "to the first one found, or specify `repository` by name. Set "
        "`overwrite=true` to replace an existing entry. Returns an "
        "actionable error if no editable repo is configured."
    ),
    input_schema={
        "type": "object",
        "required": ["path"],
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute path to the .library / .compiled-library file.",
            },
            "repository": {
                "type": "string",
                "description": "Optional target repository name; default = first editable.",
            },
            "overwrite": {
                "type": "boolean",
                "default": False,
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.install", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.resolve_missing",
    description=(
        "Trigger the IDE's 'Download missing libraries...' workflow with "
        "prompts suppressed. Pairs with `library.list_project` to confirm "
        "what was resolved. If libraries remain unresolved, install them "
        "manually via `system.install_package` (APInstaller) or by adding "
        "the .library file via `library.install`."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "forward_prompts": {
                "type": "boolean",
                "default": False,
                "description": "Advanced: forward unknown prompts instead of suppressing them.",
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.resolve_missing", args, 60.0),
))


# ---------------------------------------------------------------------------
# What a library contains (host-side, read from the repository on disk)
# ---------------------------------------------------------------------------

from .. import libdocs as _libdocs


def _lib_roots(args: dict[str, Any]) -> list[str]:
    return list(args.get("search_paths") or _libdocs.DEFAULT_ROOTS)


async def _contents_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    from . import error_envelope
    name = (args.get("library") or "").strip()
    if not name:
        return error_envelope("ValidationError", "'library' is required.")
    caches = _libdocs.find_caches(_lib_roots(args))
    if not caches:
        return error_envelope(
            "NotFound", "No library repository was found at " + ", ".join(_lib_roots(args)))
    path, candidates = _libdocs.choose_library(caches, name, args.get("version"))
    if path is None:
        if candidates:
            return error_envelope(
                "Ambiguous", f"'{name}' fits several libraries. Name one of them.",
                candidates=candidates[:40])
        return error_envelope(
            "NotFound", f"No installed library matches '{name}'. "
                        "`library.list_installed` lists them.")
    try:
        display, elements = _libdocs.parse_cache(path)
    except Exception as exc:  # noqa: BLE001 -- a damaged cache file
        return error_envelope("ReadError", f"Could not read {path}: {exc}")
    element = (args.get("element") or "").strip()
    if element:
        wanted = element.lower()
        found = [e for e in _libdocs.flatten(elements) if e.path.lower() == wanted] or \
                [e for e in _libdocs.flatten(elements) if e.name.lower() == wanted]
        if not found:
            return error_envelope("NotFound", f"'{element}' is not in {display}.")
        out = []
        for e in found[:5]:
            row = e.summary(with_doc=True)
            if e.children:
                row["members"] = [c.summary() for c in e.children]
            out.append(row)
        return format_result({
            "status": "ok", "library": display, "elements": out,
            "note": "Documentation as the library's author wrote it. Parameter "
                    "types are only here if the text names them; for a library "
                    "that ships as source, `library.declaration` returns the "
                    "declaration itself.",
        })
    limit = min(int(args.get("limit") or 300), 2000)
    rows = []
    for e in elements:
        if e.kind in ("library_manager", "project_information"):
            continue
        row = e.summary()
        if e.children:
            row["members"] = [c.name for c in e.children][:40]
        rows.append(row)
    by_kind: dict[str, int] = {}
    for r in rows:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    return format_result({
        "status": "ok", "library": display, "count": len(rows), "by_kind": by_kind,
        "elements": rows[:limit], "truncated": len(rows) > limit,
    })


async def _search_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    from . import error_envelope
    pattern = (args.get("pattern") or "").strip()
    if not pattern:
        return error_envelope("ValidationError", "'pattern' is required.")
    caches = _libdocs.find_caches(_lib_roots(args))
    if not caches:
        return error_envelope(
            "NotFound", "No library repository was found at " + ", ".join(_lib_roots(args)))
    kinds = set(args.get("kinds") or []) or None
    try:
        import asyncio as _asyncio
        result = await _asyncio.to_thread(
            _libdocs.search, caches, pattern, kinds=kinds,
            in_docs=bool(args.get("in_documentation", False)),
            newest_only=not bool(args.get("all_versions", False)),
            limit=min(int(args.get("limit") or 100), 1000))
    except Exception as exc:  # noqa: BLE001 -- bad regular expression
        return error_envelope("ValidationError", f"Not a valid regular expression: {exc}")
    return format_result({"status": "ok", "pattern": pattern, **result})


REGISTRY.register(ToolSpec(
    name="codesys.library.contents",
    description=(
        "What an installed library contains: its function blocks, functions, "
        "types, interfaces and global lists, each with the first line of its "
        "documentation. Pass `element` (e.g. `TON`, or `TimerSwitch.GetDateTime`) "
        "for one element's full documentation and its members. Works for "
        "every installed library, compiled ones included, without starting "
        "CODESYS. `library` is the library's name, optionally with `version`; "
        "the newest installed version is used otherwise."
    ),
    input_schema={
        "type": "object",
        "required": ["library"],
        "properties": {
            "library": {"type": "string", "description": "Library name, e.g. `Standard` or `Util`."},
            "version": {"type": "string"},
            "element": {"type": "string", "description": "One element, for its full documentation."},
            "limit": {"type": "integer", "default": 300, "minimum": 1, "maximum": 2000},
            "search_paths": {"type": "array", "items": {"type": "string"},
                             "description": "Repository folders; default: the managed library repository."},
        },
        "additionalProperties": False,
    },
    handler=_contents_handler,
    needs_watcher=False,
    needs_install=False,
))


REGISTRY.register(ToolSpec(
    name="codesys.library.search",
    description=(
        "Find which installed library provides a function block, function or "
        "type: a regular expression matched against the element names of "
        "every installed library (the newest version of each, unless "
        "`all_versions`). `in_documentation: true` also searches the "
        "documentation text. `kinds` narrows to `pou`, `type`, `interface`, "
        "`method`, `property`, `global_variables`. Does not start CODESYS. "
        "Add the library found with `library.add`."
    ),
    input_schema={
        "type": "object",
        "required": ["pattern"],
        "properties": {
            "pattern": {"type": "string", "description": "Regular expression, case-insensitive."},
            "kinds": {"type": "array", "items": {"type": "string"}},
            "in_documentation": {"type": "boolean", "default": False},
            "all_versions": {"type": "boolean", "default": False},
            "limit": {"type": "integer", "default": 100, "minimum": 1, "maximum": 1000},
            "search_paths": {"type": "array", "items": {"type": "string"}},
        },
        "additionalProperties": False,
    },
    handler=_search_handler,
    needs_watcher=False,
    needs_install=False,
))


REGISTRY.register(ToolSpec(
    name="codesys.library.declaration",
    description=(
        "The declaration (the VAR_INPUT / VAR_OUTPUT signature) of an element "
        "of a library that ships as source (`.library`), with its methods' "
        "declarations. A compiled library does not expose its text: use "
        "`library.contents` for its documentation."
    ),
    input_schema={
        "type": "object",
        "required": ["library", "element"],
        "properties": {
            "library": {"type": "string"},
            "version": {"type": "string"},
            "element": {"type": "string"},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.declaration", args, 120.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.library.signature",
    description=(
        "The interface of a library element as the compiler sees it: inputs, "
        "outputs and in-outs with their types and comments, the base block, "
        "implemented interfaces and member names. Works for compiled "
        "libraries. The library has to be referenced by the open project "
        "(directly or through another library). `element` is a name such as "
        "`TON`, or `Block.Method` for a member; `library` narrows it when "
        "several libraries have the name."
    ),
    input_schema={
        "type": "object",
        "required": ["element"],
        "properties": {
            "element": {"type": "string"},
            "library": {"type": "string", "description": "Start of the library's name."},
            "project_path": {"type": "string"},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "library.signature", args, 60.0),
))
