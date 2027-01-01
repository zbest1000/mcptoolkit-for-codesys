"""The screen description: what an HMI shows, as data.

One description holds the panel, the palette, the pages and the alarms. A
page is a grid of widgets (`at = [column, row, columns, rows]`), each with
an `id` that becomes the name prefix of every element it produces, so one
widget can be found and replaced later. A page may also carry plain
`elements`, in the form `codesys.visu.add_elements` takes.

The description is checked here, before anything is sent to CODESYS:
`problems()` says what does not fit, with the place and what is accepted.
`SCHEMA` is the same contract as a JSON Schema.

The shape (a grid of cards, a machine block, process items with ports)
follows johannesPettersson80/codesys-mcp-toolkit (MIT licence). Ours adds
the panel table, the display level and parent, typed variables with
limits, four alarm priorities, confirmation, and an id on every widget.
"""
from __future__ import annotations

import re
from typing import Any

from . import symbols, tokens

IDENT = r"^[A-Za-z][A-Za-z0-9_]{0,59}$"
_IDENT = re.compile(IDENT)

_STR = {"type": "string", "minLength": 1}
_VARNAME = {"type": "string", "minLength": 1}
_NUM = {"type": "number"}
_BOOL = {"type": "boolean"}
_NAME = {"type": "string", "pattern": IDENT}

VAR = {
    "description": "A variable: its full path as text, or an object with what is "
                   "known about the value.",
    "anyOf": [
        _VARNAME,
        {"type": "object", "required": ["var"], "additionalProperties": False,
         "properties": {
             "var": _VARNAME, "label": _STR, "unit": {"type": "string"},
             "decimals": {"type": "integer", "minimum": 0, "maximum": 6},
             "min": _NUM, "max": _NUM, "lo": _NUM, "hi": _NUM, "lolo": _NUM, "hihi": _NUM,
             "quality": _VARNAME}},
    ],
}

_ACCESS = {"type": "object", "additionalProperties": False, "required": ["min"],
           "properties": {"min": _STR, "below": {"enum": ["see", "hide"]}}}

_COMMAND = {"type": "object", "additionalProperties": False, "required": ["label"],
            "properties": {
                "label": _STR, "var": _VARNAME,
                "action": {"enum": ["tap", "toggle", "set", "reset"]},
                "confirm": _BOOL, "feedback": _VARNAME, "open": _NAME,
                "consequential": {"type": "boolean",
                                  "description": "True for a command that stops, bypasses or "
                                                 "cannot be undone, whatever its label says: "
                                                 "the design check then asks for `confirm`."},
                "instance": {"type": "string", "minLength": 1,
                             "description": "With `open` of a faceplate: the instance it "
                                            "shows, such as PLC_PRG.fbPump1."},
                "question": {"type": "string", "minLength": 1, "maxLength": 200,
                             "description": "What the confirmation dialog asks."},
                "user": {"enum": ["login", "logout", "change_password"],
                         "description": "Opens that dialog of the user management."}}}

_POINT = {"type": "array", "items": _NUM, "minItems": 2, "maxItems": 2}
_END = {"anyOf": [{"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_-]*\.[A-Za-z][A-Za-z0-9_]*$"},
                  _POINT]}

_ITEM = {"type": "object", "additionalProperties": False, "required": ["id", "symbol", "x", "y"],
         "properties": {
             "id": {"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_-]{0,39}$"},
             "symbol": _STR, "x": {"type": "number", "minimum": 0, "maximum": 1000},
             "y": {"type": "number", "minimum": 0, "maximum": 1000},
             "size": {"type": "number", "minimum": 2, "maximum": 100},
             "rotation": {"enum": [0, 1, 2, 3]}, "tag": _STR, "text": _STR,
             "on": _VARNAME, "fault": _VARNAME, "manual": _VARNAME, "value": VAR,
             "level": dict(VAR, description="For a vessel: the level, with `min` and "
                                            "`max`, shown as a pointer on a bar."),
             "tap": dict(_END, description="For an instrument: where it measures, as "
                                           "ITEM.port or [x, y]. Drawn as a signal line."),
             "label": {"enum": ["below", "above", "right", "left"],
                       "description": "The side the label is tried on first."},
             "priority": {"enum": [1, 2, 3, 4]}, "page": _NAME,
             "instance": {"type": "string", "minLength": 1,
                          "description": "With `page` of a faceplate: the instance it "
                                         "shows."}}}

