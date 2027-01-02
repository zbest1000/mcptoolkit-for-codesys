"""Build an HMI from a screen description, with every step verified.

`codesys.hmi.template` gives the description of a page template for a
panel. `codesys.hmi.scaffold` proposes a description from the variables of
the project. Both change nothing. `codesys.hmi.build` makes the pages: it
validates and checks the description, looks every variable up in the
project, writes the pages beside the ones that are there, compiles, reads
every element back and compares it with its plan. A step that fails takes
the build back: the pages that were there before stand again.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import uuid
from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, error_envelope, format_result
from .hmi_design import NEEDS_SP22, _lookup_variables
from ..hmi import adopt as hmi_adopt, check, examples, plan as hmi_plan, rebuild, \
    screen as screen_model, templates, tokens
from ..hmi.helper_st import DEFAULT_NAME, NOTE as HELPER_NOTE

log = logging.getLogger(__name__)

_OWN_TASKS = ("VISU_TASK", "AlarmManagerTask", "TrendRecordingTask")
_LIBRARY_NAMESPACES = ("visuelems", "alarmmanager", "visuuserman", "visuusermgmt")


# Elements whose settings the read path does not give.
_BLIND_TYPES = ("Trend", "AlarmTable", "AlarmBanner", "Meter", "Slider", "Frame")

KEPT_MARK = "(* Of the build before. They go when its pages are gone. *)"


def _with_kept(declaration: str, old_declaration: str, new_names: Any) -> tuple[str, list[str]]:
    """The declaration with the variables of the helper program that was
    there before added at the end, and their names. While the pages of the
    build before are held they are still compiled, and they read those
    variables."""
    import re
    have = {str(name).lower() for name in new_names}
    lines, names = [], []
    for line in (old_declaration or "").split("\n"):
        m = re.match(r"^\s*([A-Za-z_]\w*)\s*:\s*[^;]+;", line)
        if m and m.group(1).lower() not in have:
            have.add(m.group(1).lower())
            names.append(m.group(1))
            lines.append("\t" + line.strip())
    if not lines:
        return declaration, []
    head, _end, tail = declaration.rpartition("END_VAR")
    return head + "\t" + KEPT_MARK + "\n" + "\n".join(lines) + "\nEND_VAR" + tail, names


def _ok(data: dict[str, Any]) -> str:
    return format_result({"status": "ok", "data": data})


def _bad(message: str, kind: str = "ValidationError", **extra: Any) -> str:
    return error_envelope(kind, message, **extra)


def _base(args: dict[str, Any]) -> dict[str, Any]:
    return {k: args[k] for k in ("project_path", "application") if args.get(k)}


def _findings(result: dict[str, Any], severity: str, page: str | None = None) -> list[dict[str, Any]]:
    rows = []
    for f in result["findings"]:
        if f["severity"] != severity:
            continue
        row = {k: f[k] for k in ("rule", "message", "fix", "page", "widget", "element")
               if f.get(k) is not None}
        if page and "page" not in row:
            row["page"] = page
        rows.append(row)
    return rows


def _check_plan(made: dict[str, Any], table: dict[str, Any] | None,
                waive: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for page in made["pages"] + made["dialogs"]:
        dialog = page["usage"] == "dialog"
        result = check.check_elements(
            page["elements"], page["name"], page["width"], page["height"], page["background"],
            page.get("level"), made["panel"]["step"], made["palette"], waive=waive,
            variables=_face_table(table, page), banner=not dialog,
            regions=page.get("regions"))
        errors.extend(_findings(result, "error", page["name"]))
        warnings.extend(_findings(result, "warning", page["name"]))
    return errors, warnings


def _face_table(table: dict[str, Any] | None, page: dict[str, Any]) -> dict[str, Any] | None:
    """The variable table as a faceplate by type sees it: its parameter
    stands for the type."""
    face = page.get("face")
    if not face or table is None:
        return table
    lookup = {str(k).lower(): v for k, v in table.items()}
    entries = lookup.get(str(face["type"]).lower())
    return dict(table, **{face["param"]: entries}) if entries is not None else table


def _as_type(page: dict[str, Any]) -> list[dict[str, Any]]:
    """The elements of a faceplate by type with the type's name in place of
    the parameter, so that the lookup follows the type."""
    face = page.get("face")
    if not face:
        return page["elements"]
    pattern = re.compile(r"(?<![A-Za-z0-9_.])%s(?=\.)" % re.escape(face["param"]))

    def swap(value: Any) -> Any:
        if isinstance(value, str):
            return pattern.sub(face["type"], value)
        if isinstance(value, list):
            return [swap(part) for part in value]
        if isinstance(value, dict):
            return {key: swap(part) for key, part in value.items()}
        return value
    return [swap(el) for el in page["elements"]]


def _summary(made: dict[str, Any], elements: bool) -> dict[str, Any]:
    pages = []
    for page in made["dialogs"] + made["pages"]:
        row = {"name": page["name"], "usage": page["usage"], "width": page["width"],
               "height": page["height"], "elements": len(page["elements"]),
               "widgets": {k: len(v) for k, v in page["widgets"].items()}}
        if page.get("generated"):
            row["generated"] = True
        if page.get("interface"):
            row["interface"] = page["interface"]
        if page.get("instance"):
            row["faceplate"], row["instance"] = page["of"], page["instance"]
        if elements:
            row["element_list"] = page["elements"]
        pages.append(row)
    out: dict[str, Any] = {"panel": made["panel"]["name"], "palette": made["palette"],
                           "start": made["start"], "pages": pages, "notes": made["notes"]}
    if made["helper"]:
        out["helper"] = {k: made["helper"][k] for k in ("name", "declaration", "implementation",
                                                        "commands")}
    if made["alarms"]:
        out["alarms"] = made["alarms"]
    if made["trends"]:
        out["trends"] = made["trends"]
    if made["images"]:
        out["images"] = {"pool": made["images"]["pool"],
                         "pictures": sorted(made["images"]["pictures"])}
    return out


def _plan_elements(made: dict[str, Any], instances: Any = ()) -> list[dict[str, Any]]:
    """Every planned element, and the lines of the helper program as
    bindings, so that one lookup finds every variable the build names.
    `instances` are the instances the faceplates are opened for."""
    rows = [el for page in made["pages"] + made["dialogs"] for el in _as_type(page)]
    for instance in instances:
        rows.append({"name": "faceplate instance", "invisible_variable": instance})
    if made["helper"]:
        for line in made["helper"]["implementation"].split("\n"):
            rows.append({"name": made["helper"]["name"], "invisible_variable": line})
    return rows


class _Journal:
    """What a build did, so that a failed build can undo it in reverse."""

    def __init__(self, ctx: ToolContext):
        self.ctx = ctx
        self.rows: list[tuple[str, str, dict[str, Any]]] = []
        # What undoes the command that is on its way. Without its answer
        # nobody knows whether it was done.
        self.pending: list[tuple[str, str, dict[str, Any]]] = []
        self.kept: list[str] = []
        self.failed: list[str] = []

    def did(self, what: str, op: str, args: dict[str, Any]) -> None:
        self.rows.append((what, op, args))

    def stays(self, what: str) -> None:
        self.kept.append(what)

    async def send(self, op: str, args: dict[str, Any], timeout_s: float,
                   *undo: tuple[str, str, dict[str, Any]]) -> Any:
        """Send a command that changes something. `undo` is written down
        before it goes out, so that a build that is interrupted while the
        command is under way takes that back too."""
        self.pending = list(undo)
        result = await self.ctx.ipc.call(op, args, timeout_s=timeout_s)
        self.pending = []
        if result.status == "ok":
            self.rows.extend(undo)
        return result

    def _note_by_hand(self, result: Any) -> None:
        """New pages the person changed while they were held (shared mode)."""
        names = (result.data or {}).get("kept_by_hand")
        if names:
            self.stays("%s: a new page the person changed in the CODESYS window while the build "
                       "ran, left for them" % ", ".join(names))

    async def _take_back_pending(self, undone: list[str], failed: list[str]) -> None:
        rows, self.pending = self.pending, []
        for what, op, args in reversed(rows):
            try:
                result = await self.ctx.ipc.call(op, args, timeout_s=300.0)
            except Exception as exc:
                failed.append("%s: it may have been made, and CODESYS did not answer (%s)"
                              % (what, type(exc).__name__))
                continue
            if result.status == "ok":
                if (result.data or {}).get("held") is not False:
                    undone.append(what)
                    self._note_by_hand(result)
            elif not _NOT_THERE.search(_last_line(result)):
                failed.append("%s: %s" % (what, _last_line(result)))

    async def take_back(self) -> dict[str, Any]:
        undone, failed = [], []
        await self._take_back_pending(undone, failed)
        for what, op, args in reversed(self.rows):
            try:
                result = await self.ctx.ipc.call(op, args, timeout_s=300.0)
            except Exception as exc:               # CODESYS is gone or does not answer
                failed.append("%s: CODESYS did not answer (%s)" % (what, type(exc).__name__))
                continue
            if result.status == "ok":
                undone.append(what)
                self._note_by_hand(result)
            else:
                failed.append("%s: %s" % (what, str(result.error or "").strip().split("\n")[-1]))
        self.rows = []
        self.failed = failed
        out: dict[str, Any] = {"undone": undone}
        if failed or self.kept:
            out["left_in_place"] = failed + self.kept
        return out


# What undoing says when there was nothing to undo.
_NOT_THERE = re.compile(r"not found|does not call|no image|There is no|no alarm|no trend", re.I)


def _last_line(result: Any) -> str:
    return str(getattr(result, "error", "") or "").strip().split("\n")[-1]


class _Parts:
    """A condition in its three parts, read like a match."""

    def __init__(self, left: str, op: str, right: str):
        self._parts = (left, op, right)

    def group(self, n: int) -> str:
        return self._parts[n - 1]


def _alarm_spec(row: dict[str, Any]) -> dict[str, Any] | None:
    """An alarm as codesys.alarm.read gives it, as the arguments that write
    it again. None when its condition cannot be read back into them."""
    kind = str(row.get("type") or "")
    condition = str(row.get("condition") or "").strip()
    if not row.get("class") or row.get("id") in (None, ""):
        return None
    spec: dict[str, Any] = {"id": row["id"], "class": str(row["class"]).split(".")[-1]}
    # The last comparison of the text: what stands before it is the expression.
    marks = list(re.finditer(r"\s*(>=|<=|<>|>|<|=)\s*", condition))
    found = None
    if marks and marks[-1].start() > 0 and marks[-1].end() < len(condition):
        last = marks[-1]
        found = _Parts(condition[:last.start()], last.group(1), condition[last.end():])
    if kind == "change":
        spec.update(type="change", expression=condition)
    elif found is None:
        return None
    elif kind == "digital" and found.group(2) in ("=", "<>"):
        spec.update(type="digital", expression=found.group(1))
        spec["equals" if found.group(2) == "=" else "not_equal"] = found.group(3)
    elif kind.startswith("upper") and found.group(2) in (">", ">="):
        spec.update(type="upper_limit", expression=found.group(1), limit=found.group(3),
                    inclusive=found.group(2) == ">=")
    elif kind.startswith("lower") and found.group(2) in ("<", "<="):
        spec.update(type="lower_limit", expression=found.group(1), limit=found.group(3),
                    inclusive=found.group(2) == "<=")
    else:
        return None
    spec["expression"] = _bare(spec["expression"])
    for key in ("hysteresis", "min_pending_time", "deactivation", "latch_variables", "message"):
        if row.get(key) not in (None, ""):
            spec[key] = row[key]
    return spec


def _bare(expression: str) -> str:
    """The expression without the brackets CODESYS puts around the whole
    of it when it shows a condition: (PLC_PRG.xFault) = TRUE."""
    text = str(expression).strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        for i, ch in enumerate(text):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(text) - 1:
                return text                 # the first bracket closes before the end
        text = text[1:-1].strip()
    return text


def _same_number(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return str(a).strip().lower() == str(b).strip().lower()


def alarm_differences(group: str, planned: list[dict[str, Any]],
                      rows: list[dict[str, Any]]) -> list[str]:
    """How the alarms CODESYS holds differ from those that were written."""
    out = []
    have = {str(r.get("id")): r for r in rows}
    for want in planned:
        who = "alarm %s of the group %s" % (want["id"], group)
        row = have.get(str(want["id"]))
        if row is None:
            out.append("The %s was written and is not there." % who)
            continue
        got = _alarm_spec(row)
        if got is None:
            out.append("The %s reads back as %r, which is not the alarm that was written."
                       % (who, row.get("condition")))
            continue
        if got["class"] != want["class"]:
            out.append("The %s has the class %s and the plan says %s."
                       % (who, got["class"], want["class"]))
        if got["type"] != want["type"]:
            out.append("The %s is of the type %s and the plan says %s."
                       % (who, got["type"], want["type"]))
            continue
        if str(got.get("expression")).strip() != str(want["expression"]).strip():
            out.append("The %s watches %s and the plan says %s."
                       % (who, got.get("expression"), want["expression"]))
        if want["type"] in ("upper_limit", "lower_limit"):
            if not _same_number(got.get("limit"), want.get("limit")):
                out.append("The %s has the limit %s and the plan says %s."
                           % (who, got.get("limit"), want.get("limit")))
            if bool(got.get("inclusive")) != bool(want.get("inclusive")):
                out.append("The %s %s its limit and the plan says it %s."
                           % (who, "includes" if got.get("inclusive") else "does not include",
                              "does" if want.get("inclusive") else "does not"))
            if want.get("hysteresis") is not None \
                    and not _same_number(got.get("hysteresis"), want["hysteresis"]):
                out.append("The %s has the hysteresis %s and the plan says %s."
                           % (who, got.get("hysteresis"), want["hysteresis"]))
        if want.get("min_pending_time") and str(got.get("min_pending_time") or "").upper() \
                != str(want["min_pending_time"]).upper():
            out.append("The %s has the pending time %s and the plan says %s."
                       % (who, got.get("min_pending_time"), want["min_pending_time"]))
        if want.get("message") is not None and row.get("message") is not None \
                and row["message"] != want["message"]:
            out.append("The %s has the text %r and the plan says %r."
                       % (who, row["message"], want["message"]))
    return out


async def _build(ctx: ToolContext, args: dict[str, Any]) -> str:
    """The build, and what is said when CODESYS stops answering in the
    middle of it: a timeout or a CODESYS that went away must not leave the
    project half built without a word."""
    box: dict[str, Any] = {"hold": _Hold(ctx.ipc)}
    try:
        return await _build_steps(ctx, args, box)
    except asyncio.CancelledError:
        # The client gave up or went away. Nobody waits for an answer, and
        # nothing can be awaited here any more, so the build is taken back
        # by a task of its own, before any other command gets its turn.
        if box.get("journal") is not None and not box.get("kept"):
            box["hold"].afterwards(lambda: _after_cancel(ctx, box))
        raise
    except Exception as exc:
        why = "%s: %s" % (type(exc).__name__, str(exc).strip().split("\n")[-1][:300])
        journal = box.get("journal")
        if journal is None:
            return _bad("The build stopped before it changed anything (%s). "
                        "Nothing was changed." % why, kind="BuildInterrupted",
                        steps=box.get("steps") or [])
        if box.get("kept"):
            return _bad("The pages are built and kept, and a step after that was interrupted "
                        "(%s). Compile the project (codesys.build.build) and look at the "
                        "helper program before you go on." % why, kind="BuildInterrupted",
                        built=True, steps=box.get("steps") or [])
        state = await _undo_interrupted(ctx, box)
        if state is None:
            return _bad("The pages are built and kept, and the answer of that step was lost "
                        "(%s). Compile the project (codesys.build.build) and look at the "
                        "helper program before you go on." % why, kind="BuildInterrupted",
                        built=True, steps=box.get("steps") or [])
        if journal.failed:
            tail = ("Not everything could be taken back: `left_in_place` lists it. Pages "
                    "that are still held are taken back by CODESYS itself when the hold "
                    "runs out, at most %d minutes after they were made, or when the watcher "
                    "stops. Until then another build is refused, and a save stores both "
                    "sets of pages. Look at the project before you build again."
                    % (HOLD_S // 60))
        elif state.get("left_in_place"):
            tail = ("The build was taken back. `left_in_place` lists what a build leaves "
                    "behind on purpose.")
        else:
            tail = "The build was taken back."
        return _bad("The build was interrupted (%s). %s" % (why, tail),
                    kind="BuildInterrupted", steps=box.get("steps") or [], **state)
    finally:
        await box["hold"].leave()


# How long the pages are held for the comparison, in seconds.
HOLD_S = 3000
# Builds that were cancelled and are being taken back.
_TAKING_BACK: set = set()


class _Hold:
    """Keeps every other command of this server out while the project holds
    the new pages and the old ones side by side."""

    def __init__(self, ipc: Any):
        self.ipc, self.cm = ipc, None

    async def enter(self) -> None:
        together = getattr(self.ipc, "together", None)
        if self.cm is None and together is not None:
            cm = together()
            await cm.__aenter__()
            self.cm = cm

    def afterwards(self, work: Any) -> None:
        if self.cm is not None and hasattr(self.ipc, "finish_later"):
            self.ipc.finish_later(work)
            return
        task = asyncio.ensure_future(work())
        _TAKING_BACK.add(task)
        task.add_done_callback(_TAKING_BACK.discard)

    async def leave(self) -> None:
        cm, self.cm = self.cm, None
        if cm is not None:
            await cm.__aexit__(None, None, None)


async def _undo_interrupted(ctx: ToolContext, box: dict[str, Any]) -> dict[str, Any] | None:
    """Take an interrupted build back. None when its pages were kept: then
    the rest belongs to them and stays."""
    journal = box["journal"]
    token = box.get("finishing")
    first: list[str] = []
    if token:
        # The word to keep the pages was on its way. Only CODESYS knows
        # whether it arrived.
        unknown = ("the new pages: CODESYS did not say whether it kept them (%s), so "
                   "nothing was taken back")
        try:
            said = await ctx.ipc.call("hmi.finish_pages", {
                "token": token, "action": "take_back", "if_held": True}, timeout_s=300.0)
        except Exception as exc:
            journal.failed = [unknown % type(exc).__name__]
        else:
            if said.status != "ok":
                journal.failed = [unknown % _last_line(said)]
            elif (said.data or {}).get("action") == "keep":
                return None
            else:
                journal.failed = []
                first = [what for what, op, _a in journal.rows if op == "hmi.finish_pages"]
                journal.rows = [r for r in journal.rows if r[1] != "hmi.finish_pages"]
        if journal.failed:
            return {"undone": [], "left_in_place": journal.failed + journal.kept}
    state = await journal.take_back()
    state["undone"] = first + state["undone"]
    return state


async def _after_cancel(ctx: ToolContext, box: dict[str, Any]) -> None:
    state = await _undo_interrupted(ctx, box)
    if state is None:
        log.warning("codesys.hmi.build was cancelled after its pages were kept.")
    elif box["journal"].failed:
        log.warning("codesys.hmi.build was cancelled and not everything could be taken back: %s",
                    "; ".join(box["journal"].failed))
    else:
        log.info("codesys.hmi.build was cancelled and taken back.")


async def _build_steps(ctx: ToolContext, args: dict[str, Any], box: dict[str, Any]) -> str:
    args = dict(args or {})
    description = screen_model.normalise(args.get("screen"))
    if description is None:
        return _bad("Give `screen`, the screen description. codesys.hmi.template makes one "
                    "for a panel and codesys.hmi.scaffold proposes one from the project.")
    dry = bool(args.get("dry_run"))
    on_conflict = args.get("on_conflict") or "fail"
    if on_conflict not in rebuild.MODES:
        return _bad("`on_conflict` is one of %s. It says what happens to an element of an "
                    "earlier build that was changed by hand." % ", ".join(rebuild.MODES))
    helper_name = args.get("helper") or DEFAULT_NAME
    if not screen_model.is_valid_name(helper_name):
        return _bad("`helper` is the name of the helper program: letters, digits and _, "
                    "starting with a letter.")
    steps: list[dict[str, Any]] = []
    box["steps"] = steps

    def step(name: str, **detail: Any) -> None:
        steps.append(dict({"step": name, "ok": True}, **detail))

    # 1. The description itself, then the design check.
    found = screen_model.problems(description)
    if found:
        return _bad("The description does not fit, so nothing was sent to CODESYS. Every "
                    "problem is listed with its place.", problems=found)
    step("validate")
    first = check.check_screen(description)
    errors = _findings(first, "error")
    if errors:
        return _bad("The description does not pass the design check, so nothing was sent "
                    "to CODESYS.", kind="DesignCheckFailed", findings=errors,
                    warnings=_findings(first, "warning"), steps=steps)
    warnings = _findings(first, "warning")
    step("check", warnings=len(warnings))

    base = _base(args)
    native = None
    if not dry:
        info = await ctx.ipc.call("visu.info", {}, timeout_s=60.0)
        if info.status != "ok":
            return _bad(NEEDS_SP22 % ("codesys.hmi.build", "codesys.hmi.template, "
                        "codesys.hmi.scaffold and `dry_run` work without it. (%s)"
                        % _last_line(info)), kind="NotAvailable", steps=steps)
        have = set((info.data or {}).get("element_types") or [])
        native = {"banner": "AlarmBanner" in have, "table": "AlarmTable" in have,
                  "trend": "Trend" in have}
        step("preconditions", native=native)

    # 2. The plan, then every variable against the project.
    instances = [site["instance"] for site in screen_model.open_sites(description)
                 if site["instance"]]
    if not dry:
        # A faceplate by type needs its type in the project.
        gone = []
        for this in description["pages"]:
            face = screen_model.face_of(this)
            if face is None or not face["type"]:
                continue
            got = await ctx.ipc.call("pou.list_variables", dict(base, target=face["type"]),
                                     timeout_s=30.0)
            if got.status != "ok" and "Object not found" in str(got.error or ""):
                gone.append("pages (%s): the faceplate names the type %s, and the project "
                            "has no object of that name. Name the function block or the "
                            "structure the instances are of, or leave `type` out: then one "
                            "dialog is made for each instance." % (this["name"], face["type"]))
        if gone:
            return _bad("The description names types the project does not have. Nothing was "
                        "changed.", kind="VariablesNotResolved", problems=gone, steps=steps)
    try:
        made = hmi_plan.make(description, None, native, helper_name)
    except hmi_plan.PlanError as exc:
        return _bad("The description cannot be laid out on this panel. Nothing was sent to "
                    "CODESYS.", kind="LayoutFailed", problems=exc.problems, steps=steps)
    table = description.get("variables")
    types: dict[str, Any] = {}
    if not dry:
        table, notes = await _lookup_variables(ctx, base, _plan_elements(made, instances))
        for name in list(table):
            if name.lower() in _LIBRARY_NAMESPACES and table[name] is None:
                del table[name]
        if made["helper"]:
            table[helper_name] = [{"name": name, "type": row["type"], "section": "VAR"}
                                  for name, row in made["helper"]["variables"].items()]
        if "variables" in description:
            # What the project declares counts. The description's own table
            # only fills in names the project did not answer for, so it
            # cannot make a constant or an input pass for a plain variable.
            asked = {str(k).lower(): k for k in table if table[k] is not None}
            for name in description["variables"]:
                if str(name).lower() in asked:
                    notes.append("The project declares %s: its declaration was used, not "
                                 "the one in `variables`." % asked[str(name).lower()])
            table = dict({k: v for k, v in description["variables"].items()
                          if str(k).lower() not in asked},
                         **{k: v for k, v in table.items() if v is not None})
        again = check.check_screen(dict(description, variables=table))
        errors = _findings(again, "error")
        if errors:
            return _bad("The description names variables the project cannot give. Nothing "
                        "was changed.", kind="VariablesNotResolved", findings=errors,
                        steps=steps)
        resolved = unresolved = 0
        for page in made["pages"] + made["dialogs"] + [None]:
            if page is None:
                rows, seen, into = _plan_elements(dict(made, pages=[], dialogs=[])), table, types
            elif page.get("face"):
                rows, seen = page["elements"], _face_table(table, page)
                into = types.setdefault("@" + page["name"], {})
            else:
                rows, seen, into = page["elements"], table, types
            for use in check._element_uses(rows, None):
                for path in check._vars_in(use["var"]):
                    got = check.resolve(path, seen)
                    if got["found"]:
                        into[path] = got["type"]
                        resolved += 1
                    elif got["found"] is None and "." in path:
                        unresolved += 1
        try:
            made = hmi_plan.make(description, types, native, helper_name)
        except hmi_plan.PlanError as exc:
            return _bad("The description cannot be laid out with the types the project "
                        "declares. Nothing was changed.", kind="LayoutFailed",
                        problems=exc.problems, steps=steps)
        if made["helper"]:
            table[helper_name] = [{"name": name, "type": row["type"], "section": "VAR"}
                                  for name, row in made["helper"]["variables"].items()]
        step("resolve", not_looked_up=unresolved, notes=notes,
             variables=sum(len(v) if isinstance(v, dict) else 1 for v in types.values()))
    errors, plan_warnings = _check_plan(made, table, description.get("waive"))
    if errors:
        return _bad("The planned pages do not pass the design check. Nothing was changed.",
                    kind="DesignCheckFailed", findings=errors, warnings=plan_warnings,
                    steps=steps)
    warnings = warnings + plan_warnings
    step("plan", pages=len(made["pages"]), dialogs=len(made["dialogs"]),
         elements=sum(len(p["elements"]) for p in made["pages"] + made["dialogs"]))
    if dry:
        return _ok({"dry_run": True, "plan": _summary(made, bool(args.get("elements"))),
                    "warnings": warnings, "steps": steps,
                    "note": "Nothing was sent to CODESYS. Without the project the variables "
                            "were not looked up: the build does that."})

    # 2b. What is there already, and what the builds before wrote down.
    # Dialogs first, then pages, the start page last.
    order = made["dialogs"] + [p for p in made["pages"] if p["name"] != made["start"]] \
        + [p for p in made["pages"] if p["name"] == made["start"]]
    project_info = await ctx.ipc.call("project.info", dict(base), timeout_s=60.0)
    project_path = (project_info.data or {}).get("path") \
        if project_info.status == "ok" and isinstance(project_info.data, dict) else None
    sidecar = rebuild.sidecar_path(project_path) if project_path else None
    record = None
    if sidecar and ctx.file_access is not None:
        # The record is a file this tool writes of its own accord. It is
        # held to the same rules as a file an argument names.
        denied = ctx.file_access.check_write(sidecar, "The record of the build")
        if denied:
            return _bad("%s Nothing was changed. The build writes a record beside the "
                        "project, and without it the next build cannot tell its own pages "
                        "from yours. Save the project to a folder of your own "
                        "(codesys.project.save_as), then build." % denied,
                        kind="FileAccessDenied", steps=steps)
    if sidecar:
        record, why = rebuild.load(sidecar)
        if why:
            return _bad("The record of the builds before, %s, cannot be used: %s. Nothing was "
                        "changed. Without it the build cannot tell its own elements from "
                        "yours. Repair the file, or move it away: the pages that are there "
                        "then count as yours, and `on_conflict: \"overwrite\"` replaces "
                        "them whole." % (sidecar, why), kind="RecordUnreadable", steps=steps)
    # The pages of the application that is built, not of the whole project:
    # another application may have pages of the same names.
    listed = await ctx.ipc.call("hmi.pages_there", dict(base), timeout_s=60.0)
    if listed.status != "ok":
        return _bad("The pages of the project could not be listed (%s), so the build cannot "
                    "tell what is there. Nothing was changed." % _last_line(listed),
                    kind="NotAvailable", steps=steps)
    listing = listed.data or {}
    home, home_guid = listing.get("home"), listing.get("home_guid") or None
    part = rebuild.section(record, home)
    if part.get("home_guid") and home_guid and part["home_guid"] != home_guid:
        return _bad("The record of the builds before, %s, belongs to another project: it was "
                    "written for an application with another identity than %s has. Nothing "
                    "was changed. A project file was put in the place of another, or the "
                    "record was copied here. Move the record away: the pages that are there "
                    "then count as yours, and `on_conflict: \"overwrite\"` replaces them "
                    "whole." % (sidecar, home or "this one"), kind="RecordUnreadable",
                    steps=steps)
    # CODESYS does not tell capitals from small letters in a name.
    on_record = {str(k).lower(): v for k, v in (part.get("pages") or {}).items()}
    there_rows = {str(v.get("name")).lower(): v for v in listing.get("pages") or []}
    there = set(there_rows)
    elsewhere = {str(v.get("name")).lower(): v for v in listing.get("elsewhere") or []}
    modes: dict[str, str] = {}
    decisions: dict[str, dict[str, Any]] = {}
    conflicts: list[dict[str, Any]] = []
    for page in order:
        name = page["name"]
        if name.lower() not in there:
            modes[name] = "create"
            continue
        if name.lower() not in on_record:
            # A page that no build wrote down is the user's, whatever it is
            # called.
            if on_conflict == "overwrite":
                modes[name] = "replace"
            else:
                conflicts.append({"page": name, "problems": [
                    "The project has a page %s, and %s." % (
                        name, "the record of the builds before does not have it" if record
                        else "there is no record of a build that made it")]})
            continue
        got = await ctx.ipc.call(
            "visu.elements", dict(base, visu=there_rows[name.lower()].get("path") or name,
                                  detail=True), timeout_s=120.0)
        if got.status != "ok":
            return _bad("The page %s could not be read (%s). Nothing was changed."
                        % (name, _last_line(got)), kind="NotAvailable", steps=steps)
        decision = rebuild.decide(page, on_record[name.lower()],
                                  (got.data or {}).get("elements") or [], on_conflict)
        decisions[name] = decision
        if decision["conflicts"]:
            conflicts.append({"page": name, "problems": decision["conflicts"],
                              "hand_edited": decision["hand_edited"]})
        same_page = rebuild.same_settings(on_record[name.lower()], page)
        if not (decision["remove"] or decision["add"]) and same_page:
            modes[name] = "same"
        elif not (decision["untouched"] or decision["carried"] or decision["hand_added"]):
            # Every widget is made again and nothing on the page is by
            # hand: the page is made new, which is the same and faster.
            modes[name] = "remake"
        else:
            modes[name] = "update"
    # The helper program and the alarms are the build's own only when the
    # record or their own text says so. A program or an alarm of the same
    # name that somebody else made is not replaced without being asked.
    helper_old = None
    helper_replaced = None
    if made["helper"]:
        helper_old = await ctx.ipc.call("pou.get_text", dict(base, target=helper_name),
                                        timeout_s=60.0)
        if helper_old.status == "ok":
            held = part.get("helper") or {}
            old_decl = (helper_old.data or {}).get("declaration") or ""
            old_impl = (helper_old.data or {}).get("implementation") or ""
            recorded = str(held.get("name") or "").lower() == helper_name.lower()
            # The program is looked up by its name in the whole project, and
            # its pages read it by that name. Another application that builds
            # with the same name would lose the variables its pages read.
            others = rebuild.helper_owners(record, home, helper_name)
            if others and not recorded:
                conflicts.append({"program": helper_name, "belongs_to": others, "problems": [
                    "The program %s is the helper program of %s. The build would replace it, "
                    "and the pages there read its variables."
                    % (helper_name, ", ".join(others))]})
            # The note says that a build made it, not for which application.
            ours = recorded or (HELPER_NOTE in old_decl and not elsewhere)
            edited_by_hand = recorded and held.get("hash") \
                and held["hash"] != rebuild.text_hash(old_decl, old_impl)
            if others and not recorded:
                pass
            elif not ours:
                helper_replaced = ("The program %s was in the project and no build made it. "
                                   "Its text was replaced by the helper program." % helper_name)
                if on_conflict != "overwrite":
                    conflicts.append({"program": helper_name, "problems": [
                        "The project has a program %s that no build of this application "
                        "made%s. The build would replace its text."
                        % (helper_name, ": the record does not have it, and another "
                           "application has pages that may read it"
                           if HELPER_NOTE in old_decl else
                           ": the record does not have it and its text does not carry the "
                           "note of a build")]})
            elif edited_by_hand:
                helper_replaced = ("The helper program %s was changed by hand since the last "
                                   "build. It was written again." % helper_name)
                if on_conflict != "overwrite":
                    conflicts.append({"program": helper_name, "problems": [
                        "The helper program %s was changed by hand since the last build. "
                        "The build writes its text again." % helper_name]})
    alarms_before = None
    had: dict[str, dict[str, dict[str, Any]]] = {}
    had_classes: set[str] = set()
    foreign: dict[str, list[str]] = {}
    held_alarms = part.get("alarms") or {}
    if made["alarms"]:
        alarms_before = await ctx.ipc.call("alarm.read", dict(base), timeout_s=60.0)
        if alarms_before.status == "ok":
            for group in (alarms_before.data or {}).get("groups") or []:
                had[group.get("name")] = {str(a.get("id")): a for a in group.get("alarms") or []}
            had_classes = {c.get("name") for c in (alarms_before.data or {}).get("classes") or []}
        for group in made["alarms"]["groups"]:
            ids = [str(a["id"]) for a in group["alarms"]
                   if str(a["id"]) in had.get(group["group"], {})
                   and str(a["id"]) not in (held_alarms.get(group["group"]) or {})]
            if ids:
                foreign[group["group"]] = ids
                if on_conflict != "overwrite":
                    conflicts.append({"alarms": ids, "group": group["group"], "problems": [
                        "The alarm group %s has the alarms %s already, and no build made "
                        "them. The build would define them again."
                        % (group["group"], ", ".join(ids))]})
    if conflicts:
        whole = [c["page"] for c in conflicts if "page" in c and "hand_edited" not in c]
        edited = [c["page"] for c in conflicts if c.get("hand_edited")]
        fix = []
        if any("belongs_to" in c for c in conflicts):
            fix.append("Give the helper program of this application a name of its own with "
                       "`helper`. `on_conflict` does not change this.")
        elif any("program" in c for c in conflicts):
            fix.append("Give the helper program another name with `helper`, or rename your "
                       "program. `on_conflict: \"overwrite\"` replaces its text, and what "
                       "was in it is lost.")
        if any("alarms" in c for c in conflicts):
            fix.append("Give the alarms of the description ids that are free, or another "
                       "`group`. `on_conflict: \"overwrite\"` defines them again, and the "
                       "old definitions are lost.")
        if edited:
            fix.append("Elements of an earlier build were changed by hand on %s. "
                       "`on_conflict: \"keep\"` leaves the widgets they belong to as they "
                       "are on the page and builds the rest. `on_conflict: \"overwrite\"` "
                       "makes them again from the description." % ", ".join(edited))
        if whole:
            fix.append("%s may be yours: a page counts as built only when the record beside "
                       "the project (%s) says so. Give your page another name, or name the "
                       "page of the description differently. `on_conflict: \"overwrite\"` "
                       "replaces the page whole, and what is on it is lost."
                       % (", ".join(whole), sidecar or "none, the project has no file yet"))
        if not edited and not whole and any("page" in c for c in conflicts):
            fix.append("Rename the elements named above in CODESYS, then build again.")
        return _bad("The build would change what was made by hand, so nothing was changed.",
                    kind="HandMade", conflicts=conflicts, fix=" ".join(fix), steps=steps,
                    on_conflict=on_conflict)
    step("existing", record=sidecar,
         pages={mode: sorted(n for n, m in modes.items() if m == mode)
                for mode in ("create", "update", "remake", "same", "replace")
                if any(m == mode for m in modes.values())})

    # From here to the end of the comparison no other command of this server
    # comes between: a save would store both sets of pages.
    await box["hold"].enter()
    journal = _Journal(ctx)
    box["journal"] = journal

    async def fail(message: str, kind: str = "BuildFailed", **extra: Any) -> str:
        state = await journal.take_back()
        return _bad(message + " The build was taken back.", kind=kind, steps=steps,
                    warnings=warnings, **dict(extra, **state))

    # 3. Pictures, by the hash of their content.
    if made["images"]:
        pool = made["images"]["pool"]
        have_ids: set[str] = set()
        read = await ctx.ipc.call("imagepool.read", dict(base), timeout_s=60.0)
        if read.status == "ok":
            for row in (read.data or {}).get("pools") or []:
                if row.get("name") == pool:
                    have_ids = {img["id"] for img in row.get("images") or []}
        wrote = 0
        with tempfile.TemporaryDirectory(prefix="mcptoolkit_hmi_") as tmp:
            for image_id, svg in sorted(made["images"]["pictures"].items()):
                if image_id in have_ids:
                    continue
                path = os.path.join(tmp, image_id + ".svg")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(svg)
                result = await journal.send("imagepool.set_image", dict(
                    base, pool=pool, id=image_id, file=path), 120.0, (
                    "picture %s" % image_id, "imagepool.remove_image",
                    dict(base, pool=pool, id=image_id)))
                if result.status != "ok":
                    return await fail("The picture %s could not be put into the image pool "
                                      "%s (%s)." % (image_id, pool, _last_line(result)))
                wrote += 1
        step("images", written=wrote, unchanged=len(made["images"]["pictures"]) - wrote)

    # 4. The helper program and its call.
    task = args.get("task")
    tasks_result = await ctx.ipc.call("task.list", dict(base), timeout_s=60.0)
    tasks = (tasks_result.data or {}).get("tasks") or [] if tasks_result.status == "ok" else []
    if made["helper"] or made["trends"]:
        calls = [t["name"] for t in tasks if helper_name in (t.get("pou_calls") or [])]
        own = [t["name"] for t in tasks if t["name"] not in _OWN_TASKS]
        if task and task not in [t["name"] for t in tasks]:
            return await fail("There is no task %s. There are: %s."
                              % (task, ", ".join(t["name"] for t in tasks) or "none"))
        if not task:
            if calls:
                task = calls[0]
            elif len(own) == 1:
                task = own[0]
            else:
                return await fail("Say which task calls the helper program and records the "
                                  "trends, with `task`. There are: %s."
                                  % (", ".join(own) or "no tasks"))
    kept_names: list[str] = []
    held_declaration = ""
    if made["helper"]:
        text = made["helper"]
        old = helper_old
        if old.status == "ok":
            held_declaration, kept_names = _with_kept(
                text["declaration"], old.data.get("declaration") or "", text["variables"])
            result = await journal.send("pou.set_text", dict(
                base, target=helper_name, declaration=held_declaration,
                implementation=text["implementation"]), 120.0, (
                "helper program %s, as it was" % helper_name, "pou.set_text", dict(
                    base, target=helper_name, declaration=old.data.get("declaration") or "",
                    implementation=old.data.get("implementation") or "")))
            if result.status != "ok":
                return await fail("The helper program %s could not be written (%s)."
                                  % (helper_name, _last_line(result)))
        else:
            result = await journal.send("pou.create", dict(
                base, name=helper_name, pou_type="program", language="st",
                declaration=text["declaration"], implementation=text["implementation"]),
                120.0, ("helper program %s" % helper_name, "pou.delete",
                        dict(base, target=helper_name)))
            if result.status != "ok":
                return await fail("The helper program %s could not be made (%s)."
                                  % (helper_name, _last_line(result)))
        if helper_name not in next((t.get("pou_calls") or [] for t in tasks
                                    if t["name"] == task), []):
            call_row = ("call of %s in %s" % (helper_name, task), "task.remove_call",
                        dict(base, task=task, pou=helper_name))
            result = await journal.send("task.add_call", dict(base, task=task, pou=helper_name),
                                        60.0, call_row)
            if result.status != "ok":
                return await fail("The task %s could not be made to call %s (%s)."
                                  % (task, helper_name, _last_line(result)))
            if not (result.data or {}).get("added", True):
                journal.rows.remove(call_row)
        step("helper", program=helper_name, task=task)

    # 5. The pages, held until compared. A page of an earlier build is
    # copied and only its changed widgets are made again on the copy; a
    # page that needs no change is not sent at all.
    send = []
    for page in order:
        mode = modes[page["name"]]
        if mode == "same":
            continue
        row = {"name": page["name"], "width": page["width"], "height": page["height"],
               "usage": "dialog" if page["usage"] == "dialog" else "visualization",
               "background": page["background"]}
        if mode == "update":
            row["update"] = {"remove": decisions[page["name"]]["remove"],
                             "add": decisions[page["name"]]["add"]}
        else:
            row["elements"] = page["elements"]
        if page.get("interface"):
            row["interface"] = page["interface"]
        elif mode == "update" and on_record[page["name"].lower()].get("interface"):
            row["interface"] = ""       # the page had one and has none any more
        send.append(row)
    # CODESYS makes the first page of a project the start page, so the
    # start page is read before any page is made.
    settings = await ctx.ipc.call("visu.settings", dict(base), timeout_s=60.0)
    old_start = ((settings.data or {}).get("manager") or {}).get("start_visu") \
        if settings.status == "ok" else None
    token = None
    put_data: dict[str, Any] = {}
    if send:
        # The token is made here, so that the pages can be taken back also
        # when the answer that would name it never comes.
        token = uuid.uuid4().hex
        call = dict(base, pages=send, hold_s=HOLD_S, token=token)
        replace = sorted(n for n, m in modes.items() if m in ("replace", "remake"))
        if replace:
            call["replace"] = replace
        finish = {"token": token, "action": "take_back", "if_held": True}
        put = await journal.send("hmi.put_pages", call, 1800.0, (
            "pages %s" % ", ".join(p["name"] for p in send), "hmi.finish_pages", finish))
        if put.status != "ok":
            return await fail("The pages could not be made: %s" % _last_line(put))
        put_data = put.data or {}
        token = finish["token"] = put_data.get("token") or token
        if put_data.get("codesys_also_added"):
            journal.stays("CODESYS added %s with the first page. They stay."
                          % ", ".join(put_data["codesys_also_added"]))
    step("pages", created=put_data.get("created") or [],
         replaced=sorted(n for n, m in modes.items() if m == "replace"),
         updated=sorted(n for n, m in modes.items() if m in ("update", "remake")),
         unchanged=sorted(n for n, m in modes.items() if m == "same"))

    # 6. Alarms and trend recordings, through the tools that own them.
    if made["alarms"]:
        before = alarms_before
        for n, group in enumerate(made["alarms"]["groups"]):
            call = dict(base, group=group["group"], alarms=group["alarms"])
            if n == 0:
                call["classes"] = made["alarms"]["classes"]
            was = had.get(group["group"], {})
            new = [a["id"] for a in group["alarms"] if str(a["id"]) not in was]
            changed = [str(a["id"]) for a in group["alarms"] if str(a["id"]) in was]
            undo = []
            lost: list[str] = []
            if new:
                undo.append(("new alarms of the group %s" % group["group"], "alarm.write",
                             dict(base, group=group["group"], remove=new)))
            if changed:
                # They are written again as they were read before.
                specs = [_alarm_spec(was[i]) for i in changed]
                back = [s for s in specs if s is not None]
                if back:
                    undo.append(("alarms %s of the group %s, as they were"
                                 % (", ".join(str(s["id"]) for s in back), group["group"]),
                                 "alarm.write", dict(base, group=group["group"], alarms=back)))
                lost = [i for i, s in zip(changed, specs) if s is None]
            result = await journal.send("alarm.write", call, 300.0, *undo)
            if result.status != "ok":
                return await fail("The alarms of the group %s could not be written (%s)."
                                  % (group["group"], _last_line(result)))
            if lost:
                journal.stays("The alarms %s of the group %s were there before and were "
                              "changed. Their old definition could not be read back in "
                              "full, so they keep the new one."
                              % (", ".join(lost), group["group"]))
        made_classes = [c["name"] for c in made["alarms"]["classes"]
                        if c["name"] not in had_classes]
        if made_classes or before.status != "ok" or not had:
            journal.stays("The alarm configuration, the group and the alarm classes %s stay: "
                          "they are empty without their alarms."
                          % ", ".join(c["name"] for c in made["alarms"]["classes"]))
        # What the alarm manager holds now, against what was written.
        after = await ctx.ipc.call("alarm.read", dict(base), timeout_s=60.0)
        if after.status != "ok":
            return await fail("The alarms could not be read back (%s)." % _last_line(after))
        now_groups = {g.get("name"): g.get("alarms") or []
                      for g in (after.data or {}).get("groups") or []}
        alarm_diffs: list[str] = []
        for group in made["alarms"]["groups"]:
            alarm_diffs.extend(alarm_differences(group["group"], group["alarms"],
                                                 now_groups.get(group["group"], [])))
        if alarm_diffs:
            return await fail("CODESYS holds alarms that differ from the plan.",
                              kind="ReadBackDiffers", differences=alarm_diffs[:40])
        step("alarms", groups=[g["group"] for g in made["alarms"]["groups"]],
             count=sum(len(g["alarms"]) for g in made["alarms"]["groups"]), read_back="equal")
    if made["trends"]:
        before = await ctx.ipc.call("trend.read", dict(base), timeout_s=60.0)
        recorded: dict[str, set[str]] = {}
        if before.status == "ok":
            for row in (before.data or {}).get("trends") or []:
                recorded[row.get("name")] = {str(v.get("variable")) for v in
                                             row.get("variables") or []}
        for row in made["trends"]:
            call = dict(base, trend=row["trend"], variables=row["variables"])
            if row["trend"] not in recorded:
                call["task"] = task
            new = [v["variable"] for v in row["variables"]
                   if v["variable"] not in recorded.get(row["trend"], set())]
            undo = [("new variables of the trend %s" % row["trend"], "trend.write",
                     dict(base, trend=row["trend"], remove=new))] \
                if new and row["trend"] in recorded else []
            result = await journal.send("trend.write", call, 300.0, *undo)
            if result.status != "ok":
                return await fail("The trend recording %s could not be written (%s)."
                                  % (row["trend"], _last_line(result)))
            if row["trend"] not in recorded:
                journal.stays("The trend recording %s stays. Delete it in CODESYS if it is "
                              "not wanted." % row["trend"])
        step("trends", recordings=[row["trend"] for row in made["trends"]])

    # 7. The start page.
    now = await ctx.ipc.call("visu.settings", dict(base), timeout_s=60.0)
    now_start = ((now.data or {}).get("manager") or {}).get("start_visu") \
        if now.status == "ok" else None
    start_was = None
    if now_start != made["start"]:
        if old_start and str(old_start).lower() != str(made["start"]).lower():
            start_was = old_start
        if old_start:
            # Runs after the pages are back, so the old start page is there again.
            journal.rows.insert(0, ("start page %s" % old_start, "visu.set_settings",
                                    dict(base, start_visu=old_start)))
        result = await ctx.ipc.call("visu.set_settings", dict(base, start_visu=made["start"]),
                                    timeout_s=60.0)
        if result.status != "ok":
            if old_start:
                del journal.rows[0]
            return await fail("The start page could not be set to %s (%s)."
                              % (made["start"], _last_line(result)))
    step("settings", start=made["start"])

    # 8. Compile, and lead every message back to its widget.
    built = await ctx.ipc.call("build.build", dict(base), timeout_s=1200.0)
    if built.status != "ok":
        return await fail("The project could not be compiled: %s" % _last_line(built))
    data = built.data or {}
    found_index = hmi_plan.index(made)
    messages = []
    for message in data.get("messages") or []:
        if message.get("severity") not in ("error", "warning"):
            continue
        row = {k: message[k] for k in ("severity", "text", "object", "position")
               if message.get(k)}
        where = hmi_plan.where_from(made, message, found_index)
        if where:
            row["from"] = where
        messages.append(row)
    if data.get("errors") or data.get("diagnostics") == "unavailable" \
            or data.get("severity_confirmed") is False:
        if data.get("errors"):
            return await fail("The project does not compile with the new pages: %d errors."
                              % data["errors"], kind="CompileFailed",
                              messages=[m for m in messages if m["severity"] == "error"])
        return await fail("The compiler messages could not be read, so the build is not "
                          "known to be clean.", kind="CompileUnknown")
    step("compile", errors=0, warnings=data.get("warnings", 0))

    # 9. What was built against what was planned.
    read = {row["name"]: row for row in put_data.get("pages") or []}
    differences: list[dict[str, Any]] = []
    compared = 0
    for page in order:
        if modes[page["name"]] == "same":
            continue
        row = read.get(page["name"])
        if row is None:
            differences.append({"page": page["name"], "differences": ["The page was not "
                                                                     "read back."]})
            continue
        if modes[page["name"]] == "update":
            # The widgets that were left as they are on the page are not
            # compared, and what was drawn by hand is not in the plan.
            wanted = rebuild.expected(page, decisions[page["name"]])
            names = {el["name"] for el in wanted}
            found = hmi_plan.compare(wanted, [r for r in row.get("elements") or []
                                              if r.get("name") in names])
        else:
            wanted = page["elements"]
            found = hmi_plan.compare(wanted, row.get("elements") or [])
        compared += len(wanted)
        state = row.get("page") or {}
        for key, want in (("width", page["width"]), ("height", page["height"]),
                          ("usage", "dialog" if page["usage"] == "dialog" else "visualization"),
                          ("background", str(page["background"]).upper())):
            got = state.get(key)
            if key == "background":
                got = str(got).upper()
            if got != want:
                found.append("The page's %s is %r and the plan says %r." % (key, got, want))
        if page.get("interface") and "interface" in state \
                and not rebuild.same_interface(state["interface"], page["interface"]):
            found.append("The page's interface is %r and the plan says %r."
                         % (state["interface"], page["interface"]))
        if found:
            differences.append({"page": page["name"], "differences": found[:40],
                                "count": len(found)})
    if differences:
        return await fail("CODESYS holds pages that differ from the plan.",
                          kind="ReadBackDiffers", differences=differences)
    step("read_back", elements=compared)

    done_data: dict[str, Any] = {}
    if token is not None:
        box["finishing"] = token
        done = await ctx.ipc.call("hmi.finish_pages", {"token": token, "action": "keep"},
                                  timeout_s=300.0)
        box["finishing"] = None
        if done.status != "ok":
            return await fail("The build could not be finished: %s" % _last_line(done))
        done_data = done.data or {}
        if done_data.get("changed_by_person"):
            warnings.append("%s was changed by hand in the CODESYS window while the build ran. "
                            "The change stays and was not compared with the plan."
                            % ", ".join(done_data["changed_by_person"]))
    journal.rows = []
    box["kept"] = True
    out: dict[str, Any] = {
        "built": True, "panel": made["panel"]["name"], "start": made["start"],
        "pages": [dict({"name": p["name"], "usage": p["usage"], "elements": len(p["elements"]),
                        "change": {"create": "made", "replace": "replaced whole",
                                   "remake": "made again", "update": "updated",
                                   "same": "none"}[modes[p["name"]]]},
                       **({"faceplate": p["of"], "instance": p["instance"]}
                          if p.get("instance") else {}))
                  for p in order],
        "replaced": sorted(n for n, m in modes.items() if m == "replace"),
        "compile": {"errors": 0, "warnings": data.get("warnings", 0)},
        "read_back": "equal", "warnings": warnings, "notes": list(made["notes"]),
        "steps": steps}
    # What was found on the pages of the builds before, and what was done.
    reports = []
    for page in order:
        decision = decisions.get(page["name"])
        if decision is None:
            continue
        report = dict({"page": page["name"]}, **rebuild.summary(decision))
        reports.append(report)
    if reports:
        out["rebuild"] = {"on_conflict": on_conflict, "pages": reports}
        if any(r.get("now_under") for r in reports):
            out["notes"].append(
                "A widget that is made again lies on top of what was on the page before, and "
                "a script cannot change the order. The elements in `now_under` are hidden "
                "by it, or partly: bring them to the front in CODESYS.")
        if any(r.get("hand_added") for r in reports):
            out["notes"].append("The elements in `hand_added` were not made by a build. They "
                                "are on the pages as they were.")
        if any(r.get("not_rebuilt") for r in reports):
            out["notes"].append(
                "The widgets in `not_rebuilt` hold elements that were changed by hand, so "
                "they are on the page as they were, also where the description changed. "
                "`on_conflict: \"overwrite\"` makes them again.")
    if start_was:
        out["start_was"] = start_was
        out["notes"].append("The start page of the project was %s and is now %s. To have the "
                            "old one back: codesys.visu.set_settings with start_visu."
                            % (start_was, made["start"]))
    if helper_replaced:
        out["helper_replaced"] = helper_name
        out["notes"].append(helper_replaced)
    for group, ids in sorted(foreign.items()):
        out.setdefault("alarms_replaced", []).append({"group": group, "ids": ids})
        out["notes"].append("The alarms %s of the group %s were in the project and no build "
                            "made them. They were defined again." % (", ".join(ids), group))
    gone_alarms = []
    planned_ids = {g["group"]: {str(a["id"]) for a in g["alarms"]}
                   for g in (made["alarms"] or {}).get("groups") or []}
    for group, ids in sorted(held_alarms.items()):
        rest = sorted(i for i in ids if i not in planned_ids.get(group, set())
                      and (not made["alarms"] or i in had.get(group, {})))
        if rest:
            gone_alarms.append({"group": group, "ids": rest})
    if gone_alarms:
        out["alarms_not_described"] = gone_alarms
        out["notes"].append("An earlier build made alarms the description does not have any "
                            "more (`alarms_not_described`). Nothing was deleted: remove in "
                            "CODESYS what is not wanted.")
    same_name = sorted(elsewhere[p["name"].lower()]["path"] for p in order
                       if p["name"].lower() in elsewhere)
    if same_name:
        out["notes"].append("Pages of the same names lie in another application and were "
                            "not touched: %s. This build is for %s."
                            % (", ".join(same_name), home))
    remade_blind = []
    for page in order:
        mode = modes[page["name"]]
        if mode == "update":
            specs = decisions[page["name"]]["add"]
        elif mode in ("remake", "replace"):
            specs = page["elements"]
        else:
            continue
        remade_blind.extend(el["name"] for el in specs if isinstance(el, dict) and (
            el.get("type") in _BLIND_TYPES or el.get("actions")))
    if remade_blind:
        out["remade_without_comparing"] = sorted(remade_blind)
        out["notes"].append(
            "The elements in `remade_without_comparing` were made again on a page that was "
            "there before. CODESYS does not give a script %s, so a change made there by "
            "hand could not be seen and is gone." % ", ".join(hmi_plan.NOT_COMPARED[:2]))
    described = {p["name"].lower() for p in order}
    left = sorted(n for n in (part.get("pages") or {})
                  if n.lower() not in described and n.lower() in there)
    if left:
        out["not_described"] = left
        out["notes"].append("An earlier build made %s, and the description does not have "
                            "%s any more. Nothing was deleted: delete in CODESYS what is "
                            "not wanted." % (", ".join(left),
                                             "it" if len(left) == 1 else "them"))
    # The record of this build, beside the project.
    if sidecar:
        by_name = {p.get("name"): p for p in description["pages"]}
        described_now = {p["name"].lower() for p in order}
        pages_now = {n: entry for n, entry in (part.get("pages") or {}).items()
                     if n.lower() in there and n.lower() not in described_now}
        for page in order:
            if modes[page["name"]] == "same":
                pages_now[page["name"]] = on_record[page["name"].lower()]
        section_now: dict[str, Any] = {"home_guid": home_guid}
        if part.get("helper") and not made["helper"]:
            section_now["helper"] = part["helper"]
        alarms_now = {g: dict(ids) for g, ids in held_alarms.items()}
        for group in (made["alarms"] or {}).get("groups") or []:
            alarms_now.setdefault(group["group"], {}).update(
                {str(a["id"]): rebuild.alarm_hash(a) for a in group["alarms"]})
        if alarms_now:
            section_now["alarms"] = alarms_now
        for page in order:
            name = page["name"]
            if modes[name] == "same":
                continue
            carried = decisions[name]["carried"] if modes[name] == "update" else None
            pages_now[name] = rebuild.page_record(
                page, read[name].get("elements") or [], carried,
                by_name.get(page.get("of") or name))
        try:
            section_now.update({
                "screen": {k: v for k, v in description.items()
                           if k not in ("pages", "variables")},
                "pages": pages_now})
            rebuild.save(sidecar, rebuild.with_section(record, home, section_now, {
                "format": rebuild.FORMAT, "written_by": "codesys.hmi.build",
                "about": "Which elements, which helper program and which alarms "
                         "codesys.hmi.build made, with a hash of each. The next build reads "
                         "it to tell its own work from what was made by hand. Keep it "
                         "beside the project."}))
            out["record"] = sidecar
        except OSError as exc:
            out["notes"].append(
                "The record of this build could not be written to %s (%s). The pages are "
                "built. Without the record the next build takes them for yours and stops: "
                "it then needs `on_conflict: \"overwrite\"`." % (sidecar, exc))
    else:
        out["notes"].append(
            "The project has no file yet, so no record of this build was written beside it. "
            "Without the record the next build takes these pages for yours and stops: it "
            "then needs `on_conflict: \"overwrite\"`. Save the project before you build.")
    if messages:
        out["compiler_messages"] = messages
    if any("usermanagement" in m["text"].lower().replace(" ", "") for m in messages):
        out["notes"] = out["notes"] + [
            "The project has no user management for visualizations, so the log in, log out "
            "and password buttons do nothing yet. Set it up in the Visualization Manager "
            "(codesys.visu.set_settings with user_groups), then compile again."]
    if done_data.get("left_in_place"):
        out["left_in_place"] = done_data["left_in_place"]
    if made["helper"]:
        out["helper"] = {"program": helper_name, "task": task}
    if kept_names:
        # The pages of the build before are gone, and with them the readers
        # of its variables. They are taken out, and the project is compiled
        # once more, because a page this build does not know may read them.
        tidy = await ctx.ipc.call("pou.set_text", dict(
            base, target=helper_name, declaration=made["helper"]["declaration"],
            implementation=made["helper"]["implementation"]), timeout_s=120.0)
        again = await ctx.ipc.call("build.build", dict(base), timeout_s=1200.0) \
            if tidy.status == "ok" else tidy
        after = again.data or {}
        clean = again.status == "ok" and not after.get("errors") \
            and after.get("diagnostics") != "unavailable" \
            and after.get("severity_confirmed") is not False
        if clean:
            step("helper_tidy", removed=len(kept_names))
        else:
            back = await ctx.ipc.call("pou.set_text", dict(
                base, target=helper_name, declaration=held_declaration,
                implementation=made["helper"]["implementation"]), timeout_s=120.0)
            why = [m.get("text") for m in after.get("messages") or []
                   if m.get("severity") == "error"][:3]
            out["notes"] = out["notes"] + [
                "The helper program %s keeps %d variables of the build before (%s), because "
                "the project does not compile without them%s. A page this build did not make "
                "may still read them. Delete that page, then build again."
                % (helper_name, len(kept_names), ", ".join(kept_names[:8]),
                   ": " + " ".join(str(w) for w in why) if why else "")]
            step("helper_tidy", removed=0, kept=len(kept_names))
            if back.status != "ok":
                return _bad("The pages are built, and the helper program %s could not be "
                            "written back with the variables an older page reads (%s). The "
                            "project does not compile until that page is deleted or the "
                            "variables are declared again: %s."
                            % (helper_name, _last_line(back), ", ".join(kept_names)),
                            kind="HelperNotTidy", steps=steps)

    # The helper program as it stands now, in the record: the next build
    # tells by its hash whether somebody changed it by hand.
    if made["helper"] and out.get("record"):
        final = await ctx.ipc.call("pou.get_text", dict(base, target=helper_name),
                                   timeout_s=60.0)
        saved, _why = rebuild.load(sidecar)
        if final.status == "ok" and saved is not None:
            mine = dict(rebuild.section(saved, home))
            mine["helper"] = {
                "name": helper_name,
                "hash": rebuild.text_hash((final.data or {}).get("declaration") or "",
                                          (final.data or {}).get("implementation") or "")}
            try:
                rebuild.save(sidecar, rebuild.with_section(saved, home, mine, {}))
            except OSError:
                pass

    # 10. A picture of every page, drawn by CODESYS.
    await box["hold"].leave()
    folder = args.get("render_dir")
    if folder:
        renders = []
        # By path: another application may have a page of the same name.
        listed = await ctx.ipc.call("hmi.pages_there", dict(base), timeout_s=60.0)
        where_now = {str(v.get("name")).lower(): v.get("path")
                     for v in (listed.data or {}).get("pages") or []} \
            if listed.status == "ok" else {}
        for page in order:
            path = os.path.join(os.path.abspath(folder), page["name"] + ".png")
            shot = await ctx.ipc.call("visu.screenshot", dict(
                base, visu=where_now.get(page["name"].lower()) or page["name"], path=path),
                timeout_s=180.0)
            if shot.status == "ok":
                renders.append({"page": page["name"], "path": (shot.data or {}).get("written"),
                                "drawn_by": (shot.data or {}).get("drawn_by")})
            else:
                renders.append({"page": page["name"], "path": None,
                                "problem": _last_line(shot)})
        out["renders"] = renders
        out["render_note"] = "CODESYS draws the design, not live values."
    out["next"] = ("Save the project (codesys.project.save): the record beside it tells "
                   "what the saved project holds. To see it run: online.login in simulation "
                   "and online.start.")
    return _ok(out)


_SCREEN = {"type": "object",
           "description": "The screen description: panel, palette, machine, pages with "
                          "widgets, alarms. codesys.hmi.template gives one to start from."}

REGISTRY.register(ToolSpec(
    name="codesys.hmi.build",
    description=(
        "Build the pages of an HMI from a screen description, and verify the result. "
        "Steps: validate the description (every problem at once, with its place); run the "
        "ISA-101 design check (errors stop, warnings are listed); look every variable up "
        "in the project with its type and whether it can be written; write the pictures, "
        "the helper program and its task call; make the dialogs and the pages beside the "
        "ones that are there; write alarms and trend recordings; set the start page; "
        "compile and lead each compiler message back to its widget; read every built "
        "element back and compare it with the plan: place, size, text, font, colours, "
        "variables, alignment and the kind of each action. The alarms are read back too. "
        "A difference is a failure. Three things cannot be read back and are not "
        "compared: what an input action does, the settings of a trend, an alarm table "
        "and an alarm banner, and the access of user groups. A failed "
        "step takes the build back: the pages that were there before stand again, and the "
        "result says what could not be undone. Every element is named <widget id>__<part>. "
        "Building again keeps what was drawn by hand: a record beside the project "
        "(<project>.hmi.json) holds a hash of every built element, only the widgets whose "
        "description changed are made again, and an element that was added or changed by "
        "hand is reported. `on_conflict` says what happens to a widget with an element "
        "changed by hand: fail (default) stops before anything is changed, keep leaves "
        "the widget as it is, overwrite makes it again. A page that no build recorded is "
        "the user's: it is replaced only with overwrite. The same holds for a program "
        "with the name of the helper program that no build made or that was changed by "
        "hand, and for an alarm of the group HMI with an id of the description that no "
        "build wrote: the build stops, and overwrite replaces them and says so. "
        "Nothing is deleted by its name. "
        "A dialog page with `faceplate: {type}` is one faceplate for every instance of "
        "that function block: what opens it gives `instance`. "
        "`dry_run` returns the plan and changes nothing. `render_dir` gets a PNG of every "
        "page, drawn by CODESYS. Needs CODESYS V3.5 SP22 and a project that is logged out."),
    input_schema={
        "type": "object",
        "properties": {
            "screen": _SCREEN,
            "dry_run": {"type": "boolean", "description": "Plan and check only. Nothing is "
                                                          "sent to CODESYS."},
            "elements": {"type": "boolean", "description": "With dry_run: include every "
                                                           "planned element."},
            "task": {"type": "string", "description": "The task that calls the helper "
                                                      "program and records trends. Needed "
                                                      "when the application has several."},
            "helper": {"type": "string", "description": "Name of the helper program. "
                                                        "Default PRG_HMI. Each application "
                                                        "needs a name of its own."},
            "render_dir": {"type": "string", "description": "Folder for a PNG of every "
                                                            "page."},
            "on_conflict": {"enum": list(rebuild.MODES),
                            "description": "What happens when an element of an earlier "
                                           "build was changed by hand, or a page is there "
                                           "that no build recorded. fail (default): stop "
                                           "and list them. keep: leave those widgets as "
                                           "they are. overwrite: make them again."},
            "application": {"type": "string"},
            "project_path": {"type": "string", "description": "Already-open project to target."},
        },
        "required": ["screen"],
        "additionalProperties": False,
    },
    handler=_build,
))


# ---------------------------------------------------------------------------
# codesys.hmi.adopt
# ---------------------------------------------------------------------------

async def _adopt(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    name = args.get("visu")
    if not name or not isinstance(name, str):
        return _bad("Give `visu`, the name of the visualization to read. codesys.visu.list "
                    "names them.")
    base = _base(args)
    info = await ctx.ipc.call("visu.info", {}, timeout_s=60.0)
    if info.status != "ok":
        return _bad(NEEDS_SP22 % ("codesys.hmi.adopt", "(%s)" % _last_line(info)),
                    kind="NotAvailable")
    got = await ctx.ipc.call("visu.elements", dict(base, visu=name, detail=True),
                             timeout_s=120.0)
    if got.status != "ok":
        return _bad("The visualization %s could not be read (%s). codesys.visu.list names "
                    "the visualizations." % (name, _last_line(got)), kind="NotAvailable")
    state = await ctx.ipc.call("visu.page", dict(base, visu=name), timeout_s=60.0)
    notes = []
    if state.status != "ok":
        notes.append("The page settings could not be read (%s), so the size is taken from "
                     "the elements." % _last_line(state))
    short = str((got.data or {}).get("visu") or name).split("/")[-1].split(".")[-1]
    out = hmi_adopt.adopt(short if screen_model.is_valid_name(short) else name,
                          (got.data or {}).get("elements") or [],
                          state.data if state.status == "ok" else None,
                          args.get("title"), int(args.get("level") or 3))
    out["notes"] = notes + out["notes"]
    out["visu"] = (got.data or {}).get("visu")
    out["elements"] = len(out["screen"]["pages"][0]["elements"])
    found = screen_model.problems(out["screen"])
    if found:
        out["problems"] = found
        out["note"] = ("The page was read, and the description does not fit as it is: see "
                       "`problems`. Nothing was changed.")
    else:
        result = check.check_screen(out["screen"])
        out["check"] = {"errors": _findings(result, "error"),
                        "warnings": _findings(result, "warning")}
        out["note"] = (
            "Nothing was changed. The description holds every element at its place, as "
            "plain `elements`. `not_represented` names what CODESYS does not let a script "
            "read: add it by hand before you build, or the built page does less than this "
            "one. `suggestions` are widgets some elements could become. To build it back "
            "over the page it came from, codesys.hmi.build needs `on_conflict: "
            "\"overwrite\"`: the page is yours, not a build's.")
    return _ok(out)


REGISTRY.register(ToolSpec(
    name="codesys.hmi.adopt",
    description=(
        "Read a visualization that was drawn by hand into a screen description, as far as "
        "its elements allow. Every element comes back at its place with its type, text, "
        "bindings, colours and font, as the plain `elements` of one page. "
        "codesys.hmi.build can build it back after a waiver for N4 and with "
        "`on_conflict: \"overwrite\"`: `check`, `notes` and `note` say what stands in "
        "the way. `not_represented` says, element by element, what "
        "could not be read: what an input action does (CODESYS shows a script only that "
        "there is one), and the configuration of alarm tables, trends and frames. "
        "`suggestions` name elements that have the form of a widget. Changes nothing. "
        "Needs CODESYS V3.5 SP22."),
    input_schema={
        "type": "object",
        "properties": {
            "visu": {"type": "string", "description": "The visualization to read."},
            "title": {"type": "string", "description": "Title of the page. Default: its "
                                                       "name."},
            "level": {"type": "integer", "minimum": 1, "maximum": 4,
                      "description": "ISA-101 display level of the page. Default 3."},
            "application": {"type": "string"},
            "project_path": {"type": "string", "description": "Already-open project to target."},
        },
        "required": ["visu"],
        "additionalProperties": False,
    },
    handler=_adopt,
))


# ---------------------------------------------------------------------------
# codesys.hmi.template
# ---------------------------------------------------------------------------

async def _template(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    if args.get("list") or not args.get("template"):
        return _ok({"templates": templates.catalogue(),
                    "examples": [{"name": "process", "about": "A process diagram of a tank "
                                  "with two pumps, and one faceplate that serves both. "
                                  "Comes with its function block and program."}],
                    "panels": tokens.panel_names(),
                    "note": "Pass `template` (a name, a list of names or \"all\") and "
                            "`panel`. The answer is a screen description for "
                            "codesys.hmi.build. Without `model` it shows the demo plant."})
    try:
        tokens.panel(args.get("panel") or screen_model.DEFAULT_PANEL)
    except ValueError as exc:
        return _bad(str(exc))
    if args.get("palette") is not None:
        try:
            tokens.palette(args["palette"])
        except tokens.PaletteError as exc:
            return _bad(str(exc), problems=exc.problems, fix=exc.fix)
    model = args.get("model")
    if model is not None and not isinstance(model, dict):
        return _bad("`model` is an object: machine, analogs, setpoints, equipment, "
                    "diagnostics, alarms. codesys.hmi.scaffold makes one from the project.")
    if args.get("template") == "process":
        # A worked example, not one of the ten templates: it brings its own
        # function block and program.
        example = examples.station(args.get("panel"), args.get("program") or examples.PROGRAM)
        description = example["description"]
        if args.get("palette") is not None:
            description["palette"] = args["palette"]
        try:
            hmi_plan.make(description)
        except hmi_plan.PlanError as exc:
            return _bad("The example has no room on the panel %s. It fits from 800x480 and "
                        "480x800 up." % description["panel"], problems=exc.problems)
        result = check.check_screen(description)
        return _ok({"screen": description, "code": example["code"],
                    "left_out": example["left_out"],
                    "check": {"errors": _findings(result, "error"),
                              "warnings": _findings(result, "warning")},
                    "note": example["note"]})
    program = args.get("program") or templates.DEMO_PROGRAM
    try:
        got = templates.describe(args["template"], args.get("panel"),
                                 model if model is not None else templates.demo(program),
                                 args.get("palette"))
    except (ValueError, KeyError, TypeError) as exc:
        return _bad("The template could not be made: %s" % (exc.args[0] if exc.args else exc))
    description = got["description"]
    found = screen_model.problems(description)
    if found:
        return _bad("The model does not give a description that fits.", problems=found)
    result = check.check_screen(description)
    out: dict[str, Any] = {
        "screen": description, "left_out": got["left_out"],
        "check": {"errors": _findings(result, "error"), "warnings": _findings(result, "warning")},
        "note": "A template is a function of the panel: a block that has no room on this "
                "panel is in `left_out` and not on the page. Change the description as "
                "needed and pass it to codesys.hmi.build."}
    if model is None:
        out["demo_program"] = templates.demo_program(program)
        out["note"] += (" The variables are those of the demo program in `demo_program`: "
                        "create it with codesys.pou.create and call it from a task to "
                        "build the demo.")
    return _ok(out)


REGISTRY.register(ToolSpec(
    name="codesys.hmi.template",
    description=(
        "A page template as a screen description for a panel. Ten templates: overview, "
        "unit, detail, alarms, alarm_history, trends, parameters, service, diagnostics, "
        "user. Each is a function of the panel, so it fits a 480x272 panel, a 1920x1200 "
        "one and both turned on their side; what has no room is named in `left_out`. "
        "`template: \"all\"` gives the ten as one HMI with its navigation. "
        "`template: \"process\"` is a worked example of a process diagram and a "
        "faceplate by type, with the code it reads. Without "
        "`model` the pages show a demo plant (a tank, two pumps, two valves) and the "
        "answer carries the demo program. Changes nothing."),
    input_schema={
        "type": "object",
        "properties": {
            "template": {"description": "A template name, a list of names, or \"all\".",
                         "anyOf": [{"type": "string"},
                                   {"type": "array", "items": {"type": "string"}}]},
            "panel": {"description": "A panel name such as 800x480, or {width, height}.",
                      "anyOf": [{"type": "string"}, {"type": "object"}]},
            "palette": {"description": "isa101 (default), isa101_dark, isa101_contrast or "
                                       "a brand palette."},
            "model": {"type": "object", "description": "What the plant has. Default: the "
                                                       "demo plant."},
            "program": {"type": "string", "description": "Name of the demo program. "
                                                         "Default PLC_PRG."},
            "list": {"type": "boolean", "description": "List the templates and panels."},
        },
        "additionalProperties": False,
    },
    handler=_template,
))


# ---------------------------------------------------------------------------
# codesys.hmi.scaffold
# ---------------------------------------------------------------------------

_MAX_OBJECTS = 40
_POU_TYPES = ("6f9dac99-8de1-4efc-8465-68ac443b7d08", "ffbfa93a-b94d-45fc-a329-229860183b1d")


def _leaves(tree: list[dict[str, Any]], out: list[str]) -> None:
    for node in tree:
        if str(node.get("type") or "").lower() in _POU_TYPES and node.get("name") not in out:
            out.append(node["name"])
        _leaves(node.get("children") or [], out)


async def _scaffold(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    base = _base(args)
    try:
        tokens.panel(args.get("panel") or screen_model.DEFAULT_PANEL)
    except ValueError as exc:
        return _bad(str(exc))
    names = args.get("objects")
    notes: list[str] = []
    if not names:
        tree = await ctx.ipc.call("project.tree", dict(base, max_depth=8), timeout_s=60.0)
        if tree.status != "ok":
            return _bad("The project could not be read (%s). Open a project, or name the "
                        "programs and variable lists with `objects`." % _last_line(tree),
                        kind="NotAvailable")
        names = []
        _leaves((tree.data or {}).get("tree") or [], names)
    helper = args.get("helper") or DEFAULT_NAME
    names = [n for n in names if n != helper]
    if len(names) > _MAX_OBJECTS:
        notes.append("The project has %d programs and variable lists. The first %d were "
                     "read: name the ones that matter with `objects`."
                     % (len(names), _MAX_OBJECTS))
        names = names[:_MAX_OBJECTS]
    table: dict[str, Any] = {}
    skipped = []
    for name in names:
        text = await ctx.ipc.call("pou.get_text", dict(base, target=name), timeout_s=30.0)
        declaration = str((text.data or {}).get("declaration") or "") if text.status == "ok" else ""
        upper = declaration.upper()
        if "VAR_GLOBAL" not in upper and "PROGRAM" not in upper.split("VAR")[0]:
            skipped.append(name)
            continue
        result = await ctx.ipc.call("pou.list_variables", dict(base, target=name),
                                    timeout_s=30.0)
        if result.status == "ok":
            table[name] = (result.data or {}).get("variables") or []
        else:
            skipped.append(name)
    if not any(table.values()):
        return _bad("No program or global variable list with variables was found%s. An HMI "
                    "shows variables: write the program first, or name the objects with "
                    "`objects`." % (" among " + ", ".join(names) if names else ""),
                    kind="NothingToShow")
    got = templates.model_from_variables(table, args.get("title"))
    wanted = args.get("templates") or "all"
    try:
        described = templates.describe(wanted, args.get("panel"), got["model"],
                                       args.get("palette"))
    except (ValueError, KeyError, TypeError) as exc:
        return _bad("The page set could not be made: %s" % (exc.args[0] if exc.args else exc))
    description = described["description"]
    found = screen_model.problems(description)
    result = check.check_screen(dict(description, variables=table)) if not found else None
    if skipped:
        notes.append("Not read, because they are not programs or global variable lists: %s."
                     % ", ".join(skipped))
    return _ok({
        "screen": description, "model": got["model"], "guesses": got["guesses"],
        "not_used": got["not_used"], "left_out": described["left_out"],
        "problems": found,
        "check": {"errors": _findings(result, "error"), "warnings": _findings(result, "warning")}
        if result else None,
        "read": sorted(table), "notes": notes,
        "note": "This is a proposal to review. Nothing was built. Every placement is a "
                "guess from a name and a type, listed in `guesses`: correct ranges, units, "
                "alarm priorities and texts, then pass `screen` to codesys.hmi.build."})


REGISTRY.register(ToolSpec(
    name="codesys.hmi.scaffold",
    description=(
        "Propose the pages of an HMI from the variables the project declares. Reads the "
        "programs and global variable lists, guesses from names and types what each "
        "variable is (a machine command, an analog value, a setpoint, a piece of "
        "equipment, an alarm, a signal) and lays the ten page templates out for the "
        "panel. Returns the description, the model and every guess with its reason, for "
        "review. Builds nothing and changes nothing."),
    input_schema={
        "type": "object",
        "properties": {
            "panel": {"description": "A panel name such as 800x480, or {width, height}.",
                      "anyOf": [{"type": "string"}, {"type": "object"}]},
            "objects": {"type": "array", "items": {"type": "string"},
                        "description": "Programs and variable lists to read. Default: all."},
            "templates": {"description": "Template names, or \"all\" (default).",
                          "anyOf": [{"type": "string"},
                                    {"type": "array", "items": {"type": "string"}}]},
            "palette": {}, "title": {"type": "string"},
            "helper": {"type": "string", "description": "Name of the helper program, which "
                                                        "is not read. Default PRG_HMI."},
            "application": {"type": "string"},
            "project_path": {"type": "string", "description": "Already-open project to target."},
        },
        "additionalProperties": False,
    },
    handler=_scaffold,
))
