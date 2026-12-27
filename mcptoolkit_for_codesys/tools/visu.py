"""Visualization (operator screen) MCP tools.

They use CODESYS's own scripting interface for visualizations, which newer
versions of the Scripting package have: CODESYS V3.5 SP22 does, SP20 and
SP19 do not, and the tools then say so.
"""
from __future__ import annotations

import os
from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, error_envelope, format_result
from .. import visu_svg


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float = 120.0) -> str:
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


def _proj_arg() -> dict:
    return {"project_path": {"type": "string", "description": "Already-open project to target."}}


_VISU = {"visu": {"type": "string", "description": "Name of the visualization."}}

_ACTION = {
    "type": "object",
    "required": ["kind"],
    "properties": {
        "event": {"type": "string", "default": "click",
                  "enum": ["click", "down", "up", "move", "enter", "leave",
                           "value_changed", "dialog_closed"]},
        "kind": {"type": "string",
                 "enum": ["write_variable", "execute_st", "change_visualization",
                          "open_dialog", "close_dialog", "switch_frame"]},
        "variable": {"type": "string", "description": "write_variable: the variable the operator enters."},
        "min": {"type": "string"}, "max": {"type": "string"},
        "title": {"type": "string", "description": "write_variable: title of the input dialog."},
        "input_type": {"type": "string", "description": "write_variable: default `Default`."},
        "password": {"type": "boolean"},
        "code": {"type": "string", "description": "execute_st: Structured Text to run."},
        "visualization": {"type": "string", "description": "change_visualization: the one to show."},
        "expression": {"type": "string", "description": "change_visualization: a STRING expression naming it."},
        "go": {"type": "string", "enum": ["previous", "next"]},
        "dialog": {"type": "string", "description": "open_dialog / close_dialog: the dialog visualization."},
        "modal": {"type": "boolean"}, "centered": {"type": "boolean"},
        "result": {"type": "string", "description": "close_dialog: default OK."},
        "frame": {"description": "switch_frame: id or name of the Frame element."},
        "index": {"type": "integer", "description": "switch_frame: which of its visualizations."},
    },
}

_COLOR = {"description": "'#RRGGBB', [r, g, b] or a name such as red. `fill_color` and "
                         "`frame_color` also take 'transparent'."}

_ELEMENT_PROPS: dict[str, Any] = {
    "name": {"type": "string", "description": "Element name, to refer to it later."},
    "x": {"type": "integer"}, "y": {"type": "integer"},
    "width": {"type": "integer"}, "height": {"type": "integer"},
    "points": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}},
               "description": "Line (2 points) and Polygon/Polyline/BezierCurve (5): [[x, y], ...]."},
    "text": {"type": "string", "description": "Shown text. `%d`, `%2.1f`, `%s` show `text_variable`."},
    "tooltip": {"type": "string"},
    "text_variable": {"type": "string", "description": "Variable shown by the placeholder in `text`."},
    "tooltip_variable": {"type": "string"},
    "variable": {"type": "string", "description": "Lamp and switches: the BOOL they show or set."},
    "fill_color": _COLOR, "frame_color": _COLOR, "color": _COLOR,
    "alarm_fill_color": _COLOR, "alarm_frame_color": _COLOR, "alarm_color": _COLOR,
    "alarm_variable": {"type": "string",
                       "description": "BOOL that switches the element to its alarm colours."},
    "invisible_variable": {"type": "string", "description": "BOOL that hides the element."},
    "disable_variable": {"type": "string", "description": "BOOL that turns its inputs off."},
    "toggle_variable": {"type": "string", "description": "BOOL toggled by a click."},
    "tap_variable": {"type": "string", "description": "BOOL that is TRUE while pressed."},
    "line_width": {"type": "integer"},
    "h_align": {"description": "left | center | right"},
    "v_align": {"description": "top | middle | bottom"},
    "font": {"type": "object", "description": "{name, size, bold, italic, color}"},
    "begin": {"type": "integer"}, "end": {"type": "integer"},
    "begin_variable": {"type": "string"}, "end_variable": {"type": "string"},
    "image": {"type": "string", "description": "Image ID from an image pool."},
    "switch_variable": {"type": "string", "description": "Frame: INT that selects its visualization."},
    "move_x_variable": {"type": "string"}, "move_y_variable": {"type": "string"},
    "rotation_variable": {"type": "string"},
    "visualizations": {"type": "array", "items": {"type": "string"},
                       "description": "Frame: the visualizations it can show."},
    "actions": {"type": "array", "items": _ACTION,
                "description": "What happens on a click or another input event."},
    "properties": {"type": "object",
                   "description": "Any other property by its path in the editor, "
                                  "e.g. {\"Appearance.Line style\": 1}. "
                                  "`visu.element_properties` lists the paths."},
}

