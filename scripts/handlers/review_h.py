# -*- coding: utf-8 -*-
"""
Review: what the host needs to show what changed since the person last
accepted it, and to put one object's text back.

  review.snapshot   every object with its text, and the PLCopenXML of a
                    body that is not text
  review.put_text   write the text of one object, only if it is still what
                    the host says it is

The host keeps the baseline and decides what changed
(mcptoolkit_for_codesys/review.py). This side reads and writes. A body in
a graphical language is put back by the host through pou.write_diagram, the
checked import, not from here.
"""
import hashlib
import re

import _codesys_helpers as h
import _registry
from handlers import graph_h

# Declared kinds whose body is code. A body without text is a diagram then.
_CODE_KINDS = ("PROGRAM", "FUNCTION_BLOCK", "FUNCTION")
# CODESYS writes the time of the export into the file. It says nothing
# about the object.
_DATES = re.compile(r"\b(creationDateTime|modificationDateTime)\s*=\s*\"[^\"]*\"")


def plain_xml(xml):
    """An export without the time it was made."""
    return _DATES.sub("", xml)


def _text(obj, attr, path, word):
    """The text of one part of an object, or None when it has no such
    part. A read that fails is an error naming the object: an empty string
    in its place would later be written back over real code."""
    try:
        text_obj = getattr(obj, attr, None)
    except Exception:
        text_obj = None
    if text_obj is None:
        return None
    try:
        return h.read_text_object(text_obj).replace("\r\n", "\n")
    except Exception as exc:
        raise RuntimeError(
            "The %s of %s could not be read: %s. Nothing was changed. Try again; "
            "if it keeps failing, open the object in CODESYS to see why."
            % (word, path, h.safe_text(exc)[:300]))


def _body_xml(proj, obj):
    path = graph_h._tmp("review")
    try:
        graph_h._export(proj, obj, path)
        return graph_h._read(path)
    finally:
        graph_h._forget(path)


def _digest(row):
    """A short mark of what an object holds. It is only compared with marks
    this same code made earlier."""
    m = hashlib.md5()
    for key in ("declaration", "implementation", "xml"):
        value = row.get(key)
        if value is None:
            m.update(b"-")
            continue
        if key == "xml":
            value = plain_xml(value)
        m.update(b"+")
        m.update(h.utf8_bytes(value))
        m.update(b"\x00")
    return m.hexdigest()


def describe(proj, path, obj, parent_kind=None):
    """One object as the host keeps it: guid, path, name, parent, kind,
    declaration, implementation, and `xml` when its body is a diagram."""
    row = {"guid": str(obj.guid).lower(), "path": path, "name": h._safe_name(obj),
           "parent": path.rsplit("/", 1)[0] if "/" in path else ""}
    row["declaration"] = _text(obj, "textual_declaration", path, "declaration")
    row["implementation"] = _text(obj, "textual_implementation", path, "implementation")
    kind = h.declared_kind(row["declaration"]) if row["declaration"] is not None else None
    row["kind"] = kind or ""
    row["xml"] = None
    if row["implementation"] is None:
        if kind in _CODE_KINDS:
            # A program without text has a diagram. Not being able to read
            # it is an error: it must not look like a program without one.
            try:
                row["xml"] = _body_xml(proj, obj)
            except Exception as exc:
                raise RuntimeError(
                    "The diagram of %s could not be read: %s. Nothing was changed. "
                    "Try again." % (path, h.safe_text(exc)[:300]))
        elif kind == "METHOD" or (kind is None and row["declaration"] is None
                                  and parent_kind in _CODE_KINDS):
            # A method, action or transition drawn as a diagram.
            try:
                row["xml"] = _body_xml(proj, obj)
            except Exception as exc:
                row["body_not_read"] = h.safe_text(exc)[:300]
    row["digest"] = _digest(row)
    return row


def _walk(proj):
    unread = []
    objects = h.walk_textual(proj, unread)
    if unread:
        # A place that could not be listed is not an empty place.
        raise RuntimeError(
            "The objects under %s could not be listed: %s. Nothing was changed. Try again."
            % (unread[0]["object"], unread[0]["error"]))
    return objects


