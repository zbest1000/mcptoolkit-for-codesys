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
  visu.screenshot       the picture CODESYS draws of it, as a PNG
  visu.page             size, usage, background and interface of the page
  visu.set_page         change them

The interface came with a later version of the CODESYS Scripting package.
CODESYS V3.5 SP22 has it; SP20 and SP19 do not, and every op then says so.

Some of what is here goes past that interface, to the objects behind the
CODESYS editor: the picture without the window, the page settings, the
corner radius, access rights, and the element types the scripting
enumeration leaves out (alarm table, trend, meter and others). CODESYS
does not document those for scripting. Each was run on CODESYS V3.5 SP22
Patch 1, and a version that lacks one answers that it is not available.

Method credits: painting a visualization object straight to a bitmap, the
page size and background members, the radius members and the access right
objects were worked out by johannesPettersson80/codesys-mcp-toolkit (MIT
licence). The code here is our own. Making toolbox elements without the
editor window, polygons with any number of points, and frame parameters by
their property path are ours.
"""
import _codesys_helpers as h
import _registry

NS = "_3S.CoDeSys.ScriptDriverVisualization.VisualObject."
ACTION_KINDS = ["write_variable", "execute_st", "change_visualization",
                "open_dialog", "close_dialog", "switch_frame", "user_management"]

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
    _cache["enum_types"] = [str(n) for n in System.Enum.GetNames(element_type)]
    _cache["assembly"] = found
    _cache["toolbox"] = _toolbox()
    extra = [name for name, iec in h.VISU_EXTRA_TYPES
             if _cache["toolbox"] is not None and iec in _cache["toolbox"]["known"]
             and name not in _cache["enum_types"]]
    _cache["extra_types"] = extra
    _cache["types"] = _cache["enum_types"] + extra
    _cache["version"] = str(found.GetName().Version)
    return _cache


def _flags():
    import System
    BF = System.Reflection.BindingFlags
    return BF.Public | BF.NonPublic | BF.Instance | BF.Static


def _toolbox():
    """What makes the elements of the editor's toolbox: {manager, context,
    known type names}, or None where this CODESYS does not have it."""
    try:
        from handlers import internal_h
        manager_type = internal_h._find_type("_3S.CoDeSys.VisualEditor.VisualObjectManager")
        context_type = internal_h._find_type(
            "_3S.CoDeSys.VisualEditor.VisuElementMultiplier.MultiplierEditorContext")
        if manager_type is None or context_type is None:
            return None
        manager = manager_type.GetProperty("Singleton", _flags()).GetValue(None, None)
        known = set()
        for ident in manager_type.GetProperty("AllAvailableElements", _flags()).GetValue(manager, None):
            known.add(str(ident.TypeName))
        return {"manager": manager, "context": context_type, "known": known}
    except Exception:
        return None


_EXTRA = dict(h.VISU_EXTRA_TYPES)
_EXTRA_BY_IEC = dict((iec, name) for name, iec in h.VISU_EXTRA_TYPES)


def _enum(kind, name):
    import System
    return System.Enum.Parse(_driver()[kind], name)


def _type_name(name):
    for known in _driver()["types"]:
        if known.lower() == str(name).lower():
            return known
    for extra in _EXTRA:
        if extra.lower() == str(name).lower():
            raise RuntimeError(
                "This CODESYS cannot make a %s from a script: it lacks the part of "
                "the visualization editor that makes the toolbox elements. The "
                "types it can make are: %s." % (extra, ", ".join(_driver()["types"])))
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
    if kind in _EXTRA_BY_IEC:
        return _EXTRA_BY_IEC[kind]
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
        # Where a text stands in its box, when that is not the middle: the
        # design check measures the text there. The middle is left out, so
        # the row of an element that was never moved stays as it was.
        v_align = _read(el, h.VISU_SHORT["v_align"][0])
        if v_align in (0, 2):
            row["v_align"] = v_align
        # What the design check needs to tell an alarm from a state: the
        # second set of colours and the variables that disable or turn.
        for key in ("alarm_fill_color", "alarm_frame_color", "disable_variable",
                    "rotation_variable", "move_x_variable", "move_y_variable"):
            value = _read(el, h.VISU_SHORT[key][0])
            if value not in (None, ""):
                row[key] = value
        radius = _radius(el)
        if radius is not None:
            row["radius"] = radius
        wrap = _read(el, _WRAP_PATH)
        if wrap in (1, 2):
            row["wrap"] = h.VISU_WRAP_NAMES[wrap]
        access = _access(el)
        if access:
            row["access"] = access
        image = _read(el, h.VISU_SHORT["image"][0])
        if image not in (None, ""):
            row["image"] = image
        actions = _action_kinds(el)
        if actions:
            row["actions"] = actions
    return row


_EVENT_NAMES = dict((v, k) for k, v in h.VISU_EVENTS.items())
_ACTION_NAMES = {"execute st-code": "execute_st", "open dialog": "open_dialog",
                 "close dialog": "close_dialog", "write variable": "write_variable",
                 "change shown visualization": "change_visualization",
                 "switch frame visualization": "switch_frame",
                 "user management": "user_management"}


def _action_kinds(el):
    """The input actions of an element as [[event, kind], ...]. CODESYS
    shows which actions an event has and not what they do: the code, the
    dialog and its parameters are not readable by a script."""
    out = []
    try:
        node = _node(el, "Input configuration")
        if node is None:
            return out
        for i in range(int(node.ChildCount)):
            event = node.GetChild(i)
            name = str(event.Path).split(".")[-1]
            if name not in _EVENT_NAMES:
                continue
            for j in range(int(event.ChildCount)):
                kind = str(event.GetChild(j).Path).split(".")[-1]
                out.append([_EVENT_NAMES[name],
                            _ACTION_NAMES.get(kind.lower(), kind.lower().replace(" ", "_"))])
    except Exception:
        return out
    return out


# ---------------------------------------------------------------------------
# What the property list does not reach
# ---------------------------------------------------------------------------
_WRAP_PATH = "Text properties.Text format"
_RADIUS_KIND = "m_Radius.m_RadiusSelectedValue"
_RADIUS_SIZE = "m_Radius.m_iRadius"
_RADIUS_OWN = "VISU_ST_EXPLICIT"


def _member(el, name):
    try:
        member = el.ReadOnlyElement.GetVisualElemMember(name)
    except Exception:
        return None
    return member


def _radius(el):
    """The corner radius an element was given, None when it takes the one
    of the visualization style or has no corners to round."""
    kind = _member(el, _RADIUS_KIND)
    size = _member(el, _RADIUS_SIZE)
    if kind is None or size is None:
        return None
    try:
        if str(kind.Value) != _RADIUS_OWN:
            return None
        return int(size.Value)
    except Exception:
        return None


def _set_radius(el, radius):
    # The editor has no property for the radius. It is two members of the
    # element; without the first the style's rounding is drawn. Method:
    # johannesPettersson80/codesys-mcp-toolkit (MIT).
    if _kind_of(el) != "RoundedRectangle":
        raise RuntimeError("'radius' applies to a RoundedRectangle, not a %s." % _kind_of(el))
    radius = int(radius)
    try:
        ro = el.ReadOnlyElement
        ro.GetVisualElemMember(_RADIUS_KIND, True, _RADIUS_OWN).Value = _RADIUS_OWN
        ro.GetVisualElemMember(_RADIUS_SIZE, True, radius).Value = radius
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("radius: this CODESYS does not take a corner radius from a "
                           "script (%s)." % str(exc)[:160])
    if _radius(el) != radius:
        raise RuntimeError("radius: CODESYS did not take %d; the element still has %r."
                           % (radius, _radius(el)))


def _set_wrap(el, value):
    if _node(el, _WRAP_PATH) is None:
        raise RuntimeError("'wrap' does not apply to a %s: it has no text format."
                           % _kind_of(el))
    _set(el, _WRAP_PATH, h.visu_wrap_index(value))


def _manager_of(visu):
    """The Visualization Manager above a visualization, or None."""
    from handlers import hmi_h
    node = visu
    for _ in range(12):
        try:
            node = node.parent
        except Exception:
            node = None
        if node is None:
            return None
        found = hmi_h._kids(node, hmi_h.T_MANAGER)
        if found:
            return found[0]
    return None


def _group_ids(visu):
    """User group name -> id, with CODESYS's own group for nobody logged in."""
    from handlers import hmi_h
    groups = {h.VISU_NO_USER_GROUP: 0}
    manager = _manager_of(visu)
    if manager is not None:
        for group in hmi_h.user_groups(manager):
            groups[group["name"]] = group["id"]
    return groups


