# -*- coding: utf-8 -*-
"""
Programs in the graphical languages, through PLCopenXML.

  pou.write_diagram   import a ladder, function block, sequential or
                      continuous chart that the host wrote as PLCopenXML
  pou.finish_diagram  keep a held write, or take it back
  pou.read_diagram    the PLCopenXML of a graphical program
  pou.interface       the pins of function blocks and functions a chart
                      uses, from the project or from its libraries

The host builds and reads the XML (mcptoolkit_for_codesys/plcopen.py); this
side moves it in and out of the project. Every write goes through
import_diagram, which collects what CODESYS reports, checks what CODESYS
kept against what was sent, and leaves an existing program as it was when
anything is wrong. The host compares every element; until it has, the write
is held and the program it replaces is not given up (see import_diagram).
"""
import os
import re
import tempfile
import time

import _codesys_helpers as h
import _registry

SFC_ENTRY = "a6b08bd8-b696-47e3-9cbf-7408b61c9ff8"
SFC_EXIT = "a2621e18-7de3-4ea6-ae6d-89e9e0b7befd"
# A program that is replaced is set aside as <name>_mcp_old. A name in IEC
# 61131-3 cannot have two underscores in a row, and CODESYS refuses a rename
# to one ("The name ... is not valid for this object", seen on SP22). So the
# ending has one in front, and underscores at the end of the name itself are
# left out first: Lad_ is set aside as Lad_mcp_old. The rename that makes
# room, and its two underscore rule, come from MoonSigh99 (issue 8).
PARKED = "_mcp_old"
# What the person drew on a new program that is taken back is kept as this.
BY_HAND = "_by_hand"


def parked_name(name):
    """The name a program is set aside under while it is replaced."""
    return name.rstrip("_") + PARKED


# A held write is one that is in the project and waits for the host to
# compare it with what was sent. The program it replaces is still there,
# under its set-aside name. HELD: token -> what is needed to finish it or
# take it back. SETTLED: what became of writes that were taken back without
# their host. NOTES: sentences for the result of the next command.
HOLD_SECONDS = 60.0
HELD = {}
SETTLED = []
NOTES = []


def _tmp(name):
    folder = os.path.join(tempfile.gettempdir(), "mcptoolkit-for-codesys", "diagrams")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    return os.path.join(folder, "%s_%d.xml" % (name, os.getpid()))


def _child(parent, name):
    # CODESYS names do not differ by case.
    for c in parent.get_children(False):
        if h._safe_name(c).lower() == name.lower():
            return c
    return None


def _export(proj, obj, path):
    try:
        proj.export_xml([obj], path, True)
    except TypeError:
        proj.export_xml([obj], path)


def native_export(proj, obj, path):
    """The export of an object in the format of CODESYS itself, as text. It
    holds what PLCopenXML leaves out, such as a commented out network."""
    # CODESYS asks before it writes over a file, in a window nobody answers.
    _forget(path)
    if os.path.exists(path):
        raise RuntimeError("The file %s is in the way and could not be deleted." % path)
    try:
        try:
            proj.export_native([obj], path, False)
        except TypeError:
            proj.export_native([obj], path)
        return _read(path)
    finally:
        _forget(path)


def _read(path):
    import io
    with io.open(path, "r", encoding="utf-8") as f:
        return f.read()


def _write(path, text):
    import io
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text if isinstance(text, type(u"")) else text.decode("utf-8"))


def _forget(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# What a PLCopenXML file holds
# ---------------------------------------------------------------------------
_NOT_TAGS = re.compile(r"<!--.*?-->|<\?.*?\?>", re.S)
_CDATA = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.S)
_TAG = re.compile(r"<(/?)([A-Za-z_][\w.\-:]*)((?:\s+[\w.\-:]+\s*=\s*(?:\"[^\"]*\"|'[^']*'))*)\s*(/?)>")
_ATTR = re.compile(r"([\w.\-:]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")


# CODESYS drops the wires to the right rail of a ladder on export, and
# describes parallel branches a second time in an element of its own.
# Neither says anything about what was kept.
_NOT_WIRES = ("rightPowerRail", "vendorElement")


def _unescape(text):
    for mark, char in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"),
                       ("&amp;", "&")):
        text = text.replace(mark, char)
    return text


