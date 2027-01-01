"""A page drawn by hand in CODESYS, read into a screen description.

`adopt()` takes the elements of a visualization as `codesys.visu.elements`
gives them (with `detail`) and the page settings, and returns a page
description that `codesys.hmi.build` builds back: every element goes into
the page's plain `elements`, at its own place, with what can be read of
it. What cannot be read is named, element by element: a description that
left it out without a word would build a page that looks right and does
less.

It also proposes widgets for the elements that have the form of one (a
text with a number and a variable is a `value`, a button that operates a
variable is a `buttons` item). These are proposals only: a widget sits on
the grid in a card, so it would not stand where the element stands now.
"""
from __future__ import annotations

from typing import Any

from . import text as _text

# What a new element reports before anybody has set it. A value that is
# the same is left out of the description: the element gets it again by
# itself, and an untouched font is drawn with the font of the style.
DEFAULT_FONT = {"name": "Arial", "size": 12.0, "bold": False, "italic": False,
                "color": "#000000"}
DEFAULTS = {"fill_color": "#FFFFFF", "frame_color": "#000000", "alarm_fill_color": "#FFCFCF",
            "alarm_frame_color": "#FF0000", "line_width": 1, "h_align": 1}
BUTTON_COLOR = "#505050"
_ALIGN = {0: "left", 1: "center", 2: "right"}
_V_ALIGN = {0: "top", 1: "middle", 2: "bottom"}

_COPIED = ("text", "text_variable", "variable", "alarm_variable", "invisible_variable",
           "toggle_variable", "tap_variable", "switch_variable", "fill_color", "frame_color",
           "color", "line_width", "h_align", "v_align", "alarm_fill_color",
           "alarm_frame_color",
           "disable_variable", "rotation_variable", "move_x_variable", "move_y_variable",
           "radius", "wrap", "access", "image", "begin", "end")
# Types whose content is set in an editor of their own.
_CONFIGURED = {"AlarmTable": "its columns and control variables",
               "AlarmBanner": "its columns and filter",
               "Trend": "its trend recording and axes", "Frame": "the pages it shows",
               "ImageSwitcher": "its pictures", "Table": "its columns",
               "Meter": "its scale", "Meter180": "its scale", "Meter90": "its scale",
               "BarDisplay": "its scale"}
_ACTION_NEEDS = {"execute_st": "the code", "open_dialog": "the dialog and its parameters",
                 "close_dialog": "the dialog", "write_variable": "the variable and its limits",
                 "change_visualization": "the page", "switch_frame": "the frame and the page",
                 "user_management": "which dialog"}
_SHAPES_WITH_POINTS = ("Polygon", "Polyline", "BezierCurve", "Line")


