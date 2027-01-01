"""Text lists, image pools, the Visualization Manager, alarms and trends.

Text lists and image pools use CODESYS's own scripting interface. The
manager settings, alarms and trends use the objects behind the CODESYS
editors, which CODESYS does not document for scripting.
"""
from __future__ import annotations

from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, format_result

_INTERNAL = (" Uses the objects behind the CODESYS editor, which CODESYS does not "
             "document for scripting: a version without them answers that it is "
             "not available. Tested on CODESYS V3.5 SP22.")


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float = 120.0) -> str:
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


def _common() -> dict:
    return {"project_path": {"type": "string", "description": "Already-open project to target."},
            "application": {"type": "string",
                            "description": "Which application, as Device/Application, when "
                                           "the project has several."}}


def _tool(name: str, op: str, description: str, properties: dict, required: list[str] | None = None,
          timeout: float = 120.0) -> None:
    REGISTRY.register(ToolSpec(
        name=name, description=description,
        input_schema={"type": "object", "required": required or [],
                      "properties": {**properties, **_common()},
                      "additionalProperties": False},
        # A read tool shows its object: a write over what the person changed
        # in it is allowed from then on (scripts/_shared.py, Person.SHOWS).
        handler=lambda ctx, args: _call(
            ctx, op, dict(args, _shown=True) if op.endswith(".read") else args, timeout),
    ))


# ---- text lists ------------------------------------------------------------
_tool("codesys.textlist.list", "textlist.list",
      "The text lists of the project, with their languages and number of rows. "
      "The text list of an alarm group is one of them.", {})

_tool("codesys.textlist.read", "textlist.read",
      "The rows of a text list: id, default text and translations.",
      {"textlist": {"type": "string", "description": "Name or tree path of the text list."}},
      ["textlist"])

_tool("codesys.textlist.write", "textlist.write",
      "Create a text list or change one: add rows, change texts, add languages and "
      "translations, remove rows. A row whose `id` exists is updated, any other is "
      "added; rows you do not name stay as they are. A visualization shows a text "
      "of a list by its id (dynamic texts), and translations make a screen "
      "switch language.",
      {"textlist": {"type": "string", "description": "Name of the text list; created when missing."},
       "languages": {"type": "array", "items": {"type": "string"},
                     "description": "Languages to add, such as de or fr."},
       "rows": {"type": "array", "items": {
           "type": "object", "required": ["id", "text"],
           "properties": {"id": {"type": "string"}, "text": {"type": "string"},
                          "translations": {"type": "object",
                                           "description": "Language -> text."}},
           "additionalProperties": False}},
       "remove": {"type": "array", "items": {"type": "string"}, "description": "Row ids to remove."}},
      ["textlist"])

# ---- image pools -----------------------------------------------------------
_tool("codesys.imagepool.read", "imagepool.read",
      "The image pools of the project and their images. Without `pool`, all of them.",
      {"pool": {"type": "string"}})

_tool("codesys.imagepool.set_image", "imagepool.set_image",
      "Put an image file into an image pool under an id; the pool is created when "
      "missing and an image with the same id is replaced. An Image element shows "
      "it with `image` set to the returned `use_as` (Pool.id). `link` is "
      "`embedded` (the default: the project carries the picture), `linked` or "
      "`embedded_and_linked`.",
      {"pool": {"type": "string"}, "id": {"type": "string"},
       "file": {"type": "string", "description": "Path of the image file (png, jpg, bmp, svg)."},
       "link": {"type": "string", "enum": ["embedded", "linked", "embedded_and_linked"],
                "default": "embedded"}},
      ["pool", "id", "file"])

_tool("codesys.imagepool.remove_image", "imagepool.remove_image",
      "Remove one image from an image pool. Elements that show it lose their picture.",
      {"pool": {"type": "string"}, "id": {"type": "string"}}, ["pool", "id"])

# ---- visualization manager -------------------------------------------------
_SETTINGS = {"type": "object", "description": "Setting name -> value, as visu.settings returns them."}

_tool("codesys.visu.settings", "visu.settings",
      "The settings of the Visualization Manager and of its WebVisu and TargetVisu "
      "objects: start visualization, client size and scaling, update rate, touch "
      "handling, buffer sizes. Also `user_groups`: the groups of the visualization "
      "user management, which the `access` of an element names." + _INTERNAL, {})

_tool("codesys.visu.set_settings", "visu.set_settings",
      "Change settings of the Visualization Manager (`manager`), WebVisu (`web`) "
      "and TargetVisu (`target`). `start_visu` sets the screen shown first in all "
      "three. Use the names `visu.settings` returns; `width` and `height` set the "
      "client size. Each value is read back, and the call fails when CODESYS did "
      "not keep it. `user_groups` adds groups to the visualization user "
      "management (and the user management itself when the application has "
      "none); a group that exists is left as it is and none is removed. No "
      "user is created and no password is set: that is done in CODESYS." + _INTERNAL,
      {"start_visu": {"type": "string", "description": "The visualization shown first."},
       "manager": _SETTINGS, "web": _SETTINGS, "target": _SETTINGS,
       "user_groups": {"type": "array", "minItems": 1, "items": {"type": "string"},
                       "description": "Names of user groups to add, e.g. "
                                      "[\"Operator\", \"Maintenance\"]."}})

