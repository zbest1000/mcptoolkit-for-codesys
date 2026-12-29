# -*- coding: utf-8 -*-
"""
Project lifecycle handlers.

Ops:
  project.open       open a .project file
  project.create     create a new empty .project
  project.save       save the targeted project
  project.save_as    save to a new path
  project.save_archive  save a .projectarchive
  project.close      close the targeted project
  project.list_open  list all open projects
  project.info       metadata about a project
  project.tree       list tree objects (depth-limited)
"""
import os
import _registry
import _codesys_helpers as h


def _project_summary(p):
    return {
        "path": getattr(p, "path", None),
        "primary": (p == h.projects_obj().primary),
        "dirty": bool(getattr(p, "dirty", False)),
        "library": bool(getattr(p, "library", False)),
        "title": getattr(p, "title", None),
    }


@_registry.handler("project.open")
def op_open(args):
    """Open a project.

    The API is `projects.open(path, password=None, primary=True, ...)`.
    This used to call `open(path, update, password)`, which put the flag in
    the password slot and the password in `primary`, then fell back to a
    call without the password: a protected project never got it, and
    CODESYS asks in a dialog when it is missing. There is no
    `update_storage_format` parameter in the API; the argument is accepted
    and ignored.
    """
    path = args.get("path")
    if not path:
        raise RuntimeError("project.open: 'path' is required")
    if not os.path.exists(path):
        raise RuntimeError("project.open: path does not exist: " + path)
    password = args.get("password") or None
    if password:
        # Never retry without it: that call would block on a password prompt.
        proj = h.projects_obj().open(path, password)
    else:
        proj = h.projects_obj().open(path)
    if proj is None:
        raise RuntimeError("project.open: CODESYS returned no project for " + path)

    out = {"opened": True, "project": _project_summary(proj)}

    # Surface library-resolution diagnostics inline IF there are problems —
    # otherwise stay quiet to keep the response lean. Bypass with
    # `diagnose_libraries=false` to suppress entirely (e.g. when the caller
    # plans to handle diagnosis themselves).
    if args.get("diagnose_libraries") is not False:
        try:
            import handlers.library_h as _libh
            diag = _libh.op_diagnose({})
            if diag.get("total_missing", 0) > 0:
                out["library_diagnostics"] = {
                    "total_missing": diag["total_missing"],
                    "missing": diag["missing"],
                    "advice": diag.get("advice", ""),
                }
        except Exception:
            pass  # never fail open() on a diagnostic side path

    return out


@_registry.handler("project.create")
def op_create(args):
    path = args.get("path")
    if not path:
        raise RuntimeError("project.create: 'path' is required")
    overwrite = bool(args.get("overwrite", False))
    if os.path.exists(path) and not overwrite:
        raise RuntimeError("project.create: path exists (set overwrite=true to replace): " + path)
    aside = None
    if os.path.exists(path) and overwrite:
        # The old file is moved aside, not deleted: if CODESYS cannot make
        # the new project, the old one goes back where it was.
        aside, n = path + ".replaced", 1
        while os.path.exists(aside):
            n += 1
            aside = path + ".replaced" + str(n)
        os.rename(path, aside)
    try:
        proj = h.projects_obj().create(path)
    except Exception as exc:
        if aside is None:
            raise
        try:
            if os.path.exists(path):
                os.remove(path)
            os.rename(aside, path)
        except Exception as back:
            raise RuntimeError(
                "project.create: the new project could not be created (%s), and "
                "the project that was at %s could not be put back (%s). It is "
                "kept, unchanged, at %s." % (exc, path, back, aside))
        raise RuntimeError(
            "project.create: the new project could not be created (%s). The "
            "project that was at %s is back in place, unchanged." % (exc, path))
    out = {"created": True, "project": _project_summary(proj)}
    if aside is not None:
        try:
            os.remove(aside)
        except Exception:
            out["note"] = ("The replaced project is still on disk at " + aside
                           + ". It could not be removed.")
    return out