def diagram_summary(xml):
    """What the program in a PLCopenXML file holds, for comparing what was
    sent with what CODESYS kept.

      elements    how many elements of each kind the body has. A comment
                  counts when it has text.
      wires       how many connections, without those to the right rail
                  of a ladder
      steps       the names of the SFC steps
      actions     the names of the actions the program defines
      references  the names of the actions and transition objects the
                  chart itself uses: in action blocks, as step entry and
                  exit, and as transition conditions

    Only the body of the program itself is counted, not the bodies of its
    methods or actions. CODESYS exports the second output of a box in a
    function block diagram inside the box; it is counted as the output
    element and the wire it was sent as.
    """
    text = _CDATA.sub(lambda m: "x" if m.group(1).strip() else "", _NOT_TAGS.sub("", xml))
    out = {"elements": {}, "wires": 0, "steps": [], "actions": [], "references": []}
    counts = out["elements"]
    stack = []
    comment_at = None
    comment_text = False
    waiting = None
    position = 0
    for m in _TAG.finditer(text):
        between = text[position:m.start()].strip()
        position = m.end()
        if between:
            if comment_at is not None:
                comment_text = True
            if waiting == "output":
                counts["outVariable"] = counts.get("outVariable", 0) + 1
                out["wires"] += 1
            elif waiting == "reference":
                out["references"].append(_unescape(between))
        waiting = None
        name = m.group(2).split(":")[-1]
        if m.group(1):
            if name == "comment" and comment_at == len(stack):
                if comment_text:
                    counts["comment"] = counts.get("comment", 0) + 1
                comment_at = None
            while stack and stack.pop() != name:
                pass
            continue
        attrs = {}
        for a in _ATTR.finditer(m.group(3)):
            attrs[a.group(1).split(":")[-1]] = _unescape(a.group(2) if a.group(2) is not None
                                                         else a.group(3))
        single = bool(m.group(4))
        own = False
        if "body" in stack:
            above = stack[:stack.index("body")]
            own = not [n for n in above if n in ("addData", "actions", "transitions")]
        if own:
            if "localId" in attrs:
                if name == "comment":
                    if not single:
                        comment_at = len(stack) + 1
                        comment_text = False
                else:
                    counts[name] = counts.get(name, 0) + 1
            if name == "connection":
                if not [n for n in stack if n in _NOT_WIRES]:
                    out["wires"] += 1
            elif name == "step" and attrs.get("name"):
                out["steps"].append(attrs["name"])
            elif name == "reference" and attrs.get("name"):
                out["references"].append(attrs["name"])
            elif name == "attribute" and attrs.get("guid") in (SFC_ENTRY, SFC_EXIT) and not single:
                waiting = "reference"
            elif name == "expression" and stack and stack[-1] == "connectionPointOut" and not single:
                waiting = "output"
        elif name == "action" and stack and stack[-1] == "actions" and attrs.get("name") \
                and "addData" not in stack:
            out["actions"].append(attrs["name"])
        if not single:
            stack.append(name)
    return out


def diagram_losses(sent, kept):
    """What was sent and is not in what CODESYS kept. An empty list when
    nothing is missing. CODESYS may add elements of its own; that is not
    a loss."""
    out = []
    fewer = []
    for kind in sorted(sent["elements"]):
        want, have = sent["elements"][kind], kept["elements"].get(kind, 0)
        if have < want:
            fewer.append("%d of %d %s element%s" % (have, want, kind, "" if want == 1 else "s"))
    if kept["wires"] < sent["wires"]:
        fewer.append("%d of %d wires" % (kept["wires"], sent["wires"]))
    if fewer:
        out.append("CODESYS kept %s." % ", ".join(fewer))
    for key, word in (("steps", "Steps"), ("actions", "Actions")):
        have = [n.lower() for n in kept[key]]
        missing = []
        for name in sent[key]:
            if name.lower() in have:
                have.remove(name.lower())
            else:
                missing.append(name)
        if missing:
            out.append("%s not kept: %s." % (word, ", ".join(missing)))
    return out


# ---------------------------------------------------------------------------
# Import with everything CODESYS says about it
# ---------------------------------------------------------------------------
def _reporter(log):
    """An import reporter that keeps what CODESYS reports. A name that is
    already taken is skipped, never copied under another name.

    That an import reporter gets the messages which are otherwise dropped
    was shown by johannesPettersson80/codesys-mcp-toolkit (MIT licence).
    """
    base = h._g("ImportReporter")
    skip = h._g("ConflictResolve").Skip

    class Reporter(base):
        def error(self, message):
            log["errors"].append(h.safe_text(message))

        def warning(self, message):
            log["warnings"].append(h.safe_text(message))

        def resolve_conflict(self, obj):
            log["conflicts"].append(h._safe_name(obj))
            return skip

        def added(self, obj):
            log["added"].append(obj)

        def replaced(self, obj):
            log["replaced"].append(h._safe_name(obj))

        def skipped(self, name):
            log["skipped"].append(h.safe_text(name))

        @property
        def aborting(self):
            return False

    return Reporter()


def _counted(messages):
    """Each message once, with how often it came."""
    order, count = [], {}
    for text in messages:
        if text not in count:
            order.append(text)
        count[text] = count.get(text, 0) + 1
    return [t if count[t] == 1 else "%s (%d times)" % (t, count[t]) for t in order]


