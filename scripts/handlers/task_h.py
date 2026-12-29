# -*- coding: utf-8 -*-
"""
Task configuration handlers.

Discovered SP22 surface (locale-safe via type GUIDs — this install is German,
"Taskkonfiguration"):
  - Task config object (ae1de277-...) has `create_task(name)`.
  - Task object (98a2708a-...) exposes `interval` (IEC TIME string, settable),
    `priority` (string, settable), and `watchdog` (enabled/time/sensitivity).
  - A task's POU calls are CHILD task-reference objects (413e2a7d-...).

  - `task.pous` is the list of POU calls: `add(name[, comment])` and
    `insert(index, name[, comment])` work. They validate nothing: a name that
    is not a POU, or one already in the list, is accepted. Its `remove()` has
    no effect (by name) or raises (by index); removing the child
    task-reference object is what works.
  - `task.kind_of_task` is a settable KindOfTask enum (Cyclic, Freewheeling,
    Event, ExternalEvent, Status, ParentSynchron); `task.event` is the
    trigger variable of an event or status task.
  Seen on SP19 P7 and SP22 P1 (script engine 4.1 and 4.2).

Ops:
  task.list         list tasks with type/interval/priority/watchdog + POU calls
  task.set          set a task's type / event / interval / priority / watchdog
  task.create       create a new task under the task configuration
  task.add_call     have a task call a POU
  task.remove_call  stop a task calling a POU
  task.delete       remove a task
"""
import _registry
import _codesys_helpers as h

_TASK_GUID = "98a2708a-9b18-4f31-82ed-a1465b24fa2d"
_TASK_CONFIG_GUID = "ae1de277-a207-4a28-9efb-456c06bd52f3"
_TASK_REF_GUID = "413e2a7d-adb1-4d2c-be29-6ae6e4fab820"


def _find_by_type(proj, type_guid):
    out = []

    def visit(o):
        try:
            children = list(o.get_children(False))
        except Exception:
            children = []
        for ch in children:
            if str(getattr(ch, "type", "")).lower() == type_guid:
                out.append(ch)
            visit(ch)

    visit(proj)
    return out


def _watchdog_summary(task):
    try:
        wd = task.watchdog
    except Exception:
        return None
    out = {}
    for a in ("enabled", "time", "time_unit", "sensitivity"):
        try:
            out[a] = str(getattr(wd, a))
        except Exception:
            pass
    return out


def _task_summary(task):
    calls = []
    try:
        for ch in task.get_children(False):
            if str(getattr(ch, "type", "")).lower() == _TASK_REF_GUID:
                calls.append(h._safe_name(ch))
    except Exception:
        pass
    out = {"name": h._safe_name(task), "path": h.tree_path(task),
           "pou_calls": calls}
    try:
        out["kind"] = str(task.kind_of_task)
    except Exception:
        out["kind"] = None
    for a in ("interval", "priority", "event"):
        try:
            out[a] = str(getattr(task, a))
        except Exception:
            out[a] = None
    wd = _watchdog_summary(task)
    if wd is not None:
        out["watchdog"] = wd
    return out


def _scope(proj, args):
    """Where to look for tasks: one application when named, else the project."""
    if args.get("application"):
        return h.resolve_application(proj, args.get("application"))
    return proj


def _resolve_task(proj, args):
    """The task meant by `name`, within `application` when that is given.

    Every application has its own task configuration, and the default
    "MainTask" exists in each. A name that fits several is an error: the
    first match used to be taken, so a delete could hit another PLC's task.
    """
    tasks = _find_by_type(_scope(proj, args), _TASK_GUID)
    name = args.get("name") or args.get("task")
    if name:
        return h.objects_named(tasks, name, "Task")
    if not tasks:
        raise RuntimeError("No task found in project.")
    if len(tasks) > 1:
        raise RuntimeError(
            "Multiple tasks (" + ", ".join([h.tree_path(t) for t in tasks])
            + "); pass 'name'."
        )
    return tasks[0]


def _set_kind(task, kind):
    member = h.task_kind_member(kind)
    before = str(task.kind_of_task)
    task.kind_of_task = getattr(type(task.kind_of_task), member)
    return {"before": before, "after": str(task.kind_of_task)}


def _call_names(task):
    return [str(p) for p in task.pous]


