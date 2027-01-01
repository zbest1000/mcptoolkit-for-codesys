# -*- coding: utf-8 -*-
"""
Online / runtime handlers — connect to a PLC, download, control, read/write.

Ops:
  online.login            log into the target device (download or online change)
  online.logout
  online.start
  online.stop
  online.reset            cold / warm / origin
  online.state            current app + operation state
  online.read             read one or more IEC expressions
  online.write            write one or more IEC expressions (commit prepared)
  online.force            hold expression at a value (force)
  online.unforce_all
  online.create_boot      build boot application on target
  online.source_download  embed source archive on target

Login modes (map to OnlineChangeOption — verified member names on SP22):
  download / never  -> OnlineChangeOption.Never  (full download, no online change)
  try               -> OnlineChangeOption.Try    (online change if possible, else download)
  force             -> OnlineChangeOption.Force  (force online change)
  keep              -> OnlineChangeOption.Keep    (keep current code on target)
"""
import time
import _registry
import _codesys_helpers as h


# Stable CODESYS type GUID for IEC Application objects. The tree object's
# `.type` is a GUID string, NOT a human name, so substring-matching
# "application" never worked — match the GUID instead.
_APP_TYPE_GUID = h.TYPEGUID_APPLICATION


def _resolve_app(args):
    """The application an online op is aimed at.

    A name that fits several applications is refused, never resolved to the
    first one: every op here acts on a controller, and the wrong one must
    not be picked silently. See `h.choose_application`.
    """
    return h.resolve_application(h.resolve_project(args), args.get("application"))


def _online_app(args):
    app = _resolve_app(args)
    oapp = h.online_obj().create_online_application(app)
    return app, oapp


def _device_for_app(app):
    """Walk up from an Application to its owning device node, or None."""
    return h.owning_device(app)


def _target(app):
    """Which controller an op went to: named in every actuating result."""
    dev = _device_for_app(app)
    out = {"application": h.application_label(
        h._safe_name(app), h._safe_name(dev) if dev is not None else None)}
    if dev is not None:
        for key, getter in (("address", "get_address"),
                            ("simulation", "get_simulation_mode")):
            try:
                value = getattr(dev, getter)()
                out[key] = bool(value) if key == "simulation" else str(value)
            except Exception:
                pass
    return out


def _apply_credentials(args, app):
    """Set device credentials before a login, if provided.

    On a fresh SP22 runtime the device has no user yet and enforces a password
    policy, so the first connect needs:
      - `set_default_credentials(user, pw)` so login authenticates, AND
      - `set_credentials_for_initial_user(...)` to CREATE that first user
        (when `setup_initial_user` is true, the default for a first download).
    Both are no-ops if the runtime already has matching users.
    """
    user = args.get("username")
    pw = args.get("password")
    if not user or pw is None:
        return {"credentials": "not_provided"}
    online = h.online_obj()
    online.set_default_credentials(user, pw)
    out = {"default_credentials": "set", "username": user}
    if args.get("setup_initial_user", False):
        dev = _device_for_app(app)
        if dev is not None:
            try:
                odev = online.create_online_device(dev)
                odev.set_credentials_for_initial_user(
                    user, pw,
                    bool(args.get("can_change_password", True)),
                    bool(args.get("must_change_password", False)),
                )
                out["initial_user"] = "set"
            except Exception as exc:  # noqa: BLE001
                # Already-provisioned runtimes reject re-creating the user;
                # that's fine — default_credentials still authenticate.
                out["initial_user"] = "skipped: " + str(exc)[:120]
    return out