def _import_problems(log, failure):
    out = []
    if failure:
        out.append("CODESYS did not accept the diagram: %s" % failure)
    for text in _counted(log["errors"]):
        out.append("CODESYS reported an error: %s" % text)
    for name in _counted(log["conflicts"]):
        out.append("The name %s is used twice, or is already taken where the diagram "
                   "goes." % name)
    for name in _counted(log["skipped"]):
        if name not in log["conflicts"]:
            out.append("CODESYS skipped %s." % name)
    return out


def _free_name(parent, wanted):
    taken = [h._safe_name(c).lower() for c in parent.get_children(False)]
    name, k = wanted, 1
    while name.lower() in taken:
        k += 1
        name = "%s%d" % (wanted, k)
    return name


def _code_of(obj):
    """The Structured Text of an object, or None when it has none or it
    cannot be read."""
    try:
        text = obj.textual_implementation.text
    except Exception:
        return None
    return text if isinstance(text, type(u"")) or isinstance(text, str) else None


_POU_TYPE = re.compile(r"<pou\b[^>]*\bpouType\s*=\s*[\"']([^\"']*)[\"']")
_SENT_KINDS = {"program": "PROGRAM", "functionblock": "FUNCTION_BLOCK", "function": "FUNCTION"}
_TOOL_TYPES = {"PROGRAM": "program", "FUNCTION_BLOCK": "function_block"}


def sent_kind(xml):
    """PROGRAM, FUNCTION_BLOCK or FUNCTION as the file states it, or None."""
    m = _POU_TYPE.search(xml or "")
    return _SENT_KINDS.get(m.group(1).lower()) if m else None


def _sort_children(proj, old, sent, path):
    """What becomes of the objects under a program that is replaced.

    Returns (keep, drop): the objects to keep, and (name, code) of what
    is dropped. The step actions of the old chart go with it:
    they are its content. Everything else, such as methods, properties
    and actions no step uses, is kept and moves to the new program.
    Raises, with nothing changed, when the new chart would write over
    something the old chart did not use.
    """
    children = list(old.get_children(False))
    if not children:
        return [], []
    name = h._safe_name(old)
    try:
        _export(proj, old, path)
        used = [n.lower() for n in diagram_summary(_read(path))["references"]]
    except Exception as exc:
        raise RuntimeError(
            "%s has objects under it, and it could not be read to tell which of them "
            "belong to its chart (%s). Nothing was changed." % (name, h.safe_text(exc)[:300]))
    finally:
        _forget(path)
    defined = [n.lower() for n in sent["actions"]]
    keep, drop, clash = [], [], []
    for child in children:
        low = h._safe_name(child).lower()
        code = _code_of(child)
        if low in used and code is not None:
            drop.append((h._safe_name(child), code))
        elif low in defined:
            clash.append(h._safe_name(child))
        else:
            keep.append(child)
    if clash:
        raise RuntimeError(
            "The new chart defines %s, and %s already has %s under it that its chart does "
            "not use as Structured Text step code. Writing would replace %s. Give the "
            "action in the chart another name, or rename or delete the object first. "
            "Nothing was changed."
            % (", ".join(clash), name, "an object of that name" if len(clash) == 1
               else "objects of those names", "it" if len(clash) == 1 else "them"))
    return keep, drop


def _undo_checked(parent, name, old, old_name, parked, log, moved):
    """Take the import back out and give the old object its name again.
    Returns (clean, sentence): whether the project is as it was, and a
    sentence that says how it stands."""
    stuck = []
    for child in reversed(moved):
        try:
            child.move(old)
        except Exception:
            stuck.append(h._safe_name(child))
    left = None
    if stuck:
        left = _child(parent, name)
    else:
        for obj in reversed(log["added"]):
            try:
                obj.remove()
            except Exception:
                pass
        left = _child(parent, name)
        if left is not None:
            try:
                left.remove()
            except Exception:
                pass
            left = _child(parent, name)
    if old is None:
        if left is not None:
            return False, ("What was imported could NOT be taken out again: %s is in the "
                           "project and is not complete. Delete it." % name)
        return True, "Nothing was added to the project."
    if left is not None:
        return False, ("The old %s is in the project as %s. The new one could NOT be taken "
                       "out again%s. Delete the new %s, then rename %s to %s."
                       % (old_name, parked,
                          ", and %s moved to it and could not be moved back" % ", ".join(stuck)
                          if stuck else "", name, parked, old_name))
    try:
        old.rename(old_name)
    except Exception as exc:
        return False, ("The old %s could NOT get its name back (%s). It is in the project, "
                       "with everything under it, as %s. Rename it to %s."
                       % (old_name, h.safe_text(exc)[:200], parked, old_name))
    return True, "The old %s is in place, unchanged." % old_name


