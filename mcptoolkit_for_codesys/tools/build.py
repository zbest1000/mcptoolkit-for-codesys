"""Build / compile MCP tools."""
from __future__ import annotations

from collections import Counter
from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, error_envelope, format_result


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float) -> str:
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


async def _validate_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Build + categorize messages + flag common issues in one call.

    Runs `build.build`, then `library.diagnose`, and synthesizes a lint-style
    report: error/warning counts, messages grouped by source and by error
    number, missing-library flags, and a verdict. Host-side orchestrator —
    no new watcher op.
    """
    build = await ctx.ipc.call("build.build", args, timeout_s=600.0)
    if build.status != "ok":
        return format_result({
            "status": "error", "error_kind": "BuildFailed",
            "error": build.error, "stage": "build.build",
        })
    data = build.data or {}
    messages = data.get("messages", [])
    errors = [m for m in messages if m.get("severity") == "error"]
    warnings = [m for m in messages if m.get("severity") == "warning"]

    by_source = Counter((m.get("source") or "<none>") for m in errors)
    by_number = Counter(str(m.get("number")) for m in errors if m.get("number"))

    # Common-issue flags.
    flags = []
    err_text = " ".join((m.get("text") or "") for m in errors).lower()
    if "device not installed" in err_text:
        flags.append("device_not_installed: a device package is missing or the "
                     "PLC descriptor is outdated; try device.update or "
                     "system.install_package")
    if "has not been installed" in err_text or "could not open library" in err_text:
        flags.append("missing_library: see library.diagnose / library.install_missing")
    if "maximum number of tasks" in err_text:
        flags.append("task_limit: the runtime's task limit was exceeded")

    # Cross-check unresolved libraries (best-effort; ignore if unavailable).
    missing_libs = []
    try:
        diag = await ctx.ipc.call("library.diagnose", _proj_only(args), timeout_s=30.0)
        if diag.status == "ok":
            missing_libs = (diag.data or {}).get("missing", [])
            if missing_libs and not any(f.startswith("missing_library") for f in flags):
                flags.append("missing_library: see library.diagnose")
    except Exception:  # noqa: BLE001
        pass

    n_errors = max(len(errors), int(data.get("errors") or 0))
    n_warnings = max(len(warnings), int(data.get("warnings") or 0))
    # Messages that came as plain text have no severity field. Without the
    # build's own closing count, no recognized error is not a clean build.
    unavailable = data.get("diagnostics") == "unavailable"
    unconfirmed = (data.get("diagnostics") in ("text", "unavailable")
                   and not data.get("severity_confirmed"))
    verdict = ("errors" if n_errors
               else "unverified" if unconfirmed
               else "warnings_only" if n_warnings
               else "clean")
    report: dict[str, Any] = {}
    if unavailable:
        report["note"] = (
            "The build ran, but CODESYS did not give its messages ("
            + str(data.get("diagnostics_error") or "no reason given")
            + "), so errors and warnings could not be counted. Do not treat "
            "this build as clean. Run the build again, or read the Messages "
            "window in CODESYS.")
    elif unconfirmed:
        report["note"] = (
            "CODESYS gave the build messages as plain text without a closing "
            "count, so their severity could not be confirmed. Read "
            "`messages` before treating this build as clean.")
        report["messages"] = [m.get("text") for m in messages][:50]
    return format_result({
        "status": "ok",
        "verdict": verdict,
        "errors": n_errors,
        "warnings": n_warnings,
        **report,
        "errors_by_source": dict(by_source),
        "errors_by_number": dict(by_number),
        "flags": flags,
        "missing_libraries": [
            {"name": m.get("name"), "version": m.get("version")} for m in missing_libs
        ],
        "first_errors": [
            {"source": m.get("source"), "text": m.get("text"), "position": m.get("position")}
            for m in errors[:10]
        ],
    })


def _same_path(path: Any) -> str:
    """A project path in a form two spellings of it share."""
    return str(path).replace("/", "\\").rstrip("\\").lower() if path else ""


def _proj_only(args: dict[str, Any]) -> dict:
    out = {}
    if args.get("project_path"):
        out["project_path"] = args["project_path"]
    return out


def _common() -> dict:
    return {
        "project_path": {"type": "string", "description": "Already-open project to target."},
        "application": {
            "type": "string",
            "description": "Name of the Application object; omit if the project has exactly one.",
        },
    }


REGISTRY.register(ToolSpec(
    name="codesys.build.build",
    description=(
        "Incremental build of an Application. Returns counts of errors/warnings "
        "and the most recent build messages."
    ),
    input_schema={
        "type": "object",
        "properties": _common(),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "build.build", args, 600.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.build.rebuild",
    description="Full rebuild of an Application. Slower; use after deep changes.",
    input_schema={
        "type": "object",
        "properties": _common(),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "build.rebuild", args, 900.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.build.validate",
    description=(
        "Build and return a lint-style report: a `verdict` "
        "(clean/errors/warnings_only, or unverified when CODESYS gave the "
        "messages as plain text and their severity could not be confirmed), "
        "error/warning counts, errors grouped by "
        "`source` and by error `number`, the first few errors, detected "
        "`missing_libraries`, and `flags` for common root causes "
        "(device_not_installed, missing_library, task_limit) with the tool to "
        "fix each. One call instead of build + manual triage."
    ),
    input_schema={
        "type": "object",
        "properties": _common(),
        "additionalProperties": False,
    },
    handler=_validate_handler,
))


REGISTRY.register(ToolSpec(
    name="codesys.build.clean",
    description="Drop compile output for one Application.",
    input_schema={
        "type": "object",
        "properties": _common(),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "build.clean", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.build.clean_all",
    description="Drop compile output for the entire project.",
    input_schema={
        "type": "object",
        "properties": {"project_path": {"type": "string"}},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "build.clean_all", args, 120.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.build.generate_code",
    description="Run the codegen pass (does NOT download; safe to call before login).",
    input_schema={
        "type": "object",
        "properties": _common(),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "build.generate_code", args, 600.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.build.messages",
    description="Return the most recent build/compile messages without running a build.",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "build.messages", args, 10.0),
))


async def _force_recompile_handler(ctx: ToolContext, args: dict[str, Any]) -> str:
    """Restart CODESYS, then reopen the project and build it.

    A fresh CODESYS has a clean compile context and sees packages installed
    since it started. With no project open it only restarts. Costs the
    CODESYS startup time on every call.
    """
    import logging
    log = logging.getLogger("mcptoolkit_for_codesys.build.force_recompile")

    def dump(result: Any) -> Any:
        return result.model_dump() if hasattr(result, "model_dump") else result

    # A CODESYS someone started by hand is not this server's to close. It
    # used to be "restarted" by detaching and attaching again, which changed
    # nothing and was still reported as a success.
    wp = ctx.manager.process
    if wp is not None and wp.running_mode() == "shared":
        return error_envelope(
            "NotRestartable",
            "CODESYS is in shared mode: a person may be working in its window, "
            "so the server does not save for them and close it. Ask the user "
            "to close and reopen CODESYS, or switch with codesys.bridge.set_mode "
            "to online first, if they agree.",
        )
    if wp is not None and not wp.may_be_killed:
        return error_envelope(
            "NotRestartable",
            "This CODESYS was started outside the server, so the server does "
            "not close it. Close and reopen it yourself, then build with "
            "build.rebuild.",
        )
    before_pid = ctx.manager.current_pid()

    # 1. Save, and learn which project to bring back.
    path = None
    listed = await ctx.ipc.call("project.list_open", {}, timeout_s=30.0)
    projects = (listed.data or {}).get("projects") or [] if listed.status == "ok" else []
    has_project = bool(projects) if listed.status == "ok" else True
    if has_project:
        save_args = {k: v for k, v in (args or {}).items() if k == "project_path"}
        # Only one project is saved and reopened. Any other open project
        # with unsaved changes would lose them in the restart.
        wanted = _same_path(save_args.get("project_path"))
        others = [
            p.get("path") for p in projects
            if p.get("dirty") and not (
                _same_path(p.get("path")) == wanted if wanted else p.get("primary"))
        ]
        if others:
            return format_result({
                "status": "error",
                "error": "force_recompile: CODESYS was not restarted. Another "
                         "open project has unsaved changes that the restart "
                         "would throw away: " + ", ".join(str(o) for o in others)
                         + ". Save or close it first (project.save or "
                         "project.close with its project_path).",
                "unsaved_projects": others,
            })
        save = await ctx.ipc.call("project.save", save_args, timeout_s=60.0)
        path = ((save.data or {}).get("project") or {}).get("path")
        if save.status != "ok" or not path:
            return format_result({
                "status": "error",
                "error": "force_recompile: the project could not be saved, so "
                         "CODESYS was not restarted (unsaved changes would be lost).",
                "save_result": dump(save),
            })

    # 2. Stop CODESYS, 3. start a new one.
    log.info("force_recompile: restarting CODESYS")
    await ctx.manager.stop(even_if_adopted=True)
    await ctx.manager.ensure_started()
    after_pid = ctx.manager.current_pid()
    restarted = after_pid is not None and after_pid != before_pid
    if not path:
        return format_result({
            "status": "ok" if restarted else "error",
            "restarted": restarted,
            "codesys_pid": after_pid,
            "note": "No project was open, so nothing was built.",
        })

    # 4. Reopen the project (a fresh CODESYS has none open).
    open_result = await ctx.ipc.call("project.open", {"path": path}, timeout_s=120.0)
    if open_result.status != "ok":
        return format_result({
            "status": "error",
            "error": "force_recompile: project.open failed after the restart",
            "restarted": restarted,
            "open_result": dump(open_result),
        })

    # 5. Build.
    build_args = {k: v for k, v in (args or {}).items() if k == "application"}
    build_result = await ctx.ipc.call("build.build", build_args, timeout_s=600.0)
    build_data = build_result.data if isinstance(build_result.data, dict) else {}
    return format_result({
        # The status is the build's: this used to say "ok" whatever it was.
        # A build that ran and found errors is "ok" with `errors` > 0, the
        # same as build.build.
        "status": build_result.status if restarted else "error",
        "errors": build_data.get("errors"),
        "warnings": build_data.get("warnings"),
        "force_recompile": True,
        "restarted": restarted,
        "codesys_pid": after_pid,
        "reopened_project": path,
        "build": dump(build_result),
    })


REGISTRY.register(ToolSpec(
    name="codesys.build.force_recompile",
    description=(
        "Restart CODESYS, then reopen the current project and build it. Use "
        "it after installing a package, or when a build has to start from a "
        "clean compile context; a normal `build.build` or `build.rebuild` "
        "is the right call otherwise. Saves the project first and does not "
        "restart if the save fails, or while another open project has "
        "unsaved changes. With no project open it only restarts. "
        "Refused for a CODESYS that was started by hand: the server does "
        "not close that one, nor one in shared mode. Costs the CODESYS startup time (30 s or more)."
    ),
    input_schema={
        "type": "object",
        "properties": _common(),
        "additionalProperties": False,
    },
    handler=_force_recompile_handler,
))