_PIPE = {"type": "object", "additionalProperties": False, "required": ["from", "to"],
         "properties": {"from": _END, "to": _END,
                        "via": {"type": "array", "items": _POINT},
                        "path": {"type": "array", "items": _POINT, "minItems": 2},
                        "signal": _BOOL, "flow": _VARNAME, "animate": _BOOL, "label": _STR,
                        "arrow": _BOOL}}

# type -> (required keys, its own properties)
WIDGETS: dict[str, tuple[tuple[str, ...], dict[str, Any]]] = {
    "value": (("value",), {"value": VAR, "label": _STR}),
    "analog": (("value",), {"value": VAR, "setpoint": VAR, "label": _STR,
                            "orientation": {"enum": ["vertical", "horizontal"]}}),
    "status": (("items",), {"items": {"type": "array", "minItems": 1, "items": {
        "type": "object", "additionalProperties": False, "required": ["label", "var"],
        "properties": {"label": _STR, "var": _VARNAME, "on_text": _STR, "off_text": _STR,
                       "invert": _BOOL}}}}),
    "buttons": (("items",), {"items": {"type": "array", "minItems": 1, "items": _COMMAND}}),
    "switch": (("var",), {"var": _VARNAME, "label": _STR, "confirm": _BOOL}),
    "mode": (("var", "options"), {
        "var": _VARNAME, "label": _STR, "confirm": _BOOL,
        "options": {"type": "array", "items": _STR, "minItems": 2, "maxItems": 4},
        "values": {"type": "array", "minItems": 2, "maxItems": 4}}),
    "setpoint": (("value",), {"value": VAR, "label": _STR, "actual": VAR,
                              "step": {"type": "number", "exclusiveMinimum": 0}}),
    "trend": (("series",), {
        "series": {"type": "array", "minItems": 1, "maxItems": 6, "items": {
            "type": "object", "additionalProperties": False, "required": ["value"],
            "properties": {"value": VAR, "label": _STR}}},
        "seconds": {"type": "integer", "minimum": 5, "maximum": 86400},
        "recording": _STR}),
    "alarms": ((), {"history": _BOOL,
                    "lines": {"type": "integer", "minimum": 1, "maximum": 50,
                              "description": "How many alarms the list shows at once. The "
                                             "table is made that high, when the card has "
                                             "the room."}}),
    "text": (("text",), {"text": _STR}),
    "frame": (("visu",), {"visu": _NAME, "params": {"type": "object"}}),
    "interlocks": (("items",), {"items": {"type": "array", "minItems": 1, "items": {
        "type": "object", "additionalProperties": False, "required": ["label", "var"],
        "properties": {"label": _STR, "var": _VARNAME, "invert": _BOOL}}},
        "summary": {"type": "string", "minLength": 1, "maxLength": 24,
                    "description": "The command the interlocks hold back, such as Start. "
                                   "Adds a line that says whether it is blocked."}}),
    "line": (("stations",), {"stations": {"type": "array", "minItems": 2, "maxItems": 12, "items": {
        "type": "object", "additionalProperties": False, "required": ["name"],
        "properties": {"name": _STR, "tag": _STR, "symbol": _STR, "on": _VARNAME,
                       "fault": _VARNAME, "manual": _VARNAME, "value": VAR, "page": _NAME,
                       "instance": {"type": "string", "minLength": 1},
                       "priority": {"enum": [1, 2, 3, 4]}}}}}),
    "process": (("items",), {
        "items": {"type": "array", "minItems": 1, "items": _ITEM},
        "pipes": {"type": "array", "items": _PIPE},
        "span": {"type": "array", "minItems": 2, "maxItems": 2,
                 "items": {"type": "number", "minimum": 10, "maximum": 1000},
                 "description": "The size of the diagram in its own units. Default "
                                "[100, 100]. One unit is as long across as down."},
        "grid": {"type": "number", "minimum": 0.5, "maximum": 20,
                 "description": "The step items snap to and pipes run on. Default 2."}}),
}