def _call_objects(task, name):
    return [
        ch for ch in task.get_children(False)
        if str(getattr(ch, "type", "")).lower() == _TASK_REF_GUID
        and h._safe_name(ch) == name
    ]


def _pou_exists(proj, name):
    """True if the project has an object called `name` besides task calls.

    Only the last part of a qualified name is looked up: a call may be written
    `Folder.PRG` or `Lib.PRG`, and the tree knows objects by their own name.
    """
    return _program_check(proj, name)[0]


def _program_check(proj, name):
    """(True, "") when the project has a PROGRAM called `name`, else
    (False, what was found instead). A task can only call a program, so a
    folder, a function block or a data type of that name does not count.
    """
    leaf = name.split(".")[-1]
    try:
        matches = list(proj.find(leaf, True))
    except Exception:
        return False, ""
    others = []
    for m in matches:
        if str(getattr(m, "type", "")).lower() == _TASK_REF_GUID:
            continue
        if bool(getattr(m, "is_folder", False)):
            others.append(h.tree_path(m) + " is a folder")
            continue
        decl = getattr(m, "textual_declaration", None)
        if decl is None:
            others.append(h.tree_path(m) + " is not a POU")
            continue
        try:
            text = h.read_text_object(decl) or ""
        except Exception:
            # Its kind cannot be told, so it is not turned away.
            return True, ""
        kind = h.declared_kind(text)
        if kind == "PROGRAM":
            return True, ""
        others.append("%s is %s" % (h.tree_path(m), kind or "not a PROGRAM"))
    return False, "; ".join(others)


@_registry.handler("task.add_call")
def op_add_call(args):
    proj = h.resolve_project(args)
    task = _resolve_task(proj, {"name": args.get("task"),
                                "application": args.get("application")})
    pou = args.get("pou")
    if not pou:
        raise RuntimeError("task.add_call: 'pou' is required.")
    before = _call_names(task)
    # CODESYS accepts anything here, so a typo would only show up as a build
    # error far from its cause. Check what it does not.
    if pou in before and not args.get("allow_duplicate"):
        return {
            "task": h._safe_name(task), "pou": pou, "added": False,
            "existed": True, "pou_calls": before,
        }
    found, instead = _program_check(proj, pou)
    if not found and not args.get("allow_missing"):
        if instead:
            raise RuntimeError(
                "No PROGRAM named '" + pou + "' in the project (" + instead
                + "). A task can only call a program, so nothing was added. "
                "Pass allow_missing=true if the program comes from a library."
            )
        raise RuntimeError(
            "No POU named '" + pou + "' in the project, so the task would "
            "call nothing and the build would fail. Create it first, or pass "
            "allow_missing=true if it comes from a library."
        )
    comment = args.get("comment")
    index = args.get("index")
    if index is None:
        if comment:
            task.pous.add(pou, str(comment))
        else:
            task.pous.add(pou)
    else:
        index = int(index)
        if index < 0 or index > len(before):
            raise RuntimeError(
                "task.add_call: index " + str(index) + " is outside 0.."
                + str(len(before)) + "."
            )
        task.pous.insert(index, pou, str(comment or ""))
    return {
        "task": h._safe_name(task), "pou": pou, "added": True,
        "pou_calls": _call_names(task),
    }


@_registry.handler("task.remove_call")
def op_remove_call(args):
    proj = h.resolve_project(args)
    task = _resolve_task(proj, {"name": args.get("task"),
                                "application": args.get("application")})
    pou = args.get("pou")
    if not pou:
        raise RuntimeError("task.remove_call: 'pou' is required.")
    found = _call_objects(task, pou)
    if not found:
        raise RuntimeError(
            "Task '" + h._safe_name(task) + "' does not call '" + pou
            + "'. It calls: " + (", ".join(_call_names(task)) or "nothing") + "."
        )
    # task.pous.remove() does nothing; removing the call object does.
    for ch in found:
        ch.remove()
    return {
        "task": h._safe_name(task), "pou": pou, "removed": len(found),
        "pou_calls": _call_names(task),
    }


@_registry.handler("task.list")
def op_list(args):
    proj = h.resolve_project(args)
    tasks = _find_by_type(_scope(proj, args), _TASK_GUID)
    return {"count": len(tasks), "tasks": [_task_summary(t) for t in tasks]}


