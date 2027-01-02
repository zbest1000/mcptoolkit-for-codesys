"""
MCP stdio server entry point.

Run via:

    mcptoolkit-for-codesys                  # uses defaults + env vars
    mcptoolkit-for-codesys --workdir <dir>  # override IPC dir
    mcptoolkit-for-codesys --sp 22          # pin a specific CODESYS service pack
    mcptoolkit-for-codesys setup            # add the server to the MCP clients on this PC
    mcptoolkit-for-codesys pause on|off     # hold the assistant back, or let it go on

Env vars:
    MCPTOOLKIT_WORKDIR   directory for commands/ + results/ (default: %TEMP%/mcptoolkit-for-codesys)
    CODESYS_EXE           full path to CODESYS.exe (overrides discovery)
    CODESYS_PROFILE       full path to .profile.xml (overrides discovery)
    MCPTOOLKIT_SP        prefer this SP number (e.g. 22)
    MCPTOOLKIT_HEADLESS  set "1" to launch CODESYS with --noUI
    MCPTOOLKIT_IDE_MODE  online (default) or shared: a person can use the CODESYS window too
    MCPTOOLKIT_STARTUP_TIMEOUT  seconds to wait for the watcher to come up
    MCPTOOLKIT_TIMEOUT_SCALE    multiply every per-op timeout (e.g. 2.5)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from . import __version__
from .ipc import IpcClient, IpcTimeout, WatcherDied, last_gate
from .watcher_manager import (
    WatcherManager,
    WatcherUnresponsive,
    find_watcher_script,
    pick_install,
)
from .tools import REGISTRY, ToolContext, error_envelope
from . import pause as _pause
from . import plc_access
from . import review as _review
from .ide_mode import DEFAULT_MODE, MODES
from .file_access import FileAccess, parse_allowed
from .tools.batch import BATCH_TOOL, run_batch
from .tools import review as _review_tools
from . import resources as _resources


log = logging.getLogger("mcptoolkit_for_codesys")


def _default_workdir() -> Path:
    env = os.environ.get("MCPTOOLKIT_WORKDIR")
    if env:
        return Path(env)
    tmp = os.environ.get("TEMP") or os.environ.get("TMP") or "."
    return Path(tmp) / "mcptoolkit-for-codesys"


DEFAULT_STARTUP_TIMEOUT_S = 90.0
DEFAULT_HEADLESS_STARTUP_TIMEOUT_S = 180.0


def _positive_float(raw: str) -> float:
    """argparse type: a strictly positive number of seconds."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("must be a number of seconds")
    if value <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return value


def _env_timeout_scale() -> float | None:
    """The MCPTOOLKIT_TIMEOUT_SCALE env var, if it holds a usable value."""
    raw = os.environ.get("MCPTOOLKIT_TIMEOUT_SCALE")
    if not raw:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _resolve_timeout_scale(explicit: float | None) -> float:
    """Multiplier for every per-op timeout.

    Precedence matches --startup-timeout: command-line flag > environment
    variable > 1.0 (the tuned defaults). The per-op defaults assume a local
    workstation; a VM or a soft PLC can need 2-3x (issue #4).
    """
    if explicit is not None:
        return explicit
    env = _env_timeout_scale()
    return env if env is not None else 1.0


def _env_startup_timeout() -> float | None:
    """The MCPTOOLKIT_STARTUP_TIMEOUT env var, if it holds a usable value."""
    raw = os.environ.get("MCPTOOLKIT_STARTUP_TIMEOUT")
    if not raw:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _resolve_startup_timeout(explicit: float | None, headless: bool) -> float:
    """How long to wait for CODESYS to bring the watcher up.

    Precedence: command-line flag > environment variable > default. The
    default depends on the mode: a headless start is slower, because the IDE
    rebuilds the profile's device repository before the script engine runs
    (measured ~110 s on a cold SP22 install, vs ~15 s once warm).
    """
    if explicit is not None:
        return explicit
    env = _env_startup_timeout()
    if env is not None:
        return env
    return DEFAULT_HEADLESS_STARTUP_TIMEOUT_S if headless else DEFAULT_STARTUP_TIMEOUT_S