_WIDGET_BASE = {
    "id": {"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_]{0,39}$",
           "description": "Unique on the page. The name prefix of the widget's elements."},
    "type": {"enum": sorted(WIDGETS)},
    "at": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 4,
           "maxItems": 4, "description": "[column, row, columns, rows], counted from 1."},
    "title": {"type": "string"}, "access": _ACCESS,
    "blink": _BOOL,
}


def widget_schema(kind: str) -> dict[str, Any]:
    required, own = WIDGETS[kind]
    return {"type": "object", "additionalProperties": False,
            "required": ["id", "type", "at"] + list(required),
            "properties": dict(_WIDGET_BASE, type={"const": kind}, **own)}


_WAIVE = {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["rule", "reason"],
    "properties": {"rule": _STR, "reason": {"type": "string"}, "page": _STR,
                   "widget": _STR, "element": _STR}}}

_FRAME = {"type": "object", "additionalProperties": False,
          "properties": {"banner": _BOOL, "navigation": _BOOL, "commands": _BOOL,
                         "title": _BOOL}}

PAGE = {
    "type": "object", "additionalProperties": False, "required": ["name", "title"],
    "properties": {
        "name": _NAME, "title": _STR,
        "level": {"enum": [1, 2, 3, 4],
                  "description": "1 overview, 2 unit, 3 detail, 4 support (ISA-101)."},
        "parent": _NAME, "usage": {"enum": ["page", "dialog"]},
        "faceplate": {
            "type": "object", "additionalProperties": False,
            "description": "Makes a dialog the faceplate of a kind of equipment. Its "
                           "widgets name the equipment as `inst` (inst.xRun), and what "
                           "opens it gives `instance`.",
            "properties": {
                "type": dict(_NAME, description="The function block or structure every "
                                                "instance is of. With it one dialog "
                                                "serves all instances."),
                "param": dict(_NAME, description="The name the widgets use. Default "
                                                 "inst.")}},
        "in_navigation": _BOOL,
        "nav": {"type": "string", "minLength": 1, "maxLength": 16,
                "description": "The short word on the page's navigation button. "
                               "Default: the title."},
        "grid": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 2,
                 "maxItems": 2},
        "frame": _FRAME,
        "widgets": {"type": "array", "items": {"type": "object"}},
        "elements": {"type": "array", "items": {"type": "object"}},
        "waive": _WAIVE,
    },
}

_ALARM = {"type": "object", "additionalProperties": False, "required": ["text", "priority", "var"],
          "properties": {
              "id": {"type": ["integer", "string"]}, "tag": _STR, "text": _STR,
              "priority": {"enum": [1, 2, 3, 4]}, "var": _VARNAME,
              "kind": {"enum": ["digital", "upper", "lower", "change"]},
              "limit": {"type": ["number", "string"]}, "hysteresis": {"type": ["number", "string"]},
              "min_pending_time": _STR, "group": _STR,
              "page": {"type": "string", "pattern": IDENT,
                       "description": "The page the alarm belongs to: its navigation "
                                      "button carries the alarm's mark."}}}

_MACHINE = {"type": "object", "additionalProperties": False,
            "properties": {
                "states": {"type": "array", "maxItems": 6, "items": {
                    "type": "object", "additionalProperties": False, "required": ["on", "text"],
                    "properties": {"on": _VARNAME, "text": _STR, "invert": _BOOL}}},
                "idle": _STR,
                "start": _VARNAME, "stop": _VARNAME, "reset": _VARNAME,
                "mode": {"type": "object", "additionalProperties": False,
                         "required": ["var", "options"],
                         "properties": {"var": _VARNAME,
                                        "options": {"type": "array", "items": _STR,
                                                    "minItems": 2, "maxItems": 4},
                                        "values": {"type": "array"}}},
                "confirm": {"type": "array", "items": {"enum": ["start", "stop", "reset", "mode"]}}}}

SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "title": "HMI screen description",
    "type": "object", "additionalProperties": False, "required": ["pages"],
    "properties": {
        "name": _NAME, "title": _STR,
        "panel": {"description": "A name from the panel table, such as 800x480, or "
                                 "{width, height}.",
                  "anyOf": [{"type": "string"},
                            {"type": "object", "additionalProperties": False,
                             "required": ["width", "height"],
                             "properties": {"width": {"type": "integer"},
                                            "height": {"type": "integer"}}}]},
        "palette": {"anyOf": [
            {"enum": sorted(tokens.PALETTES)},
            {"type": "object", "additionalProperties": False, "required": ["brand"],
             "properties": {"brand": {
                 "type": "object", "additionalProperties": False, "required": ["accent"],
                 "properties": {"accent": _STR, "base": {"enum": sorted(tokens.PALETTES)}}}}}]},
        "start": _NAME,
        "user": {"type": "boolean",
                 "description": "Show the logged-in user in the top bar. Default true."},
        "machine": _MACHINE,
        "pages": {"type": "array", "minItems": 1, "items": PAGE},
        "alarms": {"type": "array", "items": _ALARM},
        "priorities": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["priority"],
            "properties": {"priority": {"enum": [1, 2, 3, 4]}, "color": _STR, "shape": _STR}}},
        "variables": {"type": "object",
                      "description": "What the project declares: object name -> the list "
                                     "`codesys.pou.list_variables` gives for it."},
        "waive": _WAIVE,
    },
}

DEFAULT_PANEL = "1280x720"
# Widget ids the layer uses for its own elements.
RESERVED_IDS = ("frame", "dlg")


def normalise(screen: Any) -> Any:
    """A description of one page (name, title and widgets or elements at the
    top) as a description with `pages`. Anything else is returned as it is."""
    if isinstance(screen, dict) and "pages" not in screen \
            and ("widgets" in screen or "elements" in screen):
        page_keys = set(PAGE["properties"]) - {"waive"}
        page = {k: v for k, v in screen.items() if k in page_keys}
        rest = {k: v for k, v in screen.items() if k not in page_keys}
        page.setdefault("name", "Page")
        page.setdefault("title", page["name"])
        rest.pop("name", None)
        rest.pop("title", None)
        return dict(rest, pages=[page])
    return screen


def _where(path: Any) -> str:
    out = ""
    for part in path:
        out += "[%d]" % part if isinstance(part, int) else ("." if out else "") + str(part)
    return out


# Keys a widget does not take, with the reason. They were accepted and
# dropped once: now the description says why.
_NOT_TAKEN = {
    ("setpoint", "confirm"): "A setpoint is entered in the input dialog of CODESYS, where "
                             "the operator types the value and presses OK or Cancel: that "
                             "is its confirmation. Remove `confirm`.",
    ("switch", "feedback"): "A switch shows the state of its own variable. Remove "
                            "`feedback`, or show the feedback in a `status` widget.",
}
_NOT_IN_A_VARIABLE = (";", ":=", "(*", "*)", "//")
# Keys whose text is a variable path or an expression.
_PATH_KEYS = ("var", "on", "fault", "manual", "feedback", "quality", "flow", "instance",
              "start", "stop", "reset")


def _walk_problems(node: Any, place: str, out: list[str], key: str = "") -> None:
    """What no schema says: a number that no REAL holds, and a variable
    that is more than a variable."""
    import math
    if isinstance(node, dict):
        for name, value in node.items():
            if name == "variables" and not place:
                continue                      # the project's table, not ours
            _walk_problems(value, "%s.%s" % (place, name) if place else str(name), out,
                           str(name))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            _walk_problems(value, "%s[%d]" % (place, i), out, key)
    elif isinstance(node, float) and (math.isnan(node) or math.isinf(node)
                                      or abs(node) > 3.4e38):
        out.append("%s: %r is not a number a REAL variable holds." % (place, node))
    elif isinstance(node, int) and not isinstance(node, bool) and abs(node) > 3.4e38:
        out.append("%s: the number is larger than a REAL variable holds." % place)
    elif isinstance(node, str) and (key in _PATH_KEYS or key in _REF_KEYS):
        bad = [mark for mark in _NOT_IN_A_VARIABLE if mark in node]
        if bad or "\n" in node or "\r" in node:
            out.append("%s: %r is not a variable. It holds %s. Give the path of one "
                       "variable, such as PLC_PRG.rLevel."
                       % (place, node, " and ".join(repr(m) for m in bad) or "a line break"))


