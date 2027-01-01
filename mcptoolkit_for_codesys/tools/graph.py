"""Programs in ladder, function block diagram, sequential function chart and
continuous function chart.

CODESYS has no scripting calls for the content of a graphical program. These
tools write it as PLCopenXML (mcptoolkit_for_codesys/plcopen.py) and let
CODESYS import it, and read it back the same way.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, error_envelope, format_result
from .. import diagram_edit, plcopen

_NOTE = (" Variables are declared in `declaration` (Structured Text, as in "
         "pou.set_text). With `overwrite` the diagram is replaced as a whole. "
         "Methods, properties and actions under the program that its old chart "
         "did not use are kept, and so is the declaration when `declaration` is "
         "left out. A function block is not replaced by a program, or the "
         "other way round, unless `declaration` is given: pass `type` as the "
         "object is. The write is checked before the old program is given up: "
         "what CODESYS reports during the import is collected, and the program "
         "is read back and compared with what was sent, element for element. "
         "On an error, or when CODESYS kept anything other than what was sent, "
         "the call fails (error_kind DiagramNotKept names the first "
         "differences) and nothing is changed: an existing program stays as it "
         "was, with everything under it. `keep_if_different: true` keeps what "
         "CODESYS made anyway; `same_as_sent` is false then and `warnings` "
         "names the differences. "
         "The result has `warnings` from CODESYS, `kept` (objects carried over) "
         "and `removed_with_old_chart` (step code of the old chart, with its "
         "text). Build afterwards. Tested on CODESYS V3.5 SP22, SP20 and SP19.")


def _common(extra: dict) -> dict:
    return {
        "name": {"type": "string", "description": "Name of the program or function block."},
        "type": {"type": "string", "enum": ["program", "function_block"], "default": "program"},
        "declaration": {"type": "string",
                        "description": "The declaration, e.g. 'PROGRAM Motor\\nVAR\\n  xRun : BOOL;\\nEND_VAR'."},
        **extra,
        "overwrite": {"type": "boolean", "default": False,
                      "description": "Replace an existing object of that name."},
        "keep_if_different": {
            "type": "boolean", "default": False,
            "description": "Keep the diagram even when CODESYS kept something other than "
                           "what was sent. Without it such a write fails and the program "
                           "that was there stays."},
        "parent": {"type": "string", "description": "Folder or object to put it under. "
                                                    "Default: the application."},
        "application": {"type": "string"},
        "project_path": {"type": "string", "description": "Already-open project to target."},
    }


def _first_difference(sent: Any, kept: Any, where: str) -> str | None:
    """Where two write forms first differ, as a sentence."""
    if isinstance(sent, list) and isinstance(kept, list):
        for i, (a, b) in enumerate(zip(sent, kept)):
            found = _first_difference(a, b, "%s[%d]" % (where, i))
            if found:
                return found
        if len(sent) != len(kept):
            return "%s has %d items as sent and %d as kept." % (where, len(sent), len(kept))
        return None
    if isinstance(sent, dict) and isinstance(kept, dict):
        for key in sorted(set(sent) | set(kept)):
            if key not in kept:
                return "%s.%s was sent and is not in what was kept." % (where, key)
            if key not in sent:
                return "%s.%s was not sent and is in what was kept." % (where, key)
            found = _first_difference(sent[key], kept[key], "%s.%s" % (where, key))
            if found:
                return found
        return None
    if isinstance(sent, str) and isinstance(kept, str):
        # Code and conditions: the same but for line ends and the space around.
        sent, kept = sent.replace("\r\n", "\n").strip(), kept.replace("\r\n", "\n").strip()
    return None if sent == kept else "%s was sent as %r and kept as %r." % (where, sent, kept)


def sfc_same(sent: str, kept: str) -> list[str]:
    """What differs between a chart as it was sent and as CODESYS kept
    it: both are read into the form pou.write_sfc takes and compared,
    with every condition, time, qualifier, action name, action code and
    flag. Empty when they are the same."""
    a, b = plcopen.parse(sent), plcopen.parse(kept)
    if b.get("language") != "SFC":
        return ["What was kept is not a sequential function chart."]
    if not a.get("editable"):
        return ["What was sent does not read back in the write form, so the two cannot be "
                "compared: %s" % " ".join(a.get("not_represented") or [])]
    if not b.get("editable"):
        return ["What CODESYS kept does not read back in the write form: %s"
                % " ".join(b.get("not_represented") or [])]
    out = []
    for key in ("sequence", "flags"):
        found = _first_difference(a.get(key) or [], b.get(key) or [], key)
        if found:
            out.append(found)
    return out


# How many differences an error or a warning names.
_NAMED = 5


def _named(differences: list[str]) -> str:
    """The first differences, and how many more there are."""
    text = " ".join(differences[:_NAMED])
    more = len(differences) - _NAMED
    if more > 0:
        text += " And %d more." % more
    return text


# Take-backs that were sent without waiting for their answer.
_SENT_OFF: set = set()


def _take_back_unwaited(ctx: ToolContext, finish: dict[str, Any]) -> None:
    """Tell CODESYS to take a held write back, without waiting: the call
    that held it was cancelled. If this does not get through, the watcher
    takes the write back itself before its next command."""
    async def go() -> None:
        with contextlib.suppress(Exception):
            await ctx.ipc.call("pou.finish_diagram", dict(finish, commit=False), timeout_s=30.0)
    try:
        task = asyncio.ensure_future(go())
    except RuntimeError:        # no running loop any more
        return
    _SENT_OFF.add(task)
    task.add_done_callback(_SENT_OFF.discard)


async def _send(ctx: ToolContext, args: dict[str, Any], xml: str, same, notes: list[str],
                word: str, check=None, added=None) -> str:
    """Write `xml`, and let the exact comparison decide whether it stays.

    Two commands, with no other command of this server between them:

    1. pou.write_diagram with `hold`. CODESYS imports the diagram, checks
       what it reports and how much it kept, and returns its export. The
       program that was there before is set aside, not given up.
    2. The export is compared here with what was sent (`same`), and
       pou.finish_diagram keeps the write or takes it back.

    When the second command never comes, the watcher takes the write back
    itself: before its next command, after a minute, or when it stops.

    For a change of one part: `check` gets the held answer, with the native
    export of the new program, and returns further differences. `added` gets
    it too and returns what goes into the result. Such a write has no
    keep_if_different.
    """
    # expect_digest: set by a revert from the review. The watcher writes
    # only over an object that still has this mark.
    call = {k: args[k] for k in ("name", "declaration", "overwrite", "parent", "application",
                                 "project_path", "expect_digest") if args.get(k) is not None}
    call["xml"] = xml
    token = uuid.uuid4().hex
    call["hold"] = token
    if check is not None:
        call["native"] = True
    finish: dict[str, Any] = {"token": token}
    if args.get("project_path"):
        finish["project_path"] = args["project_path"]
    keep_anyway = bool(args.get("keep_if_different"))
    together = getattr(ctx.ipc, "together", None)
    async with (together() if together is not None else contextlib.nullcontext()):
        try:
            result = await ctx.ipc.call("pou.write_diagram", call, timeout_s=120.0)
        except asyncio.CancelledError:
            _take_back_unwaited(ctx, finish)
            raise
        except Exception:
            # No answer. If CODESYS still gets to the write it is held there:
            # this takes it back as soon as it is. Without it the watcher
            # does the same before its next command.
            with contextlib.suppress(Exception):
                await ctx.ipc.call("pou.finish_diagram", dict(finish, commit=False),
                                   timeout_s=30.0)
            raise
        if result.status != "ok":
            return format_result(result)
        held = dict(result.data or {})
        if held.get("held") != token:
            # A watcher from before held writes: it has written the diagram
            # for good and nothing compared it.
            held["same_as_sent"] = None
            held["warnings"] = list(held.get("warnings") or []) + [
                "The CODESYS side runs an older version of the scripts and wrote the %s "
                "without holding it, so it was not compared with what was sent. Restart "
                "CODESYS: codesys.build.force_recompile restarts a CODESYS this server "
                "started. Otherwise ask the user to close CODESYS and start it again "
                "through this server. Then write again." % word]
            if notes:
                held["notes"] = notes
            result = result.model_dump()
            result["data"] = held
            return format_result(result)
        # Every network with what was sent: elements, wires, negations,
        # edges, titles, comments and labels. A sequential chart: the write
        # form of both, with conditions, times, qualifiers, action code and
        # flags. A continuous chart: every element and attribute.
        try:
            differences = list(same(xml, held.get("xml") or ""))
            if check is not None:
                differences.extend(check(held))
        except Exception as exc:  # a comparison that failed did not show them equal
            differences = ["The comparison failed (%s: %s)." % (type(exc).__name__, exc)]
        keep = keep_anyway or not differences
        try:
            done = await ctx.ipc.call("pou.finish_diagram", dict(finish, commit=keep),
                                      timeout_s=120.0)
        except asyncio.CancelledError:
            # Withdrawn before CODESYS took it, the write is still held:
            # this takes it back. If CODESYS has it already, this finds
            # nothing held and changes nothing.
            _take_back_unwaited(ctx, finish)
            raise
        except Exception as exc:
            return error_envelope(
                "DiagramNotFinished",
                "The %s was imported and is held in CODESYS, and the command that %s did not "
                "get an answer (%s: %s). CODESYS takes a held write back before its next "
                "command and at the latest after a minute; the program that was there before "
                "is in place again then, and the result of the next command says so. If the "
                "command did arrive, the write is %s. Read the program with "
                "codesys.pou.read_diagram to see which, then write again if needed."
                % (word, "keeps it" if keep else "takes it back", type(exc).__name__, exc,
                   "kept" if keep else "taken back"),
                differences=differences[:_NAMED])
    if not keep:
        if done.status == "ok":
            state = (done.data or {}).get("state") or ""
            clean = bool((done.data or {}).get("clean"))
            then = ((" Change what differs and write again, or pass keep_if_different: true to "
                     "keep what CODESYS makes of it." if check is None else
                     " Change the operation, or make the change in the CODESYS editor.")
                    if clean else
                    " The write could NOT be taken back cleanly: do what the last sentences "
                    "say before writing again.")
        else:
            # The watcher answers with a traceback; its last line is the message.
            lines = [ln.strip() for ln in (done.error or "").splitlines() if ln.strip()]
            state = lines[-1] if lines else "CODESYS gave no reason."
            for prefix in ("RuntimeError: ", "Exception: "):
                if state.startswith(prefix):
                    state = state[len(prefix):]
            clean = False
            then = (" That is what CODESYS answered when it was told to take the write back. "
                    "Read the program with codesys.pou.read_diagram to see how it stands "
                    "before writing again.")
        return error_envelope(
            "DiagramNotKept",
            "CODESYS did not keep the %s as it was sent, so it was not written. %s %s%s"
            % (word, _named(differences), state, then),
            differences=differences[:_NAMED], difference_count=len(differences),
            taken_back=clean)
    if done.status != "ok":
        # Keeping it failed: the watcher has put things back and says how
        # the project stands.
        return format_result(done)
    data = dict(done.data or {})
    if notes:
        # What was written in another way than it was given.
        data["notes"] = notes
    data["same_as_sent"] = not differences
    if added is not None:
        data.update(added(held))
    if differences:
        data["warnings"] = list(data.get("warnings") or []) + [
            "CODESYS did not keep the %s exactly as it was sent. It was kept because "
            "keep_if_different was passed. %s" % (word, _named(differences))]
    result = done.model_dump()
    result["data"] = data
    return format_result(result)


async def _write(ctx: ToolContext, args: dict[str, Any], build, notes_of=None,
                 compare: Any = False) -> str:
    args = dict(args or {})
    try:
        xml = build(args)
    except plcopen.DiagramError as exc:
        return error_envelope("ValidationError", str(exc))
    notes = notes_of(args) if notes_of is not None else []
    same = sfc_same if compare == "sfc" else plcopen.diagram_same
    return await _send(ctx, args, xml, same, notes, "diagram")


_BOX_OUTPUTS = "`outputs` {PIN: variable} writes other outputs of the box to variables."

_LOGIC = {"description": (
    "What the rung needs to be on. A variable name is a contact, 'NOT x' a "
    "normally closed one. {and: [...]} puts parts in series, {or: [...]} in "
    "parallel; both nest to any depth. {contact: x, negated: true, edge: "
    "rising|falling}. {block: TON, instance: t1, inputs: {PT: 'T#2S'}, "
    "outputs: {ET: tElapsed}} puts a function block in the rung; for other "
    "function blocks than the standard timers, triggers and counters name "
    "the pins the rung passes through with `input` and `output`. A box "
    "without an instance takes the rung at EN and ENO, which is checked "
    "with operators: {block: ADD, inputs: {In1: n, In2: 1}, outputs: {Out1: "
    "n}} adds while the rung is on. An input of a box is a variable, a value, "
    "'NOT x' or {not: value}. " + _BOX_OUTPUTS + " Leave `logic` out for a rung "
    "that is always on.")}

REGISTRY.register(ToolSpec(
    name="codesys.pou.write_ladder",
    description=(
        "Write a program in ladder diagram (LD) from a list of rungs. Each rung "
        "has `logic` and what it ends in: `coils`, `jump` or `return`. A coil is "
        "a variable name or {coil, kind} with kind normal, negated, set or "
        "reset. Example rung, a motor latch: "
        "{logic: {and: [{or: ['xStart', 'xRun']}, 'NOT xStop']}, coils: ['xRun']}. "
        "`jump: Name` goes on at the rung with `label: Name` when the rung is "
        "on, and leaves out the rungs between. `return: true` leaves the "
        "program when the rung is on. A function block in a rung has one "
        "output that carries the rung on; the others are written to variables "
        "with `outputs`. Every problem in the rungs is reported at once, each "
        "with its place. After the write the diagram is read back; "
        "`same_as_sent` is true when CODESYS kept every rung as sent. "
        "pou.read_diagram returns `rungs` in this form." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["name", "rungs"],
        "properties": _common({"rungs": {"type": "array", "minItems": 1, "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "comment": {"type": "string"},
                           "label": {"type": "string",
                                     "description": "A name a `jump` of another rung goes to."},
                           "logic": _LOGIC,
                           "coils": {"type": "array", "minItems": 1,
                                     "items": {"description": "A variable name or {coil, kind}."}},
                           "jump": {"type": "string", "description": (
                               "In place of coils: the label of the rung to go on at.")},
                           "return": {"type": "boolean", "description": (
                               "In place of coils: true leaves the program.")}},
            "additionalProperties": False}}}),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _write(ctx, args, lambda a: plcopen.ladder(
        a.get("name"), a.get("rungs"), a.get("type") or "program"), compare=True),
))

REGISTRY.register(ToolSpec(
    name="codesys.pou.write_fbd",
    description=(
        "Write a program in function block diagram (FBD) from a list of networks. "
        "Each network has `expr` and `assign`, the variable that takes the result "
        "(a list of variables when several take it). An expression is a variable "
        "or value, 'NOT x', {not: expr}, {edge: rising|falling, of: variable} "
        "at an input of a box, or a block: {block: AND, inputs: [expr, ...]} "
        "for operators, {block: MyFunction, inputs: {nIn: expr}, output: "
        "MyFunction} for a function of the project (its result has the name of "
        "the function), {block: TON, instance: t1, inputs: {IN: expr, PT: "
        "'T#2S'}, outputs: {ET: tElapsed}} for a function block. `output` names "
        "the pin that feeds the next block (default Q for function blocks). An "
        "in-out pin of a function block is given among `inputs`. " + _BOX_OUTPUTS +
        " `pins` lists the output pins the box shows, in order, when that is "
        "more than the ones in use. Example: {assign: 'y', expr: {block: 'OR', inputs: [{block: 'AND', "
        "inputs: ['a', 'NOT b']}, 'c']}}. `store: set` or `reset` writes the "
        "variable only when the result is TRUE. In place of `assign`, `jump: "
        "Name` goes on at the network with `label: Name` when the result is "
        "TRUE, and `return: true` leaves the program. A function block call "
        "needs none of them. EN and ENO are not written in this language: "
        "CODESYS does not keep them from a file. Every problem in the networks "
        "is reported at once, each with its place. After the write the diagram "
        "is read back; `same_as_sent` is true when CODESYS kept every network "
        "as sent. pou.read_diagram returns `fbd_networks` in this form." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["name", "networks"],
        "properties": _common({"networks": {"type": "array", "minItems": 1, "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "comment": {"type": "string"},
                           "label": {"type": "string",
                                     "description": "A name a `jump` of another network goes to."},
                           "assign": {"description": (
                               "The variable that takes the result, or a list of variables.")},
                           "store": {"type": "string", "enum": ["set", "reset"]},
                           "jump": {"type": "string"},
                           "return": {"type": "boolean"},
                           "expr": {"description": (
                               "A variable, a value, {not: ...}, {edge, of} or {block: ...}.")}},
            "required": ["expr"], "additionalProperties": False}}}),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _write(ctx, args, lambda a: plcopen.fbd(
        a.get("name"), a.get("networks"), a.get("type") or "program"), compare=True),
))

_SFC_CODE = {"description": (
    "Structured Text. Or {name, code} to give the action a name; one name is "
    "one action.")}
_SFC_ITEM = {
    "type": "object",
    "properties": {
        "step": {"type": "string"},
        "initial": {"type": "boolean", "description": (
            "The step the chart starts in. Default: the first step. One step only, "
            "and not inside a branch.")},
        "entry": dict(_SFC_CODE, description="Run once when the step becomes active. "
                      + _SFC_CODE["description"]),
        "exit": dict(_SFC_CODE, description="Run once when the step is left. "
                     + _SFC_CODE["description"]),
        "min": {"type": "string", "description": (
            "Shortest time the step stays active, for example T#2S. The step is not "
            "left before, whatever its transition says.")},
        "max": {"type": "string", "description": (
            "Longest time the step is meant to be active, for example T#30S. Past it "
            "SFCError comes on. Needs the flags SFCEnableLimit and SFCError, and "
            "SFCEnableLimit set to TRUE.")},
        "actions": {"type": "array", "items": {
            "type": "object",
            "properties": {"qualifier": {"type": "string", "default": "N", "enum": [
                               "N", "S", "R", "P", "L", "D", "SD", "DS", "SL", "P0", "P1"]},
                           "time": {"type": "string", "description": (
                               "For L, D, SD, DS and SL: a time such as T#5S.")},
                           "code": {"type": "string", "description": (
                               "Structured Text. Needed, except for a named action "
                               "that another step gives the code for.")},
                           "name": {"type": "string", "description": (
                               "Name of the action. Default: made from the step. One "
                               "name is one action: steps that give the same name use "
                               "the same action.")}},
            "additionalProperties": False}},
        "transition": {"type": "string"},
        "jump": {"type": "string"},
        "alternative": {"type": "array", "minItems": 2, "description": "Paths; each is a list of items like this one.",
                        "items": {"type": "array", "minItems": 1, "items": {"type": "object"}}},
        "parallel": {"type": "array", "minItems": 2, "description": "Paths; each is a list of items like this one.",
                     "items": {"type": "array", "minItems": 1, "items": {"type": "object"}}},
    },
    "additionalProperties": False,
}

def _with_bases(face: dict[str, Any], row: dict[str, Any]) -> dict[str, Any] | None:
    """The pins of a function block that extends another: those of its
    bases in front of its own, the first base first. None when a base is
    not known, or the bases do not lead up to the type."""
    bases = row.get("bases")
    if row.get("base_not_found") or not isinstance(bases, list) or not bases:
        return None
    chain = []
    for base in bases:
        above = plcopen.interface_of(base.get("declaration") or "") if isinstance(base, dict) else None
        if above is None or above["kind"] != "function_block":
            return None
        chain.append(above)
    chain.append(face)
    if chain[0].get("extends"):
        return None
    for above, below in zip(chain, chain[1:]):
        if (below.get("extends") or "").split(".")[-1].lower() != above["name"].lower():
            return None
    out = dict((k, v) for k, v in face.items() if k != "extends")
    for key in ("inputs", "outputs", "in_outs"):
        out[key] = []
        for part in chain:
            out[key].extend(p for p in part[key] if p.lower() not in [q.lower() for q in out[key]])
    return out


def _interfaces(found: dict[str, Any]) -> dict[str, Any]:
    """What the watcher found about the types of a chart, as pins. A
    function block that extends another gets the pins of its bases in
    front of its own. When a base could not be read the type keeps
    `extends`, and the writer then does not check its pins."""
    out: dict[str, Any] = {}
    for name, row in (found or {}).items():
        if not isinstance(row, dict):
            continue
        if row.get("declaration"):
            face = plcopen.interface_of(row["declaration"])
            if face is not None:
                out[name] = (_with_bases(face, row) or face) if face.get("extends") else face
        elif row.get("kind"):
            out[name] = {"kind": row["kind"], "inputs": row.get("inputs") or [],
                         "outputs": row.get("outputs") or [], "in_outs": row.get("in_outs") or []}
    return out


async def _write_cfc(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Write a chart. The pins of types that are not standard function
    blocks are asked from the project first, and what CODESYS kept is
    compared with what was sent before the write is kept."""
    args = dict(args or {})
    chart = args.get("chart")
    interfaces: dict[str, Any] = {}
    names = plcopen.cfc_types(chart)
    if names:
        asked = {"types": names}
        if args.get("project_path"):
            asked["project_path"] = args["project_path"]
        found = await ctx.ipc.call("pou.interface", asked, timeout_s=60.0)
        if found.status == "ok":
            interfaces = _interfaces((found.data or {}).get("types") or {})
    try:
        xml, notes = plcopen.cfc_written(args.get("name"), chart, args.get("type") or "program",
                                         interfaces)
    except plcopen.DiagramError as exc:
        return error_envelope("ValidationError", str(exc))
    return await _send(ctx, args, xml, plcopen.cfc_same, notes, "chart")