def _access(el):
    out = {}
    try:
        rights = el.ReadOnlyElement.UserManagementAccessRights
    except Exception:
        rights = None
    for right in rights or []:
        try:
            out[str(right.GroupName)] = h.VISU_ACCESS_NAMES[str(right.AccessRight)]
        except Exception:
            continue
    return out


def _set_access(visu, el, wanted):
    # Access rights are a list of (group, id, right) on the element.
    # Method: johannesPettersson80/codesys-mcp-toolkit (MIT).
    import System
    from handlers import internal_h
    groups = _group_ids(visu)
    for name in sorted(wanted):
        if name not in groups:
            raise RuntimeError(
                "access: there is no user group %r. The groups are: %s. "
                "visu.set_settings with user_groups adds one."
                % (name, ", ".join(sorted(groups))))
    info = internal_h._find_type("_3S.CoDeSys.VisualElem.VisuAccessRightInfo")
    kinds = internal_h._find_type("_3S.CoDeSys.VisualElem.VisuAccessRightType")
    if info is None or kinds is None:
        raise RuntimeError("access: this CODESYS has no access rights for elements "
                           "that a script can set.")
    full = dict((name, "operable") for name in groups)
    for name in wanted:
        full[name] = str(wanted[name]).lower()
    rights = System.Collections.ArrayList()
    for name in sorted(full, key=lambda n: groups[n]):
        rights.Add(System.Activator.CreateInstance(info, System.Array[System.Object]([
            name, System.Int32(groups[name]),
            System.Enum.Parse(kinds, h.VISU_ACCESS[full[name]])])))
    try:
        el.ReadOnlyElement.UserManagementAccessRights = rights
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("access: CODESYS refused the access rights (%s)." % str(exc)[:160])
    now = _access(el)
    if now != full:
        raise RuntimeError("access: CODESYS did not keep the access rights; the "
                           "element has %r." % (now,))