def _install_templates_dir(args):
    """Locate <install>/CODESYS/Templates.

    Preferred path: host injects `templates_dir` into the command args (it
    knows from `ctx.install.install_dir`). The watcher can't derive it from
    `system.executable_filename` alone — on SP22 that returns just
    'CODESYS.exe' with no path.

    Fallback: walk a few well-known locations.
    """
    candidate = args.get("templates_dir")
    if candidate and os.path.isdir(candidate):
        return candidate

    fallbacks = [
        r"C:\Program Files\CODESYS 3.5.22.10\CODESYS\Templates",
        r"C:\Program Files (x86)\CODESYS 3.5.22.10\CODESYS\Templates",
    ]
    for c in fallbacks:
        if os.path.isdir(c):
            return c
    raise RuntimeError(
        "could not locate <install>/CODESYS/Templates; pass templates_dir explicitly "
        "via the host (ctx.install.install_dir)."
    )


@_registry.handler("project.create_standard")
def op_create_standard(args):
    """Create a project from the CODESYS Standard.project template (Device +
    PLC Logic + Application + MainTask + PLC_PRG). This is the same template
    the IDE's New Project wizard uses; we copy it to the target path and open
    it. Required to make `build.build` testable from an MCP-only workflow.

    Args:
      path (str, required): destination .project path.
      overwrite (bool, default False): replace existing file at `path`.
      template (str, default "Standard"): template basename to use; resolved
        against `<install>/CODESYS/Templates/<template>.project`. Pass
        "Empty" to start from the bare template (Project Settings only).
    """
    import shutil
    path = args.get("path")
    if not path:
        raise RuntimeError("project.create_standard: 'path' is required")
    overwrite = bool(args.get("overwrite", False))
    template = (args.get("template") or "Standard").strip()
    if not template.endswith(".project"):
        template = template + ".project"

    if os.path.exists(path) and not overwrite:
        raise RuntimeError(
            "project.create_standard: path exists (set overwrite=true to replace): " + path
        )

    templates_dir = _install_templates_dir(args)
    src = os.path.join(templates_dir, template)
    if not os.path.exists(src):
        available = []
        try:
            for f in os.listdir(templates_dir):
                if f.endswith(".project"):
                    available.append(f)
        except OSError:
            pass
        raise RuntimeError(
            "Template not found: " + src
            + ". Available: " + (", ".join(sorted(available)) if available else "(none)")
        )

    # If a primary project is open, close it first — IDE only allows one at a
    # time at the top of the stack via projects.open().
    cur = h.projects_obj().primary
    closed = None
    if cur is not None:
        closed = _refuse_if_unsaved(cur, args, "project.create_standard")
        try:
            cur.close()
        except Exception:
            pass

    target_dir = os.path.dirname(path)
    if target_dir and not os.path.exists(target_dir):
        os.makedirs(target_dir)
    # Copy next to the target first: if the copy fails, the file being
    # replaced is still there.
    staged = path + ".new"
    shutil.copyfile(src, staged)
    if os.path.exists(path):
        os.remove(path)
    os.rename(staged, path)

    proj = h.projects_obj().open(path)
    out = {
        "created": True,
        "template": template,
        "source": src,
        "project": _project_summary(proj),
    }
    if closed is not None:
        out["closed_project"] = closed
    return out


def _refuse_if_unsaved(proj, args, op):
    """Stop before closing a project that has unsaved changes.

    `close()` discards them without a word. Returns {"path", "was_dirty"}
    for the result, or raises unless the caller passed discard_changes.
    """
    path = getattr(proj, "path", None)
    discard = bool(args.get("discard_changes", False))
    try:
        dirty = bool(proj.dirty)
    except Exception as exc:
        # Not knowing is not the same as "saved".
        if not discard:
            raise RuntimeError(
                op + ": refused. Whether " + str(path) + " has unsaved changes "
                "could not be read (" + str(exc)[:200] + "), and closing it "
                "would throw them away. Call project.save first, or pass "
                "discard_changes: true if they are not wanted.")
        return {"path": path, "was_dirty": None, "changes_discarded": None}
    if dirty and not discard:
        raise RuntimeError(
            op + ": refused. " + str(path) + " has unsaved changes, and "
            "closing it throws them away. Call project.save first, or pass "
            "discard_changes: true if they are not wanted.")
    return {"path": path, "was_dirty": dirty, "changes_discarded": dirty}