# ---- alarms ----------------------------------------------------------------
_ALARM = {
    "type": "object", "required": ["id", "expression"],
    "properties": {
        "id": {"type": "string", "description": "The alarm's id in its group, and the id "
                                               "of its message in the group's text list."},
        "type": {"type": "string", "default": "digital",
                 "enum": ["digital", "upper_limit", "lower_limit", "change"]},
        "expression": {"type": "string", "description": "What is watched, e.g. PLC_PRG.xHigh."},
        "equals": {"description": "digital: the alarm is active while expression = this. Default TRUE."},
        "not_equal": {"description": "digital: active while expression <> this."},
        "limit": {"description": "upper_limit / lower_limit: the limit, a number or an expression."},
        "inclusive": {"type": "boolean", "description": "Active at the limit too (>= or <=)."},
        "hysteresis": {"description": "upper_limit / lower_limit: percent of the limit."},
        "class": {"type": "string", "default": "Error",
                  "description": "Alarm class. CODESYS creates Error, Warning and Info."},
        "message": {"type": "string", "description": "The text the operator reads."},
        "min_pending_time": {"type": "string", "description": "E.g. T#2S: the condition has to "
                                                             "hold this long."},
        "deactivation": {"type": "string", "description": "A BOOL variable that switches the alarm off."},
        "latch_variables": {"type": "array", "items": {"type": "string"}, "maxItems": 2,
                            "description": "Values recorded when the alarm comes."},
    },
    "additionalProperties": False,
}

_tool("codesys.alarm.read", "alarm.read",
      "The alarm configuration of an application: alarm classes, groups and their "
      "alarms with condition, class and message." + _INTERNAL, {})

_tool("codesys.alarm.write", "alarm.write",
      "Create or change alarms. The Alarm Configuration (with the classes Error, "
      "Warning and Info, the alarm storage and the alarm task) and the group are "
      "created when missing. An alarm whose `id` exists in the group is replaced; "
      "others stay. `classes` adds alarm classes or changes priority, acknowledge "
      "method (ACK, REP, REP_ACK, ACK_REP, ACK_REP_ACK) and archiving. Types: "
      "`digital` (a BOOL), `upper_limit`, `lower_limit`, `change`. Build afterwards: "
      "the expressions are checked by the compiler, not here. The scripting "
      "interface cannot place an alarm table on a screen; add that element in "
      "CODESYS." + _INTERNAL,
      {"group": {"type": "string", "description": "The alarm group; created when missing."},
       "alarms": {"type": "array", "items": _ALARM},
       "remove": {"type": "array", "items": {"type": "string"}, "description": "Alarm ids to remove."},
       "classes": {"type": "array", "items": {
           "type": "object", "required": ["name"],
           "properties": {"name": {"type": "string"},
                          "priority": {"type": "integer", "minimum": 0, "maximum": 255},
                          "acknowledge": {"type": "string",
                                          "enum": ["ACK", "REP", "REP_ACK", "ACK_REP", "ACK_REP_ACK"]},
                          "archiving": {"type": "boolean"}},
           "additionalProperties": False}}})

# ---- trends ----------------------------------------------------------------
_tool("codesys.trend.read", "trend.read",
      "The trend recordings of an application: task, recorded variables, storage "
      "interval." + _INTERNAL, {})

_tool("codesys.trend.write", "trend.write",
      "Create or change a trend recording: which task records and which variables. "
      "The Trend Recording Manager (with its task) and the recording are created "
      "when missing. A variable that is already recorded is updated; others stay. "
      "A trend uses the visualization libraries: the application compiles with "
      "one only once it has a visualization. Build afterwards. The scripting interface cannot place a trend element on a "
      "screen; add that element in CODESYS." + _INTERNAL,
      {"trend": {"type": "string", "description": "Name of the trend recording."},
       "task": {"type": "string", "description": "The task that records. Needed for a new "
                                                "recording when the application has several."},
       "variables": {"type": "array", "items": {
           "type": "object", "required": ["variable"],
           "properties": {"variable": {"type": "string", "description": "E.g. PLC_PRG.rLevel."},
                          "description": {"type": "string"},
                          "color": {"description": "'#RRGGBB', [r, g, b] or a name."}},
           "additionalProperties": False}},
       "remove": {"type": "array", "items": {"type": "string"},
                  "description": "Variables to stop recording."},
       "condition": {"type": "string", "description": "Record only while this BOOL expression is TRUE."},
       "store_every_ms": {"type": "integer", "minimum": 1,
                          "description": "How often the recording is written to its file."}},
      ["trend"])
