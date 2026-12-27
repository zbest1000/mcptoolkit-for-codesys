# -*- coding: utf-8 -*-
"""
Visualizations (operator screens), through CODESYS's own scripting interface
for them.

  visu.info             element types, events, action kinds, short names
  visu.create           a visualization, optionally with its elements
  visu.list             the visualizations of the project
  visu.elements         what is on a visualization
  visu.element_properties   every property of one element
  visu.add_elements     add elements
  visu.set_properties   change elements
  visu.remove_elements  remove elements

The interface came with a later version of the CODESYS Scripting package.
CODESYS V3.5 SP22 has it; SP20 and SP19 do not, and every op then says so.
"""
import _codesys_helpers as h
import _registry

NS = "_3S.CoDeSys.ScriptDriverVisualization.VisualObject."
ACTION_KINDS = ["write_variable", "execute_st", "change_visualization",
                "open_dialog", "close_dialog", "switch_frame"]

_cache = {}


def _driver():
    """The element and event enumerations of the visualization script driver."""
    if "types" in _cache:
        return _cache
    import System
    found = None
    for asm in System.AppDomain.CurrentDomain.GetAssemblies():
        try:
            if asm.GetName().Name == "ScriptDriverVisualization.plugin":
                found = asm
                break
        except Exception:
            pass
    element_type = found.GetType(NS + "VisualElementType") if found is not None else None
    if element_type is None:
        raise RuntimeError(
            "This CODESYS has no scripting interface for visualizations. It "
            "comes with newer versions of the CODESYS Scripting package: "
            "CODESYS V3.5 SP22 has it, SP20 and SP19 do not.")
    _cache["element_type"] = element_type
    _cache["event_type"] = found.GetType(NS + "InputActionEventType")
    _cache["change_type"] = found.GetType(NS + "ChangeShownVisualizationType")
    _cache["types"] = [str(n) for n in System.Enum.GetNames(element_type)]
    _cache["version"] = str(found.GetName().Version)
    return _cache


def _enum(kind, name):
    import System
    return System.Enum.Parse(_driver()[kind], name)


def _type_name(name):
    for known in _driver()["types"]:
        if known.lower() == str(name).lower():
            return known
    raise RuntimeError("Unknown element type %r. The types are: %s."
                       % (name, ", ".join(_driver()["types"])))


def _is_visu(obj):
    try:
        return bool(obj.is_visualobject)
    except Exception:
        return False


def _all_visus(proj):
    out = []
    for obj in proj.get_children(True):
        if _is_visu(obj):
            out.append(obj)
    return out


def _find_visu(proj, name):
    if not name:
        raise RuntimeError("'visu' is required: the name of the visualization.")
    visus = _all_visus(proj)
    want = str(name).replace("\\", "/")
    hits = [v for v in visus if h._safe_name(v) == want or h.tree_path(v) == want
            or h.tree_path(v).endswith("/" + want)]
    if not hits:
        names = [h._safe_name(v) for v in visus]
        raise RuntimeError(
            "No visualization named %r. %s" % (name, (
                "The visualizations are: " + ", ".join(names) + "." if names
                else "The project has none; visu.create makes one.")))
    if len(hits) > 1:
        raise RuntimeError("%r names several visualizations: %s. Give the path."
                           % (name, ", ".join(h.tree_path(v) for v in hits)))
    return hits[0]


# ---------------------------------------------------------------------------
# Properties
# ---------------------------------------------------------------------------

def _root(el):
    return el.ReadOnlyElement.GetPropertyRootNode()


def _node(el, path):
    try:
        node = _root(el).FindChildNodeByPath(path)
    except Exception:
        node = None
    return node


def _plain(value):
    """A property value as JSON can carry it; None when it is an editor
    object with nothing to show."""
    if value is None:
        return None
    kind = value.GetType().FullName if hasattr(value, "GetType") else ""
    if kind == "System.Drawing.Color":
        if int(value.A) == 255:
            return "#%02X%02X%02X" % (int(value.R), int(value.G), int(value.B))
        return "#%02X%02X%02X%02X" % (int(value.A), int(value.R), int(value.G), int(value.B))
    if kind.endswith("ColorFontView"):
        font = value.Font
        return {"name": str(font.Name), "size": float(font.Size), "bold": bool(font.Bold),
                "italic": bool(font.Italic), "color": _plain(value.Color)}
    if isinstance(value, bool):
        return value
    if kind in ("System.Int16", "System.Int32", "System.UInt16", "System.UInt32",
                "System.Int64", "System.Byte") or isinstance(value, int):
        return int(value)
    if kind in ("System.Single", "System.Double") or isinstance(value, float):
        return float(value)
    if kind == "System.String" or isinstance(value, str):
        text = str(value)
        # An unset variable shows a hint such as "<toggle/tap variable>".
        return "" if text.startswith("<") and text.endswith(">") else text
    try:
        if isinstance(value, unicode):  # noqa: F821 - IronPython 2
            return value
    except NameError:
        pass
    return None