@_registry.handler("project.save")
def op_save(args):
    proj = h.resolve_project(args)
    proj.save()
    return {"saved": True, "project": _project_summary(proj)}


@_registry.handler("project.save_as")
def op_save_as(args):
    new_path = args.get("new_path")
    if not new_path:
        raise RuntimeError("project.save_as: 'new_path' is required")
    proj = h.resolve_project(args)
    proj.save_as(new_path)
    return {"saved_as": new_path, "project": _project_summary(proj)}


@_registry.handler("project.save_archive")
def op_save_archive(args):
    out_path = args.get("path")
    if not out_path:
        raise RuntimeError("project.save_archive: 'path' is required")
    proj = h.resolve_project(args)
    # save_archive(path, comment=None, additional_files=None, *categories).
    # With no categories CODESYS includes its default set.
    comment = args.get("comment")
    if comment:
        proj.save_archive(out_path, str(comment))
    else:
        proj.save_archive(out_path)
    return {"archived": True, "path": out_path}


@_registry.handler("project.close")
def op_close(args):
    proj = h.resolve_project(args)
    info = _refuse_if_unsaved(proj, args, "project.close")
    proj.close()
    return {"closed": True, "path": info["path"], "was_dirty": info["was_dirty"],
            "changes_discarded": info["changes_discarded"]}


@_registry.handler("project.list_open")
def op_list_open(args):
    """List open projects. By default filters out compiled-library projects
    (they show up in projects.all because the IDE treats them as Project
    instances too, but they're not user projects). Pass
    `include_libraries=true` to see everything."""
    include_libs = bool(args.get("include_libraries", False))
    out = []
    for p in h.projects_obj().all:
        summary = _project_summary(p)
        if not include_libs and summary.get("library"):
            continue
        out.append(summary)
    return {"projects": out, "filtered_libraries": (not include_libs)}


@_registry.handler("project.info")
def op_info(args):
    proj = h.resolve_project(args)
    out = _project_summary(proj)
    try:
        if getattr(proj, "has_project_info", False):
            pi = proj.get_project_info()
            out["info"] = {
                "company": getattr(pi, "company", None),
                "title": getattr(pi, "title", None),
                "version": getattr(pi, "version", None),
                "author": getattr(pi, "author", None),
                "description": getattr(pi, "description", None),
            }
    except Exception:
        pass
    return out


def _walk(obj, depth, max_depth, out):
    name = h._safe_name(obj)
    entry = {
        "name": name,
        "type": str(getattr(obj, "type", "")),
        "guid": str(getattr(obj, "guid", "")),
        "is_folder": bool(getattr(obj, "is_folder", False)),
    }
    out.append(entry)
    if depth >= max_depth:
        return
    try:
        children = list(obj.get_children(False))
    except Exception:
        children = []
    if children:
        entry["children"] = []
        sub_out = entry["children"]
        for ch in children:
            _walk(ch, depth + 1, max_depth, sub_out)


@_registry.handler("project.tree")
def op_tree(args):
    proj = h.resolve_project(args)
    max_depth = int(args.get("max_depth", 3))
    out = []
    for ch in proj.get_children(False):
        _walk(ch, 1, max_depth, out)
    return {"tree": out, "max_depth": max_depth}


# ---------------------------------------------------------------------------
# Project metadata edit
# ---------------------------------------------------------------------------