def _unused_name(visu):
    taken = set(str(_read(el, "Element name")) for el in _elements(visu))
    i = len(taken) + 1
    while "GenElemInst_%d" % i in taken:
        i += 1
    return "GenElemInst_%d" % i


def _holder(visu):
    """The element list as the scripting interface holds it while it is
    being changed, and the two calls that put a finished element in."""
    import System
    vl = visu.visual_element_list
    kind = vl.GetType()
    base = kind.GetField("_base", _flags()).GetValue(vl)
    holder = base.GetType().GetField("_modifiable", _flags()).GetValue(base)
    add = kind.GetMethod("AddElement", _flags())
    wrap = kind.GetMethod("Wrap", _flags())
    if holder is None or add is None or wrap is None:
        raise RuntimeError("this CODESYS does not let a script put a finished "
                           "element into a visualization")

    def put(element):
        add.Invoke(vl, System.Array[System.Object]([holder, element]))
        return wrap.Invoke(vl, System.Array[System.Object]([element]))
    return put


def _new_from_toolbox(visu, type_name):
    """An element the scripting enumeration does not list, made the way the
    editor's toolbox makes it. Needs no window."""
    import System
    from handlers import internal_h
    box = _driver()["toolbox"]
    iec = _EXTRA[type_name]
    # CODESYS stops with an assertion window when it gets no context here.
    context = System.Activator.CreateInstance(
        box["context"], _flags() & ~System.Reflection.BindingFlags.Static, None,
        System.Array[System.Object]([System.Int32(internal_h._project_handle()), visu.guid]),
        None)
    if context is None:
        raise RuntimeError("CODESYS gave no editor context for a %s" % type_name)
    put = _holder(visu)
    element = box["manager"].CreateElementByTypeName(
        iec, None, _unused_name(visu), -1, context, True, None, None)
    if element is None:
        raise RuntimeError("CODESYS made no %s" % type_name)
    return put(element)