_NEW_ELEMENT = {
    "type": "object", "required": ["type"],
    "properties": {"type": {"type": "string", "description": "Rectangle, Button, Lamp, ... "
                                                             "(`visu.info` lists them)."},
                   **_ELEMENT_PROPS},
    "additionalProperties": False,
}

_CHANGE = {
    "type": "object", "required": ["element"],
    "properties": {"element": {"description": "Id or name of the element."}, **_ELEMENT_PROPS},
    "additionalProperties": False,
}

_NOTE = (" Needs the visualization scripting interface of newer CODESYS "
         "versions (V3.5 SP22 has it, SP20 and SP19 do not).")


REGISTRY.register(ToolSpec(
    name="codesys.visu.info",
    description=(
        "What a visualization can be built from here: the element types, the "
        "input events, the kinds of input action, the short property names "
        "and the colour names." + _NOTE
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "visu.info", args, 60.0),
))

REGISTRY.register(ToolSpec(
    name="codesys.visu.create",
    description=(
        "Create a visualization (an operator screen) under the application, "
        "optionally with its `elements` in the same call. CODESYS adds the "
        "Visualization Manager with a TargetVisu and WebVisu itself the first "
        "time. Each element is `{type, name, x, y, width, height, ...}`: "
        "`text` with `text_variable` shows a value (`'Level %2.1f'`), "
        "`variable` binds a Lamp or switch, `alarm_variable` switches to the "
        "alarm colours, `toggle_variable` / `tap_variable` make it a push "
        "button, and `actions` add input actions (write a variable, run ST, "
        "change the shown visualization, open a dialog). If one element is "
        "rejected, nothing is created. Build afterwards: variable names are "
        "checked by the compiler, not here. Read the resource "
        "`codesys://guide/hmi-design` before designing a screen, and run "
        "`visu.preview` on the result." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["name"],
        "properties": {
            "name": {"type": "string"},
            "elements": {"type": "array", "items": _NEW_ELEMENT},
            "application": {"type": "string"},
            "parent": {"type": "string", "description": "Another container, by path, instead "
                                                        "of the application."},
            **_proj_arg(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "visu.create", args, 300.0),
))

REGISTRY.register(ToolSpec(
    name="codesys.visu.list",
    description="The visualizations of the project, with how many elements each has." + _NOTE,
    input_schema={"type": "object", "properties": {**_proj_arg()}, "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "visu.list", args, 60.0),
))

REGISTRY.register(ToolSpec(
    name="codesys.visu.elements",
    description=(
        "What is on a visualization: each element's id, type, name, position, "
        "text and the variables it is bound to. `detail: true` adds colours, "
        "font and line width." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["visu"],
        "properties": {**_VISU, "detail": {"type": "boolean", "default": False}, **_proj_arg()},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "visu.elements", args, 120.0),
))

REGISTRY.register(ToolSpec(
    name="codesys.visu.element_properties",
    description=(
        "Every property of one element with its path and current value, as "
        "the CODESYS properties editor shows them. Use the paths with "
        "`properties` in `visu.set_properties`. `contains` filters by a part "
        "of the path." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["visu", "element"],
        "properties": {**_VISU, "element": {"description": "Id or name of the element."},
                       "contains": {"type": "string"}, **_proj_arg()},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "visu.element_properties", args, 60.0),
))

REGISTRY.register(ToolSpec(
    name="codesys.visu.add_elements",
    description=(
        "Add elements to a visualization. Same element descriptions as "
        "`visu.create`. If one is rejected, none is added." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["visu", "elements"],
        "properties": {**_VISU, "elements": {"type": "array", "minItems": 1, "items": _NEW_ELEMENT},
                       **_proj_arg()},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "visu.add_elements", args, 300.0),
))

REGISTRY.register(ToolSpec(
    name="codesys.visu.set_properties",
    description=(
        "Change elements of a visualization: move or resize them, change "
        "text, colours and bound variables, add input actions. Each entry "
        "names its `element` by id or name. An action is added to the ones "
        "the element already has." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["visu", "elements"],
        "properties": {**_VISU, "elements": {"type": "array", "minItems": 1, "items": _CHANGE},
                       **_proj_arg()},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "visu.set_properties", args, 300.0),
))

REGISTRY.register(ToolSpec(
    name="codesys.visu.remove_elements",
    description=(
        "Remove elements from a visualization by id or name, or all of them "
        "with `all: true`. To delete the visualization itself use "
        "`pou.delete`." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["visu"],
        "properties": {**_VISU, "elements": {"type": "array", "items": {}},
                       "all": {"type": "boolean", "default": False}, **_proj_arg()},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "visu.remove_elements", args, 120.0),
))


async def _preview(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    path = args.pop("path", None)
    result = await ctx.ipc.call("visu.elements", dict(args, detail=True), timeout_s=120.0)
    if result.status != "ok":
        return format_result(result)
    data = result.data or {}
    elements = data.get("elements") or []
    svg = visu_svg.render(elements, data.get("visu") or "")
    width, height = visu_svg.size_of(elements)
    out: dict[str, Any] = {"visu": data.get("visu"), "elements": len(elements),
                           "width": width, "height": height,
                           "overlaps": visu_svg.overlaps(elements),
                           "design_notes": visu_svg.design_notes(elements),
                           "note": "A sketch from the element list for checking the layout, "
                                   "not CODESYS's own rendering."}
    if path:
        if not str(path).lower().endswith(".svg"):
            return error_envelope("ValidationError", "`path` must end in .svg.")
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)
        out["written"] = os.path.abspath(path)
    else:
        out["svg"] = svg
    return format_result({"status": "ok", "data": out})


REGISTRY.register(ToolSpec(
    name="codesys.visu.preview",
    description=(
        "A picture of a visualization as SVG, drawn from its elements, to "
        "check the layout: positions, sizes, colours and texts. It also "
        "lists elements that overlap, and `design_notes`: where the screen "
        "departs from the HMI design guide (small touch targets, weak text "
        "contrast, colour without an alarm, edges that almost line up). "
        "Returned as text, or written to "
        "`path` (.svg). It is a sketch, not CODESYS's own rendering: lamps, "
        "switches and images are placeholders." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["visu"],
        "properties": {**_VISU, "path": {"type": "string", "description": "Write the SVG here."},
                       **_proj_arg()},
        "additionalProperties": False,
    },
    handler=_preview,
))


REGISTRY.register(ToolSpec(
    name="codesys.visu.screenshot",
    description=(
        "A picture of a visualization as CODESYS itself draws it: opens it in "
        "the CODESYS editor, saves that drawing as a PNG at `path` and closes "
        "the editor again. Look at the result to check a screen you built. "
        "It shows the design, not live values: placeholders such as `%2.1f` "
        "appear as written. Needs CODESYS running with its window (not "
        "headless); a visualization larger than the editor area is cut off "
        "and the result says so. `visu.preview` works without a window." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["visu", "path"],
        "properties": {**_VISU, "path": {"type": "string", "description": "Where to write the .png."},
                       "wait_ms": {"type": "integer", "default": 1500,
                                   "description": "Time for the editor to draw."},
                       **_proj_arg()},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "visu.screenshot", args, 120.0),
))
