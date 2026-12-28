# -*- coding: utf-8 -*-
"""
Checkpoints: remember the code of a project, see what changed since, and
put one object back.

  project.checkpoint      remember every object's text
  project.changes         what was added, removed or changed since
  project.revert_object   put one object's text back

A checkpoint holds text only. It is kept in a file beside the project's
other temporary data, so it survives a restart of CODESYS; it is not part
of the project file.
"""
import codecs
import hashlib
import json
import os
import tempfile
import time

import _codesys_helpers as h
import _registry


def _file(proj):
    path = os.path.normcase(os.path.abspath(str(proj.path)))
    folder = os.path.join(tempfile.gettempdir(), "mcptoolkit-for-codesys", "checkpoints")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    return os.path.join(folder, hashlib.md5(path.encode("utf-8")).hexdigest() + ".json")


def _read(text_obj, path, key):
    """The text of one part of an object. A read that fails is an error
    naming the object: an empty string in its place would later be written
    back over real code."""
    try:
        return h.read_text_object(text_obj).replace("\r\n", "\n")
    except Exception as exc:
        raise RuntimeError(
            "The %s of %s could not be read: %s. Nothing was changed. Try again; "
            "if it keeps failing, open the object in CODESYS to see why."
            % (key, path, exc))


def _snapshot(proj):
    """guid -> {path, declaration, implementation} for every object with text."""
    out = {}
    for path, obj in h.walk_textual(proj):
        entry = {"path": path}
        for key, attr in (("declaration", "textual_declaration"),
                          ("implementation", "textual_implementation")):
            try:
                text_obj = getattr(obj, attr, None)
            except Exception:
                text_obj = None
            if text_obj is not None:
                entry[key] = _read(text_obj, path, key)
        out[str(obj.guid).lower()] = entry
    return out


def _load(proj):
    path = _file(proj)
    if not os.path.isfile(path):
        raise RuntimeError(
            "No checkpoint has been taken for this project. project.checkpoint takes one.")
    with codecs.open(path, "r", "utf-8") as f:
        return json.load(f)


@_registry.handler("project.checkpoint")
def op_checkpoint(args):
    proj = h.resolve_project(args)
    objects = _snapshot(proj)
    data = {"taken": time.strftime("%Y-%m-%d %H:%M:%S"), "label": args.get("label") or "",
            "project": str(proj.path), "objects": objects}
    path = _file(proj)
    replaced = os.path.isfile(path)
    # Written beside the old checkpoint and swapped in when complete, so a
    # write that fails leaves the old checkpoint as it was.
    tmp = path + ".tmp"
    try:
        with codecs.open(tmp, "w", "utf-8") as f:
            json.dump(data, f)
        h.replace_file(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise
    return {"checkpoint": True, "objects": len(objects), "taken": data["taken"],
            "label": data["label"], "replaced_earlier_checkpoint": replaced}


@_registry.handler("project.changes")
def op_changes(args):
    proj = h.resolve_project(args)
    data = _load(proj)
    rows = h.compare_snapshots(data["objects"], _snapshot(proj))
    return {"since": data["taken"], "label": data.get("label") or "",
            "count": len(rows), "changes": rows}


@_registry.handler("project.revert_object")
def op_revert_object(args):
    target = args.get("target")
    if not target:
        raise RuntimeError("project.revert_object: 'target' is required.")
    proj = h.resolve_project(args)
    data = _load(proj)
    obj = h.find_object(proj, target)
    old = data["objects"].get(str(obj.guid).lower())
    if old is None:
        raise RuntimeError(
            "project.revert_object: %s did not exist when the checkpoint was "
            "taken (%s). To undo adding it, delete it with pou.delete."
            % (h.tree_path(obj), data["taken"]))
    restored = []
    for key, attr in (("declaration", "textual_declaration"),
                      ("implementation", "textual_implementation")):
        if key not in old:
            continue
        text_obj = getattr(obj, attr, None)
        if text_obj is None:
            continue
        if _read(text_obj, h.tree_path(obj), key) != old[key]:
            h.set_text_object_content(text_obj, old[key])
            restored.append(key)
    out = {"object": h.tree_path(obj), "restored": restored, "to_checkpoint": data["taken"],
           "changed": bool(restored)}
    if old["path"] != h.tree_path(obj) and old["path"].split("/")[-1] != h._safe_name(obj):
        out["note"] = ("The object was called %s at the checkpoint. Its text is "
                       "back; its name is not changed." % old["path"].split("/")[-1])
    return out
