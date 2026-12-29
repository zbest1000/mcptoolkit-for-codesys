# -*- coding: utf-8 -*-
"""
Tools that go past the documented script interface.

The script engine runs inside the IDE, so the IDE's own components can be
reached from it: the language model (what the compiler knows), the
breakpoint manager, the refactoring service, the online manager and the
main window. CODESYS does not document these for scripting and may change
them between versions. Everything here therefore looks its types up by
name at call time and answers "not available in this CODESYS version"
instead of failing in some other way.

Ops:
  library.signature       inputs, outputs and types of a library element,
                          compiled libraries included
  project.selection       what is selected in the IDE's trees, and the
                          editor in front
  pou.rename_variable     rename a variable and exactly its uses, as the
                          compiler resolves them
  online.set_breakpoint   online.clear_breakpoint   online.breakpoints
  online.step             online.where
  online.device_log       the controller's log
"""
import re
import time

import _codesys_helpers as h
import _registry


class NotAvailable(RuntimeError):
    pass


_types = {}


def _find_type(full_name):
    if full_name in _types:
        return _types[full_name]
    import System
    found = None
    for asm in System.AppDomain.CurrentDomain.GetAssemblies():
        try:
            found = asm.GetType(full_name)
        except Exception:
            found = None
        if found is not None:
            break
    if found is None:
        raise NotAvailable(
            "This needs the CODESYS component %s, which this CODESYS version "
            "does not provide." % full_name.split(".")[-1])
    _types[full_name] = found
    return found


def _system_instance(prop):
    t = _find_type("_3S.CoDeSys.Core.SystemInstances")
    p = t.GetProperty(prop)
    value = p.GetValue(None, None) if p is not None else None
    if value is None:
        raise NotAvailable("The CODESYS component %s is not available." % prop)
    return value


def _service(full_name):
    cmt = _find_type("_3S.CoDeSys.Core.Components.ComponentManager")
    cm = cmt.GetProperty("Singleton").GetValue(None, None)
    getter = [m for m in cmt.GetMethods() if m.Name == "TryGetSystemInstance"][0]
    value = getter.MakeGenericMethod(_find_type(full_name)).Invoke(cm, None)
    if value is None:
        raise NotAvailable("The CODESYS component %s is not available."
                           % full_name.split(".")[-1])
    return value


def _prop(obj, name, default=None):
    """A property of a .NET object, also when it is only reachable through
    one of its interfaces (explicit implementation)."""
    try:
        return getattr(obj, name)
    except Exception:
        pass
    try:
        for itf in obj.GetType().GetInterfaces():
            p = itf.GetProperty(name)
            if p is not None:
                return p.GetValue(obj, None)
    except Exception:
        pass
    return default


def _s(value):
    return None if value is None else str(value)


def _project_handle():
    return _system_instance("Engine").Projects.PrimaryProject.Handle


def _objects_by_guid(proj):
    out = {}
    for o in proj.get_children(True):
        try:
            out[str(o.guid).lower()] = o
        except Exception:
            continue
    return out


def _delay(ms):
    try:
        h.system_obj().delay(ms)
    except Exception:
        time.sleep(ms / 1000.0)


# ---------------------------------------------------------------------------
# Library signatures
# ---------------------------------------------------------------------------

def _variable(v):
    out = {"name": _s(v.OrgName or v.Name), "type": _s(v.Type)}
    comment = (_s(v.Comment) or "").strip()
    if comment:
        out["comment"] = comment
    try:
        if v.Initial is not None:
            out["initial"] = _s(v.Initial)
    except Exception:
        pass
    return out


def _visible(variables):
    out = []
    for v in variables or []:
        try:
            if v.HasAttribute("hide"):
                continue
        except Exception:
            pass
        out.append(_variable(v))
    return out


def _signature(sig, library):
    out = {"library": library, "name": _s(sig.OrgName or sig.Name),
           "kind": _s(sig.POUType)}
    for key, attr in (("inputs", "Inputs"), ("outputs", "Outputs"),
                      ("in_outs", "InOuts")):
        rows = _visible(getattr(sig, attr, None))
        if rows:
            out[key] = rows
    try:
        if sig.BaseSignature is not None:
            out["extends"] = _s(sig.BaseSignature)
    except Exception:
        pass
    try:
        itfs = [_s(i) for i in (sig.Interfaces or [])]
        if itfs:
            out["implements"] = itfs
    except Exception:
        pass
    try:
        members = sorted(set(_s(s.OrgName or s.Name) for s in (sig.SubSignatures or [])))
        if members:
            out["members"] = members
    except Exception:
        pass
    return out