@_registry.handler("project.set_info")
def op_set_info(args):
    """Edit Project Information (title, author, version, description,
    company). Each is optional — only fields supplied are updated.

    The IDE keeps these in a Project Information POU (well, settings-like
    object). The script API exposes them via the ScriptProject.set_project_info
    method on SP22.
    """
    proj = h.resolve_project(args)
    updates = {}
    for field in ("title", "version", "author", "company", "description"):
        if field in args and args[field] is not None:
            updates[field] = args[field]
    if not updates:
        raise RuntimeError(
            "project.set_info: provide at least one of "
            "title / version / author / company / description"
        )

    # Read existing info to merge with updates (script API typically wants the
    # full record on set).
    try:
        pi = proj.get_project_info()
    except Exception as exc:
        # The fields that were not asked for are filled in from this record.
        # Without it they would be written back empty.
        raise RuntimeError(
            "project.set_info: the current Project Information could not be "
            "read (" + str(exc)[:200] + "), so nothing was changed. Writing "
            "now would blank the fields that were not given.")

    current = {
        "title": getattr(pi, "title", "") or "" if pi else "",
        "version": getattr(pi, "version", "") or "" if pi else "",
        "author": getattr(pi, "author", "") or "" if pi else "",
        "company": getattr(pi, "company", "") or "" if pi else "",
        "description": getattr(pi, "description", "") or "" if pi else "",
    }
    merged = dict(current)
    merged.update(updates)

    # Try the obvious shapes — different SP versions vary.
    set_fn = None
    for attr in ("set_project_info", "update_project_info", "set_info"):
        f = getattr(proj, attr, None)
        if callable(f):
            set_fn = f
            break
    if set_fn is None:
        # Fallback: assign directly to .project_info attribute fields.
        if pi is None:
            # Nothing to assign to. This used to report "updated" anyway.
            raise RuntimeError(
                "project.set_info: this project has no Project Information "
                "object to write to, so nothing was changed.")
        try:
            applied = []
            for k, v in updates.items():
                if hasattr(pi, k):
                    setattr(pi, k, v)
                    applied.append(k)
            if not applied:
                raise RuntimeError(
                    "none of " + ", ".join(sorted(updates.keys()))
                    + " exists on the Project Information object")
            out = {"updated": True, "info": merged, "method": "direct_attr_set",
                   "fields_set": applied,
                   "fields_skipped": [k for k in updates if k not in applied]}
            try:
                now = proj.get_project_info()
                out["not_confirmed"] = [
                    k for k in applied
                    if str(getattr(now, k, "")) != str(updates[k])]
            except Exception:
                pass
            return out
        except Exception as e:
            raise RuntimeError(
                "project.set_info: no set_project_info-style method and "
                "direct attribute set failed: " + str(e)
            )

    # Try call shapes.
    last_err = None
    for call in (
        lambda: set_fn(merged.get("title", ""), merged.get("version", ""),
                       merged.get("author", ""), merged.get("company", ""),
                       merged.get("description", "")),
        lambda: set_fn(**merged),
        lambda: set_fn(merged),
    ):
        try:
            call()
            return {"updated": True, "info": merged, "method": "set_project_info"}
        except Exception as e:
            last_err = e
    raise RuntimeError("project.set_info: all set shapes failed; last: " + str(last_err))


# ---------------------------------------------------------------------------
# Mirror export — write project source to a filesystem tree for git diff
# ---------------------------------------------------------------------------


def _mirror_safe_segment(name):
    """Make a tree-node name safe for filesystem use. Replaces path
    separators and characters Windows hates."""
    bad = '<>:"/\\|?*\x00'
    out = []
    for ch in name:
        if ch in bad or ord(ch) < 32:
            out.append("_")
        else:
            out.append(ch)
    # Strip trailing dots/spaces (Windows quirk).
    return ("".join(out)).rstrip(". ") or "_unnamed"