_PLACE = {
    "page": {"type": "integer", "minimum": 1, "description": "Page, from 1. Needs `pages`."},
    "x": {"type": "integer", "minimum": 0, "description": (
        "Place in grid units, with `y`. On a page it counts from the left edge of the "
        "page, margin included. Left out: placed automatically.")},
    "y": {"type": "integer", "minimum": 0},
}
_AREA = {"area": {"type": "string", "enum": ["left", "content", "right"], "description": (
    "Part of the page: a margin or the content area between them. Default: left for "
    "what is read, right for what is written.")}}
_ORDER = {"order": {"type": "integer", "minimum": 1, "description": (
    "Place in the run order. Give it for every box, output, jump, label and return, "
    "or for none.")}}
_PINS = {"type": "array", "items": {"type": "string"}}

REGISTRY.register(ToolSpec(
    name="codesys.pou.write_cfc",
    description=(
        "Write a program in continuous function chart (CFC) from boxes and "
        "wires. `chart.blocks` lists the boxes: {id, type} for an operator or a "
        "function (AND, ADD, GT, SEL, ...), {id, type, instance} for a function "
        "block (the instance is declared in `declaration`). `chart.wires` is a "
        "list of {from, to}. An end is the id of an element, with a pin for a "
        "box: 'ton1.Q' is an output of the box ton1, 'ton1' its Q (Q1 for RS "
        "and SR), 'and1' the result of an operator or function, 'ton1.IN' an "
        "input, 'and1.In1' the first input of an operator. Any other text is a "
        "variable or a value that is read ('xStart', 'T#2S', '42', 'GVL.rLevel') "
        "or, as `to`, the variable that is written. Example: {blocks: [{id: "
        "'and1', type: 'AND'}, {id: 'ton1', type: 'TON', instance: 'tonDelay'}], "
        "wires: [{from: 'xA', to: 'and1.In1'}, {from: 'xB', to: 'and1.In2'}, "
        "{from: 'and1', to: 'ton1.IN'}, {from: 'T#2S', to: 'ton1.PT'}, {from: "
        "'ton1.Q', to: 'xOut'}]}. "
        "Pins: the standard function blocks (TON, TOF, TP, CTU, CTD, CTUD, "
        "R_TRIG, F_TRIG, RS, SR) get all their pins, in the order they are "
        "declared, and a pin they do not have is refused with the names they "
        "have. The pins of any other type are read from the project: a "
        "function block or function of the project, or of a library once the "
        "project has been built. The inputs of a function have the names of "
        "its parameters. When a type is not found, the pins the chart gives are "
        "written and `notes` says so. `inputs` and `outputs` on a box list the "
        "pins to show. `en: true` gives an operator or function block the pins "
        "EN and ENO. A function block of the project that extends another "
        "shows the pins of its base in front of its own. A wire can be negated at the pin it goes into: {from, to, "
        "negate: true}. "
        "More elements, each with an `id` for the wires: `inputs` [{id, "
        "expression}] for one variable that feeds several pins (`negate: true` "
        "inverts it), `outputs` [{id, expression}] (`store: set` or `reset` "
        "writes only when the signal is TRUE), `comments` [{text}], `marks` "
        "[{id, name}]. Two marks of one name are joined: the one a wire goes "
        "into is the source, the one wires come out of is the sink. `returns` "
        "[{id}] leaves the program when the wire into it is TRUE; `jumps` "
        "[{id, label}] and `labels` [{id, label}] skip what runs between them. "
        "Pages: `pages` [{name, width, height, margin}] makes the chart "
        "page-oriented, and each element takes a `page`. A wire stays on its "
        "page; a signal crosses pages through a pair of marks. What is read "
        "stands in the left margin, what is written in the right one. "
        "Places: every element takes `x` and `y`; the rest is placed "
        "automatically, in columns from left to right, with sizes from the "
        "width of the text, and nothing on top of anything else. Refused, with "
        "every problem named at once: given places that overlap or lie outside "
        "the page or its area, a chart that does not fit its page, a wire "
        "across pages. "
        "Run order: by the flow of the signals, or the `order` given on every "
        "box, output, jump, label and return. A chart with a jump, a label or "
        "a return needs `order`. A loop is cut at the box of the loop furthest "
        "to the top left and `notes` says where. After the write the chart is read back; "
        "`same_as_sent` is true when CODESYS kept every element as sent." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["name", "chart"],
        "properties": _common({"chart": {
            "type": "object",
            "properties": {
                "pages": {"type": "array", "minItems": 1, "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}, "description": {"type": "string"},
                                   "width": {"type": "integer", "minimum": 24, "default": 72},
                                   "height": {"type": "integer", "minimum": 8, "default": 96},
                                   "margin": {"type": "integer", "minimum": 2, "default": 12,
                                              "description": "Width of each of the two margins."}},
                    "additionalProperties": False}},
                "blocks": {"type": "array", "items": {
                    "type": "object", "required": ["id", "type"],
                    "properties": {"id": {"type": "string"}, "type": {"type": "string"},
                                   "instance": {"type": "string"},
                                   "en": {"type": "boolean", "description": "Add the pins EN and ENO."},
                                   "inputs": dict(_PINS, description=(
                                       "The input pins to show, in this order. Default: all. "
                                       "For an operator [In1, In2, ...]; then a pin may stay "
                                       "without a wire.")),
                                   "outputs": dict(_PINS, description="The output pins to show."),
                                   "in_outs": dict(_PINS, description="The in-out pins to show."),
                                   **_ORDER, **_PLACE},
                    "additionalProperties": False}},
                "inputs": {"type": "array", "items": {
                    "type": "object", "required": ["id", "expression"],
                    "properties": {"id": {"type": "string"},
                                   "expression": {"type": "string",
                                                  "description": "The variable or value that is read."},
                                   "negate": {"type": "boolean"}, **_AREA, **_PLACE},
                    "additionalProperties": False}},
                "outputs": {"type": "array", "items": {
                    "type": "object", "required": ["id", "expression"],
                    "properties": {"id": {"type": "string"},
                                   "expression": {"type": "string",
                                                  "description": "The variable that is written."},
                                   "store": {"type": "string", "enum": ["set", "reset"]},
                                   **_ORDER, **_AREA, **_PLACE},
                    "additionalProperties": False}},
                "marks": {"type": "array", "items": {
                    "type": "object", "required": ["id", "name"],
                    "properties": {"id": {"type": "string"}, "name": {"type": "string"},
                                   "kind": {"type": "string", "enum": ["source", "sink"],
                                            "description": "Default: by its wires."},
                                   **_AREA, **_PLACE},
                    "additionalProperties": False}},
                "jumps": {"type": "array", "items": {
                    "type": "object", "required": ["id", "label"],
                    "properties": {"id": {"type": "string"}, "label": {"type": "string"},
                                   **_ORDER, **_PLACE},
                    "additionalProperties": False}},
                "labels": {"type": "array", "items": {
                    "type": "object", "required": ["id", "label"],
                    "properties": {"id": {"type": "string"}, "label": {"type": "string"},
                                   **_ORDER, **_PLACE},
                    "additionalProperties": False}},
                "returns": {"type": "array", "items": {
                    "type": "object", "required": ["id"],
                    "properties": {"id": {"type": "string"}, **_ORDER, **_PLACE},
                    "additionalProperties": False}},
                "comments": {"type": "array", "items": {
                    "type": "object", "required": ["text"],
                    "properties": {"id": {"type": "string"}, "text": {"type": "string"}, **_PLACE},
                    "additionalProperties": False}},
                "wires": {"type": "array", "items": {
                    "type": "object", "required": ["from", "to"],
                    "properties": {"from": {"type": "string"}, "to": {"type": "string"},
                                   "negate": {"type": "boolean", "description": (
                                       "Invert the signal at the pin or output it goes into.")}},
                    "additionalProperties": False}},
            },
            "additionalProperties": False}}),
        "additionalProperties": False,
    },
    handler=_write_cfc,
))