def _read(el, path):
    node = _node(el, path)
    if node is None:
        return None
    try:
        return _plain(node.GetValue(1))
    except Exception:
        return None


def _color(value):
    import clr
    clr.AddReference("System.Drawing")
    import System.Drawing
    a, r, g, b = h.parse_color(value)
    return System.Drawing.Color.FromArgb(a, r, g, b)


def _font(current, value):
    import clr
    clr.AddReference("System.Drawing")
    import System
    import System.Drawing
    if not isinstance(value, dict):
        raise RuntimeError("'font' is an object: {name, size, bold, italic, color}.")
    old = current.Font
    style = System.Drawing.FontStyle.Regular
    if value.get("bold", bool(old.Bold)):
        style = style | System.Drawing.FontStyle.Bold
    if value.get("italic", bool(old.Italic)):
        style = style | System.Drawing.FontStyle.Italic
    font = System.Drawing.Font(str(value.get("name", old.Name)),
                               System.Single(float(value.get("size", old.Size))), style)
    color = _color(value["color"]) if "color" in value else current.Color
    new = System.Activator.CreateInstance(current.GetType(), color, font)
    # Without these two CODESYS fails on the visualization with an internal
    # error ("stFontName") that it reports in a dialog.
    new.FontName = str(font.Name)
    new.WindowsFontName = str(font.Name)
    return new


def _coerce(el, path, value):
    """`value` as the property at `path` takes it."""
    node = _node(el, path)
    if node is None:
        raise KeyError(path)
    current = node.GetValue(1)
    kind = current.GetType().FullName if current is not None else "System.String"
    if kind == "System.Drawing.Color":
        return _color(value)
    if kind.endswith("ColorFontView"):
        return _font(current, value)
    if kind == "System.Boolean":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("true", "1", "yes")
    if kind in ("System.Int16", "System.Int32", "System.UInt16", "System.UInt32", "System.Byte"):
        if not isinstance(value, bool) and isinstance(value, int):
            return value
        low = str(value).strip().lower()
        if path.endswith("alignment") and low in h.VISU_ALIGN:
            return h.VISU_ALIGN[low]
        try:
            return int(low)
        except ValueError:
            raise RuntimeError(
                "%s takes a whole number, got %r. A choice (line style, text "
                "format) is given by its position in the editor's list, from 0."
                % (path, value))
    if kind == "System.String":
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        return str(value) if not isinstance(value, type(u"")) else value
    raise RuntimeError(
        "%s cannot be set from here: it is edited through its own dialog in "
        "CODESYS (%s)." % (path, kind.split(".")[-1]))


def _same(wanted, now):
    if hasattr(wanted, "GetType"):
        return True                     # a colour or font object: trust the set
    if isinstance(now, (int, float)) and not isinstance(now, bool):
        try:
            return float(wanted) == float(now)
        except Exception:
            return False
    return wanted == now or str(wanted) == str(now)


def _set(el, path, value):
    wanted = _coerce(el, path, value)
    try:
        el.set_property(path, wanted)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("%s: CODESYS refused %r (%s)" % (path, value, str(exc)[:160]))
    now = _read(el, path)
    if not _same(wanted, now):
        raise RuntimeError(
            "%s: CODESYS did not take %r; the property still holds %r."
            % (path, value, now))


def _short_path(el, key):
    for path in h.VISU_SHORT[key]:
        if _node(el, path) is not None:
            return path
    raise RuntimeError(
        "'%s' does not apply to a %s. visu.element_properties lists what it has."
        % (key, _kind_of(el)))