def _undo(parent, name, old, old_name, parked, log, moved):
    """As _undo_checked, the sentence only."""
    return _undo_checked(parent, name, old, old_name, parked, log, moved)[1]


def _bring_in(proj, parent, name, xml, declaration, overwrite):
    """The first half of a write: set the old program aside, import, and
    check what CODESYS reports and how much it kept. Returns what the
    second half needs. On an error everything is put back.

    After this the new program is in the project under its name and the
    old one, if there was one, under its set-aside name with everything
    still under it. Nothing of the old one has been given up."""
    old = _child(parent, name)
    if old is not None and not overwrite:
        raise RuntimeError("%s already has an object called %s. Pass overwrite: true to "
                           "replace it." % (h.tree_path(parent), h._safe_name(old)))
    sent = diagram_summary(xml)
    path = _tmp(name)
    keep, drop, old_name, old_declaration, parked = [], [], None, None, None
    # An object that already has the set-aside name was not put there by
    # this write. It is said, not hidden behind a second name.
    stray = _child(parent, parked_name(name))
    if old is not None:
        old_name = h._safe_name(old)
        keep, drop = _sort_children(proj, old, sent, path + ".old")
        if not declaration:
            try:
                old_declaration = old.textual_declaration.text
            except Exception as exc:
                raise RuntimeError(
                    "The declaration of %s could not be read (%s), so it cannot be carried "
                    "over. Pass 'declaration'. Nothing was changed."
                    % (old_name, h.safe_text(exc)[:200]))
            # A function block is not replaced by a program because 'type'
            # was left out: its declaration could not be kept then.
            was, now = h.declared_kind(old_declaration), sent_kind(xml)
            if was and now and was != now:
                raise RuntimeError(
                    "%s is a %s and the diagram that was sent is a %s. %sass 'declaration' "
                    "to change the type. Nothing was changed."
                    % (old_name, was, now,
                       "Pass type: %s to keep it, or p" % _TOOL_TYPES[was]
                       if was in _TOOL_TYPES else "P"))
        parked = _free_name(parent, parked_name(old_name))
        try:
            old.rename(parked)
        except Exception as exc:
            raise RuntimeError("%s could not be set aside to make room for the new one (%s). "
                               "Nothing was changed." % (old_name, h.safe_text(exc)[:300]))
    log = {"errors": [], "warnings": [], "conflicts": [], "skipped": [], "added": [],
           "replaced": []}
    try:
        try:
            _write(path, xml)
            failure = None
            try:
                parent.import_xml(_reporter(log), path, True)
            except Exception as exc:
                failure = h.safe_text(exc)[:500]
            problems = _import_problems(log, failure)
            new = _child(parent, name)
            if new is None and not problems:
                problems.append("CODESYS imported nothing. It does that when it finds "
                                "something in the diagram it cannot place.")
            kept, kept_xml = None, None
            if not problems:
                try:
                    _export(proj, new, path)
                    kept_xml = _read(path)
                    kept = diagram_summary(kept_xml)
                except Exception as exc:
                    problems.append("The imported program could not be read back to check "
                                    "it (%s)." % h.safe_text(exc)[:300])
                if kept is not None:
                    losses = diagram_losses(sent, kept)
                    if losses:
                        problems.append("CODESYS did not keep everything that was sent. "
                                        + " ".join(losses))
            if problems:
                for text in _counted(log["warnings"]):
                    problems.append("CODESYS warned: %s" % text)
                raise RuntimeError(" ".join(problems))
        except Exception as exc:
            state = _undo(parent, name, old, old_name, parked, log, [])
            # On one line: the last line of an error is what is shown first.
            raise RuntimeError("%s %s" % (" ".join(h.safe_text(exc).split()), state))
    finally:
        _forget(path)
    warnings = _counted(log["warnings"])
    if stray is not None:
        warnings.append(
            "%s is in the project beside %s. This write did not put it there and did not "
            "touch it. A name like that is given to a program that is set aside while it is "
            "replaced, so it may be left from a write that was never finished. Look at it, "
            "then rename or delete it." % (h._safe_name(stray), name))
    return {"proj": proj, "parent": parent, "name": name, "sent": sent, "new": new, "old": old,
            "old_name": old_name, "parked": parked, "log": log, "keep": keep, "drop": drop,
            "declaration": declaration, "old_declaration": old_declaration, "kept": kept,
            "kept_xml": kept_xml, "warnings": warnings}


