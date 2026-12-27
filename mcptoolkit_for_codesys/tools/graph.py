"""Programs in ladder, function block diagram and sequential function chart.

CODESYS has no scripting calls for the content of a graphical program. These
tools write it as PLCopenXML (mcptoolkit_for_codesys/plcopen.py) and let
CODESYS import it, and read it back the same way.
"""
from __future__ import annotations

from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, error_envelope, format_result
from .. import plcopen

_NOTE = (" The program is replaced as a whole. Variables are declared in "
         "`declaration` (Structured Text, as in pou.set_text). Build afterwards. "
         "Tested on CODESYS V3.5 SP22.")


def _common(extra: dict) -> dict:
    return {
        "name": {"type": "string", "description": "Name of the program or function block."},
        "type": {"type": "string", "enum": ["program", "function_block"], "default": "program"},
        "declaration": {"type": "string",
                        "description": "The declaration, e.g. 'PROGRAM Motor\\nVAR\\n  xRun : BOOL;\\nEND_VAR'."},
        **extra,
        "overwrite": {"type": "boolean", "default": False,
                      "description": "Replace an existing object of that name."},
        "parent": {"type": "string", "description": "Folder or object to put it under. "
                                                    "Default: the application."},
        "application": {"type": "string"},
        "project_path": {"type": "string", "description": "Already-open project to target."},
    }


async def _write(ctx: ToolContext, args: dict[str, Any], build) -> str:
    args = dict(args or {})
    try:
        xml = build(args)
    except plcopen.DiagramError as exc:
        return error_envelope("ValidationError", str(exc))
    call = {k: args[k] for k in ("name", "declaration", "overwrite", "parent", "application",
                                 "project_path") if args.get(k) is not None}
    call["xml"] = xml
    return format_result(await ctx.ipc.call("pou.write_diagram", call, timeout_s=120.0))


_LOGIC = {"description": (
    "What the rung needs to be on. A variable name is a contact, 'NOT x' a "
    "normally closed one. {and: [...]} puts parts in series, {or: [...]} in "
    "parallel. {contact: x, edge: rising|falling}. {block: TON, instance: t1, "
    "inputs: {PT: 'T#2S'}} puts a function block in the rung; for other blocks "
    "than the standard timers, triggers and counters name the pins the rung "
    "passes through with `input` and `output`. Leave it out for a rung that is "
    "always on.")}

REGISTRY.register(ToolSpec(
    name="codesys.pou.write_ladder",
    description=(
        "Write a program in ladder diagram (LD) from a list of rungs. Each rung "
        "has `logic` and `coils`: a coil is a variable name or {coil, kind} with "
        "kind normal, negated, set or reset. Example rung, a motor latch: "
        "{logic: {and: [{or: ['xStart', 'xRun']}, 'NOT xStop']}, coils: ['xRun']}. "
        "A function block in a rung has one output; read the others as "
        "instance.PIN." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["name", "rungs"],
        "properties": _common({"rungs": {"type": "array", "minItems": 1, "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "comment": {"type": "string"},
                           "logic": _LOGIC,
                           "coils": {"type": "array", "minItems": 1,
                                     "items": {"description": "A variable name or {coil, kind}."}}},
            "required": ["coils"], "additionalProperties": False}}}),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _write(ctx, args, lambda a: plcopen.ladder(
        a.get("name"), a.get("rungs"), a.get("type") or "program")),
))

REGISTRY.register(ToolSpec(
    name="codesys.pou.write_fbd",
    description=(
        "Write a program in function block diagram (FBD) from a list of networks. "
        "Each network has `expr` and `assign`, the variable that takes the result. "
        "An expression is a variable or value, 'NOT x', {not: expr} or a block: "
        "{block: AND, inputs: [expr, ...]} for operators and functions, "
        "{block: TON, instance: t1, inputs: {IN: expr, PT: 'T#2S'}, "
        "outputs: {ET: tElapsed}} for a function block. `output` names the pin "
        "that feeds the next block (default Q for function blocks). Example: "
        "{assign: 'y', expr: {block: 'OR', inputs: [{block: 'AND', inputs: ['a', "
        "'NOT b']}, 'c']}}." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["name", "networks"],
        "properties": _common({"networks": {"type": "array", "minItems": 1, "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "comment": {"type": "string"},
                           "assign": {"type": "string"},
                           "expr": {"description": "A variable, a value, {not: ...} or {block: ...}."}},
            "required": ["expr"], "additionalProperties": False}}}),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _write(ctx, args, lambda a: plcopen.fbd(
        a.get("name"), a.get("networks"), a.get("type") or "program")),
))

REGISTRY.register(ToolSpec(
    name="codesys.pou.write_sfc",
    description=(
        "Write a program in sequential function chart (SFC) as one sequence: "
        "[{step: Init}, {transition: 'xStart'}, {step: Fill}, {transition: "
        "'rLevel > 90'}, {jump: Init}]. The first step is the initial one; a "
        "transition is a BOOL expression; the sequence ends by jumping to a step "
        "(to the first one when left out). Branches and step actions are not "
        "written: put what a step does in Structured Text that reads the step "
        "flag, e.g. `IF Filler.Fill.x THEN ...`, where Filler is this program." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["name", "sequence"],
        "properties": _common({"sequence": {"type": "array", "minItems": 2, "items": {
            "type": "object",
            "properties": {"step": {"type": "string"}, "transition": {"type": "string"},
                           "jump": {"type": "string"}},
            "additionalProperties": False}}}),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _write(ctx, args, lambda a: plcopen.sfc(
        a.get("name"), a.get("sequence"), a.get("type") or "program")),
))


async def _read(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    include_xml = bool(args.pop("include_xml", False))
    result = await ctx.ipc.call("pou.read_diagram", args, timeout_s=120.0)
    if result.status != "ok":
        return format_result(result)
    data = result.data or {}
    try:
        parsed = plcopen.parse(data.get("xml") or "", data.get("name"))
    except plcopen.DiagramError as exc:
        return error_envelope("ValidationError", str(exc))
    out: dict[str, Any] = {"path": data.get("path"), "declaration": data.get("declaration")}
    out.update(parsed)
    if include_xml:
        out["xml"] = data.get("xml")
    return format_result({"status": "ok", "data": out})


REGISTRY.register(ToolSpec(
    name="codesys.pou.read_diagram",
    description=(
        "Read a program written in a graphical language: ladder (LD), function "
        "block diagram (FBD), sequential function chart (SFC) or continuous "
        "function chart (CFC). Returns the language and, per network, the "
        "elements: each has an `id`, a `kind` (contact, coil, block, inVariable, "
        "outVariable, step, transition, ...) and `from`, the ids it is wired to. "
        "An SFC that is one line of steps also comes back as `sequence`, in the "
        "form pou.write_sfc takes. `include_xml` adds the PLCopenXML. Works by "
        "exporting the object; nothing is changed."
    ),
    input_schema={
        "type": "object", "required": ["target"],
        "properties": {"target": {"type": "string", "description": "Name or tree path of the program."},
                       "include_xml": {"type": "boolean", "default": False},
                       "project_path": {"type": "string"}},
        "additionalProperties": False,
    },
    handler=_read,
))