# CODESYS makes one kind of element for these and tells them apart by the
# property "Type of element". Its add_element() leaves that at the first
# variant whatever was asked for, so it is set here.
_VARIANTS = {
    "VisuFbElemSimple": ["Rectangle", "RoundedRectangle", "Ellipse"],
    "VisuFbElemPolygon": ["Polygon", "Polyline", "BezierCurve"],
}


def _kind_of(el):
    try:
        kind = str(el.ReadOnlyElement.TypeName)
    except Exception:
        return "element"
    variants = _VARIANTS.get(kind)
    if variants:
        index = _read(el, "Type of element")
        if isinstance(index, int) and 0 <= index < len(variants):
            return variants[index]
        return variants[0]
    for prefix in ("VisuFbElem", "VisuFb"):
        if kind.startswith(prefix):
            return kind[len(prefix):]
    return kind


def _set_variant(el, type_name):
    for variants in _VARIANTS.values():
        if type_name in variants and variants.index(type_name) > 0:
            _set(el, "Type of element", variants.index(type_name))


# CODESYS does not keep the transparency of a colour. An element is made
# see-through with these two properties instead: no fill, and an invisible
# line. Checked against the editor's own rendering.
_SEE_THROUGH = {"fill_color": ("Appearance.Fill attributes", 1),
                "frame_color": ("Appearance.Line style", 5)}


def _is_transparent(value):
    if isinstance(value, (list, tuple)):
        return False
    return str(value).strip().lower() == "transparent"


def _set_see_through(el, key, value):
    path, hidden = _SEE_THROUGH[key]
    if _node(el, path) is None:
        if _is_transparent(value):
            raise RuntimeError("A %s cannot have a transparent %s"
                               % (_kind_of(el), key.replace("_", " ")))
        return path
    if _is_transparent(value):
        _set(el, path, hidden)
    elif _read(el, path) == hidden:
        _set(el, path, 0)
    return path


def _walk(node, out, depth=0):
    if depth > 8:
        return
    for i in range(int(node.ChildCount)):
        child = node.GetChild(i)
        try:
            path = str(child.Path)
        except Exception:
            continue
        try:
            raw = child.GetValue(1)
        except Exception:
            raw = None
        value = _plain(raw)
        has_children = int(child.ChildCount) > 0
        if value is not None or not has_children:
            row = {"path": path, "value": value}
            if raw is not None and value is None:
                row["note"] = "edited in CODESYS, not from here"
            try:
                row["kind"] = str(child.PropertyItem.Type).lower()
            except Exception:
                pass
            out.append(row)
        if has_children and not (raw is not None and value is not None
                                 and str(raw.GetType().FullName) == "System.Drawing.Color"):
            _walk(child, out, depth + 1)


# ---------------------------------------------------------------------------
# Elements
# ---------------------------------------------------------------------------

def _elements(visu):
    return list(visu.visual_element_list)


def _find_element(visu, ref):
    els = _elements(visu)
    text = str(ref)
    if not isinstance(ref, bool) and (isinstance(ref, int) or text.isdigit()):
        for el in els:
            if int(el.id) == int(text):
                return el
    hits = [el for el in els if _read(el, "Element name") == text]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise RuntimeError("Several elements are named %r (ids %s). Use the id."
                           % (text, ", ".join(str(int(e.id)) for e in hits)))
    raise RuntimeError("No element %r on %s. visu.elements lists them."
                       % (ref, h._safe_name(visu)))


def _points(el):
    out = []
    i = 0
    while True:
        x = _read(el, "Position.Points.[%d].X" % i)
        if x is None:
            break
        out.append([x, _read(el, "Position.Points.[%d].Y" % i)])
        i += 1
    return out


def _row(el, detail):
    row = {"id": int(el.id), "type": _kind_of(el), "name": _read(el, "Element name")}
    pts = _points(el)
    if pts:
        row["points"] = pts
    else:
        for key, path in (("x", "Position.X"), ("y", "Position.Y"),
                          ("width", "Position.Width"), ("height", "Position.Height")):
            row[key] = _read(el, path)
    for key in ("text", "text_variable", "variable", "alarm_variable", "invisible_variable",
                "toggle_variable", "tap_variable", "switch_variable"):
        for path in h.VISU_SHORT[key]:
            value = _read(el, path)
            if value not in (None, ""):
                row[key] = value
                break
    if detail:
        for key in ("fill_color", "frame_color", "color", "line_width", "h_align", "font",
                    "begin", "end"):
            path = h.VISU_SHORT[key][0]
            value = _read(el, path)
            if value is not None:
                row[key] = value
        for key, (path, hidden) in _SEE_THROUGH.items():
            if key in row and _read(el, path) == hidden:
                row[key] = "transparent"
    return row