@_registry.handler("library.signature")
def op_library_signature(args):
    element = (args.get("element") or "").strip()
    if not element:
        raise RuntimeError("library.signature: 'element' is required.")
    h.resolve_project(args)
    lmm = _system_instance("LanguageModelMgr")
    wanted_lib = (args.get("library") or "").strip().lower()
    parts = element.split(".")
    found, libraries = [], 0
    for ctx in lmm.LibraryContexts or []:
        library = _s(ctx.LibraryPath) or ""
        if wanted_lib and not library.lower().startswith(wanted_lib):
            continue
        libraries += 1
        try:
            sigs = ctx.FindSignature(parts[0])
        except Exception:
            sigs = None
        for sig in sigs or []:
            for part in parts[1:]:
                sig = sig.GetSubSignature(part) if sig is not None else None
            if sig is not None:
                row = _signature(sig, library)
                same = [f for f in found
                        if dict(f, library="") == dict(row, library="")]
                if not same:
                    found.append(row)
    if not found:
        raise RuntimeError(
            "library.signature: '%s' was not found in the %d librar%s the open "
            "project uses%s. A library has to be referenced by the project "
            "(library.add) before its signatures can be read; library.search "
            "finds the library that holds an element."
            % (element, libraries, "y" if libraries == 1 else "ies",
               (" matching '%s'" % args.get("library")) if wanted_lib else ""))
    return {"element": element, "count": len(found), "signatures": found[:20]}


# ---------------------------------------------------------------------------
# IDE selection
# ---------------------------------------------------------------------------

@_registry.handler("project.selection")
def op_selection(args):
    frame = _system_instance("Engine").Frame
    if frame is None:
        raise NotAvailable("CODESYS runs without a window, so nothing is selected.")
    try:
        proj = h.projects_obj().primary
        by_guid = _objects_by_guid(proj) if proj is not None else {}
    except Exception:
        by_guid = {}

    def describe(guid, name):
        obj = by_guid.get(str(guid).lower())
        row = {"name": _s(name)}
        if obj is not None:
            row["path"] = h.tree_path(obj)
            row["type"] = str(obj.type)
        return row

    trees = {}
    for view in frame.GetViews():
        if type(view).__name__ != "NavigatorControl":
            continue
        nodes = _prop(view, "SelectedSVNodes") or []
        trees[_s(_prop(view, "Caption"))] = [describe(n.ObjectGuid, n.Name) for n in nodes]
    out = {"trees": trees}
    front = frame.EditorViewInFront
    if front is not None:
        out["editor_in_front"] = _s(_prop(front, "Caption"))
    out["open_editors"] = [_s(_prop(e, "Caption")) for e in frame.GetEditorViews()]
    return out


# ---------------------------------------------------------------------------
# Rename, with the uses the compiler resolves
# ---------------------------------------------------------------------------

def compiler_references(obj, variable, new_name):
    """Where the compiler sees the variable (or, with variable None, the
    object itself) used. Rows of {object_guid, name, line, column, access}."""
    import clr
    service = _service("_3S.CoDeSys.Refactoring.IRefactoringService")
    factories = service.Factories
    if variable:
        op = factories.CreateRenameVariableOperation(obj.guid, variable, "rename", new_name)
    else:
        op = factories.CreateRenameSignatureOperation(obj.guid, "rename", new_name)
    if op is None:
        return []
    collection_type = clr.GetPythonType(_find_type("_3S.CoDeSys.Refactoring.ICrossRefCollection"))
    box = clr.Reference[collection_type]()
    op.FindCrossReferences(box)
    rows = []
    for node in box.Value or []:
        line, column = h.parse_location(_s(_prop(node, "Location")))
        rows.append({
            "object_guid": _s(_prop(node, "ObjectGuid")),
            "name": _s(_prop(node, "Name")),
            "line": line, "column": column,
            "access": _s(_prop(node, "AccessText")),
        })
    return rows