def _mirror_target(ch, base, state, dryrun, out_dirs_created):
    """The .st path for `ch`, moved aside if another object already took it.

    Devices and applications are not folders, so their contents share one
    directory: two PLCs that each hold a PLC_PRG both mapped to PLC_PRG.st
    and the second silently replaced the first. The later one now goes
    under its full tree path instead (Device2/Plc Logic/Application/...).
    """
    target = base + ".st"
    if target.lower() not in state["seen"]:
        state["seen"].add(target.lower())
        return target
    parts = [_mirror_safe_segment(p) for p in h.tree_path(ch).split("/") if p]
    alt_dir = os.path.join(state["root"], *parts[:-1]) if len(parts) > 1 else state["root"]
    stem = os.path.join(alt_dir, os.path.basename(base))
    target, n = stem + ".st", 1
    while target.lower() in state["seen"]:
        n += 1
        target = stem + "_" + str(n) + ".st"
    state["seen"].add(target.lower())
    state["relocated"].append({"object": h.tree_path(ch), "path": target})
    if not dryrun and not os.path.isdir(alt_dir):
        os.makedirs(alt_dir)
        out_dirs_created.append(alt_dir)
    return target


# The list of files an export wrote, kept in the export folder. `clean`
# removes only what an earlier list names, so a .st file somebody put there
# by hand is never taken for a leftover.
MIRROR_MANIFEST = ".codesys_mirror.json"


def _manifest_files(out_dir):
    """Relative paths the last export into `out_dir` wrote, or None when
    there is no usable record of one."""
    try:
        data = h.read_json(os.path.join(out_dir, MIRROR_MANIFEST))
    except Exception:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        return None
    return [f for f in data["files"] if isinstance(f, basestring_type)]


try:
    basestring_type = basestring        # IronPython 2.7
except NameError:
    basestring_type = str


def _inside(out_dir, rel):
    """The absolute path of `rel` if it stays inside `out_dir`, else None."""
    full = os.path.abspath(os.path.join(out_dir, rel.replace("/", os.sep)))
    root = os.path.abspath(out_dir)
    if full != root and full.startswith(root.rstrip("\\/") + os.sep):
        return full
    return None


def _clean_mirror(out_dir, earlier, keep):
    """Remove what an earlier export wrote and this one did not: the files
    in `earlier` (relative paths from its record) that are not in `keep`
    (absolute paths just written), and the directories that leaves empty.
    Nothing else is touched. Returns the number of files removed."""
    kept = set(os.path.normcase(os.path.abspath(k)) for k in keep)
    removed = 0
    parents = set()
    for rel in earlier:
        full = _inside(out_dir, rel)
        if full is None or not full.lower().endswith(".st"):
            continue
        if os.path.normcase(full) in kept or not os.path.isfile(full):
            continue
        try:
            os.remove(full)
            removed += 1
            parents.add(os.path.dirname(full))
        except (IOError, OSError):
            pass
    root = os.path.abspath(out_dir)
    for folder in sorted(parents, key=len, reverse=True):
        while folder != root and folder.startswith(root):
            try:
                if os.listdir(folder):
                    break
                os.rmdir(folder)
            except (IOError, OSError):
                break
            folder = os.path.dirname(folder)
    return removed


def _children(obj, state):
    """The children of `obj`. A failure is written down, not taken for
    "no children": an export that could not read part of the tree is
    incomplete, and has to say so."""
    try:
        return list(obj.get_children(False))
    except Exception as exc:
        where = ""
        try:
            where = h.tree_path(obj)
        except Exception:
            where = ""
        state.setdefault("unread", []).append(
            {"object": where or "(project)", "error": str(exc)[:200]})
        return []