def _login_mode(s):
    """Map a friendly mode string to OnlineChangeOption.

    SP22 members are Never / Try / Force / Keep (verified at runtime) — the
    old code mapped to `login_on_download_no_change*` names that don't exist,
    so every login raised. Default 'never' = full download, no online change.
    """
    OLM = h._g("OnlineChangeOption")
    m = (s or "never").strip().lower()
    mapping = {
        # full download, no online change (the safe default for first download)
        "never": getattr(OLM, "Never", None),
        "download": getattr(OLM, "Never", None),
        "login_on_download_no_change_no_oc": getattr(OLM, "Never", None),
        "login_on_download_no_change": getattr(OLM, "Never", None),
        # online change if possible, else download
        "try": getattr(OLM, "Try", None),
        "online_change": getattr(OLM, "Try", None),
        "login_with_online_change": getattr(OLM, "Try", None),
        # force online change
        "force": getattr(OLM, "Force", None),
        # keep current code on the target
        "keep": getattr(OLM, "Keep", None),
    }
    v = mapping.get(m)
    if v is None:
        raise RuntimeError(
            "Unknown login mode " + repr(m)
            + ". Use one of: never/download, try/online_change, force, keep."
        )
    return v


@_registry.handler("online.set_credentials")
def op_set_credentials(args):
    """Provision device-user credentials for the target runtime.

    Required before the first login to an SP22 soft PLC, which ships with no
    user and enforces a password policy (8+ chars, mixed case, digit, special).
    Pass `username` + `password`; `setup_initial_user` (default true) also
    creates that user on the runtime if it has none yet."""
    app = _resolve_app(args)
    result = _apply_credentials(args, app)
    return result


@_registry.handler("online.login")
def op_login(args):
    app, oapp = _online_app(args)
    cred = _apply_credentials(args, app)
    mode = _login_mode(args.get("mode"))
    # Off unless asked for: it removes every other application from the
    # controller, and the host asks for `confirm` before it lets it through.
    delete_foreign = bool(args.get("delete_foreign_apps", False))
    try:
        oapp.login(mode, delete_foreign)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        low = msg.lower()
        creds_given = bool(args.get("username"))
        if "compile error" in low:
            # CODESYS words this as "Login failed: Compile errors occurred",
            # which the check below would take for a password problem.
            raise RuntimeError(
                "Login failed: the application does not compile. Run build.build, "
                "fix the errors it lists, then log in again. [detail: " + msg[:300] + "]")
        # Auth/policy failures should steer the caller to ASK THE USER for
        # credentials rather than invent any. We never auto-create a user here.
        if any(k in low for k in ("password", "credential", "user name",
                                  "username", "authentication", "not authorized",
                                  "login failed")):
            hint = (
                ". The runtime requires authentication. Ask the USER for the "
                "device username and password and pass them as `username`/"
                "`password`. Do NOT invent credentials. To CREATE a new device "
                "user on a fresh runtime, the user must explicitly opt in via "
                "`setup_initial_user: true` with a password they choose "
                "(policy: 8+ chars, upper+lower+digit+special)."
            )
            if creds_given:
                hint = (
                    ". The supplied credentials were rejected (wrong user/"
                    "password, or password fails the runtime policy). Ask the "
                    "USER to confirm the correct device credentials."
                )
            raise RuntimeError("Login failed" + hint + " [detail: " + msg[:300] + "]")
        raise
    out = {
        "logged_in": bool(getattr(oapp, "is_logged_in", False)),
        "mode": str(args.get("mode") or "never"),
        "deleted_foreign_apps": delete_foreign,
        "state": str(getattr(oapp, "application_state", "")),
        "credentials": cred,
        "target": _target(app),
    }
    if not out["logged_in"]:
        out["note"] = ("login() returned without an error, but CODESYS does "
                       "not report the application as logged in.")
    return out


@_registry.handler("online.logout")
def op_logout(args):
    _, oapp = _online_app(args)
    oapp.logout()
    return {"logged_in": False}


@_registry.handler("online.start")
def op_start(args):
    app, oapp = _online_app(args)
    if _start_with_breakpoints(app):
        h.system_obj().delay(300)
        return {"started": True, "state": str(getattr(oapp, "application_state", "")),
                "note": "Breakpoints are set: the application halts when it reaches "
                        "one. online.where shows where it stands."}
    oapp.start()
    return {"started": True, "state": str(getattr(oapp, "application_state", ""))}


