# -*- coding: utf-8 -*-
"""
Symbol Configuration handlers.

SP22 scripting exposes a single entry point for symbol config:

    app.create_symbol_config(export_comments_to_xml, support_opc_ua, layout_guid)

The created object is a plain tree node (type 21d4fe94-...) with no per-symbol
scripting API. WHICH symbols get exported is driven by the
`{attribute 'symbol' := 'read'|'write'|'readwrite'|'none'}` pragma on the
variable declaration (write it via pou.set_text); the configuration picks those
up at build time. So we expose create + list — symbol selection is a
code-attribute concern, not a scripted per-symbol one.

Ops:
  symbol.create_config   add a Symbol Configuration under the application
  symbol.list            list symbol configurations in the project
"""
import _registry
import _codesys_helpers as h

_APP_TYPE_GUID = "639b491f-5557-464c-af91-1471bac9f549"
_SYMBOL_CONFIG_TYPE_GUID = "21d4fe94-4123-4e23-9091-ead220afbd1f"


def _guid(obj):
    try:
        return str(getattr(obj, "guid", ""))
    except Exception:
        return ""


def _find_app(args):
    proj = h.resolve_project(args)
    apps = []

    def visit(o):
        try:
            children = list(o.get_children(False))
        except Exception:
            children = []
        for ch in children:
            if str(getattr(ch, "type", "")).lower() == _APP_TYPE_GUID:
                apps.append(ch)
            visit(ch)

    visit(proj)
    name = args.get("application")
    if name:
        for a in apps:
            if h._safe_name(a) == name:
                return a
        raise RuntimeError("Application not found: " + name)
    if not apps:
        raise RuntimeError("No Application object found in project tree.")
    if len(apps) > 1:
        names = [h._safe_name(a) for a in apps]
        raise RuntimeError(
            "Multiple applications (" + ", ".join(names) + "); pass 'application'."
        )
    return apps[0]


def _find_symbol_configs(app):
    out = []
    try:
        for ch in app.get_children(False):
            if str(getattr(ch, "type", "")).lower() == _SYMBOL_CONFIG_TYPE_GUID:
                out.append(ch)
    except Exception:
        pass
    return out


@_registry.handler("symbol.list")
def op_list(args):
    app = _find_app(args)
    cfgs = _find_symbol_configs(app)
    return {
        "application": h._safe_name(app),
        "count": len(cfgs),
        "symbol_configs": [
            {"name": h._safe_name(c), "guid": _guid(c)} for c in cfgs
        ],
    }


@_registry.handler("symbol.create_config")
def op_create_config(args):
    from System import Guid
    app = _find_app(args)
    existing = _find_symbol_configs(app)
    if existing and not args.get("force"):
        c = existing[0]
        return {
            "created": False,
            "existed": True,
            "name": h._safe_name(c),
            "guid": _guid(c),
            "note": ("a symbol configuration already exists; pass force=true "
                     "to add another"),
        }
    export_comments = bool(args.get("export_comments", True))
    support_opc_ua = bool(args.get("support_opc_ua", True))
    sc = app.create_symbol_config(export_comments, support_opc_ua, Guid.Empty)
    return {
        "created": True,
        "name": h._safe_name(sc),
        "guid": _guid(sc),
        "export_comments": export_comments,
        "support_opc_ua": support_opc_ua,
        "hint": ("Mark variables for export with the declaration pragma "
                 "{attribute 'symbol' := 'readwrite'} (or 'read'/'write'/'none'), "
                 "set via pou.set_text; the config collects them at build."),
    }


def _textual_objects(root):
    """Every object under `root` that has a textual declaration."""
    out = []

    def visit(o, path):
        try:
            children = list(o.get_children(False))
        except Exception:
            children = []
        for ch in children:
            name = h._safe_name(ch)
            here = path + "/" + name if path else name
            try:
                decl = getattr(ch, "textual_declaration", None)
            except Exception:
                decl = None
            if decl is not None:
                out.append((here, ch, decl))
            visit(ch, here)

    visit(root, "")
    return out


@_registry.handler("symbol.exported")
def op_exported(args):
    """Which variables the declarations mark for symbol export.

    Reads the `{attribute 'symbol' := ...}` pragmas. This is what the symbol
    configuration collects at the next build; it is not read back from the
    configuration object, which the script API does not open up.
    """
    proj = h.resolve_project(args)
    target = args.get("target")
    if target:
        obj = h.find_object(proj, target)
        decl = getattr(obj, "textual_declaration", None)
        if decl is None:
            raise RuntimeError("'%s' has no textual declaration" % h._safe_name(obj))
        objects = [(h._safe_name(obj), obj, decl)]
    else:
        objects = _textual_objects(proj)
    rows = []
    total = 0
    for path, obj, decl in objects:
        found = h.symbol_pragmas(h.get_text_object_content(decl))
        if found["object"] is None and not found["variables"]:
            continue
        total += len(found["variables"])
        rows.append({
            "object": h._safe_name(obj), "path": path,
            "whole_object": found["object"], "variables": found["variables"],
        })
    cfg_count = None
    try:
        cfg_count = len(_find_symbol_configs(_find_app(args)))
    except Exception:
        pass
    out = {"objects": rows, "object_count": len(rows), "variable_count": total}
    if cfg_count is not None:
        out["symbol_configs"] = cfg_count
        if cfg_count == 0 and rows:
            out["note"] = ("Nothing is exported yet: the application has no "
                           "symbol configuration. Add one with symbol.create_config.")
    return out


@_registry.handler("symbol.set")
def op_set(args):
    """Set, change or clear the symbol access of a variable or a whole object."""
    target = args.get("target")
    if not target:
        raise RuntimeError("symbol.set: 'target' is required")
    access = args.get("access", "readwrite")
    if access is not None and str(access).strip().lower() in ("remove", "clear", ""):
        access = None
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    decl = getattr(obj, "textual_declaration", None)
    if decl is None:
        raise RuntimeError("'%s' has no textual declaration" % h._safe_name(obj))
    names = args.get("names")
    if not names:
        names = [args.get("name")] if args.get("name") else [None]
    text = h.get_text_object_content(decl) or ""
    results = []
    any_change = False
    for n in names:
        text, previous, changed = h.set_symbol_pragma(text, n, access)
        any_change = any_change or changed
        results.append({
            "variable": n if n is not None else "(whole object)",
            "before": previous, "after": access, "changed": changed,
        })
    if any_change:
        h.set_text_object_content(decl, text)
    return {"object": h._safe_name(obj), "changed": any_change, "symbols": results}