def _mirror_walk(obj, dirpath, out_dirs_created, out_files_written, dryrun=False,
                 state=None):
    """Recursively dump textual children. Folders become subdirectories;
    code-bearing objects become a .st file (or .decl + .impl pair)."""
    if state is None:
        state = {"root": dirpath, "seen": set(), "relocated": [], "failed": []}
    children = _children(obj, state)
    for ch in children:
        name = _mirror_safe_segment(h._safe_name(ch))
        is_folder = bool(getattr(ch, "is_folder", False))
        decl_attr = getattr(ch, "textual_declaration", None)
        impl_attr = getattr(ch, "textual_implementation", None)

        if is_folder:
            subdir = os.path.join(dirpath, name)
            if not dryrun and not os.path.isdir(subdir):
                os.makedirs(subdir)
                out_dirs_created.append(subdir)
            _mirror_walk(ch, subdir, out_dirs_created, out_files_written, dryrun, state)
            continue

        # Code-bearing object: dump declaration and implementation if present.
        decl_text = None
        impl_text = None
        # A part that cannot be read is written down. An empty string in
        # its place would go into the file as if the code were empty.
        unreadable = []
        if decl_attr is not None:
            try:
                decl_text = h.read_text_object(decl_attr)
            except Exception as exc:
                unreadable.append(("declaration", str(exc)[:200]))
        if impl_attr is not None:
            try:
                impl_text = h.read_text_object(impl_attr)
            except Exception as exc:
                unreadable.append(("implementation", str(exc)[:200]))

        if decl_text is None and impl_text is None and not unreadable:
            # Non-textual leaf (devices, library refs, etc.). Recurse — some
            # of these have children (e.g. methods/properties under FBs).
            _mirror_walk(ch, dirpath, out_dirs_created, out_files_written, dryrun, state)
            continue

        # For objects that ALSO have children (Function Block with methods),
        # write the FB's own .st AND walk into a subdir for its members.
        sub_kids = _children(ch, state)

        if sub_kids:
            subdir = os.path.join(dirpath, name)
            if not dryrun and not os.path.isdir(subdir):
                os.makedirs(subdir)
                out_dirs_created.append(subdir)
            _mirror_walk(ch, subdir, out_dirs_created, out_files_written, dryrun, state)
            base = os.path.join(subdir, "__self__")
        else:
            base = os.path.join(dirpath, name)

        # Write a single combined .st file with declaration + a separator +
        # implementation. Easier to git-diff than two files.
        body = []
        if decl_text:
            body.append("(* === DECLARATION === *)")
            body.append(decl_text)
        if impl_text is not None:
            if body:
                body.append("")
            body.append("(* === IMPLEMENTATION === *)")
            body.append(impl_text)
        content = "\n".join(body).rstrip() + "\n"
        target = _mirror_target(ch, base, state, dryrun, out_dirs_created)
        if unreadable:
            # No file is written, so one from an earlier export stays.
            for part, why in unreadable:
                state["failed"].append({"object": h.tree_path(ch), "part": part,
                                        "path": target, "error": why})
            continue
        # UTF-8 bytes: text mode writes the ANSI code page under IronPython,
        # which project.diff (and git) then read as damaged UTF-8.
        payload = h.utf8_bytes(content)
        if not dryrun:
            try:
                f = open(target, "wb")
                try:
                    f.write(payload)
                finally:
                    f.close()
            except (IOError, OSError) as exc:
                state["failed"].append({"object": h.tree_path(ch), "path": target,
                                        "error": str(exc)[:200]})
                continue
        out_files_written.append({"path": target, "bytes": len(payload)})