def _start_with_breakpoints(app):
    """Start without waiting for the run state, when breakpoints are set.

    The script interface's start() waits until the application reports
    "run". With a breakpoint in the first cycle it halts before that, and
    start() fails with a timeout a minute later. The IDE's own start
    returns at once. False means: nothing was done, start the normal way.
    """
    try:
        from handlers import internal_h
        bpm = internal_h._service("_3S.CoDeSys.Breakpoints.IBPManager")
        if not list(bpm.GetBreakpoints(app.guid)):
            return False
        internal_h._system_instance("OnlineMgr").GetApplication(app.guid).Start()
        return True
    except Exception:
        return False


@_registry.handler("online.stop")
def op_stop(args):
    _, oapp = _online_app(args)
    oapp.stop()
    return {"stopped": True, "state": str(getattr(oapp, "application_state", ""))}


@_registry.handler("online.reset")
def op_reset(args):
    _, oapp = _online_app(args)
    kind = (args.get("kind") or "warm").strip().lower()
    force_kill = bool(args.get("force_kill", True))
    # SP22 ResetOption uses PascalCase members (Cold/Warm/Original) — verified
    # at runtime. reset() signature is reset(reset_option, force_kill) — the
    # second arg was missing before, which raised TypeError on every call.
    try:
        RT = h._g("ResetOption")
        mapping = {
            "warm": getattr(RT, "Warm", None),
            "cold": getattr(RT, "Cold", None),
            "origin": getattr(RT, "Original", None),
            "original": getattr(RT, "Original", None),
        }
        opt = mapping.get(kind)
        if opt is None:
            raise RuntimeError("Unknown reset kind: " + repr(kind))
        oapp.reset(opt, force_kill)
    except RuntimeError:
        # If ResetOption isn't exposed (older SPs), try the convenience methods.
        if kind == "warm" and hasattr(oapp, "reset_warm"):
            oapp.reset_warm()
        elif kind == "cold" and hasattr(oapp, "reset_cold"):
            oapp.reset_cold()
        elif kind in ("origin", "original") and hasattr(oapp, "reset_origin"):
            oapp.reset_origin()
        else:
            raise
    return {"reset": kind, "state": str(getattr(oapp, "application_state", ""))}


@_registry.handler("online.state")
def op_state(args):
    _, oapp = _online_app(args)
    return {
        "application_state": str(getattr(oapp, "application_state", "")),
        "operation_state": str(getattr(oapp, "operation_state", "")),
        "is_logged_in": bool(getattr(oapp, "is_logged_in", False)),
    }


@_registry.handler("online.read")
def op_read(args):
    _, oapp = _online_app(args)
    exprs = args.get("expressions")
    if not exprs:
        single = args.get("expression")
        if not single:
            raise RuntimeError("online.read: provide 'expression' or 'expressions'")
        return {"values": {single: _value_to_jsonable(oapp.read_value(single))}}
    values = oapp.read_values(list(exprs))
    out = {}
    for expr, val in zip(exprs, values):
        out[expr] = _value_to_jsonable(val)
    return {"values": out}


def _prepared(oapp):
    try:
        return [str(x) for x in oapp.get_prepared_expressions()]
    except Exception:
        return []


def _unprepare(oapp, expressions):
    for expr in expressions:
        try:
            oapp.set_prepared_value(expr, None)
        except Exception:
            try:
                oapp.set_prepared_value(expr, "")
            except Exception:
                pass