def _action(visu, spec):
    import System
    factory = visu.input_action_factory
    kind = str(spec["kind"]).lower()
    if kind == "execute_st":
        return factory.create_execute_st_code(str(spec["code"]))
    if kind == "write_variable":
        title = str(spec.get("title") or "")
        if title and not (title.startswith("'") or title.startswith('"')):
            title = "'" + title.replace("'", "$'") + "'"     # CODESYS takes an ST string
        return factory.create_write_variable(
            str(spec["variable"]), str(spec.get("input_type") or "Default"),
            str(spec.get("min", "")), str(spec.get("max", "")), title,
            bool(spec.get("password", False)), bool(spec.get("use_text_output_variable", False)))
    if kind == "change_visualization":
        go = spec.get("go")
        if go in ("previous", "next"):
            name = "PreviousShownVisualization" if go == "previous" else "NextShownVisualization"
            return factory.create_change_shown_visualization(_enum("change_type", name), "")
        if spec.get("expression"):
            return factory.create_change_shown_visualization(
                _enum("change_type", "AssignmentExpression"), str(spec["expression"]))
        return factory.create_change_shown_visualization(
            _enum("change_type", "Assignment"), str(spec["visualization"]))
    if kind == "open_dialog":
        params = System.Collections.Generic.Dictionary[System.Object, System.Object]()
        results = System.Collections.Generic.List[System.Object]()
        return factory.create_open_dialog(
            str(spec["dialog"]), params, results, bool(spec.get("modal", True)),
            bool(spec.get("centered", True)), str(spec.get("x", "")), str(spec.get("y", "")))
    if kind == "close_dialog":
        return factory.create_close_dialog(str(spec["dialog"]), str(spec.get("result", "OK")))
    if kind == "switch_frame":
        return factory.create_switch_frame_visualization_locally(
            _find_element(visu, spec["frame"]), int(spec["index"]))
    raise RuntimeError("Unknown action kind %r." % spec["kind"])


def _apply(proj, visu, el, spec):
    """Set everything `spec` asks for on `el`. Returns the property paths set."""
    done = []
    for key in spec:
        if key in h.VISU_SHORT:
            if key in _SEE_THROUGH:
                done.append(_set_see_through(el, key, spec[key]))
                if _is_transparent(spec[key]):
                    continue
            path = _short_path(el, key)
            _set(el, path, spec[key])
            done.append(path)
    for path, value in (spec.get("properties") or {}).items():
        if _node(el, path) is None:
            raise RuntimeError(
                "A %s has no property %r. visu.element_properties lists what it has."
                % (_kind_of(el), path))
        _set(el, path, value)
        done.append(path)
    points = spec.get("points")
    if points is not None:
        have = len(_points(el))
        if not have:
            raise RuntimeError("A %s has no points; it is placed with x, y, width, height."
                               % _kind_of(el))
        if len(points) != have:
            raise RuntimeError(
                "A %s made from here has %d points and the number cannot be "
                "changed by script; got %d." % (_kind_of(el), have, len(points)))
        for i, (x, y) in enumerate(points):
            _set(el, "Position.Points.[%d].X" % i, int(x))
            _set(el, "Position.Points.[%d].Y" % i, int(y))
        done.append("Position.Points")
    frames = spec.get("visualizations")
    if frames is not None:
        if _node(el, "References") is None:
            raise RuntimeError("'visualizations' applies to a Frame, not a %s." % _kind_of(el))
        for name in frames:
            _find_visu(proj, name)
        el.set_frame_references([visu.create_frame_reference(
            h._safe_name(_find_visu(proj, name))) for name in frames])
        done.append("References")
    for action in spec.get("actions") or []:
        event = h.VISU_EVENTS[str(action.get("event", "click")).lower()]
        el.add_input_action(_action(visu, action), _enum("event_type", event))
        done.append("Input configuration." + event)
    return done


def _check_specs(specs, adding):
    if not isinstance(specs, list) or not specs:
        raise RuntimeError("'elements' is required: a list of element descriptions.")
    problems = []
    for i, spec in enumerate(specs):
        for problem in h.visu_spec_problems(spec, _driver()["types"], adding):
            problems.append("element %d: %s" % (i + 1, problem))
    if problems:
        raise RuntimeError("Nothing was changed. " + "; ".join(problems[:20]))