@_registry.handler("project.export_xml")
def op_export_xml(args):
    """Export tree objects to a PLCopenXML file.

    Use with `project.import_xml` to build re-usable snippet libraries
    (devices, application skeletons, library reference sets, etc.).
    Export from a working project once, save the .xml next to your CI,
    then `import_xml` it into target projects.

    Args:
      path        absolute output path (required)
      objects     optional list of object names/paths to export. Empty
                  list or omitted = export the whole project.
      recursive   default True; include children of selected objects.
    """
    out_path = args.get("path")
    if not out_path:
        raise RuntimeError("project.export_xml: 'path' is required")
    proj = h.resolve_project(args)
    object_paths = args.get("objects") or []
    recursive = bool(args.get("recursive", True))

    if object_paths:
        objects = [h.find_object(proj, p) for p in object_paths]
    else:
        objects = list(proj.get_children(False))

    last_err = None
    out = None
    for call in (
        lambda: proj.export_xml(objects, out_path, recursive),
        lambda: proj.export_xml(objects, out_path),
        lambda: proj.export_xml(out_path, objects),
        lambda: proj.export_xml(out_path),
    ):
        try:
            out = call()
            break
        except TypeError as e:
            last_err = e
            continue
        except Exception as e:
            raise RuntimeError("project.export_xml: export failed: " + str(e))
    if out is None and last_err is not None:
        raise RuntimeError(
            "project.export_xml: no compatible signature; last: " + str(last_err)
        )

    import os as _os
    try:
        size = _os.path.getsize(out_path)
    except OSError:
        size = -1
    return {
        "exported": True,
        "path": out_path,
        "object_count": len(objects),
        "recursive": recursive,
        "size_bytes": size,
    }


@_registry.handler("project.import_xml")
def op_import_xml(args):
    """Import objects from PLCopenXML.

    The canonical way to add devices, complex POU trees, GVLs, etc.
    programmatically without invoking interactive IDE wizards. Most
    serious CODESYS workflows ship a small library of pre-baked
    PLCopenXML snippets and feed them through here.

    Args:
      path             absolute path to a .xml file (required)
      parent           optional path/name of the tree object to import
                       into. If omitted, imports at the project root.
      reporter         optional. Pass "silent" (default) to discard
                       progress callbacks; the IDE's interactive importer
                       is suppressed.
    """
    path = args.get("path")
    if not path:
        raise RuntimeError("project.import_xml: 'path' is required")
    if not os.path.exists(path):
        raise RuntimeError("project.import_xml: file does not exist: " + path)
    proj = h.resolve_project(args)
    parent_target = args.get("parent")
    parent = h.find_object(proj, parent_target) if parent_target else proj

    # SP22 has 4 import_xml overloads (verified via CLR reflection):
    #   (IImportReporter, String)
    #   (IImportReporter, String, Boolean)
    #   (ConflictResolve, String, Boolean)
    #   (String, Boolean)                  ← the simple one
    # Use signature 4 for the basic call (no conflict policy, no reporter).
    recursive = bool(args.get("recursive", True))
    try:
        out = parent.import_xml(path, recursive)
    except Exception as e:
        # Try the ConflictResolve variant with a sensible default.
        try:
            CR = h._g("ConflictResolve")
            # Common members on this enum (verified at runtime via probes):
            # Use, Copy, Skip, Replace, Replace_All_Existing, Use_All_Existing.
            policy = (
                getattr(CR, "Copy", None)
                or getattr(CR, "Use", None)
                or getattr(CR, "Replace", None)
            )
            if policy is None:
                raise RuntimeError(
                    "import_xml(path, recursive) failed and ConflictResolve enum "
                    "has no Copy/Use/Replace member: " + str(e)
                )
            out = parent.import_xml(policy, path, recursive)
        except Exception as e2:
            raise RuntimeError(
                "project.import_xml: import failed. Simple-form err: " + str(e)
                + "; conflict-resolve fallback err: " + str(e2)
            )
    return {
        "imported": True,
        "path": path,
        "parent": h._safe_name(parent),
        "result": _safe_str(out),
    }


def _safe_str(v):
    try:
        return str(v) if v is not None else None
    except Exception:
        return repr(v)