def _commit_values(oapp, targets, commit, what, discard_prepared):
    """Write or force exactly `targets`, and nothing else.

    CODESYS commits every value that is "prepared" for the application, not
    the ones a caller names: `write_prepared_values()` also writes what an
    earlier failed call left behind and what someone prepared by hand in the
    IDE. So this refuses to start while anything is prepared, checks every
    expression before preparing the first, and takes its own preparations
    back if the commit fails.
    """
    try:
        pending = [str(x) for x in oapp.get_prepared_expressions()]
    except Exception as exc:  # noqa: BLE001
        # Not knowing what is prepared is not "nothing is prepared": the
        # commit would take along whatever is there.
        raise RuntimeError(
            "online." + what + ": refused, nothing was changed. CODESYS did "
            "not say which values are already prepared (" + str(exc)[:160]
            + "), and committing now would " + what + " those too. Try "
            "again, or look at the prepared values in the IDE.")
    if pending:
        if not discard_prepared:
            raise RuntimeError(
                "online." + what + ": refused, nothing was changed. CODESYS "
                "already holds prepared values for: " + ", ".join(pending[:20])
                + ". They were left by an earlier call that failed or were "
                "prepared in the IDE, and committing now would " + what
                + " them too. Pass discard_prepared: true to drop them "
                "first, or clear them in the IDE.")
        _unprepare(oapp, pending)
        try:
            left = [str(x) for x in oapp.get_prepared_expressions()]
        except Exception:  # noqa: BLE001
            left = pending
        if left:
            raise RuntimeError(
                "online." + what + ": refused, nothing was changed. Could "
                "not drop the prepared values for: " + ", ".join(left[:20]))
    exprs = list(targets.keys())
    bad = []
    for expr in exprs:
        try:
            oapp.read_value(expr)
        except Exception as exc:  # noqa: BLE001
            bad.append(expr + " (" + str(exc)[:120] + ")")
    if bad:
        raise RuntimeError(
            "online." + what + ": refused, nothing was changed. Not readable "
            "on the controller: " + "; ".join(bad))
    done = []
    try:
        for expr in exprs:
            oapp.set_prepared_value(expr, str(targets[expr]))
            done.append(expr)
        commit()
    except Exception:
        _unprepare(oapp, done)
        raise
    values = {}
    for expr in exprs:
        try:
            values[expr] = _value_to_jsonable(oapp.read_value(expr))
        except Exception:
            values[expr] = None
    return exprs, values, pending


@_registry.handler("online.write")
def op_write(args):
    app, oapp = _online_app(args)
    writes = _targets(args, "writes")
    exprs, values, dropped = _commit_values(
        oapp, writes, oapp.write_prepared_values, "write",
        bool(args.get("discard_prepared", False)))
    out = {"written": exprs, "values_now": values, "target": _target(app)}
    if dropped:
        out["discarded_prepared"] = dropped
    return out


@_registry.handler("online.force")
def op_force(args):
    app, oapp = _online_app(args)
    forces = _targets(args, "forces")
    exprs, values, dropped = _commit_values(
        oapp, forces, oapp.force_prepared_values, "force",
        bool(args.get("discard_prepared", False)))
    out = {"forced": exprs, "values_now": values, "target": _target(app)}
    if dropped:
        out["discarded_prepared"] = dropped
    return out


_RESET_EFFECT = {
    "warm": "re-initialises all variables except RETAIN and PERSISTENT ones",
    "cold": "re-initialises all variables including RETAIN ones; PERSISTENT ones are kept",
    "origin": "removes the application from the PLC and clears all variables, RETAIN and PERSISTENT included",
}


def _targets(args, plural):
    targets = args.get(plural)
    if not targets:
        expr = args.get("expression")
        val = args.get("value")
        if expr is None or val is None:
            raise RuntimeError(
                "provide '" + plural + "' or both 'expression' and 'value'")
        targets = {expr: val}
    return targets