def _commit(work):
    """The second half of a write: the declaration, what moves over from
    the old program, and only then the old program goes. On an error
    everything is put back."""
    parent, name, new, old = work["parent"], work["name"], work["new"], work["old"]
    old_name, old_declaration = work["old_name"], work["old_declaration"]
    declaration, keep, kept = work["declaration"], work["keep"], work["kept"]
    warnings = list(work["warnings"])
    moved = []
    out = {}
    try:
        if declaration:
            h.set_text_object_content(new.textual_declaration, declaration)
        elif old_declaration:
            made = h.get_text_object_content(new.textual_declaration)
            if h.declared_kind(old_declaration) == h.declared_kind(made):
                h.set_text_object_content(new.textual_declaration, old_declaration)
                out["declaration_kept"] = True
            else:
                out["old_declaration"] = old_declaration
                warnings.append(
                    "The old declaration was not carried over, because the old %s was "
                    "of another type. It is returned as old_declaration." % old_name)
        kept_names = [h._safe_name(c) for c in keep]
        for child in keep:
            child.move(new)
            moved.append(child)
        if old is not None:
            old.remove()
    except Exception as exc:
        state = _undo(parent, name, old, old_name, work["parked"], work["log"], moved)
        # On one line: the last line of an error is what is shown first.
        raise RuntimeError("%s %s" % (" ".join(h.safe_text(exc).split()), state))
    out.update({
        "written": h.tree_path(new), "replaced": old is not None,
        "declaration": h.get_text_object_content(new.textual_declaration),
        "checked": {"elements": kept["elements"], "wires": kept["wires"]},
    })
    if warnings:
        out["warnings"] = warnings
    if kept_names:
        out["kept"] = kept_names
    defined = [n.lower() for n in work["sent"]["actions"]]
    removed = [{"name": n, "code": code} for n, code in work["drop"] if n.lower() not in defined]
    if removed:
        out["removed_with_old_chart"] = removed
    return out


# ---------------------------------------------------------------------------
# Held writes
# ---------------------------------------------------------------------------
def _held_file():
    """Where the held writes of this CODESYS are noted, so that a watcher
    that was started again in the same CODESYS still knows of them."""
    folder = os.path.join(tempfile.gettempdir(), "mcptoolkit-for-codesys", "diagrams")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    return os.path.join(folder, "held_%d.json" % os.getpid())


def _note_held():
    """Write the held writes to disk, or remove the note when there are
    none. A note that cannot be written loses nothing: HELD has them."""
    try:
        path = _held_file()
        rows = []
        for token in HELD:
            work = HELD[token]
            rows.append({
                "token": token, "name": work["name"], "old_name": work["old_name"],
                "parked": work["parked"], "parent": h.tree_path(work["parent"]),
                "project": h.safe_text(getattr(work["proj"], "path", None) or "")})
        if rows:
            h.atomic_write(path, h.json_payload({"held": rows}))
        else:
            _forget(path)
    except Exception:
        pass


def _settled(token, text):
    SETTLED.append((token, text))
    del SETTLED[:-20]
    NOTES.append(text)


def _watch(work):
    """From here on the person may change the new program or the old one
    while the write is held (shared mode)."""
    work["watch"] = h.person.watch([work["new"], work["old"]]) if h.person else None
    work["watcher"] = h.person
    try:
        work["new_declaration"] = work["new"].textual_declaration.text
    except Exception:
        work["new_declaration"] = None


def _by_hand(work, which):
    """Whether the person changed work["new"] or work["old"] meanwhile."""
    return bool(work.get("watch")) and work["watcher"].changed(work["watch"], work[which])


def _unwatch(work):
    if work.get("watch"):
        work["watcher"].unwatch(work["watch"])


def _leave_both(work):
    """Take a write back that the person went on to edit: what they did
    stays in the project under a name of its own."""
    parent, name, old, old_name = work["parent"], work["name"], work["old"], work["old_name"]
    if old is None:
        return False, ("%s was changed by hand in the CODESYS window while it was held, so "
                       "it stays in the project. Look at it with the user." % name)
    mine = _free_name(parent, name.rstrip("_") + BY_HAND)
    try:
        work["new"].rename(mine)
        old.rename(old_name)
    except Exception as exc:
        return False, ("The new %s was changed by hand in the CODESYS window while it was "
                       "held, so nothing was deleted, and the names could not be put back "
                       "(%s). The old one is in the project as %s."
                       % (name, h.safe_text(exc)[:200], work["parked"]))
    return False, ("The old %s is in place, unchanged. The new one was changed by hand in the "
                   "CODESYS window while it was held, so it is in the project too, as %s. "
                   "Look at it with the user." % (old_name, mine))


def _take_back(work):
    """Take a held write out again. Returns (clean, sentence)."""
    try:
        if _by_hand(work, "new"):
            return _leave_both(work)
        return _undo_checked(work["parent"], work["name"], work["old"], work["old_name"],
                             work["parked"], work["log"], [])
    except Exception as exc:
        return False, ("Taking it back failed (%s). Look in the project for %s%s."
                       % (h.safe_text(exc)[:200], work["name"],
                          " and %s" % work["parked"] if work["parked"] else ""))
    finally:
        _unwatch(work)