def _new_polygon(visu, type_name, points):
    """A Polygon, Polyline or BezierCurve with the points it is to have.
    add_element() always makes one with 5."""
    import clr
    clr.AddReference("System.Drawing")
    import System
    import System.Drawing
    if type_name == "BezierCurve" and (len(points) < 4 or (len(points) - 1) % 3):
        raise RuntimeError(
            "A BezierCurve has 4, 7, 10, ... points (each further curve adds 3); got %d."
            % len(points))
    if type_name == "Polygon" and len(points) < 3:
        raise RuntimeError("A Polygon has at least 3 points; got %d." % len(points))
    environment = _driver()["assembly"].GetType(
        "_3S.CoDeSys.ScriptDriverVisualization.APEnvironment")
    make = environment.GetMethod("CreateVisualElemCreatorFactory", _flags()) \
        if environment is not None else None
    if make is None:
        raise RuntimeError(
            "this CODESYS makes a %s with 5 points and a script cannot change "
            "the number; got %d" % (type_name, len(points)))
    creator = make.Invoke(None, None).CreateInstance("VisuFbElemPolygon")
    kind = creator.GetType().GetProperty("Type").PropertyType
    creator.Type = System.Enum.Parse(kind, {"Polygon": "VISU_PT_POLYGON",
                                            "Polyline": "VISU_PT_POLYLINE",
                                            "BezierCurve": "VISU_PT_POLYBEZIERS"}[type_name])
    creator.Position = System.Array[System.Drawing.Point](
        [System.Drawing.Point(int(x), int(y)) for x, y in points])
    put = _holder(visu)
    return put(creator.CreateVisualElement(_unused_name(visu)))


def _new(visu, spec):
    """The new element `spec` asks for, with nothing set on it yet."""
    name = _type_name(spec["type"])
    points = spec.get("points")
    if name in _driver()["extra_types"]:
        return _new_from_toolbox(visu, name)
    if name in h.VISU_POLYGONS and points is not None and len(points) != 5:
        return _new_polygon(visu, name, points)
    if name == "Line" and points is not None and len(points) != 2:
        raise RuntimeError("A Line has 2 points; got %d. A Polyline takes more." % len(points))
    el = visu.visual_element_list.add_element(_enum("element_type", name))
    _set_variant(el, name)
    return el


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
        for name in sorted(spec.get("parameters") or {}):
            params[str(name)] = str(spec["parameters"][name])
        results = System.Collections.Generic.List[System.Object]()
        return factory.create_open_dialog(
            str(spec["dialog"]), params, results, bool(spec.get("modal", True)),
            bool(spec.get("centered", True)), str(spec.get("x", "")), str(spec.get("y", "")))
    if kind == "close_dialog":
        return factory.create_close_dialog(str(spec["dialog"]), str(spec.get("result", "OK")))
    if kind == "switch_frame":
        return factory.create_switch_frame_visualization_locally(
            _find_element(visu, spec["frame"]), int(spec["index"]))
    if kind == "user_management":
        # The login dialog of the visualization user management. Method:
        # johannesPettersson80/codesys-mcp-toolkit (MIT).
        from handlers import internal_h
        maker = internal_h._find_type("_3S.CoDeSys.VisualElem.VisuUserMgmtInputActionFactory")
        if maker is None:
            raise RuntimeError("This CODESYS has no user management action a script can add.")
        action = System.Activator.CreateInstance(maker).CreateInputAction()
        dialog = h.VISU_USER_DIALOGS[str(spec.get("dialog") or "login").lower()]
        which = action.GetType().GetProperty("Type", _flags())
        if which is None or not which.CanWrite:
            if dialog != "Login":
                raise RuntimeError("This CODESYS adds only the login dialog from a script.")
            return action
        which.SetValue(action, System.Enum.Parse(which.PropertyType, dialog), None)
        if str(which.GetValue(action, None)) != dialog:
            raise RuntimeError("CODESYS did not take the user management dialog %r."
                               % spec.get("dialog"))
        return action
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
                "This %s has %d points and the number of an existing element cannot "
                "be changed by script; got %d. Remove it and add a new one with "
                "the points it is to have." % (_kind_of(el), have, len(points)))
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
    params = spec.get("parameters")
    if params is not None:
        if _node(el, "References") is None:
            raise RuntimeError("'parameters' applies to a Frame, not a %s." % _kind_of(el))
        for shown in sorted(params):
            for param in sorted(params[shown]):
                path = "References.%s.%s" % (shown, param)
                if _node(el, path) is None:
                    have = []
                    _walk(_node(el, "References"), have)
                    raise RuntimeError(
                        "The Frame has no parameter %s of %s. It has: %s. A parameter "
                        "is a variable of the interface of a visualization the Frame "
                        "shows (visu.page reads the interface)."
                        % (param, shown, ", ".join(
                            r["path"][len("References."):] for r in have
                            if r["path"].count(".") == 2) or "none"))
                _set(el, path, params[shown][param])
                done.append(path)
    if "radius" in spec:
        _set_radius(el, spec["radius"])
        done.append("radius")
    if "wrap" in spec:
        _set_wrap(el, spec["wrap"])
        done.append(_WRAP_PATH)
    if "access" in spec:
        _set_access(visu, el, spec["access"])
        done.append("access")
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