@_registry.handler("online.preview")
def op_preview(args):
    """What an actuating op would do, without doing it. Only reads.

    The host sends a `dry_run` here instead of to online.write / force /
    reset / start, so nothing in this op may change the PLC.
    """
    action = (args.get("action") or "").strip().lower()
    app, oapp = _online_app(args)
    state = str(getattr(oapp, "application_state", ""))
    out = {"dry_run": True, "action": action, "application_state": state,
           "changed_nothing": True, "target": _target(app)}
    if action == "login":
        mode = (args.get("mode") or "never").strip().lower()
        _login_mode(mode)   # rejects an unknown mode
        out["mode"] = mode
        out["logged_in_now"] = bool(getattr(oapp, "is_logged_in", False))
        for attr in ("is_uptodate", "is_online_change_possible"):
            try:
                out[attr] = bool(getattr(app, attr))
            except Exception as exc:  # noqa: BLE001
                out[attr] = None
                out[attr + "_error"] = str(exc)[:200]
        out["would"] = {
            "keep": "Attach to the program running on the controller. "
                    "Nothing is downloaded.",
            "force": "Apply an online change to the running program; do "
                     "nothing if an online change is not possible.",
            "try": "Apply an online change if possible, otherwise a full "
                   "download that replaces the program on the controller.",
            "online_change": "Apply an online change if possible, otherwise "
                             "a full download that replaces the program on "
                             "the controller.",
        }.get(mode, "Full download: replace the program on the controller "
                    "with this project's application.")
        if bool(args.get("delete_foreign_apps", False)):
            out["would"] += (" Every other application on the controller "
                             "is removed.")
        return out
    if action in ("write", "force"):
        targets = _targets(args, "writes" if action == "write" else "forces")
        exprs = list(targets.keys())
        rows = []
        for expr in exprs:
            row = {"expression": expr, "new": str(targets[expr])}
            try:
                row["current"] = _value_to_jsonable(oapp.read_value(expr))
                row["would_change"] = not h.same_iec_value(row["current"], row["new"])
            except Exception as exc:  # noqa: BLE001
                # Read one by one so a single bad expression is named
                # instead of failing the whole preview.
                row["error"] = str(exc)[:200]
            rows.append(row)
        out["would_" + action] = rows
        out["unreadable"] = [r["expression"] for r in rows if "error" in r]
        try:
            out["already_forced"] = [str(x) for x in oapp.get_forced_expressions()]
        except Exception:
            out["already_forced"] = []
        try:
            out["already_prepared"] = [str(x) for x in oapp.get_prepared_expressions()]
        except Exception as exc:  # noqa: BLE001
            # null: not known. The real call is refused in this state.
            out["already_prepared"] = None
            out["blocked"] = (
                "CODESYS did not say which values are already prepared ("
                + str(exc)[:160] + "), so the real call is refused.")
        if out["already_prepared"]:
            out["blocked"] = (
                "Values are already prepared in CODESYS, so the real call "
                "is refused until they are dropped (discard_prepared: true).")
        if action == "write":
            overridden = [e for e in exprs if e in out["already_forced"]]
            if overridden:
                out["note"] = ("Forced, so a write will not stick: "
                               + ", ".join(overridden))
    elif action == "reset":
        kind = (args.get("kind") or "warm").strip().lower()
        if kind == "original":
            kind = "origin"
        if kind not in _RESET_EFFECT:
            raise RuntimeError("Unknown reset kind: " + repr(kind))
        out["kind"] = kind
        out["would"] = "A " + kind + " reset " + _RESET_EFFECT[kind] + "."
        out["stops_running_application"] = bool(args.get("force_kill", True)) and state.lower() == "run"
    elif action == "start":
        out["would"] = ("Nothing: the application is already running."
                        if state.lower() == "run"
                        else "Start the application (now: " + state + ").")
    else:
        raise RuntimeError("online.preview: unknown action " + repr(action))
    return out


@_registry.handler("online.snapshot")
def op_snapshot(args):
    """Read several IEC expressions at one instant and stamp the result with a
    timestamp + application state — a monitoring snapshot. For structs/arrays,
    list each member/element expression (e.g. 'PLC_PRG.st.member', 'arr[1]');
    SP22 read returns one string per expression."""
    _, oapp = _online_app(args)
    exprs = args.get("expressions")
    if not exprs:
        single = args.get("expression")
        if not single:
            raise RuntimeError("online.snapshot: provide 'expressions' (list) or 'expression'")
        exprs = [single]
    exprs = list(exprs)
    values = oapp.read_values(exprs)
    out = {}
    for expr, val in zip(exprs, values):
        out[expr] = _value_to_jsonable(val)
    return {
        "timestamp": time.time(),
        "application_state": str(getattr(oapp, "application_state", "")),
        "values": out,
    }