def plan_rename(proj, obj, variable, old, new_name):
    """Turn the compiler's references into edits per text. Returns
    (edits, listing, problems); edits are (text_object, before, after)."""
    refs = compiler_references(obj, variable, new_name)
    by_guid = _objects_by_guid(proj)
    grouped = {}
    for r in refs:
        if (r["name"] or "").lower() != old.lower() or r["line"] is None:
            continue        # e.g. an instance of the renamed type
        key = (r["object_guid"] or "").lower()
        grouped.setdefault(key, []).append(r)
    edits, listing, problems = [], [], []
    try:
        own_guid = str(obj.guid).lower()
    except Exception:
        own_guid = None
    for guid, rows in grouped.items():
        target = by_guid.get(guid)
        if target is None:
            problems.append("a use is in an object that could not be found (%s)" % guid)
            continue
        path = h.tree_path(target)
        # A use with a column is in the implementation; one without is the
        # declaration line. Where an object has only a declaration (a GVL, a
        # DUT), every use is there.
        impl_obj = getattr(target, "textual_implementation", None)
        decl_obj = getattr(target, "textual_declaration", None)
        buckets = {"impl": [], "decl": []}
        for r in rows:
            part = "impl" if (r["column"] is not None and impl_obj is not None) else "decl"
            buckets[part].append((r["line"], r["column"]))
        for part, text_obj in (("decl", decl_obj), ("impl", impl_obj)):
            spots = buckets[part]
            if not spots:
                continue
            if text_obj is None:
                problems.append("%s has no %s text" % (path, part))
                continue
            try:
                before = h.read_text_object(text_obj)
            except Exception as exc:
                problems.append("%s (%s): could not be read (%s)" % (path, part, exc))
                continue
            # The object that declares the variable holds the plain name;
            # anywhere else a plain declaration of the same name is a local.
            owner = (not variable) or guid == own_guid
            if part == "decl":
                # A column the compiler gives for a declaration is used
                # when the name really is there: it tells A.x from B.x on
                # one line. Otherwise the line alone has to do.
                rows_of_text = before.replace("\r\n", "\n").split("\n")
                exact = []
                for line_no, column in spots:
                    held = ""
                    if column is not None and 1 <= line_no <= len(rows_of_text):
                        held = rows_of_text[line_no - 1][column - 1:column - 1 + len(old)]
                    exact.append((line_no, column if held.lower() == old.lower() else None))
                spots = exact
            after, bad = h.rename_at(before, old, new_name, spots, part, owner)
            if bad:
                problems.extend("%s (%s): %s" % (path, part, b) for b in bad)
                continue
            edits.append((text_obj, before, after))
            listing.append({"object": path,
                            "part": "declaration" if part == "decl" else "implementation",
                            "lines": sorted(set(s[0] for s in spots))})
    return edits, listing, problems, len([r for rows in grouped.values() for r in rows])


def apply_edits(edits, then=None):
    done = []
    try:
        for text_obj, before, after in edits:
            if after != before:
                h.set_text_object_content(text_obj, after)
                done.append((text_obj, before))
        if then is not None:
            then()
    except Exception:
        for text_obj, before in done:
            try:
                h.set_text_object_content(text_obj, before)
            except Exception:
                pass
        raise


@_registry.handler("pou.rename_variable")
def op_rename_variable(args):
    target = args.get("target")
    variable = (args.get("variable") or "").strip()
    new_name = (args.get("new_name") or "").strip()
    if not target or not variable or not new_name:
        raise RuntimeError(
            "pou.rename_variable: 'target', 'variable' and 'new_name' are required.")
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", new_name):
        raise RuntimeError("pou.rename_variable: '%s' is not a valid identifier." % new_name)
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    decl_obj = getattr(obj, "textual_declaration", None)
    if decl_obj is None:
        raise RuntimeError("pou.rename_variable: %s has no declaration." % h.tree_path(obj))
    declared = [v["name"].lower() for v in
                h.parse_var_declarations(h.get_text_object_content(decl_obj))]
    if variable.lower() not in declared:
        raise RuntimeError("pou.rename_variable: '%s' is not declared in %s."
                           % (variable, h.tree_path(obj)))
    if new_name.lower() in declared and new_name.lower() != variable.lower():
        raise RuntimeError("pou.rename_variable: '%s' is already declared in %s."
                           % (new_name, h.tree_path(obj)))
    edits, listing, problems, count = plan_rename(proj, obj, variable, variable, new_name)
    if not count:
        raise RuntimeError(
            "pou.rename_variable: the compiler reported no place where '%s' is "
            "used, not even its declaration. Build the project first; with "
            "errors in the code the compiler cannot resolve the uses." % variable)
    if problems:
        raise RuntimeError("pou.rename_variable: nothing was changed. " + "; ".join(problems[:6]))
    out = {"object": h.tree_path(obj), "from": variable, "to": new_name,
           "references": count, "objects": listing, "resolved_by": "compiler"}
    if args.get("dry_run"):
        out["dry_run"] = True
        out["changed_nothing"] = True
        return out
    apply_edits(edits)
    out["renamed"] = True
    return out