def _name_clashes(visu, specs, own_ids):
    """CODESYS compiles a visualization only when its element names differ."""
    taken = {}
    for el in _elements(visu):
        if int(el.id) not in own_ids:
            taken[str(_read(el, "Element name"))] = "element %d" % int(el.id)
    problems = []
    for i, spec in enumerate(specs):
        name = spec.get("name")
        if name in (None, ""):
            continue
        if str(name) in taken:
            problems.append("element %d: the name %r is already used by %s; CODESYS "
                            "does not compile two elements with one name"
                            % (i + 1, name, taken[str(name)]))
        else:
            taken[str(name)] = "element %d of this call" % (i + 1)
    if problems:
        raise RuntimeError("Nothing was changed. " + "; ".join(problems[:20]))


def _add(proj, visu, specs):
    """Add the elements, or none of them."""
    _name_clashes(visu, specs, ())
    added = []
    visu.begin_modify()
    try:
        try:
            for i, spec in enumerate(specs):
                try:
                    el = _new(visu, spec)
                except Exception as exc:  # noqa: BLE001
                    raise RuntimeError("element %d (%s): %s" % (i + 1, spec["type"], exc))
                added.append(el)
                try:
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
    out = {"element_types": d["types"], "events": sorted(h.VISU_EVENTS),
           "action_kinds": ACTION_KINDS, "short_names": sorted(h.VISU_SHORT),
           "colors": sorted(h.VISU_COLORS), "script_driver_version": d["version"],
           "other_keys": ["radius", "wrap", "access", "parameters", "points",
                          "visualizations", "actions", "properties"],
           "page_usages": sorted(h.VISU_USAGE)}
    missing = [name for name, _ in h.VISU_EXTRA_TYPES if name not in d["types"]]
    if missing:
        out["not_available_here"] = missing
        out["note"] = ("This CODESYS lacks the part of the visualization editor that "
                       "makes these element types from a script.")
    return out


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
    # The names as they are after the call: two elements may swap theirs.
    _name_clashes(visu, specs, [int(el.id) for el, spec in zip(targets, specs)
                                if spec.get("name") not in (None, "")])
    changed = []
    visu.begin_modify()
    try:
        for el, spec in zip(targets, specs):
            try:
                # Fetched again: the members behind radius and access are
                # only writable on the element as it is inside the bracket.
                el = _find_element(visu, int(el.id))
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