@_registry.handler("online.forced")
def op_forced(args):
    """List the expressions currently FORCED and PREPARED on the target —
    read-only. Useful for safety/audit before a run (forces override program
    logic on outputs)."""
    _, oapp = _online_app(args)

    problems = {}

    def _lst(key, getter_name):
        try:
            return [str(x) for x in getattr(oapp, getter_name)()]
        except Exception as exc:  # noqa: BLE001
            problems[key] = str(exc)[:200]
            return None

    out = {
        "forced": _lst("forced", "get_forced_expressions"),
        "prepared": _lst("prepared", "get_prepared_expressions"),
    }
    if problems:
        # null is "could not be read". An empty list would read as "none".
        out["unavailable"] = problems
        out["note"] = ("CODESYS did not answer for: " + ", ".join(sorted(problems))
                       + ". A null list is unknown, not empty.")
    return out


@_registry.handler("online.unforce_all")
def op_unforce(args):
    _, oapp = _online_app(args)
    oapp.unforce_all_values()
    return {"unforced_all": True}


@_registry.handler("online.create_boot")
def op_create_boot(args):
    _, oapp = _online_app(args)
    oapp.create_boot_application()
    return {"boot_created": True}


@_registry.handler("online.source_download")
def op_source_download(args):
    _, oapp = _online_app(args)
    oapp.source_download()
    return {"source_downloaded": True}


def _value_to_jsonable(v):
    """Coerce IronPython-side values to something json.dumps can take."""
    if v is None:
        return None
    if isinstance(v, (int, float, bool)):
        return v
    try:
        return str(v)
    except Exception:
        return repr(v)


@_registry.handler("online.watch")
def op_watch(args):
    """Sample expressions repeatedly for a while and return the series.

    Read-only. The watcher is single-threaded, so nothing else runs until
    the watch ends: duration is capped at 60 s.
    """
    _, oapp = _online_app(args)
    exprs = args.get("expressions")
    if not exprs:
        single = args.get("expression")
        if not single:
            raise RuntimeError("online.watch: provide 'expressions' (list) or 'expression'")
        exprs = [single]
    # Each expression once: a repeated one would be read twice per sample
    # and counted twice in its summary.
    unique = []
    for e in exprs:
        if e not in unique:
            unique.append(e)
    exprs = unique
    duration = float(args.get("duration_s") or 5.0)
    duration = max(0.1, min(duration, 60.0))
    interval_ms = int(args.get("interval_ms") or 200)
    interval_ms = max(20, min(interval_ms, 10000))
    max_samples = max(2, min(int(args.get("max_samples") or 300), 1000))
    system = h.system_obj()
    start = None
    samples = []
    columns = dict((e, []) for e in exprs)
    while True:
        t0 = time.time()
        if start is None:
            start = t0          # time runs from the first sample
        values = oapp.read_values(exprs)
        row = {}
        for expr, val in zip(exprs, values):
            v = _value_to_jsonable(val)
            row[expr] = v
            columns[expr].append(v)
        samples.append({"t": round(t0 - start, 3), "values": row})
        if len(samples) >= max_samples or (time.time() - start) >= duration:
            break
        spent_ms = int((time.time() - t0) * 1000)
        system.delay(max(1, interval_ms - spent_ms))
    return {
        "duration_s": round(time.time() - start, 3),
        "interval_ms": interval_ms,
        "count": len(samples),
        "application_state": str(getattr(oapp, "application_state", "")),
        "summary": dict((e, h.series_summary(columns[e])) for e in exprs),
        "samples": samples,
    }


# The IDE's "Single Cycle" command (Debug menu). The script API has no call
# for it, so the command itself is run. It acts on the active application.
_SINGLE_CYCLE_NAMES = ("Single Cycle", "Einzelzyklus")


def _single_cycle_command():
    for cmd in h.system_obj().commands:
        try:
            if str(cmd.name) in _SINGLE_CYCLE_NAMES:
                return cmd
        except Exception:
            continue
    return None