def take_back_unfinished(why, only_expired=False):
    """Take back every held write whose host did not finish it. With
    only_expired, those that waited longer than they may."""
    now = time.time()
    changed = False
    for token in list(HELD.keys()):
        work = HELD[token]
        if only_expired and now < work["until"]:
            continue
        del HELD[token]
        changed = True
        state = _take_back(work)[1]
        _settled(token, "A write of %s was held to be compared with what was sent and was "
                        "not finished %s. It was taken back. %s"
                        % (work["name"], why, state))
    if changed:
        _note_held()


def _adopt_noted():
    """Held writes that are noted on disk and that this watcher does not
    know: it was started again while CODESYS stayed open. Where the old
    program still stands beside the new one under its set-aside name, it
    is put back. Anything else is said."""
    try:
        path = _held_file()
        if not os.path.exists(path):
            return
        rows = (h.read_json(path) or {}).get("held") or []
        _forget(path)
    except Exception:
        return
    for row in rows:
        try:
            token, name, parked = row.get("token"), row.get("name"), row.get("parked")
            if not name or token in HELD:
                continue
            proj = h.find_project_by_path(row.get("project")) if row.get("project") else None
            parent = h.find_object(proj, row.get("parent"), prefer_textual=False) \
                if proj is not None and row.get("parent") else None
            if parent is None:
                # The project is not open: what was held went with it,
                # unless it was saved. Then the next write of that name
                # names the set-aside object.
                continue
            new = _child(parent, name)
            old = _child(parent, parked) if parked else None
            if old is not None:
                state = _undo_checked(parent, name, old, row.get("old_name") or name, parked,
                                      {"added": [new] if new is not None else []}, [])[1]
                _settled(token, "A write of %s was held to be compared with what was sent "
                                "and was not finished before the watcher was started again. "
                                "It was taken back. %s" % (name, state))
            elif new is not None and not parked:
                _settled(token, "A write of %s was held to be compared with what was sent "
                                "and was not finished before the watcher was started again. "
                                "%s is in the project and was NOT compared. Read it, and "
                                "delete it if it is not what was meant." % (name, name))
        except Exception as exc:
            NOTES.append("A held write of %s could not be looked at after the watcher was "
                         "started again (%s). Look in the project for %s and %s."
                         % (row.get("name"), h.safe_text(exc)[:200], row.get("name"),
                            row.get("parked") or parked_name(row.get("name") or "")))


def before_command(op, args, gave_way=False):
    """Runs before every command. A write that is still held when another
    command comes was left by a host that is gone: commands of one host
    do not come between a held write and its finish. It is taken back, and
    the result of this command says so.

    A command that gives way (`gave_way`: it came with `_yield`) is a read
    of the review or of the page. It is not told: those callers have
    nobody to pass the sentence on to. The sentence stays for the next
    command that does not give way, which is a tool of the assistant."""
    if op in ("ping", "pou.finish_diagram"):
        return None
    if not HELD:
        _adopt_noted()
    take_back_unfinished("before the next command came (%s)" % op)
    if gave_way:
        return None
    notes = NOTES[:]
    del NOTES[:]
    return notes or None


def when_idle():
    """Runs while the watcher waits. A held write that nobody finished in
    time is taken back; the next command is told."""
    if HELD:
        take_back_unfinished("in time", only_expired=True)
    return None


def when_stopping():
    """Runs when the watcher ends. Nothing stays held."""
    take_back_unfinished("before the watcher stopped")
    notes = NOTES[:]
    del NOTES[:]
    return notes or None


def holding():
    """Runs for a command that gives way (`_yield`): a page that looks at
    the project, or a review step. While a write is held for comparison
    such a command is not run: it would take the write back, and it would
    see a project that holds both the new program and the old one. A
    write that has waited longer than it may is not waited for."""
    now = time.time()
    for token in list(HELD.keys()):
        work = HELD[token]
        if now < work["until"]:
            return ["A write of %s is held in CODESYS while it is compared with what was "
                    "sent, so this command was not run. Nothing was changed. Try again in "
                    "a few seconds." % work["name"]]
    return None


_registry.before(before_command)
_registry.idle(when_idle)
_registry.stopping(when_stopping)
_registry.holding(holding)


