"""Online / runtime MCP tools."""
from __future__ import annotations

import os
from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, error_envelope, format_result


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float = 60.0) -> str:
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


# Ops that actuate physical equipment. They require an explicit `confirm: true`
# so an LLM can't start/reset/perturb a live PLC by accident — the skill's
# "confirm destructive actions" pattern, enforced at the MCP boundary before
# anything reaches CODESYS.
_CONFIRM_REQUIRED = {
    "online.start": "START the PLC application: the controlled equipment may move/run",
    "online.reset": "RESET the PLC application",
    "online.write": "WRITE values to the LIVE PLC: can change outputs / move actuators",
    "online.force": "FORCE values on the LIVE PLC: overrides program logic on outputs",
}

# What each kind of reset does, for the confirmation message. The watcher's
# preview says the same in more words.
_RESET_CONFIRM = {
    "warm": "variables are re-initialised, RETAIN and PERSISTENT ones are kept",
    "cold": "variables are re-initialised, RETAIN ones included",
    "origin": "the application is REMOVED from the PLC and every variable is "
              "cleared, RETAIN and PERSISTENT included",
}


def _login_mode(args: dict[str, Any]) -> str:
    return str(args.get("mode") or "never").strip().lower()


def _login_needs_confirm(args: dict[str, Any]) -> str | None:
    """What a login would do to the controller, or None for a plain attach.

    Only `mode: keep` leaves the controller's program alone. Every other
    mode can download, which replaces what is running there, so it is
    gated like start/reset/write/force.
    """
    effects = []
    mode = _login_mode(args)
    if mode != "keep":
        effects.append(
            {
                "force": "apply an ONLINE CHANGE to the running program",
                "try": "apply an ONLINE CHANGE to the running program, or a "
                       "FULL DOWNLOAD that replaces it if that is not possible",
                "online_change": "apply an ONLINE CHANGE to the running "
                                 "program, or a FULL DOWNLOAD that replaces "
                                 "it if that is not possible",
            }.get(mode, "DOWNLOAD this project's application, replacing the "
                        "program on the controller")
        )
    if bool(args.get("delete_foreign_apps", False)):
        effects.append("REMOVE every other application from the controller")
    return " and ".join(effects) or None


async def _online_call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float = 60.0) -> str:
    """Host-side wrapper for online ops adding two safety controls:

    1. Env-var credential references: `username_env`/`password_env` name an
       environment variable the HOST reads, so the raw secret never appears in
       the tool-call arguments (which are logged in the conversation transcript).
    2. Confirm-gate: physical-impact ops require `confirm: true`.
    """
    args = dict(args or {})
    # 1. Resolve env-var credential references.
    for field in ("username", "password"):
        env_key = args.pop(field + "_env", None)
        if env_key and not args.get(field):
            val = os.environ.get(env_key)
            if val is None or val == "":
                return error_envelope(
                    "MissingEnvCredential",
                    f"environment variable {env_key!r} (for {field}) is not set on the host",
                )
            args[field] = val
    # 2. Dry run: a preview goes to a watcher op of its own, one that only
    #    reads. The actuating op never sees the request, so a preview cannot
    #    turn into the real thing through a lost or misread flag.
    if op in _CONFIRM_REQUIRED and bool(args.pop("dry_run", False)):
        args.pop("confirm", None)
        args["action"] = op.split(".", 1)[1]
        return format_result(await ctx.ipc.call("online.preview", args, timeout_s=timeout))
    if op == "online.login" and bool(args.pop("dry_run", False)):
        args.pop("confirm", None)
        for secret in ("username", "password"):
            args.pop(secret, None)   # a preview never authenticates
        args["action"] = "login"
        return format_result(await ctx.ipc.call("online.preview", args, timeout_s=60.0))
    args.pop("dry_run", None)
    # 3. Confirm-gate for actuating ops.
    if op in _CONFIRM_REQUIRED:
        if not bool(args.pop("confirm", False)):
            what = _CONFIRM_REQUIRED[op]
            if op == "online.reset":
                kind = str(args.get("kind") or "warm").strip().lower()
                kind = "origin" if kind == "original" else kind
                what += f" ({kind}): " + _RESET_CONFIRM.get(kind, "unknown kind")
            return error_envelope(
                "ConfirmationRequired",
                f"This will {what}. Re-call with confirm: true to proceed.",
                requires="confirm: true",
            )
    if op == "online.login":
        effect = _login_needs_confirm(args)
        if effect and not bool(args.pop("confirm", False)):
            return error_envelope(
                "ConfirmationRequired",
                f"This login (mode '{_login_mode(args)}') will {effect}. Ask "
                f"the user first, then re-call with confirm: true. To attach "
                f"to what is already running and change nothing, use mode "
                f"'keep'. `dry_run: true` reports whether the controller "
                f"already runs this project.",
                requires="confirm: true",
            )
    args.pop("confirm", None)  # never forward to the watcher
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