def alarm_ids(alarms: list[dict[str, Any]]) -> list[Any]:
    """The id every alarm gets, in the order of the list. An alarm with
    `id` keeps it. The others are numbered from 1 within their group, past
    every number an alarm of the group was given."""
    given: dict[str, set[str]] = {}
    for alarm in alarms:
        if alarm.get("id") is not None:
            given.setdefault(alarm.get("group") or ALARM_GROUP, set()).add(str(alarm["id"]))
    at: dict[str, int] = {}
    out = []
    for alarm in alarms:
        group = alarm.get("group") or ALARM_GROUP
        if alarm.get("id") is not None:
            out.append(alarm["id"])
            continue
        n = at.get(group, 0) + 1
        while str(n) in given.get(group, set()):
            n += 1
        at[group] = n
        out.append(n)
    return out


ALARM_GROUP = "HMI"


def _schema_problems(value: Any, schema: dict[str, Any], prefix: str) -> list[str]:
    import jsonschema
    validator = jsonschema.Draft7Validator(schema)
    out = []
    for err in sorted(validator.iter_errors(value), key=lambda e: list(map(str, e.absolute_path))):
        where = _where(err.absolute_path)
        place = (prefix + ("." if prefix and where and not where.startswith("[") else "") + where) \
            or "the description"
        text = err.message
        if err.validator == "additionalProperties":
            allowed = sorted(err.schema.get("properties", {}))
            text += ". It takes: " + ", ".join(allowed)
        elif err.validator == "anyOf":
            text = "%r does not fit. %s" % (err.instance, err.schema.get("description", ""))
        out.append("%s: %s" % (place, text.strip()))
    return out