def import_diagram(proj, parent, name, xml, declaration=None, overwrite=False, hold=None,
                   hold_s=None, native=False):
    """The one way a graphical program gets into the project.

    1. What CODESYS reports during the import is collected. An error stops
       the write; warnings are returned.
    2. The imported program is exported again and compared with what was
       sent. Fewer elements, wires, steps or actions is an error.
    3. An existing program of that name is set aside under another name
       first and only deleted when the new one is complete. On any error
       the new one is taken out and the old one gets its name back, so it
       is the same object as before, with everything under it.
    4. Methods, properties and actions under the old program that its
       chart does not use move to the new program. The step actions of
       the old chart go with it and are returned with their code.
    5. With `hold` (a token the host makes up) the write stops after
       step 2 and returns the export, so the host can compare every
       element with what was sent. Nothing of the old program is given up
       before pou.finish_diagram says to keep the new one. A held write
       that is not finished is taken back: before the next command, after
       `hold_s` seconds, or when the watcher stops. With `native` the
       answer has the native export of the new program as well.

    Checked on CODESYS V3.5 SP22, SP20 and SP19.
    """
    work = _bring_in(proj, parent, name, xml, declaration, overwrite)
    if not hold:
        return _commit(work)
    try:
        seconds = float(hold_s) if hold_s else HOLD_SECONDS
    except (TypeError, ValueError):
        seconds = HOLD_SECONDS
    seconds = min(max(seconds, 1.0), 600.0)
    token = h.safe_text(hold)
    if token in HELD:
        state = _take_back(work)[1]
        raise RuntimeError("Another write is held under the token %s. %s" % (token, state))
    native_text = None
    if native:
        try:
            native_text = native_export(proj, work["new"], _tmp(name + ".native"))
        except Exception as exc:
            state = _take_back(work)[1]
            raise RuntimeError("The imported program could not be read back in the native "
                               "format to check it (%s). %s" % (h.safe_text(exc)[:300], state))
    work["until"] = time.time() + seconds
    _watch(work)
    HELD[token] = work
    _note_held()
    out = {"held": token, "hold_s": seconds, "xml": work["kept_xml"],
           "replaced": work["old"] is not None,
           "checked": {"elements": work["kept"]["elements"], "wires": work["kept"]["wires"]}}
    if native:
        out["native"] = native_text
    return out


@_registry.handler("pou.write_diagram")
def op_write_diagram(args):
    name = args.get("name")
    xml = args.get("xml")
    if not name or not xml:
        raise RuntimeError("pou.write_diagram: 'name' and 'xml' are required.")
    proj = h.resolve_project(args)
    if args.get("parent"):
        parent = h.find_object(proj, args["parent"], prefer_textual=False)
    else:
        parent = h.resolve_application(proj, args.get("application"))
    expect = args.get("expect_digest")
    if expect:
        # A revert from the review: written only over the object the
        # person was shown. Read here, in the same command as the write,
        # so nothing comes between the look and the write.
        from handlers import review_h      # here: review_h imports this module
        there = _child(parent, name)
        mark = None
        if there is not None:
            mark = review_h.describe(proj, h.tree_path(there), there).get("digest")
        if mark != h.safe_text(expect):
            raise _registry.Refused(
                "DiagramChanged",
                "%s %s, so it is not what was looked at. Nothing was written."
                % (name, "was changed after it was read" if there is not None
                   else "is not there any more: it was changed after it was read"))
    return import_diagram(proj, parent, name, xml, args.get("declaration"),
                          bool(args.get("overwrite")), args.get("hold"), args.get("hold_s"),
                          bool(args.get("native")))


@_registry.handler("pou.finish_diagram")
def op_finish_diagram(args):
    """Finish a held write. commit: true keeps the new program and lets
    the old one go. Otherwise the new one is taken out and the old one
    gets its name back."""
    token = args.get("token")
    if not token:
        raise RuntimeError("pou.finish_diagram: 'token' is required.")
    token = h.safe_text(token)
    work = HELD.pop(token, None)
    if work is None:
        for known, text in SETTLED:
            if known == token:
                if text in NOTES:
                    # Its own host is told here: no need to tell the next command.
                    NOTES.remove(text)
                raise RuntimeError("%s Write it again." % text)
        raise RuntimeError("No write is held under this token, so there is nothing to keep "
                           "or to take back. This call changed nothing.")
    _note_held()
    if args.get("commit"):
        if _by_hand(work, "old"):
            state = _take_back(work)[1]
            raise _registry.Refused(
                "ChangedByPerson",
                "%s was changed by hand in the CODESYS window while the new one was being "
                "compared, so the write was taken back. %s Read it again "
                "(codesys.pou.read_diagram), keep what the person did, and then write."
                % (work["name"], state))
        try:
            if _by_hand(work, "new"):
                work["warnings"].append(
                    "%s was changed by hand in the CODESYS window right after it was written. "
                    "Their change stays and was not compared with what was sent. Read the "
                    "program again." % work["name"])
                if h.get_text_object_content(work["new"].textual_declaration) \
                        != work["new_declaration"]:
                    # Their declaration is not written over.
                    work["declaration"] = work["old_declaration"] = None
                    work["warnings"].append("The declaration is the one they typed.")
            return _commit(work)
        finally:
            _unwatch(work)
    clean, state = _take_back(work)
    return {"taken_back": True, "clean": clean, "state": state, "name": work["name"]}