def _resolve_ide_mode(explicit: str | None) -> str:
    """The mode CODESYS is started in: command-line flag > environment
    variable > online. A value nobody knows is reported and means online."""
    raw = explicit or os.environ.get("MCPTOOLKIT_IDE_MODE") or DEFAULT_MODE
    mode = raw.strip().lower()
    if mode not in MODES:
        log.warning("MCPTOOLKIT_IDE_MODE is %r; it is one of %s. Using %s.",
                    raw, ", ".join(MODES), DEFAULT_MODE)
        return DEFAULT_MODE
    return mode


def _plc_policy(args: argparse.Namespace) -> plc_access.PlcPolicy:
    level = plc_access.parse_level(getattr(args, "plc_access", None),
                                   os.environ.get("MCPTOOLKIT_PLC_ACCESS"))
    allow = plc_access.parse_allowed(getattr(args, "allow_plc", None),
                                     os.environ.get("MCPTOOLKIT_ALLOWED_PLCS"))
    minutes = getattr(args, "unlock_minutes", None)
    if minutes is None:
        try:
            minutes = float(os.environ.get("MCPTOOLKIT_UNLOCK_MINUTES") or "")
        except ValueError:
            minutes = plc_access.DEFAULT_UNLOCK_MINUTES
    policy = plc_access.PlcPolicy(
        level=level, allow=allow, unlock_minutes=minutes,
        audit_file=Path(args.workdir) / "plc_audit.log",
    )
    log.info("access to real controllers: %s%s", level,
             " (%s)" % ", ".join(allow) if allow else "")
    if level == "control":
        problem = policy.problem()
        if problem:
            log.warning("control of real controllers will be refused: %s", problem)
    return policy


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mcptoolkit-for-codesys")
    p.add_argument("--workdir", type=Path, default=_default_workdir())
    p.add_argument("--sp", type=int, default=None, help="Prefer this CODESYS SP (e.g. 22).")
    p.add_argument("--headless", action="store_true", help="Launch CODESYS with --noUI.")
    p.add_argument(
        "--ide-mode", choices=list(MODES), default=None,
        help="online (default): the tools have CODESYS to themselves and its "
             "window is locked. shared: a person can work in the CODESYS "
             "window while the tools run. Needs the window, so not with "
             "--headless. The codesys.bridge.set_mode tool changes it later. "
             "Also MCPTOOLKIT_IDE_MODE.",
    )
    p.add_argument(
        "--allow-dir", action="append", default=None, metavar="FOLDER",
        help="Limit the files the tools may open or write to this folder and "
             "what is below it. Repeat for more folders. Default: no limit. "
             "Also MCPTOOLKIT_ALLOWED_DIRS (separated like PATH).",
    )
    p.add_argument(
        "--plc-access", choices=list(plc_access.LEVELS), default=None,
        help="What the tools may do to a REAL controller. simulation "
             "(default): nothing, only CODESYS's simulation. monitor: connect "
             "and read. control: also start, stop, write, force and download, "
             "on controllers named with --allow-plc, after the operator typed "
             "the operator passphrase in a window on this computer. "
             "Also MCPTOOLKIT_PLC_ACCESS.",
    )
    p.add_argument(
        "--allow-plc", action="append", default=None, metavar="NAME",
        help="A controller the tools may reach: its device name in the "
             "project or its address. Repeat for more. Needed for "
             "--plc-access control. Also MCPTOOLKIT_ALLOWED_PLCS (commas).",
    )
    p.add_argument(
        "--unlock-minutes", type=float, default=None,
        help="How long an operator approval lasts (default: 15). 0 asks "
             "for every call. Also MCPTOOLKIT_UNLOCK_MINUTES.",
    )
    p.add_argument(
        "--pause", action="store_true",
        help="Start paused: the tools that change the project, the controller "
             "or files are refused until `mcptoolkit-for-codesys pause off`. "
             "Without this switch the server keeps the pause state it finds "
             "in the workdir. Also MCPTOOLKIT_PAUSE=1.",
    )
    p.add_argument(
        "--no-review", action="store_true",
        help="Do not take a review baseline when a project is opened or "
             "before the first change. The review tools still work; the "
             "person starts a baseline from the workspace page.",
    )
    p.add_argument(
        "--startup-timeout",
        type=_positive_float,
        default=None,
        help="Seconds to wait for CODESYS to start the watcher "
             "(default: 90, or 180 with --headless).",
    )
    p.add_argument(
        "--timeout-scale",
        type=_positive_float,
        default=None,
        help="Multiply every per-op timeout by this factor, for slow machines "
             "(default: 1.0). E.g. 2.5 on a VM where project.open times out.",
    )
    p.add_argument(
        "--log-level",
        default=os.environ.get("MCPTOOLKIT_LOG", "INFO"),
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return p


def _resolve_install(args: argparse.Namespace):
    explicit_exe = os.environ.get("CODESYS_EXE")
    explicit_profile = os.environ.get("CODESYS_PROFILE")
    prefer_sp = args.sp or (
        int(os.environ["MCPTOOLKIT_SP"]) if os.environ.get("MCPTOOLKIT_SP") else None
    )
    return pick_install(
        prefer_sp=prefer_sp,
        explicit_exe=Path(explicit_exe) if explicit_exe else None,
        explicit_profile=Path(explicit_profile) if explicit_profile else None,
    )


INSTALL_ERROR_ADVICE = (
    "The server is running, but it could not resolve a CODESYS install, so no "
    "tool can reach the IDE. Fix the configuration and restart the server. "
    "Set CODESYS_EXE to <install>/Common/CODESYS.exe and CODESYS_PROFILE to "
    "the full path of the .profile.xml you want (both are required together), "
    "or install CODESYS via APInstaller so it can be discovered. If the "
    "profile lives under AdditionalFolders, point CODESYS_PROFILE at it there "
    "-- the additional folder is derived from that path."
)


# After these a project is open that the review may have no baseline for.
OPENS_A_PROJECT = frozenset({
    "codesys.project.open", "codesys.project.create", "codesys.project.create_standard",
})


SAVES_AS = "codesys.project.save_as"


async def before_change(review: Any, tool: str, arguments: dict[str, Any] | None,
                        auto_baseline: bool = True) -> dict[str, Any]:
    """What comes before a tool that is not read-only runs.

    The review baseline is taken when the open project has none, so the
    change is compared with how the project stood before it: a project
    the user opened in CODESYS has no baseline until then. Before a save
    under another path, the path the project has now is read, so the
    review state can go with it. Never fails the call. The answer goes to
    after_change."""
    out: dict[str, Any] = {}
    if review is None or tool in OPENS_A_PROJECT:
        return out
    target = (arguments or {}).get("project_path")
    try:
        if tool == SAVES_AS:
            out["project_was"] = await review.project_now(target)
        if auto_baseline:
            taken = await review.ensure_baseline(target)
            if taken:
                out["review"] = taken
    except _review.ReviewError as exc:
        if not exc.extra.get("no_project"):
            out["problem"] = str(exc)
    except Exception as exc:  # noqa: BLE001 -- the tool runs either way
        log.exception("review baseline before %s", tool)
        out["problem"] = "%s: %s" % (type(exc).__name__, exc)
    return out


def protected_paths(workdir: Path) -> list[Path]:
    """What in the workdir belongs to the user alone: the pause state and
    the review store. The tools that write files are kept out of them."""
    return [_pause.pause_file(workdir), Path(workdir) / _review.STORE]


async def after_change(workdir: Path, review: Any, tool: str, arguments: dict[str, Any],
                       payload: str, auto_baseline: bool = True,
                       before: dict[str, Any] | None = None) -> str:
    """What follows a call of a tool that is not read-only: it goes into
    the journal. When it opened a project the review baseline is taken or
    found, when it saved the project under another path the review state
    is carried over to that path, and the result says which. `before` is
    what before_change answered. Never fails the call."""
    before = before or {}
    try:
        parsed = json.loads(payload)
    except ValueError:
        parsed = None
    failed = isinstance(parsed, dict) and (
        parsed.get("status") == "error" or bool(parsed.get("error_kind")))
    if isinstance(parsed, dict) and parsed.get("error_kind") == _pause.PAUSED:
        # Refused at the last gate. The refusal is in the journal already.
        return payload
    try:
        _review.note_tool(workdir, tool, arguments, "failed" if failed else "ok")
    except Exception:  # noqa: BLE001 -- the journal must not break a tool
        log.exception("journal")
    if not isinstance(parsed, dict):
        return payload
    said = None
    if before.get("review"):
        # Taken before the call, whether the call then worked or not.
        said = before["review"]
    elif before.get("problem") and not failed and auto_baseline:
        said = {"baseline": "not taken", "problem": before["problem"]}
    try:
        if failed:
            pass
        elif tool == SAVES_AS:
            data = parsed.get("data") if isinstance(parsed.get("data"), dict) else {}
            summary = data.get("project") if isinstance(data.get("project"), dict) else {}
            new = summary.get("path") or data.get("saved_as") or (arguments or {}).get("new_path")
            old = before.get("project_was")
            if not old:
                said = {"baseline": "not carried over",
                        "problem": "The path the project had before it was saved could not "
                                   "be read%s, so its review baseline stayed with the old "
                                   "path. The new path has no baseline."
                                   % (" (%s)" % before["problem"] if before.get("problem") else "")}
            else:
                said = review.moved(old, new) or said
        elif auto_baseline and tool in OPENS_A_PROJECT:
            said = await review.opened()
    except _review.ReviewError as exc:
        said = {"baseline": "not carried over" if tool == SAVES_AS else "not taken",
                "problem": str(exc)}
    except Exception as exc:  # noqa: BLE001 -- the project is open either way
        log.exception("review baseline")
        said = {"baseline": "not carried over" if tool == SAVES_AS else "not taken",
                "problem": "%s: %s" % (type(exc).__name__, exc)}
    if said is None:
        return payload
    parsed["review"] = said
    return json.dumps(parsed, indent=2, default=str)


def _timeout_envelope(message: str, diag: dict) -> str:
    """The tool result for a call the watcher never answered.

    Usually CODESYS is busy or blocked on a dialog, and the hang diagnosis
    says which. But a CODESYS that is up with no watcher at all cannot answer
    anything, and for that the op timeout is the wrong story: it suggests
    scaling timeouts for an operation that was never picked up. That happens
    with the UI when the Script Engine is missing, where CODESYS stays open
    instead of exiting. The startup problem is reported then, the same one the
    first call got.
    """
    startup_problem = diag.get("startup_problem")
    if startup_problem:
        return error_envelope(
            "TimeoutError", startup_problem,
            hang_diagnosis=diag,
            advice=(
                "The watcher is not running, so the call was never picked up. "
                "This is a startup problem, not a slow operation. See the "
                "message."
            ),
        )
    if (diag.get("heartbeat") or {}).get("mode") == "shared":
        return error_envelope(
            "IpcTimeout", message,
            hang_diagnosis=diag,
            advice=(
                "CODESYS did not respond in time. It is in shared mode, so a "
                "person may be using the window: an entry in 'dialogs' can be "
                "theirs to answer. CODESYS is not restarted in this mode. Ask "
                "the user, then retry."
            ),
        )
    return error_envelope(
        "IpcTimeout", message,
        hang_diagnosis=diag,
        advice=(
            "CODESYS did not respond in time. If 'dialogs' lists a "
            "modal window, the IDE is waiting for input. The dialog "
            "guard auto-confirms safe prompts; a hung watcher is "
            "killed and respawned on the next call. Retry shortly."
        ),
    )


async def _serve(args: argparse.Namespace) -> None:
    # A configuration failure must NOT exit the process. The MCP client reads
    # an immediate exit as "server has no tools" and shows an empty tool list
    # with nothing to explain it (issue #1) -- the user sees a silent failure
    # and has no way to learn that CODESYS_EXE is what is missing. Serve the
    # tool list regardless and put the reason in the first tool result, where
    # the user will actually read it.
    install = None
    install_error: Exception | None = None
    try:
        install = _resolve_install(args)
    except Exception as exc:  # noqa: BLE001 -- reported through the tool result
        install_error = exc
        log.error("no usable CODESYS install: %s", exc)
        log.error("%s", INSTALL_ERROR_ADVICE)
    else:
        log.info("using CODESYS: %s @ %s", install.key, install.install_dir)
        log.info("profile: %s", install.profile_name())

    headless = args.headless or os.environ.get("MCPTOOLKIT_HEADLESS") == "1"
    manager = (
        WatcherManager(
            workdir=args.workdir,
            watcher_script=find_watcher_script(),
            install=install,
            startup_timeout_s=_resolve_startup_timeout(args.startup_timeout, headless),
            show_ide=not headless,
            ide_mode=_resolve_ide_mode(getattr(args, "ide_mode", None)),
        )
        if install is not None
        else None
    )
    # Do NOT await manager.start() here. CODESYS startup takes 30-180s (a cold
    # headless start is the slowest), and the MCP client's `initialize` request
    # has a 60s timeout — blocking init on
    # spawn would always trip the timeout. Spawn lazily on the first tool call
    # via manager.ensure_started() so initialize + list_tools return instantly.

    ipc = IpcClient(
        workdir=args.workdir,
        timeout_scale=_resolve_timeout_scale(args.timeout_scale),
    )
    ipc.plc_policy = _plc_policy(args)
    review = _review.Review(ipc)
    ctx = (
        ToolContext(ipc=ipc, install=install, manager=manager, review=review)
        if install is not None
        else None
    )
    workdir = ipc.workdir
    _review_tools.use_workdir(workdir)
    if getattr(args, "pause", False) or os.environ.get("MCPTOOLKIT_PAUSE") == "1":
        found = _pause.read(workdir)
        if not found.held or found.problem:
            _pause.set_pause(workdir, True, by="server start switch")
    state = _pause.read(workdir)
    if state.held:
        log.warning("paused%s: tools that change anything are refused. "
                    "`mcptoolkit-for-codesys pause off --workdir %s` ends it.",
                    " (%s)" % state.problem if state.problem else "", workdir)
    auto_baseline = not getattr(args, "no_review", False)
    if manager is not None:
        # A waiting call stops as soon as CODESYS is gone, and the dialog
        # guard only clicks while a call is waiting.
        def _watcher_alive() -> bool:
            wp = manager.process
            return wp is None or wp.is_running()

        ipc.watcher_alive = _watcher_alive
        manager.command_in_flight = lambda: ipc.busy

    # Without `version` the SDK reports its own version as this server's.
    server = Server("mcptoolkit-for-codesys", version=__version__)

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [spec.to_mcp_tool() for spec in REGISTRY.specs()]

    @server.list_resources()
    async def list_resources() -> list[Any]:
        return _resources.listing()

    @server.read_resource()
    async def read_resource(uri: Any) -> Any:
        return _resources.read(str(uri))

    access = FileAccess(
        parse_allowed(getattr(args, "allow_dir", None),
                      os.environ.get("MCPTOOLKIT_ALLOWED_DIRS")),
        # The pause state and the review store are the user's. No tool
        # that writes a file may write there.
        protected=([install.install_dir] if install is not None else [])
        + list(protected_paths(workdir)),
    )
    if access.restricted:
        log.info("file access limited to: %s", ", ".join(str(p) for p in access.allowed))
    if ctx is not None:
        # For a file a tool writes that no argument names.
        ctx.file_access = access

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        spec = REGISTRY.get(name)
        if spec is not None and spec.name == BATCH_TOOL:
            payload = await run_batch(arguments or {}, call_one)
            return [TextContent(type="text", text=payload)]
        return await call_one(name, arguments)

    async def call_one(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        spec = REGISTRY.get(name)
        if spec is None:
            return [TextContent(type="text", text=error_envelope(
                "UnknownTool", f"Unknown tool: {name}",
            ))]
        # A pause comes first: before file checks, and before CODESYS is
        # started for a call that will not run. A batch is not asked as a
        # whole; each of its calls comes through here.
        held = _pause.holds(spec.name)
        paused = _pause.check(workdir, spec.name, arguments)
        if paused is not None:
            return [TextContent(type="text", text=paused)]
        # From here on every file path is the one that is checked.
        arguments = access.resolved(spec.name, arguments)
        denied = access.check(spec.name, arguments)
        if denied:
            return [TextContent(type="text", text=error_envelope(
                "FileAccessDenied", denied,
            ))]
        if install_error is not None and spec.needs_install:
            # Answer every call with the configuration problem rather than
            # failing opaquely. This is the only place the user reliably sees
            # it: stderr from an MCP server is usually invisible in the client.
            return [TextContent(type="text", text=error_envelope(
                type(install_error).__name__, str(install_error),
                advice=INSTALL_ERROR_ADVICE,
            ))]
        before: dict[str, Any] = {}
        try:
            if spec.needs_watcher and manager is not None:
                await manager.ensure_started()
            if not held:
                payload = await spec.handler(ctx, arguments or {})
            else:
                if spec.needs_watcher and manager is not None:
                    before = await before_change(review, spec.name, arguments, auto_baseline)
                # The pause is asked once more just before the first command
                # goes to CODESYS: this call may have waited since the gate
                # above, and the person may have paused in that time.
                with last_gate(lambda: _pause.check(workdir, spec.name, arguments)) as gate:
                    payload = await spec.handler(ctx, arguments or {})
                if gate.refusal is not None:
                    payload = gate.refusal
        except WatcherUnresponsive as exc:
            return [TextContent(type="text", text=error_envelope(
                "WatcherUnresponsive", str(exc),
                hang_diagnosis=manager.diagnose_hang(),
                advice=(
                    "The server does not restart this CODESYS: a person "
                    "started it or may be working in it. Ask the user to look "
                    "at its window."
                ),
            ))]
        except WatcherDied as exc:
            log.warning("tool %s: %s", name, exc)
            return [TextContent(type="text", text=error_envelope(
                "WatcherDied", str(exc),
                hang_diagnosis=manager.diagnose_hang(),
                advice=(
                    "CODESYS is gone, so this is not a slow operation and a "
                    "longer timeout will not help. Reopen the project and "
                    "check what was saved."
                ),
            ))]
        except IpcTimeout as exc:
            # A timeout almost always means CODESYS is blocked on a modal
            # dialog. Capture which one and hand the LLM something actionable
            # instead of a bare "no result" — then mark the watcher for
            # recovery on the next call.
            diag = manager.diagnose_hang()
            log.warning("tool %s timed out; hang diagnosis: %s", name, diag)
            return [TextContent(
                type="text", text=_timeout_envelope(str(exc), diag),
            )]
        except Exception as exc:  # noqa: BLE001 — surface all failures to the LLM
            log.exception("tool %s failed", name)
            return [TextContent(type="text", text=error_envelope(
                type(exc).__name__, str(exc),
                advice="Host-side tool error. See the message; retry or adjust arguments.",
            ))]
        if held:
            payload = await after_change(workdir, review, spec.name, arguments or {},
                                         payload, auto_baseline, before)
        return [TextContent(type="text", text=payload)]

    # Background guard: auto-confirm the watcher's own modal dialogs (storage
    # upgrade, save prompts) so a scripted op never wedges waiting for a click.
    if manager is not None:
        manager.start_dialog_guard()

    try:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    finally:
        if manager is not None:
            await manager.stop_dialog_guard()
            await manager.stop()


def main() -> None:
    if sys.argv[1:2] == ["operator"]:
        raise SystemExit(plc_access.operator_cli(sys.argv[2:]))
    if sys.argv[1:2] == ["pause"]:
        raise SystemExit(_pause.cli(sys.argv[2:]))
    if sys.argv[1:2] == ["setup"]:
        from .client_setup import setup_cli

        raise SystemExit(setup_cli(sys.argv[2:]))
    args = _build_parser().parse_args()
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(_serve(args))
    except KeyboardInterrupt:
        log.info("interrupted; shutting down.")


if __name__ == "__main__":
    main()
