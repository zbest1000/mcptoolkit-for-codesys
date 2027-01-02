"""Task configuration MCP tools.

List tasks (type, interval, priority, watchdog and their POU calls), set a
task's type and scheduling, create a task, and add or remove the POU calls of a
task.
"""
from __future__ import annotations

from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, format_result


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float = 30.0) -> str:
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


def _common() -> dict:
    return {
        "project_path": {"type": "string"},
        "application": {
            "type": "string",
            "description": (
                "Which application's tasks, as `Device/Application`, when the "
                "project has several. A task name that exists in more than "
                "one application is refused without it."
            ),
        },
    }


_KIND = {
    "type": "string",
    "enum": ["cyclic", "freewheeling", "event", "external_event", "status",
             "parent_synchron"],
    "description": "Task type.",
}
_EVENT = {
    "type": "string",
    "description": "Trigger variable of an event or status task, e.g. 'GVL.xStart'.",
}


REGISTRY.register(ToolSpec(
    name="codesys.task.list",
    description=(
        "List the project's tasks with their `kind` (Cyclic, Freewheeling, "
        "Event, ...), `interval` (IEC TIME, e.g. `t#50ms`), `event`, "
        "`priority`, `watchdog` settings, and the POU calls of each in call "
        "order. The starting point for `task.set` and `task.add_call`."
    ),
    input_schema={"type": "object", "properties": _common(), "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "task.list", dict(args, _shown=True), 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.task.set",
    description=(
        "Set a task's type and scheduling. `kind` is the task type; an "
        "`event` or `status` task is triggered by the BOOL variable named in "
        "`event`. `interval` is an IEC TIME literal "
        "(`\"t#100ms\"`), `priority` a number 0 to 31 (sent as a string). "
        "`watchdog_enabled` / `watchdog_time` configure the watchdog. `name` "
        "selects the task (default the only one). Returns before/after per "
        "field. A watchdog that cannot be changed is an error, and the error "
        "names the fields the call had already changed."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Task name; default the only task."},
            "kind": _KIND,
            "event": _EVENT,
            "interval": {"type": "string", "description": "IEC TIME, e.g. 't#100ms'."},
            "priority": {"type": ["integer", "string"], "description": "0 to 31."},
            "watchdog_enabled": {"type": "boolean"},
            "watchdog_time": {"type": "string", "description": "IEC TIME for the watchdog."},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "task.set", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.task.create",
    description=(
        "Create a new task under the task configuration, optionally setting its "
        "`kind`, `event`, `interval` and `priority`. A new task calls nothing: "
        "give it POUs with `task.add_call`."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "New task name."},
            "kind": _KIND,
            "event": _EVENT,
            "interval": {"type": "string", "description": "IEC TIME, e.g. 't#20ms'."},
            "priority": {"type": ["integer", "string"]},
            **_common(),
        },
        "required": ["name"],
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "task.create", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.task.add_call",
    description=(
        "Have a task call a POU (a PROGRAM). Appends to the task's call list, "
        "or inserts at `index` (0 = called first). CODESYS itself accepts any "
        "name here, so this checks that a PROGRAM of that name exists (a "
        "folder or a function block is refused) and is not already "
        "called: an existing call returns `added: false, existed: true`. Pass "
        "`allow_missing` for a program that comes from a library. Returns the "
        "call list afterwards."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "pou": {"type": "string", "description": "POU name, e.g. 'PLC_PRG'."},
            "task": {"type": "string", "description": "Task name; default the only task."},
            "index": {"type": "integer", "minimum": 0, "description": "Position in the call order; default last."},
            "comment": {"type": "string"},
            "allow_missing": {"type": "boolean", "description": "Skip the check that the POU exists in the project."},
            "allow_duplicate": {"type": "boolean", "description": "Add it even if the task already calls it."},
            **_common(),
        },
        "required": ["pou"],
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "task.add_call", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.task.remove_call",
    description=(
        "Stop a task calling a POU: removes the call from the task, not the "
        "POU from the project. Errors, listing what the task does call, if it "
        "has no such call. Returns the call list afterwards."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "pou": {"type": "string", "description": "POU name as shown in task.list."},
            "task": {"type": "string", "description": "Task name; default the only task."},
            **_common(),
        },
        "required": ["pou"],
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "task.remove_call", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.task.delete",
    description=(
        "Delete a task from the task configuration. `name` is required. The "
        "POUs it called stay in the project but are no longer called by it; "
        "the result lists them and the tasks that remain."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Task to delete."},
            **_common(),
        },
        "required": ["name"],
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "task.delete", args, 30.0),
))