def problems(screen: Any) -> list[str]:
    """Why the description does not fit. Empty when it does. Every line
    names the place and says what is accepted there."""
    screen = normalise(screen)
    if not isinstance(screen, dict):
        return ["The description is an object with `pages`, got %s." % type(screen).__name__]
    out = _schema_problems(screen, SCHEMA, "")
    if out:
        return out
    try:
        panel = tokens.panel(screen.get("panel") or DEFAULT_PANEL)
    except ValueError as exc:
        out.append("panel: %s" % exc)
        panel = None
    try:
        tokens.palette(screen.get("palette"))
    except tokens.PaletteError as exc:
        out.append("palette: %s" % exc)
    names: dict[str, int] = {}
    for p, page in enumerate(screen["pages"]):
        place = "pages[%d] (%s)" % (p, page["name"])
        if page["name"].lower() in names:
            out.append("%s: the name is also used by pages[%d]. Page names are unique, and "
                       "CODESYS does not tell capitals from small letters in a name."
                       % (place, names[page["name"].lower()]))
        names.setdefault(page["name"].lower(), p)
        ids: dict[str, int] = {}
        for w, widget in enumerate(page.get("widgets") or []):
            spot = "%s.widgets[%d]" % (place, w)
            kind = widget.get("type")
            if kind not in WIDGETS:
                out.append("%s: type %r is not a widget. The widgets are: %s."
                           % (spot, kind, ", ".join(sorted(WIDGETS))))
                continue
            refused = [key for (of, key) in _NOT_TAKEN if of == kind and key in widget]
            for key in refused:
                out.append("%s: `%s` is not taken. %s" % (spot, key, _NOT_TAKEN[(kind, key)]))
            found = _schema_problems({k: v for k, v in widget.items() if k not in refused},
                                     widget_schema(kind), spot)
            out.extend(found)
            if found:
                continue
            if widget["id"].lower() in ids:
                out.append("%s: the id %s is also used by widgets[%d]. An id is unique "
                           "on its page." % (spot, widget["id"], ids[widget["id"].lower()]))
            ids.setdefault(widget["id"].lower(), w)
            if widget["id"].lower() in RESERVED_IDS:
                out.append("%s: the id %s is taken. The elements of the frame are named "
                           "frame__<part> and those of a dialog dlg__<part>. Give the widget "
                           "another id." % (spot, widget["id"]))
            elif "__" in widget["id"]:
                out.append("%s: the id %s has two underscores in a row. Element names are "
                           "<widget id>__<part>, so an id has none." % (spot, widget["id"]))
            if kind == "buttons":
                for i, item in enumerate(widget["items"]):
                    given = [key for key in ("var", "open", "user") if item.get(key)]
                    if len(given) != 1:
                        out.append("%s.items[%d] (%s): a button needs one of `var` (the "
                                   "variable it operates), `open` (the page it shows) and "
                                   "`user` (a dialog of the user management)%s."
                                   % (spot, i, item["label"],
                                      ", and has " + " and ".join(given) if given else ""))
            if kind in ("process", "line"):
                for i, item in enumerate(widget.get("items") or widget.get("stations") or []):
                    name = item.get("symbol")
                    if name and name not in symbols.SYMBOLS and name not in PROCESS_EXTRA:
                        try:
                            symbols.get(name)
                        except KeyError as exc:
                            out.append("%s item %d: %s" % (spot, i, exc.args[0]))
            if kind == "process":
                span = widget.get("span") or [100, 100]
                item_ids: dict[str, int] = {}
                for i, item in enumerate(widget["items"]):
                    if item["id"] in item_ids:
                        out.append("%s.items[%d]: the id %s is also used by items[%d]."
                                   % (spot, i, item["id"], item_ids[item["id"]]))
                    item_ids.setdefault(item["id"], i)
                    if item["x"] > span[0] or item["y"] > span[1]:
                        out.append("%s.items[%d] (%s): (%g, %g) is outside the diagram, "
                                   "which is %g by %g units. Move it, or give the widget "
                                   "`span`." % (spot, i, item["id"], item["x"], item["y"],
                                                span[0], span[1]))
                for i, pipe in enumerate(widget.get("pipes") or []):
                    for key in ("via", "path"):
                        points = pipe.get(key) or []
                        for point in points:
                            if not (0 <= point[0] <= span[0] and 0 <= point[1] <= span[1]):
                                out.append("%s.pipes[%d].%s: (%g, %g) is outside the diagram, "
                                           "which is %g by %g units."
                                           % (spot, i, key, point[0], point[1], span[0],
                                              span[1]))
                    path = pipe.get("path") or []
                    for a, b in zip(path, path[1:]):
                        if a[0] != b[0] and a[1] != b[1]:
                            out.append("%s.pipes[%d].path: the step from (%g, %g) to (%g, %g) "
                                       "runs at a slant. A pipe runs across or up and down: "
                                       "add a corner point, or leave `path` out and the pipe "
                                       "finds its own way."
                                       % (spot, i, a[0], a[1], b[0], b[1]))
                            break
        if page.get("faceplate") is not None and not is_dialog(page):
            out.append("%s: `faceplate` belongs to a dialog. Give the page "
                       "\"usage\": \"dialog\"." % place)
    alarms = screen.get("alarms") or []
    seen_ids: dict[tuple[str, str], int] = {}
    for n, (alarm, ident) in enumerate(zip(alarms, alarm_ids(alarms))):
        spot = "alarms[%d] (%s)" % (n, alarm["text"])
        key = (alarm.get("group") or ALARM_GROUP, str(ident))
        if key in seen_ids:
            out.append("%s: the id %s is also the id of alarms[%d] in the group %s. An "
                       "alarm id is unique in its group." % (spot, ident, seen_ids[key], key[0]))
        seen_ids.setdefault(key, n)
        kind = alarm.get("kind") or "digital"
        limit = alarm.get("limit")
        if kind in ("upper", "lower") and (limit is None or isinstance(limit, bool)
                                           or (isinstance(limit, str) and not limit.strip())):
            out.append("%s: an alarm of the kind %s needs `limit`, a number or the name of "
                       "a variable or constant." % (spot, kind))
        if kind in ("digital", "change") and limit is not None:
            out.append("%s: `limit` goes with the kinds upper and lower, and this alarm is "
                       "%s. Remove `limit`, or give `kind`." % (spot, kind))
        for name in ("limit", "hysteresis"):
            value = alarm.get(name)
            if isinstance(value, str) and any(mark in value for mark in _NOT_IN_A_VARIABLE):
                out.append("%s: `%s` %r is not a number or a name." % (spot, name, value))
    _walk_problems(screen, "", out)
    faces = {p["name"]: p for p in screen["pages"] if p.get("faceplate") is not None}
    for site in open_sites(screen):
        target = faces.get(site["target"])
        if target is not None and not site["instance"]:
            out.append("%s: %s opens the faceplate %s and does not say which equipment. "
                       "Give `instance`, such as PLC_PRG.fbPump1."
                       % (site["place"], site["what"], site["target"]))
        if target is None and site["instance"]:
            out.append("%s: %s gives `instance`, and %s is not a faceplate. A faceplate is "
                       "a dialog page with `faceplate`."
                       % (site["place"], site["what"], site["target"]))
    return out