REGISTRY.register(ToolSpec(
    name="codesys.pou.write_sfc",
    description=(
        "Write a program in sequential function chart (SFC): [{step: Init}, "
        "{transition: 'xStart'}, {step: Fill}, {transition: 'rLevel > 90'}, "
        "{jump: Init}]. The first step is the initial one, or the one step with "
        "`initial: true`. A transition is a BOOL expression; the chart ends by "
        "jumping to a step (to the first one when left out). A step can carry "
        "code: `entry` and `exit` are Structured Text that runs once when the "
        "step becomes active and when it is left, and `actions` is a list of "
        "{qualifier, code}. Qualifiers: N (while active), S (set), R (reset), P "
        "(once), and with a `time` such as T#5S: L (for at most that long), D "
        "(after that long), SD and DS (stored and delayed, in either order) and "
        "SL (stored, for that long). P1 and P0 are written as the entry and the "
        "exit action of the step, because CODESYS does not build them in an "
        "action block; the result says so in `notes`. An action can have a "
        "`name`. One name is one action: {qualifier: S, name: Motor, code: ...} "
        "on one step and {qualifier: R, name: Motor} on a later step start and "
        "stop the same code. `min` and `max` on a step are its shortest and "
        "longest active time. `flags` switches on SFC flags as variables of the "
        "program: SFCInit, SFCEnableLimit, SFCError, SFCErrorStep, SFCQuitError. "
        "Branches: {alternative: [path, path]} follows a step, one path is "
        "taken, and each path starts with its own transition and ends with a "
        "transition or a jump. {parallel: [path, path]} follows a transition, "
        "all paths run, and each path starts and ends with a step. A path can "
        "hold branches of its own. Example: [{step: Init}, {transition: 'xGo'}, "
        "{parallel: [[{step: Fill}], [{step: Heat}]]}, {transition: 'xReady'}, "
        "{step: Check}, {alternative: [[{transition: 'xOk'}, {step: Done}, "
        "{transition: 'TRUE'}], [{transition: 'NOT xOk'}, {jump: Init}]]}]. "
        "Every problem in the chart is reported at once, each with its place. "
        "After the write the chart is read back; `same_as_sent` is true when "
        "CODESYS kept every step, transition, branch, action, time and flag as "
        "sent. CODESYS checks a transition in the cycle its step becomes active, "
        "before a value the entry code sets is there. Not written: actions and "
        "transitions in another language than Structured Text, transition "
        "objects, macro steps, and the other SFC flags." + _NOTE
    ),
    input_schema={
        "type": "object", "required": ["name", "sequence"],
        "properties": _common({
            "sequence": {"type": "array", "minItems": 2, "items": _SFC_ITEM},
            "flags": {"type": "array", "description": (
                "SFC flags to switch on. CODESYS declares each as a variable of the "
                "program."), "items": {"type": "string", "enum": list(plcopen.SFC_FLAGS)}}}),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _write(
        ctx, args,
        lambda a: plcopen.sfc(a.get("name"), a.get("sequence"), a.get("type") or "program",
                              a.get("flags")),
        lambda a: plcopen.sfc_notes(a.get("sequence")), compare="sfc"),
))


async def _read(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    include_xml = bool(args.pop("include_xml", False))
    result = await ctx.ipc.call("pou.read_diagram", dict(args, _shown=True), timeout_s=120.0)
    if result.status != "ok":
        return format_result(result)
    data = result.data or {}
    try:
        parsed = plcopen.parse(data.get("xml") or "", data.get("name"))
    except plcopen.DiagramError as exc:
        return error_envelope("ValidationError", str(exc))
    out: dict[str, Any] = {"path": data.get("path"), "declaration": data.get("declaration")}
    out.update(parsed)
    if parsed.get("language") in ("LD", "FBD", "SFC", "CFC"):
        with contextlib.suppress(plcopen.DiagramError):
            out["fingerprint"] = diagram_edit.fingerprint(data.get("xml") or "", data.get("name"))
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
        "A ladder diagram also comes back as `rungs`, in the form "
        "pou.write_ladder takes: contacts in series and in parallel with "
        "nested branches, negated and edge contacts, the kinds of coil, boxes "
        "in a rung with the variables written on their pins, jumps, labels, "
        "returns, titles and comments. A function block diagram comes back as "
        "`fbd_networks`, to pass as `networks` to pou.write_fbd: nested "
        "boxes, negated inputs and results, edges, function blocks with "
        "several outputs, set and reset, jumps, labels and returns. `editable` "
        "is true then, and writing the form back gives the same diagram: "
        "every element has to be placed exactly once, and the form is written "
        "and compared with the export, network for network, before it is "
        "returned. Otherwise `editable` is false, the form is left out and "
        "`not_represented` names what it cannot hold with its place, for "
        "example a coil in the middle of a rung, a value that feeds two "
        "boxes, or EN and ENO in a function block diagram. "
        "An SFC also lists its `actions` and `transition_objects` with their "
        "code. An SFC comes back as `sequence`, in the form pou.write_sfc "
        "takes: nested branches, jumps, step code with its action names and "
        "qualifiers, times, and `flags` beside it when SFC flags are on. Pass "
        "`sequence` and `flags` back to pou.write_sfc to write the same chart. "
        "`editable` is true then. `sequence` is only there when writing it back "
        "gives the same chart: every element of the chart has to be reached "
        "exactly once, every branch has to close where it should, and the "
        "sequence is written and read again as a check. Otherwise `editable` is "
        "false and `not_represented` says what the form cannot hold, for "
        "example an action in ladder, a macro step or a flag this tool does not "
        "set. A transition that uses a transition object is the name of that "
        "object; the object stays under the program when it is overwritten. "
        "A CFC comes back as `chart`, in the form pou.write_cfc takes: pages, "
        "boxes with the pins they show, inputs, outputs, marks, jumps, labels, "
        "returns and comments, each with its place, the run order, negated "
        "pins, set and reset outputs, EN and ENO, and the wires. `editable` is "
        "true then, and writing `chart` back gives the same chart: it is "
        "written and compared with the export, element for element and "
        "attribute for attribute, before it is returned. When the export holds "
        "anything the form does not, `editable` is false, there is no `chart` "
        "and `not_represented` says what. The elements, pages and marks "
        "included, are listed in `networks` either way. `fingerprint` is a mark "
        "of the diagram as it is now: give it to codesys.pou.edit_diagram, "
        "which changes one part of an LD, FBD or CFC and then refuses when the "
        "diagram was changed in between. A network has its `number` there. "
        "`include_xml` adds the PLCopenXML. Works by exporting the object; nothing is changed."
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


async def _edit(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Change parts of a diagram: read it, change the export, write it
    back held, and compare everything that no operation named."""
    args = dict(args or {})
    target, operations = args.get("target"), args.get("operations")
    where = {"project_path": args["project_path"]} if args.get("project_path") else {}
    read = await ctx.ipc.call("pou.read_diagram", dict(where, target=target, native=True,
                                                       digest=True), timeout_s=120.0)
    if read.status != "ok":
        return format_result(read)
    data = read.data or {}
    xml, name, path = data.get("xml") or "", data.get("name"), data.get("path") or ""
    if not data.get("native") or not data.get("digest"):
        return error_envelope(
            "WatcherTooOld",
            "The CODESYS side runs an older version of the scripts, which cannot check that the "
            "rest of a diagram stays as it is. Nothing was written. Restart CODESYS: "
            "codesys.build.force_recompile restarts a CODESYS this server started. Otherwise ask "
            "the user to close CODESYS and start it again through this server.")
    if "/" not in path:
        return error_envelope(
            "ValidationError", "%s is not under an application or a folder. The import this uses "
            "needs one to put the program in. Nothing was written." % path)
    try:
        mark = diagram_edit.fingerprint(xml, name)
        if args.get("fingerprint") and args["fingerprint"] != mark:
            return error_envelope(
                "DiagramChanged",
                "The diagram of %s is not the one this fingerprint was read from. Nothing was "
                "written. Read it again with codesys.pou.read_diagram: numbers of networks and ids "
                "of elements may have changed." % path, fingerprint=mark)
        interfaces: dict[str, Any] = {}
        names = diagram_edit.types_asked(xml, operations, name)
        if names:
            found = await ctx.ipc.call("pou.interface", dict(where, types=names), timeout_s=60.0)
            if found.status == "ok":
                interfaces = _interfaces((found.data or {}).get("types") or {})
        before = diagram_edit.native_view(data["native"])
        edited = diagram_edit.edit(xml, operations, name, data.get("declaration"), before, interfaces)
    except diagram_edit.NotCarried as exc:
        return error_envelope("DiagramNotCarried", str(exc))
    except plcopen.DiagramError as exc:
        return error_envelope("ValidationError", "%s Nothing was written." % str(exc).replace(
            " Nothing was written.", ""))
    if args.get("dry_run"):
        out: dict[str, Any] = {"dry_run": True, "path": path, "language": edited.language,
                               "plan": edited.plan, "fingerprint": mark}
        if edited.notes:
            out["notes"] = edited.notes
        if edited.declaration is not None:
            out["declaration"] = edited.declaration
        return format_result({"status": "ok", "data": out})
    send = dict(where, name=name, parent=path.rsplit("/", 1)[0], overwrite=True,
                expect_digest=data["digest"])
    if edited.declaration is not None:
        send["declaration"] = edited.declaration

    def check(held: dict[str, Any]) -> list[str]:
        return diagram_edit.native_differences(
            before, diagram_edit.native_view(held.get("native") or ""), edited)

    def added(held: dict[str, Any]) -> dict[str, Any]:
        # No fingerprint: CODESYS gives the elements other ids on import, so
        # a caller has to read before it names one by its id again.
        return {"language": edited.language, "done": edited.plan}

    answer = await _send(ctx, send, edited.xml, edited.same, edited.notes, "change", check, added)
    # Only the watcher's refusal to write over another diagram has this kind.
    # The answer holds text of the program too, so its words say nothing.
    if json.loads(answer).get("error_kind") == "DiagramChanged":
        return error_envelope(
            "DiagramChanged", "%s was changed while this ran. Nothing was written. Read it again "
            "with codesys.pou.read_diagram." % path)
    return answer


_NUMBER = {"type": "integer", "minimum": 1}
REGISTRY.register(ToolSpec(
    name="codesys.pou.edit_diagram",
    description=(
        "Change parts of a program in ladder (LD), function block diagram (FBD) or continuous "
        "function chart (CFC) and leave the rest as it is: other networks, comments, titles, "
        "places, pins and the declaration. Read the program with pou.read_diagram first. "
        "`operations` are done in order and written as one change, or not at all. "
        "For all three: {op: bind, block, pin, to} puts a variable or a value on a pin of a box; "
        "`block` is its instance or its id, `to` is as in the write tools ('xRun', 'NOT xStop', "
        "'T#5S'), and null leaves the pin open. {op: bind, element, to} changes the variable of a "
        "contact, a coil or a variable, by its id. {op: add_block, type, instance, inputs: {PIN: "
        "value}, outputs: {PIN: variable}} adds a function block call and declares the instance "
        "(declare: false leaves that out). In LD and FBD it gets a network of its own, at the end "
        "or `at` a number, with `title` and `comment`; in LD the output that carries the rung "
        "needs a variable, which becomes the coil, and a block that is not a standard one needs "
        "`input` and `output`, the pins the rung runs through. "
        "For LD and FBD: {op: add_network, content, at}, {op: replace_network, network, content}, "
        "{op: delete_network, network}, {op: move_network, network, at}, {op: set_title, network, "
        "title}, {op: set_comment, network, comment}. `content` is one rung of pou.write_ladder or "
        "one network of pou.write_fbd. `network` and `at` count from 1, as the CODESYS editor and "
        "`number` in pou.read_diagram do, and as the diagram stands when the operation runs: after "
        "a delete the networks behind it have moved up. Ids of elements stay those of "
        "pou.read_diagram through all operations. "
        "For CFC: {op: add, chart, page, order} adds elements and wires in the form of "
        "pou.write_cfc, below what is there unless they have x and y; {op: remove, element} takes "
        "one out with its wires; {op: connect, from: 'ton1.Q', to: 'and1.In2', negate} wires a pin "
        "and replaces the wire that was in it. Elements are named by id or by their name in "
        "`chart`. New elements run last; `order` is another place in the run order. "
        "`fingerprint` from pou.read_diagram makes the call fail with DiagramChanged when the "
        "diagram is not the one that was read. `dry_run: true` returns the plan and writes "
        "nothing. A write gives the elements new ids: read the diagram again before "
        "the next one. After the import everything no operation names is compared with what was there, "
        "also what the PLCopenXML export does not hold; "
        "if anything differs, the change is taken back (DiagramNotKept). Programs with parts "
        "CODESYS leaves out of its PLCopenXML export, such as a commented out network or a comment "
        "at a variable, are refused before anything is written (DiagramNotCarried). SFC is not "
        "changed in parts: use pou.write_sfc. Build afterwards. Tested on CODESYS V3.5 SP22, SP20 "
        "and SP19."
    ),
    input_schema={
        "type": "object", "required": ["target", "operations"],
        "properties": {
            "target": {"type": "string", "description": "Name or tree path of the program."},
            "operations": {"type": "array", "minItems": 1, "items": {
                "type": "object", "required": ["op"],
                "properties": {
                    "op": {"type": "string", "enum": list(diagram_edit.OPS)},
                    "block": {"type": ["string", "integer"], "description": "Instance or id of a box."},
                    "pin": {"type": "string"},
                    "element": {"type": ["string", "integer"], "description": "Id of an element."},
                    "to": {"description": "bind: a variable, a value or null. connect: the "
                                          "element and pin the wire goes into."},
                    "from": {"type": "string", "description": "connect: where the wire comes from."},
                    "negate": {"type": "boolean"},
                    "network": _NUMBER, "at": _NUMBER,
                    "content": {"type": "object", "description": (
                        "One rung of pou.write_ladder or one network of pou.write_fbd.")},
                    "title": {"type": "string"}, "comment": {"type": "string"},
                    "type": {"type": "string", "description": "add_block: the function block."},
                    "instance": {"type": "string"},
                    "inputs": {"type": "object"}, "outputs": {"type": "object"},
                    "declare": {"type": "boolean", "default": True},
                    "input": {"type": "string"}, "output": {"type": "string"},
                    "chart": {"type": "object", "description": "As in pou.write_cfc, without pages."},
                    "page": _NUMBER, "order": _NUMBER,
                    "x": {"type": "integer", "minimum": 0}, "y": {"type": "integer", "minimum": 0}},
                "additionalProperties": False}},
            "fingerprint": {"type": "string", "description": "From pou.read_diagram."},
            "dry_run": {"type": "boolean", "default": False},
            "project_path": {"type": "string", "description": "Already-open project to target."}},
        "additionalProperties": False,
    },
    handler=_edit,
))
