"""Which mode CODESYS runs in, and the switch. See ide_mode.py."""
from __future__ import annotations

from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, format_result
from .. import ide_mode


async def _get_mode(ctx: ToolContext, args: dict[str, Any]) -> str:
    return format_result(dict(ide_mode.mode_now(ctx.manager), status="ok"))


async def _set_mode(ctx: ToolContext, args: dict[str, Any]) -> str:
    mode = args.get("mode")
    if mode not in ide_mode.MODES:
        return format_result({"status": "error", "error_kind": "ValidationError",
                              "error": "'mode' is online or shared."})
    return format_result(await ide_mode.switch(ctx, mode, save=args.get("save") is True))


REGISTRY.register(ToolSpec(
    name="codesys.bridge.get_mode",
    description=(
        "Report the mode CODESYS runs in and the one asked for. online (the "
        "default): the tools have CODESYS to themselves and its window is "
        "locked for a person. shared: a person can work in the window while "
        "tools run. `running` is what the watcher inside CODESYS reports, "
        "null when CODESYS is not running. Reads files only: it does not "
        "start CODESYS and answers when CODESYS is stuck."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=_get_mode,
    needs_watcher=False,
))

REGISTRY.register(ToolSpec(
    name="codesys.bridge.set_mode",
    description=(
        "Change how CODESYS is used. shared: a person can work in the CODESYS "
        "window while tools run. online: the tools have CODESYS to themselves "
        "and the window is locked. CODESYS is not restarted, the project "
        "stays open and a login is kept. All tools work in both modes, the "
        "online ones too. In shared mode a tool waits while the person types "
        "or has a dialog open (error_kind PersonBusy after about 20 s), and a write "
        "over text, a diagram or a page they changed in an editor, or its "
        "deletion, is refused (ChangedByPerson) until it was read again, "
        "also after going back to online. Not seen: a replace in the whole "
        "project, edits in dialogs and in the tree. Not checked: device "
        "parameters, I/O mappings, libraries, visualization settings. Going "
        "to online is refused while the person types, and with unsaved changes unless `save` is true, because they "
        "cannot save in a locked window: ask the user first. shared needs a "
        "visible CODESYS. When CODESYS is not running only the choice is "
        "noted."
    ),
    input_schema={
        "type": "object",
        "required": ["mode"],
        "properties": {
            "mode": {"type": "string", "enum": list(ide_mode.MODES)},
            "save": {
                "type": "boolean", "default": False,
                "description": (
                    "For mode online: save the open projects that have "
                    "unsaved changes first. It saves what the person typed "
                    "too, so ask them."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=_set_mode,
    # It may not start CODESYS: with none running there is nothing to change.
    needs_watcher=False,
))