@_registry.handler("review.snapshot")
def op_snapshot(args):
    """Every object that carries text or a diagram.

    known   {guid: digest} the host already has. An object whose digest is
            the same comes back without its content, with same: true.
    only    a list of guids and paths. Only these objects are read.
    """
    known = args.get("known") or {}
    only = args.get("only")
    wanted = None
    if only is not None:
        wanted = [h.safe_text(x).lower() for x in only]
        if not wanted:
            # Which project this is, and nothing of it. The host asks this
            # before every changing tool; with no project open that is an
            # answer, not an error in the log.
            if not args.get("project_path"):
                try:
                    proj = h.resolve_project(args)
                except Exception:
                    proj = None
                if proj is None:
                    return {"project": "", "objects": [], "no_project": True}
            else:
                proj = h.resolve_project(args)
            return {"project": h.safe_text(proj.path), "objects": []}
    proj = h.resolve_project(args)
    kinds = {}
    rows = []
    for path, obj in _walk(proj):
        guid = str(obj.guid).lower()
        if wanted is not None and guid not in wanted and path.lower() not in wanted:
            # Its kind is still wanted for what is under it.
            try:
                kinds[path.lower()] = h.declared_kind(obj.textual_declaration.text)
            except Exception:
                pass
            continue
        parent = path.rsplit("/", 1)[0].lower() if "/" in path else ""
        row = describe(proj, path, obj, kinds.get(parent))
        kinds[path.lower()] = row["kind"] or None
        if known.get(guid) == row["digest"]:
            row = {"guid": guid, "path": path, "name": row["name"], "parent": row["parent"],
                   "kind": row["kind"], "digest": row["digest"], "same": True}
        rows.append(row)
    return {"project": h.safe_text(proj.path), "objects": rows}


def _find(proj, guid, path):
    if guid:
        for found_path, obj in _walk(proj):
            if str(obj.guid).lower() == guid.lower():
                return found_path, obj
    if path:
        for found_path, obj in _walk(proj):
            if found_path.lower() == path.lower():
                return found_path, obj
    return None, None


@_registry.handler("review.put_text")
def op_put_text(args):
    """Write the declaration and implementation of one object.

    guid, path   the object: by guid, and by path when the guid is gone
    expect       {declaration, implementation} as the host last saw them
    to           {declaration, implementation} to write

    Nothing is written unless every part in `expect` is still that text;
    the answer is then applied: false with the part that differs. Both
    parts are read before either is written, and a write that fails on the
    second part puts the first one back.
    """
    expect = args.get("expect") or {}
    to = args.get("to") or {}
    proj = h.resolve_project(args)
    path, obj = _find(proj, args.get("guid"), args.get("path"))
    if obj is None:
        return {"applied": False, "reason": "missing",
                "object": args.get("path") or args.get("guid")}
    todo = []
    for key, attr in (("declaration", "textual_declaration"),
                      ("implementation", "textual_implementation")):
        now = _text(obj, attr, path, key)
        want = expect.get(key)
        if want is not None:
            want = want.replace("\r\n", "\n")
        if key in expect and now != want:
            return {"applied": False, "reason": "changed", "part": key, "object": path}
        new = to.get(key)
        if new is None:
            continue
        new = new.replace("\r\n", "\n")
        if now is None:
            return {"applied": False, "reason": "no_text", "part": key, "object": path}
        if new != now:
            todo.append((key, getattr(obj, attr), now, new))
    written = []
    for key, text_obj, now, new in todo:
        try:
            h.set_text_object_content(text_obj, new)
        except Exception as exc:
            undone, stuck = [], []
            for k2, t2, now2, _new2 in todo:
                if k2 not in written:
                    continue
                try:
                    h.set_text_object_content(t2, now2)
                    undone.append(k2)
                except Exception:
                    stuck.append(k2)
            if stuck:
                state = ("The %s WAS written and could not be returned to what it was, so "
                         "the object is now part old and part new. Look at it before "
                         "building." % " and ".join(stuck))
            elif undone:
                state = ("The %s had been written and was returned to what it was, so the "
                         "object is as it was before this call." % " and ".join(undone))
            else:
                state = "Nothing was changed."
            raise RuntimeError("The %s of %s could not be written: %s. %s"
                               % (key, path, h.safe_text(exc)[:300], state))
        written.append(key)
    return {"applied": True, "object": path, "written": written,
            "guid": str(obj.guid).lower()}