@_registry.handler("pou.read_diagram")
def op_read_diagram(args):
    """The PLCopenXML of a program and its declaration. For a change of one
    part, all read in this one command: `digest` adds the mark
    pou.write_diagram takes as expect_digest, `native` the native export."""
    target = args.get("target")
    if not target:
        raise RuntimeError("pou.read_diagram: 'target' is required.")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    if obj is None:
        raise RuntimeError("Object not found: %s" % target)
    path = _tmp("read")
    try:
        _export(proj, obj, path)
        xml = _read(path)
    finally:
        try:
            os.remove(path)
        except Exception:
            pass
    out = {"path": h.tree_path(obj), "name": h._safe_name(obj), "xml": xml}
    try:
        out["declaration"] = h.get_text_object_content(obj.textual_declaration)
    except Exception:
        pass
    if args.get("digest"):
        from handlers import review_h      # here: review_h imports this module
        out["digest"] = review_h.describe(proj, out["path"], obj).get("digest")
    if args.get("native"):
        out["native"] = native_export(proj, obj, _tmp("read.native"))
    return out


def _library_pins(name):
    """Inputs, outputs and in-out pins of a library element as the compiler
    knows it, or None. Libraries are known to the compiler once the
    project has been built."""
    try:
        import handlers.internal_h as internal
        lmm = internal._system_instance("LanguageModelMgr")
    except Exception:
        return None
    short = name.split(".")[-1]
    for ctx in lmm.LibraryContexts or []:
        try:
            sigs = ctx.FindSignature(short)
        except Exception:
            sigs = None
        for sig in sigs or []:
            try:
                kind = str(sig.POUType)
                if kind not in ("FunctionBlock", "Function"):
                    continue
                row = {"kind": "function_block" if kind == "FunctionBlock" else "function",
                       "library": str(ctx.LibraryPath or "")}
                for key, attr in (("inputs", "Inputs"), ("outputs", "Outputs"),
                                  ("in_outs", "InOuts")):
                    names = []
                    for v in getattr(sig, attr, None) or []:
                        try:
                            if v.HasAttribute("hide"):
                                continue
                        except Exception:
                            pass
                        names.append(str(v.OrgName or v.Name))
                    row[key] = names
                return row
            except Exception:
                continue
    return None


_EXTENDS = re.compile(r"\bEXTENDS\s+([A-Za-z_][\w.]*)", re.I)
_FIRST_VAR = re.compile(r"\bVAR(?:_[A-Z_]+)?\b", re.I)


def base_of(text):
    """The name of the function block a declaration extends, or None."""
    head = _FIRST_VAR.split(h.blank_comments_and_strings(text or ""), 1)[0]
    m = _EXTENDS.search(head)
    return m.group(1) if m else None


def _declared(objects, name):
    """(declaration, object) of the function block or function of that
    name in the project, or None."""
    short = name.split(".")[-1]
    for obj in objects:
        try:
            if h._safe_name(obj).lower() != short.lower():
                continue
            text = obj.textual_declaration.text
        except Exception:
            continue
        if h.declared_kind(text) in ("FUNCTION_BLOCK", "FUNCTION"):
            return text, obj
    return None


@_registry.handler("pou.interface")
def op_interface(args):
    """The pins of the types a chart puts in boxes. A type of the project
    is returned with its declaration, which the host reads the pins from;
    a library type with its pins. A function block that extends another
    has the declarations of what it extends in 'bases', the first base
    first: a box shows the inherited pins in front of its own. When a
    base is not a function block of the project, 'base_not_found' names
    it and the host does not check the pins. A type that is found
    nowhere is listed in 'unknown'. Nothing is changed."""
    names = args.get("types") or []
    proj = h.resolve_project(args)
    found, unknown = {}, []
    objects = None
    for name in names:
        short = name.split(".")[-1]
        row = None
        if objects is None:
            objects = list(proj.get_children(True))
        got = _declared(objects, name)
        if got is not None:
            row = {"declaration": got[0], "path": h.tree_path(got[1])}
            bases, seen, base = [], [short.lower()], base_of(got[0])
            while base:
                low = base.split(".")[-1].lower()
                above = None if low in seen else _declared(objects, base)
                if above is None:
                    row["base_not_found"] = base
                    break
                seen.append(low)
                bases.insert(0, {"name": h._safe_name(above[1]), "declaration": above[0]})
                base = base_of(above[0])
            if bases:
                row["bases"] = bases
        if row is None:
            row = _library_pins(name)
        if row is None:
            unknown.append(name)
        else:
            found[name] = row
    return {"types": found, "unknown": unknown}