@_registry.handler("task.set")
def op_set(args):
    proj = h.resolve_project(args)
    task = _resolve_task(proj, args)
    changed = {}
    if "interval" in args and args.get("interval") is not None:
        before = str(getattr(task, "interval", ""))
        task.interval = str(args["interval"])
        changed["interval"] = {"before": before, "after": str(task.interval)}
    if "priority" in args and args.get("priority") is not None:
        before = str(getattr(task, "priority", ""))
        task.priority = str(args["priority"])  # priority is a string property
        changed["priority"] = {"before": before, "after": str(task.priority)}
    if args.get("kind") is not None:
        changed["kind"] = _set_kind(task, args["kind"])
    if args.get("event") is not None:
        before = str(getattr(task, "event", ""))
        task.event = str(args["event"])
        changed["event"] = {"before": before, "after": str(task.event)}
    if "watchdog_enabled" in args or "watchdog_time" in args:
        try:
            wd = task.watchdog
            if "watchdog_enabled" in args:
                wd.enabled = bool(args["watchdog_enabled"])
            if args.get("watchdog_time") is not None:
                wd.time = str(args["watchdog_time"])
            changed["watchdog"] = _watchdog_summary(task)
        except Exception as exc:  # noqa: BLE001
            # A change that was asked for and did not happen is a failure,
            # not a field in a result that reads as success.
            done = sorted(changed.keys())
            raise RuntimeError(
                "task.set: the watchdog of %s could not be changed (%s). %s"
                % (h._safe_name(task), exc,
                   ("Already changed by this call: %s." % ", ".join(done)) if done
                   else "Nothing was changed."))
    if not changed:
        raise RuntimeError(
            "task.set: provide at least one of kind / event / interval / "
            "priority / watchdog_enabled / watchdog_time."
        )
    return {"task": h._safe_name(task), "changed": changed}


@_registry.handler("task.create")
def op_create(args):
    proj = h.resolve_project(args)
    name = args.get("name")
    if not name:
        raise RuntimeError("task.create: 'name' is required.")
    cfgs = _find_by_type(_scope(proj, args), _TASK_CONFIG_GUID)
    if not cfgs:
        raise RuntimeError("No task configuration found in project.")
    if len(cfgs) > 1:
        # One per application. Taking the first put the task on whichever
        # PLC came first in the tree.
        raise RuntimeError(
            "The project has several task configurations ("
            + ", ".join([h.tree_path(c) for c in cfgs])
            + "). Pass 'application' as Device/Application to say which.")
    cfg = cfgs[0]
    task = cfg.create_task(name)
    out = {"created": True, "name": h._safe_name(task), "path": h.tree_path(task)}
    if args.get("kind") is not None:
        try:
            out["kind"] = _set_kind(task, args["kind"])["after"]
        except Exception as exc:  # noqa: BLE001
            out["kind_error"] = str(exc)
    if args.get("event") is not None:
        try:
            task.event = str(args["event"])
            out["event"] = str(task.event)
        except Exception as exc:  # noqa: BLE001
            out["event_error"] = str(exc)
    # Optionally set interval/priority on the new task.
    if args.get("interval") is not None:
        try:
            task.interval = str(args["interval"])
            out["interval"] = str(task.interval)
        except Exception as exc:  # noqa: BLE001
            out["interval_error"] = str(exc)
    if args.get("priority") is not None:
        try:
            task.priority = str(args["priority"])
            out["priority"] = str(task.priority)
        except Exception as exc:  # noqa: BLE001
            out["priority_error"] = str(exc)
    return out


@_registry.handler("task.delete")
def op_delete(args):
    proj = h.resolve_project(args)
    name = args.get("name")
    if not name:
        # Never fall back to "the only task" for a delete.
        raise RuntimeError("task.delete: 'name' is required.")
    task = _resolve_task(proj, {"name": name,
                                "application": args.get("application")})
    calls = _call_names(task)
    path = h.tree_path(task)
    cfg = h.parent_of(task)
    task.remove()
    # What is left in the same application: that is what still runs there.
    remaining = [h._safe_name(t) for t in
                 _find_by_type(cfg if cfg is not None else proj, _TASK_GUID)]
    out = {"deleted": True, "name": name, "path": path,
           "pou_calls_dropped": calls, "remaining_tasks": remaining}
    if not remaining:
        out["note"] = "No task is left: nothing will run until one is created."
    return out