@_registry.handler("project.mirror_export")
def op_mirror_export(args):
    """Walk the project tree and emit a filesystem mirror of every textual
    object's source. Designed for git workflows — diff/review/merge the
    actual ST code instead of the binary .project file.

    Args:
      out_dir   absolute path of the output directory (required). Created
                if it doesn't exist; existing files are overwritten.
      clean     default False. If True, the files an earlier export wrote
                and this one did not are removed afterwards, with the
                directories that leaves empty. Only files named in the
                record of that export are removed; anything else is kept.
      dryrun    default False. If True, returns the planned file list
                without writing anything.

    Returns:
      out_dir, files_written: [{path, bytes}], dirs_created: [path]
    """
    out_dir = args.get("out_dir")
    if not out_dir:
        raise RuntimeError("project.mirror_export: 'out_dir' is required")
    out_dir = os.path.abspath(out_dir)
    clean = bool(args.get("clean", False))
    dryrun = bool(args.get("dryrun", False))

    proj = h.resolve_project(args)

    cleaned = 0
    earlier = None
    if not dryrun:
        if clean and os.path.isdir(out_dir):
            if os.path.dirname(out_dir) == out_dir:
                raise RuntimeError(
                    "project.mirror_export: refusing to clean a drive root ("
                    + out_dir + "). Export into a folder of its own.")
        if os.path.isdir(out_dir):
            earlier = _manifest_files(out_dir)
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)

    dirs_created = []
    files_written = []
    state = {"root": out_dir, "seen": set(), "relocated": [], "failed": [],
             "unread": []}
    _mirror_walk(proj, out_dir, dirs_created, files_written, dryrun=dryrun,
                 state=state)
    unread = state["unread"]
    if unread and not files_written:
        # Nothing came out and part of the tree could not be read: that is
        # a failed export, not an empty project.
        raise RuntimeError(
            "project.mirror_export: the project tree could not be read (%s: %s). "
            "Nothing was exported and nothing was removed."
            % (unread[0]["object"], unread[0]["error"]))
    clean_note = None
    if clean and not dryrun:
        if unread:
            clean_note = ("Nothing was removed: part of the project could not be "
                          "read, so files of the earlier export may still be needed.")
        elif earlier is None:
            clean_note = ("Nothing was removed: this folder has no record of an "
                          "earlier export (" + MIRROR_MANIFEST + "), so its files "
                          "cannot be told from files put there by hand. This export "
                          "wrote the record; `clean` works from the next one on.")
        else:
            # A file whose replacement failed is still the last good copy
            # of that object, so it is kept like one just written.
            keep = [f["path"] for f in files_written]
            keep += [f["path"] for f in state["failed"] if f.get("path")]
            cleaned = _clean_mirror(out_dir, earlier, keep)
    if not dryrun:
        # The record `clean` works from next time: what this export wrote,
        # and what earlier exports wrote that is still on disk. Dropping
        # the second part would make those files look hand-made later.
        rels = set()
        for f in files_written:
            rels.add(os.path.relpath(f["path"], out_dir).replace("\\", "/"))
        for rel in earlier or []:
            full = _inside(out_dir, rel)
            if full is not None and os.path.isfile(full):
                rels.add(rel)
        try:
            h.atomic_write(os.path.join(out_dir, MIRROR_MANIFEST),
                           h.json_payload({"files": sorted(rels)}))
        except Exception as exc:
            state["failed"].append({"object": "(export record)",
                                    "path": os.path.join(out_dir, MIRROR_MANIFEST),
                                    "error": str(exc)[:200]})
    out = {
        "out_dir": out_dir,
        "files_written": files_written,
        "file_count": len(files_written),
        "dirs_created": dirs_created,
        "total_bytes": sum(f.get("bytes", 0) for f in files_written),
        "dryrun": dryrun,
    }
    if clean:
        out["old_files_removed"] = cleaned
        if clean_note:
            out["clean_note"] = clean_note
    if unread:
        out["incomplete"] = True
        out["unread"] = unread
        out["note"] = ("Part of the project tree could not be read, so this "
                       "export is incomplete. `unread` lists where.")
    if state["relocated"]:
        # Same-named objects under different devices or applications.
        out["relocated"] = state["relocated"]
    if state["failed"]:
        out["failed"] = state["failed"]
        out["incomplete"] = True
        if "note" not in out:
            out["note"] = ("Some objects were not exported. `failed` lists them. "
                           "Files of an earlier export for them were left as "
                           "they were.")
    return out