def _add(proj, visu, specs):
    """Add the elements, or none of them."""
    added = []
    visu.begin_modify()
    try:
        try:
            for i, spec in enumerate(specs):
                el = visu.visual_element_list.add_element(
                    _enum("element_type", _type_name(spec["type"])))
                added.append(el)
                try:
                    _set_variant(el, _type_name(spec["type"]))
                    _apply(proj, visu, el, spec)
                except Exception as exc:  # noqa: BLE001
                    raise RuntimeError("element %d (%s): %s" % (i + 1, spec["type"], exc))
        except Exception:
            for el in added:
                try:
                    visu.visual_element_list.remove_id(int(el.id))
                except Exception:
                    pass
            raise
    finally:
        visu.end_modify()
    return [_row(el, False) for el in added]


# ---------------------------------------------------------------------------
# Ops
# ---------------------------------------------------------------------------

@_registry.handler("visu.info")
def op_info(args):
    d = _driver()
    return {"element_types": d["types"], "events": sorted(h.VISU_EVENTS),
            "action_kinds": ACTION_KINDS, "short_names": sorted(h.VISU_SHORT),
            "colors": sorted(h.VISU_COLORS), "script_driver_version": d["version"]}


@_registry.handler("visu.create")
def op_create(args):
    name = args.get("name")
    if not name:
        raise RuntimeError("visu.create: 'name' is required.")
    _driver()
    proj = h.resolve_project(args)
    specs = args.get("elements") or []
    if specs:
        _check_specs(specs, True)
    if args.get("parent"):
        parent = h.find_object(proj, args["parent"], prefer_textual=False)
    else:
        parent = h.resolve_application(proj, args.get("application"))
    if not hasattr(parent, "create_visualobject"):
        raise RuntimeError("visu.create: %s cannot hold a visualization." % h.tree_path(parent))
    for visu in _all_visus(proj):
        if h._safe_name(visu) == name:
            raise RuntimeError("visu.create: a visualization named %s already exists (%s)."
                               % (name, h.tree_path(visu)))
    before = set(h._safe_name(c) for c in parent.get_children(False))
    visu = parent.create_visualobject(name)
    try:
        rows = _add(proj, visu, specs) if specs else []
    except Exception:
        try:
            visu.remove()
        except Exception:
            pass
        raise
    also = sorted(n for n in set(h._safe_name(c) for c in parent.get_children(False)) - before
                  if n != name)
    out = {"created": h.tree_path(visu), "elements": rows}
    if also:
        out["codesys_also_added"] = also
    return out


@_registry.handler("visu.list")
def op_list(args):
    _driver()
    proj = h.resolve_project(args)
    return {"visualizations": [{"name": h._safe_name(v), "path": h.tree_path(v),
                                "elements": len(_elements(v))} for v in _all_visus(proj)]}


@_registry.handler("visu.elements")
def op_elements(args):
    _driver()
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    rows = [_row(el, bool(args.get("detail", False))) for el in _elements(visu)]
    return {"visu": h.tree_path(visu), "count": len(rows), "elements": rows}


@_registry.handler("visu.element_properties")
def op_element_properties(args):
    _driver()
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    el = _find_element(visu, args.get("element"))
    rows = []
    _walk(_root(el), rows)
    contains = (args.get("contains") or "").lower()
    if contains:
        rows = [r for r in rows if contains in r["path"].lower()]
    return {"visu": h.tree_path(visu), "id": int(el.id), "type": _kind_of(el),
            "count": len(rows), "properties": rows}


@_registry.handler("visu.add_elements")
def op_add_elements(args):
    _driver()
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    specs = args.get("elements")
    _check_specs(specs, True)
    rows = _add(proj, visu, specs)
    return {"visu": h.tree_path(visu), "added": rows, "count_now": len(_elements(visu))}


@_registry.handler("visu.set_properties")
def op_set_properties(args):
    _driver()
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    specs = args.get("elements")
    _check_specs(specs, False)
    targets = [_find_element(visu, spec["element"]) for spec in specs]
    changed = []
    visu.begin_modify()
    try:
        for el, spec in zip(targets, specs):
            try:
                done = _apply(proj, visu, el, spec)
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(
                    "element %s: %s. Changes made before this one in the same "
                    "call were kept: %s." % (spec["element"], exc,
                                             ", ".join(str(c["id"]) for c in changed) or "none"))
            changed.append({"id": int(el.id), "set": done})
    finally:
        visu.end_modify()
    return {"visu": h.tree_path(visu), "changed": changed}