def element(row: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """(element description, what of the element could not be read)."""
    kind = str(row.get("type") or "")
    spec: dict[str, Any] = {"type": kind}
    missing: list[str] = []
    if row.get("name") not in (None, ""):
        spec["name"] = row["name"]
    else:
        missing.append("it has no name")
    if row.get("points"):
        spec["points"] = [[int(p[0]), int(p[1])] for p in row["points"]]
    else:
        for key in ("x", "y", "width", "height"):
            if row.get(key) is not None:
                spec[key] = row[key]
    for key in _COPIED:
        if key not in row or row[key] in (None, ""):
            continue
        value = row[key]
        if key in DEFAULTS and value == DEFAULTS[key]:
            if not (key.startswith("alarm_") and row.get("alarm_variable")):
                continue
        if key == "color" and kind == "Button" and value == BUTTON_COLOR:
            continue
        if key == "h_align":
            value = _ALIGN.get(value, value)
        if key == "v_align":
            value = _V_ALIGN.get(value, value)
        spec[key] = value
    font = row.get("font")
    if isinstance(font, dict) and font != DEFAULT_FONT:
        spec["font"] = dict(font)
    for event, action in row.get("actions") or []:
        missing.append("its %s action on %s: CODESYS does not let a script read %s. Add it "
                       "to the element as `actions`"
                       % (action, event, _ACTION_NEEDS.get(action, "what it does")))
    if kind in _CONFIGURED:
        missing.append("%s: set with `properties` (codesys.visu.element_properties reads "
                       "them)" % _CONFIGURED[kind])
    return spec, missing


def _suggest(row: dict[str, Any]) -> dict[str, Any] | None:
    name = row.get("name")
    words = str(row.get("text") or "")
    holders = _text.placeholders(words) if words else []
    if row.get("text_variable") and len(holders) == 1 and holders[0]["kind"] in "dfiueg":
        ref: dict[str, Any] = {"var": row["text_variable"]}
        head, _mark, tail = words.partition(holders[0]["raw"])
        if tail.strip():
            ref["unit"] = tail.strip().replace("%%", "%")
        if holders[0].get("decimals") is not None:
            ref["decimals"] = holders[0]["decimals"]
        widget: dict[str, Any] = {"type": "value", "value": ref}
        if head.strip():
            widget["label"] = head.strip().rstrip(":").replace("%%", "%")
        return {"element": name, "widget": widget}
    if row.get("type") == "Button" or row.get("tap_variable") or row.get("toggle_variable"):
        variable = row.get("tap_variable") or row.get("toggle_variable")
        if variable and words:
            return {"element": name, "widget": {"type": "buttons", "items": [{
                "label": words, "var": variable,
                "action": "tap" if row.get("tap_variable") else "toggle"}]}}
    if words and not row.get("text_variable") and not row.get("actions") \
            and row.get("type") in ("Rectangle", "RoundedRectangle") and len(words) > 24:
        return {"element": name, "widget": {"type": "text", "text": words}}
    return None


def adopt(name: str, rows: list[dict[str, Any]], state: dict[str, Any] | None = None,
          title: str | None = None, level: int = 3) -> dict[str, Any]:
    """{screen, not_represented, suggestions, notes} for the visualization
    `name` with the elements `rows` and the page settings `state`."""
    state = state or {}
    elements, missing, suggestions = [], [], []
    names: dict[str, int] = {}
    for row in rows:
        spec, lost = element(row)
        elements.append(spec)
        label = spec.get("name") or "element %s" % row.get("id")
        names[label] = names.get(label, 0) + 1
        for what in lost:
            missing.append({"element": label, "what": what})
        hint = _suggest(row)
        if hint:
            suggestions.append(hint)
    for label, count in names.items():
        if count > 1:
            missing.append({"element": label, "what": "%d elements have this name. CODESYS "
                                                      "compiles a page only when its element "
                                                      "names differ" % count})
    notes = []
    width, height = state.get("width"), state.get("height")
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        right = bottom = 0
        for row in rows:
            if row.get("points"):
                right = max([right] + [p[0] for p in row["points"]])
                bottom = max([bottom] + [p[1] for p in row["points"]])
            elif row.get("x") is not None:
                right = max(right, row["x"] + (row.get("width") or 0))
                bottom = max(bottom, row["y"] + (row.get("height") or 0))
        width, height = max(right, 320), max(bottom, 240)
        notes.append("The page has no fixed size. The description takes %d by %d, the "
                     "extent of its elements: a built page has a fixed size." % (width, height))
    dialog = str(state.get("usage") or "").lower() == "dialog"
    page: dict[str, Any] = {"name": name, "title": title or name, "level": level,
                            "elements": elements}
    if dialog:
        page["usage"] = "dialog"
        notes.append("The page is a dialog. A built dialog gets a box, a title and a Close "
                     "button of its own and the size the panel gives it, so it is not built "
                     "back as it is.")
    else:
        page["frame"] = {"title": False, "banner": False, "navigation": False,
                         "commands": False}
        notes.append("The page keeps its own layout, so the description turns the frame "
                     "off. The design check then reports N4 (no alarm banner): give the page "
                     "the frame, or waive the rule with a reason.")
    if state.get("interface") and "inst" not in str(state.get("interface")) \
            and str(state.get("interface")).strip() not in ("", "VAR_IN_OUT\n\t\nEND_VAR"):
        missing.append({"element": "(page)", "what": "its interface: %s"
                        % " ".join(str(state["interface"]).split())})
    elif state.get("interface") and str(state.get("interface")).strip() \
            not in ("", "VAR_IN_OUT\n\t\nEND_VAR"):
        missing.append({"element": "(page)", "what": "its interface: %s. Describe it with "
                        "`faceplate`" % " ".join(str(state["interface"]).split())})
    if state.get("background") not in (None, "", "none"):
        notes.append("The page background is %s. A built page gets the background of the "
                     "palette." % state["background"])
    screen = {"name": name, "panel": {"width": int(width), "height": int(height)},
              "pages": [page]}
    return {"screen": screen, "not_represented": missing, "suggestions": suggestions,
            "notes": notes}