@_registry.handler("online.single_cycle")
def op_single_cycle(args):
    """Run the application for one cycle, then stop again."""
    app, oapp = _online_app(args)
    if not oapp.is_logged_in:
        raise RuntimeError("online.single_cycle: not logged in. Log in first.")
    state = str(getattr(oapp, "application_state", "")).lower()
    if state.endswith("run"):
        raise RuntimeError(
            "online.single_cycle: the application is running. Stop it first; "
            "a single cycle is run from the stopped state.")
    proj = h.resolve_project(args)
    active = getattr(proj, "active_application", None)
    if active is None or str(active.guid) != str(app.guid):
        raise RuntimeError(
            "online.single_cycle: the IDE runs a single cycle on the active "
            "application, and that is not %s. Nothing was done."
            % _target(app)["application"])
    cmd = _single_cycle_command()
    if cmd is None:
        raise RuntimeError("online.single_cycle: this CODESYS has no 'Single Cycle' command.")
    cycles = max(1, min(int(args.get("cycles") or 1), 100))
    done = 0
    for _ in range(cycles):
        cmd.execute()
        # The command returns before the cycle has run. Wait for the
        # application to be stopped again, or the next cycle is swallowed.
        if not _wait_stopped(oapp, 10.0):
            raise RuntimeError(
                "online.single_cycle: after %d of %d cycles the application did "
                "not return to stop (state: %s). It may be at a breakpoint or "
                "in an endless loop." % (done, cycles,
                                         str(getattr(oapp, "application_state", ""))))
        done += 1
    return {"cycles_run": done, "state": str(getattr(oapp, "application_state", "")),
            "target": _target(app)}


def _wait_stopped(oapp, timeout_s):
    import time
    system = h.system_obj()
    end = time.time() + timeout_s
    first = True
    while time.time() < end:
        # system.delay keeps the IDE's message loop running, which the state
        # change needs; a plain sleep would block it.
        try:
            system.delay(50 if first else 100)
        except Exception:
            time.sleep(0.1)
        first = False
        state = str(getattr(oapp, "application_state", "")).lower()
        if state.endswith("stop"):
            return True
    return False


# ---------------------------------------------------------------------------
# Test cases in simulation
# ---------------------------------------------------------------------------

def _iec(value):
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