def _editor_shot(visu, path, wait_ms):
    """The visualization as the CODESYS editor shows it, as a PNG. The way
    for a CODESYS whose visualization object cannot paint itself: it needs
    the window, and shows only what fits into the editor."""
    import clr
    clr.AddReference("System.Drawing")
    clr.AddReference("System.Windows.Forms")
    import System
    import System.Drawing
    import System.Windows.Forms
    from handlers import internal_h
    no_window = ("visu.screenshot: this CODESYS cannot draw a visualization without "
                 "its editor, the picture is taken from the editor in the CODESYS "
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
        h.system_obj().delay(int(wait_ms or 1500))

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
    out = {"visu": h.tree_path(visu), "written": str(path), "width": width, "height": height,
           "drawn_by": "editor"}
    if right + 1 > surface.Width or bottom + 1 > surface.Height:
        out["cut_off"] = True
        out["note"] = ("The visualization is %dx%d and the editor shows %dx%d of it at "
                       "this window size; the rest is not in the picture."
                       % (right, bottom, surface.Width, surface.Height))
    return out


# ---------------------------------------------------------------------------
# The page: its size, what it is used as, its background, its interface
# ---------------------------------------------------------------------------

class _NoPaint(Exception):
    """This CODESYS has no visualization object that paints itself."""


def _object_manager():
    from handlers import internal_h
    return internal_h._system_instance("ObjectMgr"), internal_h._project_handle()


def _page_property(meta):
    for prop in meta.Properties:
        if prop.GetType().Name == "VisualProperty":
            return prop
    return None


def _page_state(meta):
    """What visu.page reports, from the object behind the editor."""
    obj = meta.Object
    prop = _page_property(meta)
    if prop is None:
        raise RuntimeError("this CODESYS keeps no page settings a script can reach")
    size = obj.Size
    mode = str(prop.VisuSizeMode)
    out = {"width": int(size.Width), "height": int(size.Height),
           "size": {"Specified": "fixed", "AutoDetect": "auto"}.get(mode, mode),
           "usage": h.VISU_USAGE_NAMES.get(str(prop.UsageType), str(prop.UsageType)),
           "background": None}
    background = obj.VisualElemList.Background
    if bool(background.UseBackgroundColor):
        out["background"] = "#%06X" % (int(background.BackgroundColor) & 0xFFFFFF)
    try:
        if bool(background.UseBackgroundBitmap):
            out["background_image"] = str(background.BackgroundBitmapId)
    except Exception:
        pass
    try:
        out["interface"] = h.safe_text(obj.Interface.Text)
    except Exception:
        out["interface"] = None
    return out


def _page_apply(meta, args):
    """Set what `args` asks for on a page that is open for change."""
    import clr
    clr.AddReference("System.Drawing")
    import System
    import System.Drawing
    obj = meta.Object
    prop = _page_property(meta)
    if prop is None:
        raise RuntimeError("this CODESYS keeps no page settings a script can reach")
    if args.get("width") is not None:
        prop.Size = System.Drawing.Size(int(args["width"]), int(args["height"]))
        prop.VisuSizeMode = System.Enum.Parse(prop.VisuSizeMode.GetType(), "Specified")
    elif args.get("size") is not None:
        prop.VisuSizeMode = System.Enum.Parse(prop.VisuSizeMode.GetType(), "AutoDetect")
    if args.get("usage") is not None:
        prop.UsageType = System.Enum.Parse(prop.UsageType.GetType(),
                                           h.VISU_USAGE[str(args["usage"]).lower()])
    if args.get("background") is not None:
        background = obj.VisualElemList.Background
        if str(args["background"]).lower() == "none":
            background.UseBackgroundColor = False
        else:
            a, r, g, b = h.parse_color(args["background"])
            background.UseBackgroundColor = True
            background.BackgroundColor = System.Int32(
                System.Drawing.Color.FromArgb(255, r, g, b).ToArgb())
    if args.get("interface") is not None:
        obj.Interface.Text = args["interface"]


def _page_wanted(args):
    """The part of a page report that `args` decides."""
    wanted = {}
    if args.get("width") is not None:
        wanted.update(width=int(args["width"]), height=int(args["height"]), size="fixed")
    elif args.get("size") is not None:
        wanted["size"] = "auto"
    if args.get("usage") is not None:
        wanted["usage"] = str(args["usage"]).lower()
    if args.get("background") is not None:
        if str(args["background"]).lower() == "none":
            wanted["background"] = None
        else:
            a, r, g, b = h.parse_color(args["background"])
            wanted["background"] = "#%02X%02X%02X" % (r, g, b)
    if args.get("interface") is not None:
        wanted["interface"] = args["interface"]
    return wanted


def _page_differences(wanted, now):
    return ["%s is %r, not %r" % (key, now.get(key), wanted[key])
            for key in sorted(wanted) if now.get(key) != wanted[key]]


def _read_page(visu):
    manager, project = _object_manager()
    return _page_state(manager.GetObjectToRead(project, visu.guid))


def _write_page(visu, args):
    """Change the page in one step that CODESYS takes whole or not at all."""
    manager, project = _object_manager()
    wanted = _page_wanted(args)
    meta = manager.GetObjectToModify(project, visu.guid)
    keep = False
    try:
        _page_apply(meta, args)
        wrong = _page_differences(dict((k, v) for k, v in wanted.items()
                                       if k not in ("width", "height")), _page_state(meta))
        if wrong:
            raise RuntimeError("CODESYS did not take the change (%s)" % "; ".join(wrong))
        keep = True
    finally:
        manager.SetObject(meta, keep, None)


def _paint(visu, path, scale):
    """Have the visualization object paint itself into a PNG. Needs no
    window and has no editor area to be cut off by. Method:
    johannesPettersson80/codesys-mcp-toolkit (MIT)."""
    import clr
    clr.AddReference("System.Drawing")
    import System
    import System.Drawing
    manager, project = _object_manager()
    obj = manager.GetObjectToRead(project, visu.guid).Object
    if not hasattr(obj, "Paint") or not hasattr(obj, "Size"):
        raise _NoPaint()
    page = (int(obj.Size.Width), int(obj.Size.Height))
    width, height = h.visu_render_size(page[0], page[1], scale)
    bitmap = System.Drawing.Bitmap(width, height)
    try:
        graphics = System.Drawing.Graphics.FromImage(bitmap)
        try:
            graphics.Clear(System.Drawing.Color.White)
            # Paint fits the page into the rectangle and keeps its shape.
            obj.Paint(graphics, System.Drawing.Rectangle(0, 0, width, height))
        finally:
            graphics.Dispose()
        folder = System.IO.Path.GetDirectoryName(str(path))
        if folder and not System.IO.Directory.Exists(folder):
            System.IO.Directory.CreateDirectory(folder)
        bitmap.Save(str(path), System.Drawing.Imaging.ImageFormat.Png)
    finally:
        bitmap.Dispose()
    return {"width": width, "height": height, "page_width": page[0], "page_height": page[1]}


@_registry.handler("visu.screenshot")
def op_screenshot(args):
    """The visualization as CODESYS draws it, as a PNG."""
    path = args.get("path")
    if not path or not str(path).lower().endswith(".png"):
        raise RuntimeError("visu.screenshot: 'path' is required and must end in .png.")
    scale = args.get("scale", 1)
    _driver()
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    try:
        drawn = _paint(visu, path, scale)
    except ValueError as exc:
        raise RuntimeError("visu.screenshot: %s." % exc)
    except _NoPaint:
        return _editor_shot(visu, path, args.get("wait_ms"))
    out = {"visu": h.tree_path(visu), "written": str(path), "drawn_by": "codesys",
           "note": "The whole page at its own size, drawn by CODESYS without the "
                   "editor. It shows the design, not live values."}
    out.update(drawn)
    return out


@_registry.handler("visu.page")
def op_page(args):
    _driver()
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    try:
        out = _read_page(visu)
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("visu.page: this CODESYS does not give a script the page "
                           "settings (%s)." % str(exc)[:160])
    out["visu"] = h.tree_path(visu)
    out["elements"] = len(_elements(visu))
    return out


@_registry.handler("visu.set_page")
def op_set_page(args):
    _driver()
    problems = h.visu_page_problems(args)
    if problems:
        raise RuntimeError("visu.set_page: nothing was changed. " + "; ".join(problems) + ".")
    proj = h.resolve_project(args)
    visu = _find_visu(proj, args.get("visu"))
    try:
        before = _read_page(visu)
        _write_page(visu, args)
    except RuntimeError as exc:
        raise RuntimeError("visu.set_page: nothing was changed. %s." % str(exc).rstrip("."))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("visu.set_page: nothing was changed. This CODESYS does not "
                           "let a script change the page settings (%s)." % str(exc)[:160])
    now = _read_page(visu)
    wrong = _page_differences(_page_wanted(args), now)
    if wrong:
        raise RuntimeError("visu.set_page: CODESYS did not keep the change: %s."
                           % "; ".join(wrong))
    changed = sorted(key for key in now if now[key] != before.get(key))
    now["visu"] = h.tree_path(visu)
    return {"visu": now["visu"], "changed": changed, "page": now}