FACE_PARAM = "inst"


def face_of(page: dict[str, Any]) -> dict[str, Any] | None:
    """{param, type} of a faceplate page, or None for any other page."""
    face = page.get("faceplate")
    if face is None or not is_dialog(page):
        return None
    return {"param": face.get("param") or FACE_PARAM, "type": face.get("type")}


def open_sites(screen: dict[str, Any]) -> list[dict[str, Any]]:
    """Everything that opens a page: {page, widget, place, what, target,
    instance}, in the order of the description."""
    out = []
    for p, page in enumerate(screen.get("pages") or []):
        for w, widget in enumerate(page.get("widgets") or []):
            if not isinstance(widget, dict):
                continue
            kind = widget.get("type")
            rows = []
            if kind == "buttons":
                rows = [("the button %s" % i.get("label"), i.get("open"), i.get("instance"))
                        for i in widget.get("items") or []]
            elif kind == "line":
                rows = [("the station %s" % i.get("name"), i.get("page"), i.get("instance"))
                        for i in widget.get("stations") or []]
            elif kind == "process":
                rows = [("the item %s" % i.get("id"), i.get("page"), i.get("instance"))
                        for i in widget.get("items") or []]
            for what, target, instance in rows:
                if target or instance:
                    out.append({"page": page.get("name"), "widget": widget.get("id"),
                                "place": "pages[%d] (%s).widgets[%d]" % (p, page.get("name"), w),
                                "what": what, "target": target, "instance": instance})
    return out


_VAR_KEYS = ("var", "on", "fault", "manual", "feedback", "quality", "flow", "instance")
_REF_KEYS = ("value", "setpoint", "actual", "level")


def map_variables(node: Any, change: Any) -> Any:
    """A copy of a widget (or any part of a description) with `change`
    applied to every variable path in it. Texts and labels stay."""
    if isinstance(node, list):
        return [map_variables(part, change) for part in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key in _VAR_KEYS and isinstance(value, str):
            out[key] = change(value)
        elif key in _REF_KEYS and isinstance(value, str):
            out[key] = change(value)
        else:
            out[key] = map_variables(value, change)
    return out


def is_dialog(page: dict[str, Any]) -> bool:
    return page.get("usage") == "dialog"


def navigation_pages(screen: dict[str, Any]) -> list[str]:
    """The pages the navigation shows: level 1 and 2 pages, and any page
    with `in_navigation`."""
    return [p["name"] for p in screen["pages"]
            if p.get("in_navigation", p.get("level", 2) <= 2 and not is_dialog(p))]


def machine_commands(screen: dict[str, Any]) -> list[str]:
    """The commands of the machine block: start, stop, reset and mode."""
    machine = screen.get("machine") or {}
    found = [key for key in ("start", "stop", "reset") if machine.get(key)]
    if machine.get("mode"):
        found.append("mode")
    return found


def frame_parts(screen: dict[str, Any], page: dict[str, Any]) -> dict[str, bool]:
    """Which parts of the frame a page has: title, banner, navigation and
    commands. The navigation is there when there is more than one page to
    go to, and the command bar when the machine has a command. A dialog has
    none. The check and the build both ask here, so they lay a page out the
    same way."""
    def part(key: str) -> bool:
        return bool((page.get("frame") or {}).get(key, not is_dialog(page)))
    return {"title": part("title"), "banner": part("banner"),
            "navigation": part("navigation") and len(navigation_pages(screen)) > 1,
            "commands": part("commands") and bool(machine_commands(screen))}


# Process items that are not symbols of the set.
PROCESS_EXTRA = ("label", "value")


def is_valid_name(name: Any) -> bool:
    return isinstance(name, str) and bool(_IDENT.match(name))


def var_name(ref: Any) -> str | None:
    """The variable path of a variable reference, text or object."""
    if isinstance(ref, str):
        return ref
    if isinstance(ref, dict) and isinstance(ref.get("var"), str):
        return ref["var"]
    return None