# ---------------------------------------------------------------------------
# Breakpoints and stepping
# ---------------------------------------------------------------------------

def _debug_env(args, op):
    proj = h.resolve_project(args)
    app = h.resolve_application(proj, args.get("application"))
    oapp = h.online_obj().create_online_application(app)
    if not oapp.is_logged_in:
        raise RuntimeError("%s: not logged in. Log in first." % op)
    bpm = _service("_3S.CoDeSys.Breakpoints.IBPManager")
    return proj, app, oapp, bpm


def _always():
    import System
    return System.Enum.Parse(_find_type("_3S.CoDeSys.Core.Online.HitCountCondition"), "Always")


def _location(bpm, helper, app, handle, guid, position):
    """(line, column) of a code position, by asking the IDE to describe a
    breakpoint there. Nothing is set on the controller."""
    try:
        probe = bpm.CreateBreakpoint(app.guid, handle, guid, position, None, None, _always(), 0)
        return h.parse_location(_s(helper.GetLocationText(probe)))
    except Exception:
        return None, None


def _code_line(obj, line):
    try:
        text = h.get_text_object_content(obj.textual_implementation)
        return text.replace("\r\n", "\n").split("\n")[line - 1].strip()
    except Exception:
        return None


def _positions(bpm, helper, app, handle, obj):
    res = bpm.GetBreakpointPositions(app.guid, handle, obj.guid)
    if not isinstance(res, tuple) or not res[0]:
        return []
    rows = []
    for position in res[1]:
        line, column = _location(bpm, helper, app, handle, obj.guid, position)
        if line is not None:
            rows.append((line, column or 1, position))
    return sorted(rows)


def _bp_row(bp, helper, by_guid):
    obj = by_guid.get(str(bp.ObjectGuid).lower())
    line, column = h.parse_location(_s(helper.GetLocationText(bp)))
    row = {"object": h.tree_path(obj) if obj is not None else _s(helper.GetPOUName(bp)),
           "line": line, "enabled": bool(bp.IsEnabled), "hit": bool(bp.IsHit)}
    if obj is not None and line:
        row["code"] = _code_line(obj, line)
    try:
        if bp.Condition:
            row["condition"] = _s(bp.Condition)
    except Exception:
        pass
    return row


def _where(proj, app, oapp, bpm):
    handle = _project_handle()
    helper = bpm.CreateBreakpointHelper()
    by_guid = _objects_by_guid(proj)
    out = {"state": str(getattr(oapp, "application_state", ""))}
    res = bpm.GetCurrentStatement(app.guid)
    halted = isinstance(res, tuple) and bool(res[0])
    out["halted"] = halted
    if halted:
        guid, position = res[2], res[3]
        obj = by_guid.get(str(guid).lower())
        line, column = _location(bpm, helper, app, handle, guid, position)
        at = {"object": h.tree_path(obj) if obj is not None else _s(guid),
              "line": line, "instance": _s(res[5])}
        if obj is not None and line:
            at["code"] = _code_line(obj, line)
        out["at"] = at
        out["can_step"] = {"over": bool(bpm.CanStepOver(app.guid)),
                           "into": bool(bpm.CanStepInto(app.guid)),
                           "out": bool(bpm.CanStepOut(app.guid))}
    return out