@_registry.handler("online.test")
def op_test(args):
    """Run test cases against the simulated application: set inputs, run
    exact cycles, compare values."""
    cases = args.get("cases") or []
    if not isinstance(cases, list) or not cases:
        raise RuntimeError("online.test: 'cases' is required: a list of test cases.")
    if len(cases) > 100:
        raise RuntimeError("online.test: at most 100 cases per call.")
    app, oapp = _online_app(args)
    if not oapp.is_logged_in:
        raise RuntimeError("online.test: not logged in. Log in first.")
    target = _target(app)
    if not target.get("simulation"):
        raise RuntimeError(
            "online.test: refused. Tests write values and run cycles, and this "
            "application is connected to a controller (%s), not to the "
            "simulation. Switch the device to simulation mode "
            "(device.set_communication with simulation: true) and log in again."
            % target.get("address", "?"))
    if str(getattr(oapp, "application_state", "")).lower().endswith("run"):
        raise RuntimeError("online.test: the application is running. Stop it first; "
                           "a test runs exact cycles from the stopped state.")
    # Checked for every case before the first one runs.
    for index, case in enumerate(cases):
        if isinstance(case, dict) and case.get("steps"):
            # An empty `set` and `until: false` ask for nothing.
            beside = [k for k in ("set", "cycles", "until")
                      if k in case and (k == "cycles" or case[k])]
            if beside:
                raise RuntimeError(
                    "online.test: cases[%d] has %s beside 'steps', where it would "
                    "be ignored. Put it into a step. Nothing was run."
                    % (index, " and ".join("'%s'" % k for k in beside)))
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise RuntimeError("online.test: cases[%d] is not an object. Nothing was run." % index)
        steps = case.get("steps") or [case]
        if not case.get("expect") and not any(s.get("expect") for s in steps):
            raise RuntimeError(
                "online.test: cases[%d] has no 'expect', so it would pass without checking "
                "anything. Give the case or one of its steps the values to compare. "
                "Nothing was run." % index)
        for number, step in enumerate(steps):
            if step.get("until") and not step.get("expect"):
                raise RuntimeError(
                    "online.test: cases[%d] step %d has 'until' and nothing to wait for. It "
                    "needs an 'expect' in the same step. Nothing was run."
                    % (index, number + 1))
    stop_on_fail = bool(args.get("stop_on_fail", False))
    results, passed, failed, cycles_total = [], 0, 0, 0
    task_names = _task_names(app)

    def mismatches(step, case, number):
        found = []
        tolerance = step.get("tolerance", case.get("tolerance", 0))
        for expr, expected in (step.get("expect") or {}).items():
            try:
                actual = str(oapp.read_value(expr))
            except Exception as exc:  # noqa: BLE001
                found.append({"step": number + 1, "expression": expr, "expected": expected,
                              "error": "not readable: " + str(exc)[:160]})
                continue
            if not h.values_match(actual, expected, tolerance):
                found.append({"step": number + 1, "expression": expr,
                              "expected": expected, "actual": actual})
        return found
    for index, case in enumerate(cases):
        name = case.get("name") or "case %d" % (index + 1)
        steps = case.get("steps")
        if not steps:
            steps = [dict((k, case[k]) for k in ("set", "cycles", "expect", "tolerance", "until")
                          if k in case)]
        failures, error = [], None
        try:
            if case.get("reset", True):
                op_reset(dict(args, kind="cold"))
            for number, step in enumerate(steps):
                values = step.get("set") or {}
                if values:
                    _commit_values(oapp, dict((k, _iec(v)) for k, v in values.items()),
                                   oapp.write_prepared_values, "test", False)
                cycles = min(int(step.get("cycles", 1)), 100)
                if step.get("until"):
                    # Cycle until the expectations hold, at most `cycles` times.
                    wrong = mismatches(step, case, number)
                    used = 0
                    while wrong and used < cycles:
                        op_single_cycle(dict(args, cycles=1))
                        used += 1
                        cycles_total += 1
                        wrong = mismatches(step, case, number)
                    for row in wrong:
                        row["after_cycles"] = used
                    failures.extend(wrong)
                    continue
                if cycles > 0:
                    op_single_cycle(dict(args, cycles=cycles))
                    cycles_total += cycles
                failures.extend(mismatches(step, case, number))
            # The shorthand case was already checked as its only step.
            # Explicit steps can also have a final, case-wide assertion.
            if case.get("steps") and case.get("expect"):
                last = mismatches(case, case, len(steps) - 1)
                for row in last:
                    row["final"] = True     # from the case, not from the last step
                failures.extend(last)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)[:400]
        ok = not failures and error is None
        row = {"name": name, "passed": ok}
        if failures:
            row["failures"] = failures
        if error is not None:
            row["error"] = error
        results.append(row)
        if ok:
            passed += 1
        else:
            failed += 1
            if stop_on_fail:
                break
    out = {"passed": passed, "failed": failed, "not_run": len(cases) - len(results),
           "all_passed": failed == 0 and len(results) == len(cases),
           "cycles_run": cycles_total, "cases": results, "target": target,
           "state": str(getattr(oapp, "application_state", ""))}
    if len(task_names) > 1:
        out["warning"] = (
            "The application has %d tasks (%s). A single cycle runs the task "
            "that is due, so not every cycle runs every task: `cycles` is an "
            "upper bound for one task, not an exact count. Use `until: true` "
            "in a step to cycle until its expectations hold."
            % (len(task_names), ", ".join(task_names)))
    return out


def _task_names(app):
    names = []

    def visit(o):
        try:
            children = list(o.get_children(False))
        except Exception:
            children = []
        for ch in children:
            if str(getattr(ch, "type", "")).lower() == "98a2708a-9b18-4f31-82ed-a1465b24fa2d":
                names.append(h._safe_name(ch))
            visit(ch)

    visit(app)
    return names
