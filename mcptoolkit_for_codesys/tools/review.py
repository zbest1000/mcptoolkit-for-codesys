"""Review tools for the assistant: read only.

The assistant may see what the user has not accepted yet, whether a pause
is on, and the journal. Accepting, reverting, undoing a revert and ending a
pause belong to the user: they are functions of review.py and pause.py that
the command line and the review page call, and no tool here calls them.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, format_result
from .. import pause, plcopen
from ..review import STORE, Review, ReviewError, journal_read


# The workdir of the running server. codesys.review.status answers from it
# when no CODESYS install was found and there is no tool context.
_WORKDIR: Path | None = None


def use_workdir(workdir: Path) -> None:
    global _WORKDIR
    _WORKDIR = Path(workdir)


def review_of(ctx: ToolContext) -> Review:
    return getattr(ctx, "review", None) or Review(ctx.ipc)


def _with_diagram(content: dict[str, Any] | None) -> dict[str, Any] | None:
    """Text as it is; a diagram in the form pou.read_diagram returns,
    which is what the write tools take. The raw file is left out."""
    if content is None:
        return None
    out = {k: v for k, v in content.items() if k != "xml" and v is not None}
    if content.get("xml") is not None:
        try:
            out["diagram"] = plcopen.parse(content["xml"])
        except plcopen.DiagramError as exc:
            out["diagram_not_read"] = str(exc)
    return out


async def _changes(ctx: ToolContext, args: dict[str, Any]) -> str:
    full = bool(args.get("include_content"))
    try:
        data = await review_of(ctx).changes(args.get("project_path"), full=full)
    except ReviewError as exc:
        return exc.envelope()
    for row in data["changes"]:
        for side in ("before", "after"):
            if side in row:
                row[side] = _with_diagram(row[side])
    data["who_decides"] = ("The user accepts or reverts these, not the assistant. There is no "
                           "tool for it.")
    return format_result({"status": "ok", "data": data})


REGISTRY.register(ToolSpec(
    name="codesys.review.changes",
    description=(
        "What the user has not accepted yet: the objects that differ from the "
        "review baseline. The baseline is taken when a project is opened, or "
        "before your first change to a project the user opened, when none is "
        "stored for it. It is kept across restarts, goes with the project when "
        "it is saved under another path, and moves only when the user accepts. "
        "Reading never takes one: with none stored the answer has "
        "`no_baseline: true` and a `note` that says so. "
        "Each row has the object's `path`, the `change` "
        "(added, removed, changed, renamed), the `parts` that differ "
        "(declaration, implementation, diagram), a unified `diff` of text, and "
        "for a program in a graphical language `diagram_differences`, the "
        "result of comparing the two diagrams element for element. `when` says "
        "whether the change was already there when the project was opened. "
        "`can_revert` says whether the user can put the baseline back for this "
        "object, and `cannot_revert_because` why not. `include_content: true` "
        "adds `before` and `after` with the full text, and diagrams in the "
        "form pou.read_diagram returns. This is not `project.changes`: that "
        "one compares with your own `project.checkpoint`. Accepting and "
        "reverting belong to the user; no tool does either. Reads the project; "
        "changes nothing."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "include_content": {
                "type": "boolean", "default": False,
                "description": "Add the full text and diagrams before and after.",
            },
            "project_path": {"type": "string",
                             "description": "Already-open project to target."},
        },
        "additionalProperties": False,
    },
    handler=_changes,
))


async def _status(ctx: ToolContext, args: dict[str, Any]) -> str:
    workdir = ctx.ipc.workdir if ctx is not None else _WORKDIR
    if workdir is None:
        return format_result({"status": "error", "error_kind": "NoWorkdir",
                              "error": "The server did not say which workdir it uses."})
    state = pause.read(workdir)
    data: dict[str, Any] = {"pause": state.as_dict()}
    if state.held:
        data["pause"]["meaning"] = (
            "Tools that change the project, the controller or files are refused until the "
            "user ends the pause. Tools that only read work.")
    data["command_running"] = bool(getattr(getattr(ctx, "ipc", None), "busy", False))
    baselines = []
    try:
        for folder in sorted((workdir / STORE).iterdir()):
            file = folder / "baseline.json"
            if not file.is_file():
                continue
            try:
                base = json.loads(file.read_text(encoding="utf-8"))
                baselines.append({"project": base.get("project"), "from": base.get("created"),
                                  "objects": len(base.get("objects") or {})})
            except (OSError, ValueError, AttributeError):
                baselines.append({"file": str(file), "problem": "cannot be read"})
    except OSError:
        pass
    data["baselines"] = baselines
    try:
        raw = args.get("journal")
        n = 20 if raw is None else int(raw)
    except (TypeError, ValueError):
        n = 20
    try:
        data["journal"] = journal_read(workdir, max(0, min(n, 200))) if n > 0 else []
    except ReviewError as exc:
        data["journal_problem"] = str(exc)
    return format_result({"status": "ok", "data": data})


REGISTRY.register(ToolSpec(
    name="codesys.review.status",
    description=(
        "Whether the user has paused this server, and the review journal: who "
        "did what, and when. `pause.paused` true means tools that change the "
        "project, the controller or files are refused until the user ends the "
        "pause; `note` is what the user wrote with it. `journal` holds the "
        "last entries (default 20, `journal: n` for more, at most 200): pauses, "
        "what the user accepted, reverted or undid, new baselines, and the "
        "changing tools the assistant ran or was refused. Read it after a "
        "pause to see what the user did to the project in the meantime. "
        "`baselines` lists the projects a review baseline is stored for. "
        "Answers from the host: it works while CODESYS is busy or not running. "
        "Changes nothing."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "journal": {"type": "integer", "minimum": 0, "maximum": 200, "default": 20,
                        "description": "How many journal entries to return."},
        },
        "additionalProperties": False,
    },
    handler=_status,
    needs_watcher=False,
    needs_install=False,
))