def _common() -> dict:
    return {
        "project_path": {"type": "string"},
        "application": {
            "type": "string",
            "description": (
                "Which application, and so which controller: its name, its "
                "device's name, or `Device/Application`. Needed when the "
                "project has several; a name that fits more than one is "
                "refused, never guessed."
            ),
        },
    }


_DRY_RUN = {
    "type": "boolean",
    "description": (
        "Preview only: report what this call would do (current value next to "
        "the new one, the application state, what is already forced) and "
        "change nothing on the PLC. Needs no `confirm`."
    ),
}


_DISCARD_PREPARED = {
    "type": "boolean",
    "default": False,
    "description": (
        "Drop values that are already prepared in CODESYS (left by a failed "
        "call, or prepared by hand in the IDE) before doing this. Without it "
        "the call is refused when there are any, because CODESYS would "
        "commit them together with yours."
    ),
}


def _cred_props() -> dict:
    return {
        "username_env": {
            "type": "string",
            "description": (
                "Name of a host environment variable holding the username. "
                "Preferred over `username` so the secret stays out of the "
                "tool-call log."
            ),
        },
        "password_env": {
            "type": "string",
            "description": (
                "Name of a host environment variable holding the password. "
                "Preferred over `password` so the secret stays out of the "
                "tool-call log."
            ),
        },
    }