@_registry.handler("online.set_breakpoint")
def op_set_breakpoint(args):
    proj, app, oapp, bpm = _debug_env(args, "online.set_breakpoint")
    target = args.get("target")
    line = int(args.get("line") or 0)
    if not target or line < 1:
        raise RuntimeError("online.set_breakpoint: 'target' and 'line' are required.")
    obj = h.find_object(proj, target)
    handle = _project_handle()
    helper = bpm.CreateBreakpointHelper()
    rows = _positions(bpm, helper, app, handle, obj)
    if not rows:
        raise RuntimeError(
            "online.set_breakpoint: %s has no place for a breakpoint. It needs "
            "code in Structured Text that is part of the downloaded application."
            % h.tree_path(obj))
    at = [r for r in rows if r[0] == line]
    if not at:
        raise RuntimeError(
            "online.set_breakpoint: line %d of %s holds no statement. Lines "
            "that do: %s." % (line, h.tree_path(obj),
                              ", ".join(str(n) for n in sorted(set(r[0] for r in rows)))))
    position = at[0][2]
    for existing in bpm.GetBreakpoints(app.guid) or []:
        if str(existing.ObjectGuid).lower() == str(obj.guid).lower() \
                and existing.Position == position:
            raise RuntimeError("online.set_breakpoint: there already is a breakpoint "
                               "on line %d of %s." % (line, h.tree_path(obj)))
    bp = bpm.CreateBreakpoint(app.guid, handle, obj.guid, position, None, None, _always(), 0)
    if not bpm.SetBreakpoint(bp):
        raise RuntimeError("online.set_breakpoint: CODESYS did not accept the breakpoint.")
    bpm.EnableBreakpoint(bp)
    return {"set": True, "object": h.tree_path(obj), "line": line,
            "code": _code_line(obj, line),
            "state": str(getattr(oapp, "application_state", "")),
            "note": "The application halts when it reaches this line, and its "
                    "outputs stop being updated. online.where shows where it "
                    "stands, online.step goes on, online.start resumes."}


@_registry.handler("online.breakpoints")
def op_breakpoints(args):
    proj, app, oapp, bpm = _debug_env(args, "online.breakpoints")
    helper = bpm.CreateBreakpointHelper()
    by_guid = _objects_by_guid(proj)
    rows = [_bp_row(bp, helper, by_guid) for bp in (bpm.GetBreakpoints(app.guid) or [])]
    return {"count": len(rows), "breakpoints": rows,
            "state": str(getattr(oapp, "application_state", ""))}


@_registry.handler("online.clear_breakpoint")
def op_clear_breakpoint(args):
    proj, app, oapp, bpm = _debug_env(args, "online.clear_breakpoint")
    helper = bpm.CreateBreakpointHelper()
    by_guid = _objects_by_guid(proj)
    every = bool(args.get("all"))
    target, line = args.get("target"), int(args.get("line") or 0)
    if not every and not target:
        raise RuntimeError("online.clear_breakpoint: give 'target' (and 'line'), or all: true.")
    obj = h.find_object(proj, target) if target else None
    cleared = []
    for bp in list(bpm.GetBreakpoints(app.guid) or []):
        row = _bp_row(bp, helper, by_guid)
        if not every:
            if str(bp.ObjectGuid).lower() != str(obj.guid).lower():
                continue
            if line and row["line"] != line:
                continue
        bpm.ClearBreakpoint(bp)
        cleared.append({"object": row["object"], "line": row["line"]})
    if not cleared and not every:
        raise RuntimeError("online.clear_breakpoint: no breakpoint there. "
                           "online.breakpoints lists them.")
    return {"cleared": cleared, "remaining": len(bpm.GetBreakpoints(app.guid) or []),
            "state": str(getattr(oapp, "application_state", "")),
            "note": "A halted application stays halted until online.start."}


@_registry.handler("online.where")
def op_where(args):
    proj, app, oapp, bpm = _debug_env(args, "online.where")
    # A halt is reported a moment after it happens. With breakpoints set,
    # give a running application that moment before answering.
    wait = max(0, min(int(args.get("wait_ms", 1000)), 10000)) / 1000.0
    if bpm.GetBreakpoints(app.guid):
        end = time.time() + wait
        while time.time() < end:
            now = bpm.GetCurrentStatement(app.guid)
            if isinstance(now, tuple) and now[0]:
                break
            _delay(100)
    out = _where(proj, app, oapp, bpm)
    out["breakpoints"] = len(bpm.GetBreakpoints(app.guid) or [])
    return out


_STEPS = {"over": ("CanStepOver", "StepOver"), "into": ("CanStepInto", "StepInto"),
          "out": ("CanStepOut", "StepOut")}