@_registry.handler("visu.remove_elements")
def op_remove_elements(args):
    _driver()
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    if args.get("all"):
        targets = _elements(visu)
    else:
        refs = args.get("elements")
        if not isinstance(refs, list) or not refs:
            raise RuntimeError("visu.remove_elements: give 'elements' (ids or names) or all: true.")
        targets = [_find_element(visu, ref) for ref in refs]
    ids = [int(el.id) for el in targets]
    visu.begin_modify()
    try:
        for ident in ids:
            visu.visual_element_list.remove_id(ident)
    finally:
        visu.end_modify()
    return {"visu": h.tree_path(visu), "removed": ids, "count_now": len(_elements(visu))}


@_registry.handler("visu.screenshot")
def op_screenshot(args):
    """The visualization as the CODESYS editor draws it, as a PNG."""
    path = args.get("path")
    if not path or not str(path).lower().endswith(".png"):
        raise RuntimeError("visu.screenshot: 'path' is required and must end in .png.")
    _driver()
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    import clr
    clr.AddReference("System.Drawing")
    clr.AddReference("System.Windows.Forms")
    import System
    import System.Drawing
    import System.Windows.Forms
    from handlers import internal_h
    no_window = ("visu.screenshot: the picture is taken from the editor in the CODESYS "
                 "window, and this CODESYS runs without one. Start the server with the "
                 "window shown, or use visu.preview.")
    try:
        frame = internal_h._system_instance("Engine").Frame
    except Exception:
        frame = None
    if frame is None:
        raise RuntimeError(no_window)
    stub = internal_h._system_instance("ObjectMgr").GetMetaObjectStub(
        internal_h._project_handle(), visu.guid)
    view = frame.OpenEditorView(stub, System.Guid.Empty, None)
    if view is None or not isinstance(view, System.Windows.Forms.Control):
        raise RuntimeError(no_window)
    try:
        h.system_obj().delay(int(args.get("wait_ms") or 1500))

        def find(control):
            if control.GetType().FullName.endswith("VisualEditor.VisualEditor"):
                return control
            for child in control.Controls:
                hit = find(child)
                if hit is not None:
                    return hit
            return None

        surface = find(view)
        if surface is None or surface.Width < 2 or surface.Height < 2:
            raise RuntimeError(no_window)
        right = bottom = 0
        for el in _elements(visu):
            pts = _points(el)
            if pts:
                right = max([right] + [int(p[0] or 0) for p in pts])
                bottom = max([bottom] + [int(p[1] or 0) for p in pts])
            else:
                right = max(right, int(_read(el, "Position.X") or 0)
                            + int(_read(el, "Position.Width") or 0))
                bottom = max(bottom, int(_read(el, "Position.Y") or 0)
                             + int(_read(el, "Position.Height") or 0))
        width = max(1, min(surface.Width, right + 1))
        height = max(1, min(surface.Height, bottom + 1))
        full = System.Drawing.Bitmap(surface.Width, surface.Height)
        try:
            surface.DrawToBitmap(full, System.Drawing.Rectangle(0, 0, surface.Width, surface.Height))
            cut = full.Clone(System.Drawing.Rectangle(0, 0, width, height), full.PixelFormat)
            try:
                folder = System.IO.Path.GetDirectoryName(str(path))
                if folder and not System.IO.Directory.Exists(folder):
                    System.IO.Directory.CreateDirectory(folder)
                cut.Save(str(path), System.Drawing.Imaging.ImageFormat.Png)
            finally:
                cut.Dispose()
        finally:
            full.Dispose()
    finally:
        try:
            frame.CloseView(view)
        except Exception:
            pass
    out = {"visu": h.tree_path(visu), "written": str(path), "width": width, "height": height}
    if right + 1 > surface.Width or bottom + 1 > surface.Height:
        out["cut_off"] = True
        out["note"] = ("The visualization is %dx%d and the editor shows %dx%d of it at "
                       "this window size; the rest is not in the picture."
                       % (right, bottom, surface.Width, surface.Height))
    return out