REGISTRY.register(ToolSpec(
    name="codesys.online.login",
    description=(
        "On a device in simulation this always works. A REAL controller is "
        "out of reach unless the person started the server with --plc-access "
        "monitor or control (see codesys.info); otherwise the call returns "
        "PlcAccessDenied. "
        "Log into the target device. Destructive unless `mode` is `keep`: "
        "every other mode changes the program on the controller and so "
        "requires `confirm: true`. Ask the user before confirming.\n"
        "  - `keep`: attach to what is running and change nothing. Use this "
        "to just look at a live controller.\n"
        "  - `never`/`download` (default): FULL DOWNLOAD. Replaces the "
        "program on the controller with this project's.\n"
        "  - `try`/`online_change`: online change if possible, else download.\n"
        "  - `force`: online change only; nothing happens if it is not possible.\n"
        "`delete_foreign_apps: true` also removes every other application "
        "from the controller (off by default). `dry_run: true` logs in "
        "nowhere and reports whether the project is already the one running "
        "and whether an online change is possible.\n"
        "Requires the device's connection (gateway + target node) configured AND "
        "a runtime reachable. `application` selects which app when the project "
        "has several (by app name OR owning device name).\n"
        "\n"
        "CREDENTIALS: if the runtime requires authentication, pass `username` and "
        "`password`. ALWAYS obtain these from the user. Never invent, guess, "
        "default, or reuse a hardcoded value. If you don't have them and login "
        "fails on auth, ASK THE USER for the device username and password and "
        "retry. Creating a NEW device user (on a fresh runtime with none) is a "
        "deliberate act: only set `setup_initial_user: true` when the user has "
        "explicitly asked to provision that account."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": ["never", "download", "try", "online_change", "force", "keep"],
                "default": "never",
            },
            "delete_foreign_apps": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Remove every application on the controller that is not "
                    "in this project. Destructive; needs `confirm: true`."
                ),
            },
            "dry_run": {
                "type": "boolean",
                "description": (
                    "Preview only: report whether the controller already "
                    "runs this project and whether an online change is "
                    "possible. Logs in nowhere and changes nothing."
                ),
            },
            "confirm": {
                "type": "boolean",
                "description": (
                    "Must be true for any mode but `keep`, and for "
                    "`delete_foreign_apps`: acknowledges the program on "
                    "the controller is changed."
                ),
            },
            "username": {
                "type": "string",
                "description": (
                    "Device user to authenticate as, supplied BY THE USER. "
                    "Never auto-generate or default this."
                ),
            },
            "password": {
                "type": "string",
                "description": (
                    "Device password, supplied BY THE USER. Never invent one. "
                    "Must satisfy the runtime policy (8+ chars, "
                    "upper+lower+digit+special) for new accounts."
                ),
            },
            "setup_initial_user": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Create `username` as the initial device user if the runtime "
                    "has none. Off by default. Only enable when the user has "
                    "explicitly asked to provision a new account, using "
                    "credentials they chose."
                ),
            },
            **_cred_props(),
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _online_call(ctx, "online.login", args, 600.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.set_credentials",
    description=(
        "Register device-user credentials for the target runtime, separately "
        "from login. A fresh CODESYS SP22 soft PLC ships with no user and "
        "enforces a password policy (8+ chars, upper+lower+digit+special).\n"
        "\n"
        "ALWAYS get `username` and `password` FROM THE USER. Never generate, "
        "guess, or hardcode them. `setup_initial_user` (default false) actually "
        "CREATES `username` on the runtime if it has none; only enable it when "
        "the user has explicitly asked to provision that account, with a "
        "password they chose. Without it, this just registers credentials for "
        "authenticating against existing users."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "username": {"type": "string", "description": "Supplied by the user."},
            "password": {"type": "string", "description": "Supplied by the user; never invented."},
            "setup_initial_user": {"type": "boolean", "default": False},
            "can_change_password": {"type": "boolean", "default": True},
            "must_change_password": {"type": "boolean", "default": False},
            **_cred_props(),
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _online_call(ctx, "online.set_credentials", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.logout",
    description="Disconnect from the target device.",
    input_schema={"type": "object", "properties": _common(), "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "online.logout", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.start",
    description=(
        "Start the running application (transition to RUN). Physical-impact: "
        "controlled equipment may move/run, so this requires `confirm: true`. "
        "`dry_run: true` reports the current state instead and starts nothing."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "dry_run": _DRY_RUN,
            "confirm": {
                "type": "boolean",
                "description": "Must be true: acknowledges the PLC will run.",
            },
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _online_call(ctx, "online.start", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.stop",
    description=(
        "Stop the running application (transition to STOP). The controlled "
        "equipment stops being controlled: ask the user before stopping a "
        "live machine."
    ),
    input_schema={"type": "object", "properties": _common(), "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "online.stop", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.reset",
    description=(
        "Reset the application. Requires `confirm: true`; ask the user first. "
        "warm re-initialises variables and keeps RETAIN and PERSISTENT ones; "
        "cold also clears RETAIN ones; origin/original REMOVES the application "
        "from the PLC and clears everything. `force_kill` "
        "(default true) stops the app if it's running before resetting. "
        "`dry_run: true` reports the state and what the reset would clear, "
        "and resets nothing."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["warm", "cold", "origin", "original"], "default": "warm"},
            "force_kill": {"type": "boolean", "default": True},
            "dry_run": _DRY_RUN,
            "confirm": {
                "type": "boolean",
                "description": "Must be true: acknowledges the reset; what it clears depends on `kind`.",
            },
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _online_call(ctx, "online.reset", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.state",
    description="Report the application_state / operation_state / is_logged_in flags.",
    input_schema={"type": "object", "properties": _common(), "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "online.state", args, 10.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.read",
    description=(
        "Read one or more IEC expressions from the live device. Expressions are "
        "the same syntax as the Watch window: e.g. 'PLC_PRG.iCounter', "
        "'Application.GVL.bDone'."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "expression": {"type": "string"},
            "expressions": {"type": "array", "items": {"type": "string"}},
            **_common(),
        },
        "oneOf": [
            {"required": ["expression"]},
            {"required": ["expressions"]},
        ],
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "online.read", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.write",
    description=(
        "Write one or more IEC expressions to the live device. Requires "
        "`confirm: true`; ask the user first. Values are sent "
        "as strings and CODESYS coerces to the declared type. `dry_run: true` "
        "shows each current value next to the new one and writes nothing. "
        "Every expression is checked before anything is written, and the "
        "call is refused if other values are already prepared in CODESYS "
        "(see `online.forced`), so only the values named here are written."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "expression": {"type": "string"},
            "value": {"type": ["string", "number", "boolean"]},
            "writes": {
                "type": "object",
                "additionalProperties": {"type": ["string", "number", "boolean"]},
                "description": "Map of expression -> value for batch writes.",
            },
            "dry_run": _DRY_RUN,
            "discard_prepared": _DISCARD_PREPARED,
            "confirm": {
                "type": "boolean",
                "description": "Must be true: acknowledges this changes live PLC values.",
            },
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _online_call(ctx, "online.write", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.force",
    description=(
        "Force expressions to a value (override scan-cycle writes). Requires "
        "`confirm: true`; ask the user first. "
        "`dry_run: true` shows each current value next to the one it would be "
        "forced to, and what is already forced, without forcing anything. "
        "Refused if other values are already prepared in CODESYS, so only "
        "the values named here are forced."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "expression": {"type": "string"},
            "value": {"type": ["string", "number", "boolean"]},
            "forces": {
                "type": "object",
                "additionalProperties": {"type": ["string", "number", "boolean"]},
            },
            "dry_run": _DRY_RUN,
            "discard_prepared": _DISCARD_PREPARED,
            "confirm": {
                "type": "boolean",
                "description": "Must be true: forcing overrides program logic on live outputs.",
            },
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _online_call(ctx, "online.force", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.unforce_all",
    description=(
        "Release all forced expressions. The program's own logic takes the "
        "outputs back at once, so check `online.forced` and ask the user "
        "before releasing forces on a live machine."
    ),
    input_schema={"type": "object", "properties": _common(), "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "online.unforce_all", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.snapshot",
    description=(
        "Read several live expressions at one instant, returning "
        "`{timestamp, application_state, values}`, a monitoring snapshot. "
        "For a struct or array, list each member/element expression "
        "(`PLC_PRG.st.member`, `arr[1]`); SP22 returns one string per "
        "expression. Read-only."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "expression": {"type": "string"},
            "expressions": {"type": "array", "items": {"type": "string"}},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "online.snapshot", args, 30.0),
))


async def _watch(ctx: ToolContext, args: dict[str, Any]) -> str:
    # The op runs for `duration_s`; the wait must outlast it.
    try:
        duration = float(args.get("duration_s") or 5.0)
    except (TypeError, ValueError):
        duration = 5.0
    return await _call(ctx, "online.watch", args, min(max(duration, 0.1), 60.0) + 30.0)


REGISTRY.register(ToolSpec(
    name="codesys.online.watch",
    description=(
        "Watch live expressions over time: sample them every `interval_ms` "
        "for `duration_s` (default 5 s, at most 60) and return the series "
        "plus a per-expression `summary` (first, last, min, max, number of "
        "changes). Use it to see a counter run, a value settle, or whether a "
        "signal toggles. Read-only. Other tool calls wait until it ends."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "expression": {"type": "string"},
            "expressions": {"type": "array", "items": {"type": "string"}},
            "duration_s": {"type": "number", "minimum": 0.1, "maximum": 60, "default": 5},
            "interval_ms": {"type": "integer", "minimum": 20, "maximum": 10000, "default": 200},
            "max_samples": {"type": "integer", "minimum": 2, "maximum": 1000, "default": 300},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=_watch,
))


REGISTRY.register(ToolSpec(
    name="codesys.online.forced",
    description=(
        "List the expressions currently FORCED and PREPARED on the target "
        "(read-only). Forces override program logic on live outputs, so check "
        "this before a run; release them with `online.unforce_all`. A list "
        "that CODESYS did not give is `null`, with the reason under "
        "`unavailable`: that is unknown, not empty."
    ),
    input_schema={"type": "object", "properties": _common(), "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "online.forced", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.create_boot",
    description="Build the boot application on the target device.",
    input_schema={"type": "object", "properties": _common(), "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "online.create_boot", args, 120.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.source_download",
    description="Embed the project source archive on the target device.",
    input_schema={"type": "object", "properties": _common(), "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "online.source_download", args, 600.0),
))


async def _single_cycle(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    if not bool(args.pop("confirm", False)):
        return error_envelope(
            "ConfirmationRequired",
            "This will RUN the PLC application for one cycle: inputs are read "
            "and outputs are written, so controlled equipment may move. "
            "Re-call with confirm: true to proceed.",
            requires="confirm: true",
        )
    return format_result(await ctx.ipc.call("online.single_cycle", args, timeout_s=60.0))


REGISTRY.register(ToolSpec(
    name="codesys.online.single_cycle",
    description=(
        "Run the logged-in, stopped application for exactly one cycle (or "
        "`cycles` of them, one after the other), then leave it stopped. For "
        "stepping through logic and reading the values in between. "
        "Physical-impact: each cycle reads inputs and writes outputs, so it "
        "requires `confirm: true`. It works on the IDE's active application."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "cycles": {"type": "integer", "default": 1, "minimum": 1, "maximum": 100},
            "confirm": {"type": "boolean",
                        "description": "Must be true: acknowledges the PLC will run a cycle."},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=_single_cycle,
))


# ---------------------------------------------------------------------------
# Breakpoints, stepping, device log.
#
# These go through components of the IDE that CODESYS does not document for
# scripting (see scripts/handlers/internal_h.py). They answer "not available"
# on a CODESYS version that lacks them.
# ---------------------------------------------------------------------------

def _gated(op: str, warning: str, timeout: float):
    async def handler(ctx: ToolContext, args: dict[str, Any]) -> str:
        args = dict(args or {})
        if not bool(args.pop("confirm", False)):
            return error_envelope("ConfirmationRequired", warning, requires="confirm: true")
        return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))
    return handler


async def _plain(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float) -> str:
    return format_result(await ctx.ipc.call(op, dict(args or {}), timeout_s=timeout))


REGISTRY.register(ToolSpec(
    name="codesys.online.set_breakpoint",
    description=(
        "Set a breakpoint on a line of a POU's Structured Text "
        "implementation. Physical-impact: when the application reaches the "
        "line it HALTS, and its outputs stop being updated until it is "
        "resumed, so it requires `confirm: true`. Use it in simulation or "
        "on a machine that may stop. `line` has to hold a statement; the "
        "error names the lines that do. Then `online.where` shows where the "
        "application stands, `online.step` goes on line by line, "
        "`online.start` resumes, `online.clear_breakpoint` removes it."
    ),
    input_schema={
        "type": "object",
        "required": ["target", "line"],
        "properties": {
            "target": {"type": "string", "description": "The POU, method or action."},
            "line": {"type": "integer", "minimum": 1,
                     "description": "Line of the implementation, from 1."},
            "confirm": {"type": "boolean",
                        "description": "Must be true: acknowledges the application will halt."},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=_gated(
        "online.set_breakpoint",
        "A breakpoint HALTS the application when it is reached: the program "
        "stops and outputs are no longer updated. Controlled equipment may "
        "stop in an unsafe position. Re-call with confirm: true to proceed.",
        60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.clear_breakpoint",
    description=(
        "Remove a breakpoint (`target` and `line`), every breakpoint of one "
        "POU (`target` alone), or all of them (`all: true`). A halted "
        "application stays halted until `online.start`."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {"type": "string"},
            "line": {"type": "integer", "minimum": 1},
            "all": {"type": "boolean", "default": False},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _plain(ctx, "online.clear_breakpoint", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.breakpoints",
    description="List the breakpoints set in the application, with their line of code.",
    input_schema={
        "type": "object",
        "properties": {**_common()},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _plain(ctx, "online.breakpoints", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.where",
    description=(
        "Where a halted application stands: the POU, the line and its code, "
        "the instance, and which steps are possible. For a running "
        "application it says so. With breakpoints set it waits up to "
        "`wait_ms` for the application to reach one."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "wait_ms": {"type": "integer", "default": 1000, "minimum": 0, "maximum": 10000},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _plain(ctx, "online.where", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.step",
    description=(
        "Step a halted application: `over` the current line, `into` the "
        "call on it, or `out` of the current POU. Physical-impact: the code "
        "it runs writes outputs, so it requires `confirm: true`. Returns "
        "where the application stands afterwards. Read values in between "
        "with `online.read`."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["over", "into", "out"], "default": "over"},
            "confirm": {"type": "boolean",
                        "description": "Must be true: acknowledges code will run."},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=_gated(
        "online.step",
        "A step RUNS code of the PLC application: outputs may change and "
        "controlled equipment may move. Re-call with confirm: true to proceed.",
        60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.online.device_log",
    description=(
        "Read the controller's log: time, severity, component and text of "
        "each entry, newest last. Needs a login. `min_severity` (info, "
        "warning, error, exception) and `contains` narrow it; `limit` caps "
        "it to the newest entries."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "default": 100, "minimum": 1, "maximum": 1000},
            "min_severity": {"type": "string",
                             "enum": ["info", "warning", "error", "exception"]},
            "contains": {"type": "string"},
            "logger": {"type": "string", "description": "Default: the controller's first log."},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _plain(ctx, "online.device_log", args, 90.0),
))


_TEST_STEP = {
    "set": {"type": "object",
            "description": "Values to write first: {expression: value}."},
    "cycles": {"type": "integer", "minimum": 0, "maximum": 100, "default": 1,
               "description": "Cycles to run after writing."},
    "expect": {"type": "object",
               "description": "Values to compare afterwards: {expression: value}."},
    "tolerance": {"type": "number",
                  "description": "Allowed difference for numbers. Default 0, which "
                                 "means exactly equal: give a tolerance for REAL "
                                 "and LREAL values."},
    "until": {"type": "boolean", "default": False,
              "description": "Cycle until the `expect` beside it holds, at most "
                             "`cycles` times, instead of exactly `cycles` times."},
}


def _beside_steps(field: dict[str, Any]) -> dict[str, Any]:
    """A field of a case without steps. It names no default, so a client
    that fills in defaults does not send it beside `steps`."""
    out = {k: v for k, v in field.items() if k != "default"}
    default = " Default: %s." % str(field["default"]).lower() if "default" in field else ""
    out["description"] += default + " Not beside `steps`."
    return out


REGISTRY.register(ToolSpec(
    name="codesys.online.test",
    description=(
        "Run test cases against the application in SIMULATION: for each case, "
        "write inputs (`set`), run an exact number of `cycles`, and compare "
        "values (`expect`). Returns pass or fail per case with the actual "
        "values. Refused unless the device is in simulation mode, so it "
        "cannot reach a real controller. Each case starts from a cold reset "
        "unless `reset: false`. A case with several phases uses `steps`, a "
        "list of `{set, cycles, expect}`. An `expect` on the case beside "
        "`steps` is checked after the last step, without another cycle, and its "
        "failures carry `final: true`; `set`, `cycles` and `until` beside "
        "`steps` are refused. A case without any `expect` is refused, because "
        "it would pass without checking anything. Strings compare as text, with "
        "their case. Expressions are written as for "
        "`online.read` (`PLC_PRG.fbMotor.xRun`). Numbers compare as numbers "
        "(`5` equals `INT#5`, `true` equals `TRUE`). Cycles run as fast as "
        "the simulation goes, so a timer needs real time: for time-based "
        "logic, make the time an input of the block under test. With more "
        "than one task (a visualization adds one) a single cycle runs the "
        "task that is due, so `cycles` is not an exact count for one task: "
        "use `until: true` in a step to cycle until the `expect` of that "
        "step holds. The "
        "result carries a warning then. Needs a login and a stopped "
        "application."
    ),
    input_schema={
        "type": "object",
        "required": ["cases"],
        "properties": {
            "cases": {
                "type": "array", "minItems": 1, "maxItems": 100,
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "reset": {"type": "boolean", "default": True,
                                  "description": "Cold reset before the case."},
                        "steps": {"type": "array", "items": {
                            "type": "object", "properties": dict(_TEST_STEP),
                            "additionalProperties": False}},
                        **_TEST_STEP,
                        **{k: _beside_steps(_TEST_STEP[k]) for k in ("set", "cycles", "until")},
                    },
                    "additionalProperties": False,
                },
            },
            "stop_on_fail": {"type": "boolean", "default": False},
            **_common(),
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _plain(ctx, "online.test", args, 600.0),
))