@_registry.handler("online.step")
def op_step(args):
    proj, app, oapp, bpm = _debug_env(args, "online.step")
    kind = (args.get("kind") or "over").lower()
    if kind not in _STEPS:
        raise RuntimeError("online.step: 'kind' is over, into or out.")
    can, do = _STEPS[kind]
    res = bpm.GetCurrentStatement(app.guid)
    if not (isinstance(res, tuple) and res[0]) or not getattr(bpm, can)(app.guid):
        raise RuntimeError(
            "online.step: the application is not halted at a breakpoint (state: "
            "%s). Set one with online.set_breakpoint and let the application "
            "reach it." % str(getattr(oapp, "application_state", "")))
    before = (str(res[2]), int(res[3]), _s(res[5]))
    getattr(bpm, do)(app.guid)
    # The step returns at once; wait until the controller reports the new
    # position, or that the application ran on without halting again.
    end = time.time() + 5.0
    ran = False
    while time.time() < end:
        _delay(100)
        now = bpm.GetCurrentStatement(app.guid)
        if not (isinstance(now, tuple) and now[0]):
            ran = True          # running; it may halt again at a breakpoint
            continue
        if ran or (str(now[2]), int(now[3]), _s(now[5])) != before:
            break
    out = _where(proj, app, oapp, bpm)
    out["stepped"] = kind
    if not out["halted"]:
        out["note"] = ("The application ran on and has not halted again. It "
                       "halts at the next breakpoint it reaches.")
    return out


# ---------------------------------------------------------------------------
# Device log
# ---------------------------------------------------------------------------

def _wait(async_result, seconds):
    end = time.time() + seconds
    while not async_result.IsCompleted and time.time() < end:
        _delay(100)
    return bool(async_result.IsCompleted)


@_registry.handler("online.device_log")
def op_device_log(args):
    proj = h.resolve_project(args)
    app = h.resolve_application(proj, args.get("application"))
    oapp = h.online_obj().create_online_application(app)
    if not oapp.is_logged_in:
        raise RuntimeError("online.device_log: not logged in. Log in first; the "
                           "log is read from the controller.")
    dev = h.owning_device(app)
    if dev is None:
        raise RuntimeError("online.device_log: the application has no device.")
    online_device = _system_instance("OnlineMgr").GetOnlineDevice(dev.guid)
    if online_device is None or not bool(_prop(online_device, "IsConnected", False)):
        raise RuntimeError("online.device_log: the device is not connected.")
    handler = online_device.CreateLoggerServiceHandler()
    pending = handler.BeginGetLoggerNames(None, None)
    if not _wait(pending, 10.0):
        raise RuntimeError("online.device_log: the controller did not answer.")
    names = [str(n) for n in (handler.EndGetLoggerNames(pending) or [])]
    if not names:
        return {"loggers": [], "count": 0, "entries": [],
                "note": "The controller offers no log."}
    wanted = args.get("logger") or names[0]
    if wanted not in names:
        raise RuntimeError("online.device_log: no logger '%s'. Available: %s"
                           % (wanted, ", ".join(names)))
    import System
    try:
        config = System.Activator.CreateInstance(
            _find_type("_3S.CoDeSys.Core.Online.LoggerEntriesConfiguration"))
        config.LoggerName = wanted
        pending = handler.BeginGetLoggerEntries(None, None, config)
    except NotAvailable:
        # Before SP21 the request is made with a start handle and timestamp;
        # zero for both asks for the log from its beginning.
        pending = handler.BeginGetLoggerEntries(
            None, None, System.UInt32(0), System.UInt32(0), wanted)
    if not _wait(pending, 30.0):
        try:
            handler.CancelGetLoggerEntries(pending)
        except Exception:
            pass
        raise RuntimeError("online.device_log: reading the log took too long.")
    entries = list(handler.EndGetLoggerEntries(pending) or [])
    levels = {"info": 0, "warning": 1, "error": 2, "exception": 3}
    floor = levels.get((args.get("min_severity") or "info").lower(), 0)
    contains = (args.get("contains") or "").lower()
    rows = []
    for e in entries:
        severity = None
        try:
            severity = str(_prop(e, "GetSeverity") and e.GetSeverity())
        except Exception:
            try:
                itf = _find_type("_3S.CoDeSys.Core.Online.ILoggerEntries2")
                severity = str(itf.GetMethod("GetSeverity").Invoke(e, None))
            except Exception:
                severity = None
        text = _s(_prop(e, "Info")) or ""
        rank = 0
        for word, value in levels.items():
            if severity and word in severity.lower():
                rank = max(rank, value)
        if rank < floor or (contains and contains not in text.lower()):
            continue
        rows.append({"time": _s(_prop(e, "TimeStamp")), "severity": severity,
                     "component": _s(_prop(e, "CmpID")), "text": text})
    limit = max(1, min(int(args.get("limit") or 100), 1000))
    return {"logger": wanted, "loggers": names, "total": len(entries),
            "count": len(rows), "truncated": len(rows) > limit,
            "entries": rows[-limit:]}
