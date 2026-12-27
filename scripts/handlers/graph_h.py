# -*- coding: utf-8 -*-
"""
Programs in the graphical languages, through PLCopenXML.

  pou.write_diagram   import a ladder, function block or sequential chart
                      that the host wrote as PLCopenXML
  pou.read_diagram    the PLCopenXML of a graphical program

The host builds and reads the XML (mcptoolkit_for_codesys/plcopen.py); this
side only moves it in and out of the project.
"""
import os
import tempfile

import _codesys_helpers as h
import _registry


def _tmp(name):
    folder = os.path.join(tempfile.gettempdir(), "mcptoolkit-for-codesys", "diagrams")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    return os.path.join(folder, "%s_%d.xml" % (name, os.getpid()))


def _child(parent, name):
    for c in parent.get_children(False):
        if h._safe_name(c) == name:
            return c
    return None


def _export(proj, obj, path):
    try:
        proj.export_xml([obj], path, True)
    except TypeError:
        proj.export_xml([obj], path)


def _read(path):
    import io
    with io.open(path, "r", encoding="utf-8") as f:
        return f.read()


def _write(path, text):
    import io
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text if isinstance(text, type(u"")) else text.decode("utf-8"))


@_registry.handler("pou.write_diagram")
def op_write_diagram(args):
    name = args.get("name")
    xml = args.get("xml")
    if not name or not xml:
        raise RuntimeError("pou.write_diagram: 'name' and 'xml' are required.")
    proj = h.resolve_project(args)
    if args.get("parent"):
        parent = h.find_object(proj, args["parent"], prefer_textual=False)
    else:
        parent = h.resolve_application(proj, args.get("application"))
    old = _child(parent, name)
    if old is not None and not args.get("overwrite"):
        raise RuntimeError("%s already has an object called %s. Pass overwrite: true to "
                           "replace it." % (h.tree_path(parent), name))
    path = _tmp(name)
    backup = None
    try:
        if old is not None:
            backup = path + ".old"
            _export(proj, old, backup)
            old.remove()
        _write(path, xml)
        parent.import_xml(path, True)
        new = _child(parent, name)
        if new is None:
            if backup:
                parent.import_xml(backup, True)
            raise RuntimeError(
                "CODESYS did not accept the diagram%s. It imports nothing when it finds "
                "something in the chart it cannot place."
                % (", and the old %s is back" % name if backup else ""))
        declaration = args.get("declaration")
        if declaration:
            h.set_text_object_content(new.textual_declaration, declaration)
        return {"written": h.tree_path(new), "replaced": old is not None,
                "declaration": h.get_text_object_content(new.textual_declaration)}
    finally:
        for f in (path, backup):
            try:
                if f and os.path.exists(f):
                    os.remove(f)
            except Exception:
                pass


@_registry.handler("pou.read_diagram")
def op_read_diagram(args):
    target = args.get("target")
    if not target:
        raise RuntimeError("pou.read_diagram: 'target' is required.")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    if obj is None:
        raise RuntimeError("Object not found: %s" % target)
    path = _tmp("read")
    try:
        _export(proj, obj, path)
        xml = _read(path)
    finally:
        try:
            os.remove(path)
        except Exception:
            pass
    out = {"path": h.tree_path(obj), "name": h._safe_name(obj), "xml": xml}
    try:
        out["declaration"] = h.get_text_object_content(obj.textual_declaration)
    except Exception:
        pass
    return out
