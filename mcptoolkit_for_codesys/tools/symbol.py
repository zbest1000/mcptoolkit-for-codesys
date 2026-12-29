"""Symbol Configuration MCP tools.

The script API only lets you create the configuration object and toggle its
top-level flags (comments export, OPC-UA support). Which variables are exported
is controlled by the `{attribute 'symbol' := ...}` pragma in declarations, so
`symbol.exported` and `symbol.set` read and edit those pragmas.
"""
from __future__ import annotations

from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, format_result


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float = 60.0) -> str:
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


def _common() -> dict:
    return {
        "project_path": {"type": "string"},
        "application": {
            "type": "string",
            "description": (
                "Which application: its name, its device's name, or "
                "`Device/Application`. Needed when the project has several; "
                "a name that fits more than one is refused."
            ),
        },
    }


REGISTRY.register(ToolSpec(
    name="codesys.symbol.create_config",
    description=(
        "Add a Symbol Configuration under the application (the symbol set "
        "exposed for OPC-UA / external comms). `export_comments` and "
        "`support_opc_ua` default true. Idempotent: if one already exists it's "
        "returned (pass `force: true` to add another).\n"
        "\n"
        "Selecting WHICH variables are exported is done with the declaration "
        "pragma `{attribute 'symbol' := 'readwrite'}` (or 'read'/'write'/'none'). "
        "Set it with `symbol.set`, which never doubles a pragma; the "
        "configuration collects the marked symbols at build time. SP22 has "
        "no per-symbol scripting API."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "export_comments": {"type": "boolean", "default": True},
            "support_opc_ua": {"type": "boolean", "default": True},
            "force": {
                "type": "boolean",
                "default": False,
                "description": "Add a new config even if one already exists.",
            },
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "symbol.create_config", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.symbol.list",
    description=(
        "List the symbol configurations under the application, with their "
        "names and GUIDs. Use to check whether one exists before "
        "`symbol.create_config`."
    ),
    input_schema={
        "type": "object",
        "properties": _common(),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "symbol.list", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.symbol.exported",
    description=(
        "List the variables marked for symbol export (OPC UA / comms) and "
        "their access (read / write / readwrite / none), per POU or GVL, "
        "across the project or for one `target`. Reads the "
        "`{attribute 'symbol' := ...}` pragmas in the declarations, which is "
        "what the symbol configuration collects at the next build. "
        "`whole_object` is a pragma that exports every variable of the object."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "One POU/GVL; default the whole project."},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "symbol.exported", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.symbol.set",
    description=(
        "Set, change or clear the symbol export of variables in one POU/GVL "
        "without rewriting its declaration. `access` is read / write / "
        "readwrite (default) / none, or `remove` to take the pragma away. "
        "Give `name` or `names` for variables; give neither to mark the whole "
        "object (an empty `names` list is refused). A pragma applies to a "
        "whole declaration line, so for `a, b : BOOL;` name both or give each "
        "a line of its own. An existing pragma is replaced, never doubled. Returns "
        "before/after per symbol. Needs a symbol configuration "
        "(`symbol.create_config`) and a build to take effect."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "POU or GVL name."},
            "name": {"type": "string", "description": (
                "One variable. Leave it out for the whole object; an empty "
                "name is refused.")},
            "names": {"type": "array", "items": {"type": "string"}, "description": "Several variables."},
            "access": {
                "type": "string",
                "enum": ["read", "write", "readwrite", "none", "remove"],
                "default": "readwrite",
            },
            "project_path": {"type": "string"},
        },
        "required": ["target"],
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "symbol.set", args, 30.0),
))
