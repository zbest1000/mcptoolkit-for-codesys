"""Pages of an HMI, written whole and held until the host has compared them.

`hmi.put_pages` makes every page of a build in one command. A page that is
already there is set aside under another name first, the new one is made
beside it, and the elements of the new one are read back. Any failure on
the way undoes what the command did: the pages that were there before
stand again under their own names.

A page of an earlier build is not made again. It is copied, and on the
copy only the elements the host names are taken out and put in: what
somebody drew on the page by hand is on the copy as CODESYS itself copied
it. A page that is there and that the host did not say it may replace is
never touched: the command stops.

The pages are then held. The host compiles, compares what was read with
its plan and answers with `hmi.finish_pages`: `keep` deletes what was set
aside, `take_back` removes the new pages and puts the old ones back. A
hold that nobody finishes in time is taken back, and so is one that is
still open when the watcher stops. This is the way scripts/handlers/
graph_h.py holds a diagram, for more than one object and across several
commands.
"""
import os
import tempfile
import time

import _codesys_helpers as h
import _registry
from handlers import visu_h

PARKED = "_hmi_before"
# What the person drew on a new page that is taken back is kept as this.
BY_HAND = "_by_hand"
HOLD_S = 600.0
MAX_HOLD_S = 3600.0
HELD = {}
# How the last holds ended: (token, "keep" or "take_back"). A host whose
# answer got lost asks with if_held.
DONE = []
NOTES = []
_count = [0]


def _scope(parent):
    """The application `parent` is or lies in. A page is looked for in it
    and not in the whole project: two applications of one project may
    each have a page of the same name."""
    at = parent
    for _n in range(32):
        try:
            if getattr(at, "is_application", False):
                return at
        except Exception:
            pass
        up = getattr(at, "parent", None)
        if up is None or not hasattr(up, "get_children") or hasattr(up, "active_application"):
            break
        at = up
    return parent


def _visus_under(home):
    out = []
    for obj in home.get_children(True):
        if visu_h._is_visu(obj):
            out.append(obj)
    return out


def _visu_named(proj, name, home=None):
    """The visualization of that name, capitals and small letters alike,
    as CODESYS tells names apart. Under `home` when given, else in the
    whole project."""
    visus = _visus_under(home) if home is not None else visu_h._all_visus(proj)
    want = str(name).lower()
    for visu in visus:
        if h._safe_name(visu).lower() == want:
            return visu
    return None


@_registry.handler("hmi.pages_there")
def op_pages_there(args):
    """The visualizations of the application a build writes to, and those
    of the same project that lie elsewhere. Changes nothing."""
    visu_h._driver()
    proj = h.resolve_project(args)
    if args.get("parent"):
        parent = h.find_object(proj, args["parent"], prefer_textual=False)
    else:
        parent = h.resolve_application(proj, args.get("application"))
    home = _scope(parent)
    mine = _visus_under(home)
    guids = set(str(getattr(v, "guid", "")) for v in mine)
    elsewhere = [v for v in visu_h._all_visus(proj) if str(getattr(v, "guid", "")) not in guids]
    return {"home": h.tree_path(home), "home_guid": str(getattr(home, "guid", "")),
            "pages": [{"name": h._safe_name(v), "path": h.tree_path(v)} for v in mine],
            "elsewhere": [{"name": h._safe_name(v), "path": h.tree_path(v)}
                          for v in elsewhere]}


def _rename(obj, name):
    try:
        obj.rename(name)
    except Exception as exc:
        text = h.safe_text(exc)
        if "logged" in text.lower():
            raise RuntimeError("CODESYS does not rename a visualization while it is logged "
                               "in to the controller or the simulation. Log out first "
                               "(online.logout), then build again.")
        raise RuntimeError("CODESYS did not rename %s to %s (%s)."
                           % (h._safe_name(obj), name, text[:200]))


def _ended(token, how):
    DONE.append((token, how))
    del DONE[:-20]


def _by_hand(work, which):
    """The names of the pages whose new or old object ("new", "old") the
    person changed while they were held (shared mode)."""
    if not work.get("watch"):
        return []
    return [row["name"] for row in work["pages"]
            if work["watcher"].changed(work["watch"], row.get(which))]


def _unwatch(work):
    if work.get("watch"):
        work["watcher"].unwatch(work["watch"])


def _take_back(work):
    mine = _by_hand(work, "new")
    try:
        done, state = _take_back_pages(work, mine)
    finally:
        _unwatch(work)
    return done, state


def _take_back_pages(work, mine):
    """Remove the new pages and give the old ones their names again.
    Returns (all done, sentence)."""
    proj = work["proj"]
    home = work.get("home")
    failed, kept = [], []
    for row in reversed(work["pages"]):
        name = row["name"]
        try:
            new = _visu_named(proj, name, home) if row.get("made") else None
            if new is not None and name in mine:
                # What the person drew is not deleted.
                other, n = name + BY_HAND, 1
                while _visu_named(proj, other, home) is not None:
                    n += 1
                    other = "%s%s%d" % (name, BY_HAND, n)
                _rename(new, other)
                kept.append(other)
                work["kept_by_hand"] = kept
            elif new is not None:
                new.remove()
            if row.get("parked"):
                old = _visu_named(proj, row["parked"], home)
                if old is None:
                    failed.append("%s, set aside as %s, is no longer in the project"
                                  % (name, row["parked"]))
                else:
                    _rename(old, name)
        except Exception as exc:
            failed.append("%s (%s)" % (name, h.safe_text(exc)[:160]))
    if failed:
        return False, ("Not everything could be put back: %s. Look for objects whose name "
                       "ends in %s: each is the page as it was before."
                       % ("; ".join(failed), PARKED))
    was = [row["name"] for row in work["pages"] if row.get("parked")]
    state = ("The pages are as they were before%s."
             % (": %s stand again" % ", ".join(was) if was else ""))
    if kept:
        state += (" The person changed a new page in the CODESYS window while it was held, so "
                  "it stays in the project as %s. Look at it with the user." % ", ".join(kept))
    return True, state


def _copy(proj, old, name, home, row):
    """A copy of the page `old` under `name`, made by CODESYS: `old` is
    set aside under another name first. Everything on the page comes
    along, also what no script reads. `row` is told what was done, so
    that a failure half way is taken back."""
    folder = os.path.join(tempfile.gettempdir(), "mcptoolkit-for-codesys", "pages")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, "page_%d_%d.export" % (os.getpid(), int(time.time() * 1000)))
    try:
        try:
            proj.export_native([old], path, False)
        except TypeError:
            proj.export_native([old], path)
        _rename(old, name + PARKED)
        row["parked"] = name + PARKED
        row["made"] = True
        try:
            home.import_native(path)
        except Exception as exc:
            raise RuntimeError("CODESYS did not copy the page %s (%s)."
                               % (name, h.safe_text(exc)[:300]))
    finally:
        try:
            os.remove(path)
        except Exception:
            pass
    new = _visu_named(proj, name, home)
    if new is None:
        raise RuntimeError("CODESYS copied the page %s and the copy is not in the "
                           "project." % name)
    return new


def _update(proj, visu, change):
    """Take the named elements off the page and add the new ones."""
    names = [str(n) for n in change.get("remove") or []]
    ids = []
    for name in names:
        ids.append(int(visu_h._find_element(visu, name).id))
    if ids:
        visu.begin_modify()
        try:
            for ident in ids:
                visu.visual_element_list.remove_id(ident)
        finally:
            visu.end_modify()
    if change.get("add"):
        visu_h._add(proj, visu, change["add"])


def _read_back(visu):
    rows = [visu_h._row(el, True) for el in visu_h._elements(visu)]
    try:
        page = visu_h._read_page(visu)
    except Exception as exc:
        page = {"unread": h.safe_text(exc)[:160]}
    return {"name": h._safe_name(visu), "page": page, "elements": rows}


@_registry.handler("hmi.put_pages")
def op_put_pages(args):
    visu_h._driver()
    pages = args.get("pages")
    if not isinstance(pages, list) or not pages:
        raise RuntimeError("hmi.put_pages: 'pages' is a list of pages, each with name, "
                           "width, height and elements.")
    names = []
    for i, page in enumerate(pages):
        if not isinstance(page, dict) or not page.get("name"):
            raise RuntimeError("hmi.put_pages: pages[%d] needs 'name'." % i)
        if page["name"] in names:
            raise RuntimeError("hmi.put_pages: the page %s is given twice." % page["name"])
        names.append(page["name"])
        change = page.get("update")
        if change is not None:
            if not isinstance(change, dict) or page.get("elements") is not None:
                raise RuntimeError("hmi.put_pages: pages[%d] (%s) has either 'elements' "
                                   "(the whole page) or 'update' {remove, add}."
                                   % (i, page["name"]))
            specs = change.get("add") or []
        elif not isinstance(page.get("elements"), list):
            raise RuntimeError("hmi.put_pages: pages[%d] (%s) needs 'elements'."
                               % (i, page["name"]))
        else:
            specs = page["elements"]
        try:
            if specs:
                visu_h._check_specs(specs, True)
        except RuntimeError as exc:
            raise RuntimeError("hmi.put_pages: nothing was changed. Page %s: %s"
                               % (page["name"], h.safe_text(exc)))
        problems = h.visu_page_problems(_page_args(page))
        if problems:
            raise RuntimeError("hmi.put_pages: nothing was changed. Page %s: %s."
                               % (page["name"], "; ".join(problems)))
    proj = h.resolve_project(args)
    asked = h.safe_text(args.get("token") or "")
    if asked in [known for known, _how in DONE]:
        raise RuntimeError("hmi.put_pages: nothing was changed. The token %s was used "
                           "before." % asked)
    for token in list(HELD.keys()):
        raise RuntimeError("hmi.put_pages: nothing was changed. An earlier build is "
                           "still held for comparison (%s). Finish it first with "
                           "hmi.finish_pages." % token)
    stray = [h._safe_name(v) for v in visu_h._all_visus(proj)
             if h._safe_name(v).endswith(PARKED)]
    if stray:
        raise RuntimeError("hmi.put_pages: nothing was changed. The project holds %s, set "
                           "aside by a build that did not finish. Each is a page as it was "
                           "before that build. Rename it back or delete it, then build "
                           "again." % ", ".join(stray))
    if args.get("parent"):
        parent = h.find_object(proj, args["parent"], prefer_textual=False)
    else:
        parent = h.resolve_application(proj, args.get("application"))
    if not hasattr(parent, "create_visualobject"):
        raise RuntimeError("hmi.put_pages: %s cannot hold a visualization." % h.tree_path(parent))
    # A page that is there is somebody's. It is replaced whole only when
    # the host names it in 'replace', and updated only where the host
    # says so. A page is never taken for ours by its name.
    may_replace = [str(n) for n in args.get("replace") or []]
    scope = _scope(parent)
    for page in pages:
        there = _visu_named(proj, page["name"], scope) is not None
        if page.get("update") is not None and not there:
            raise RuntimeError("hmi.put_pages: nothing was changed. The page %s is to be "
                               "updated and is not in the project." % page["name"])
        if page.get("update") is None and there and page["name"] not in may_replace:
            raise RuntimeError("hmi.put_pages: nothing was changed. The project has a page "
                               "%s that this build did not make, and the build was not "
                               "told to replace it." % page["name"])
    before = set(h._safe_name(c) for c in parent.get_children(False))
    work = {"proj": proj, "pages": [], "until": 0, "home": scope}
    read = []
    try:
        for page in pages:
            name = page["name"]
            row = {"name": name, "parked": None, "made": False}
            work["pages"].append(row)
            old = _visu_named(proj, name, scope)
            home = parent
            if page.get("update") is not None:
                home = old.parent if hasattr(old.parent, "import_native") else parent
                visu = _copy(proj, old, name, home, row)
                row.update(old=old, new=visu)
                _update(proj, visu, page["update"])
                visu_h._write_page(visu, _page_args(page))
                read.append(_read_back(visu))
                continue
            if old is not None:
                home = old.parent
                _rename(old, name + PARKED)
                row["parked"] = name + PARKED
            if not hasattr(home, "create_visualobject"):
                home = parent
            visu = home.create_visualobject(name)
            row["made"] = True
            row.update(old=old, new=visu)
            visu_h._add(proj, visu, page["elements"])
            visu_h._write_page(visu, _page_args(page))
            read.append(_read_back(visu))
    except Exception as exc:
        done, state = _take_back(work)
        raise RuntimeError("hmi.put_pages: the page %s could not be made (%s). %s"
                           % (work["pages"][-1]["name"] if work["pages"] else "?",
                              h.safe_text(exc)[:600], state))
    hold = args.get("hold_s")
    try:
        hold = float(hold) if hold is not None else HOLD_S
    except Exception:
        hold = HOLD_S
    hold = max(10.0, min(MAX_HOLD_S, hold))
    _count[0] += 1
    token = asked or "hmi-%d-%d" % (int(time.time()), _count[0])
    work["until"] = time.time() + hold
    work["watcher"] = h.person
    work["watch"] = h.person.watch([row.get(k) for row in work["pages"]
                                    for k in ("new", "old")]) if h.person else None
    HELD[token] = work
    also = sorted(n for n in set(h._safe_name(c) for c in parent.get_children(False)) - before
                  if n not in names and not n.endswith(PARKED))
    out = {"token": token, "held_s": hold, "pages": read,
           "replaced": [row["name"] for row in work["pages"] if row["parked"]],
           "updated": [page["name"] for page in pages if page.get("update") is not None],
           "created": [row["name"] for row in work["pages"] if not row["parked"]],
           "note": "The pages are held. Answer with hmi.finish_pages: action keep, or "
                   "take_back to get the pages that were there before."}
    if also:
        out["codesys_also_added"] = also
    return out


def _page_args(page):
    out = {}
    for key in ("width", "height", "usage", "background", "interface"):
        if page.get(key) is not None:
            out[key] = page[key]
    return out


@_registry.handler("hmi.finish_pages")
def op_finish_pages(args):
    token = args.get("token")
    action = str(args.get("action") or "").lower()
    if action not in ("keep", "take_back"):
        raise RuntimeError("hmi.finish_pages: 'action' is keep or take_back.")
    work = HELD.get(token)
    if work is None and args.get("if_held"):
        # A host that lost an answer asks how it ended.
        how = dict(DONE).get(token)
        return {"token": token, "action": how, "held": False,
                "state": "No pages are held under this token."}
    if work is None:
        raise RuntimeError("hmi.finish_pages: there is no held build %r. It was finished, "
                           "or it waited too long and was taken back: the pages are then "
                           "as they were before it." % (token,))
    del HELD[token]
    lost = _by_hand(work, "old") if action == "keep" else []
    if lost:
        _ended(token, "take_back")
        state = _take_back(work)[1]
        raise _registry.Refused(
            "ChangedByPerson",
            "%s was changed by hand in the CODESYS window while the build was held, so the new "
            "pages were taken back. %s" % (", ".join(lost), state))
    _ended(token, action)
    if action == "take_back":
        done, state = _take_back(work)
        if not done:
            raise RuntimeError("hmi.finish_pages: " + state)
        out = {"token": token, "action": action, "state": state}
        if work.get("kept_by_hand"):
            out["kept_by_hand"] = work["kept_by_hand"]
        return out
    mine = _by_hand(work, "new")
    _unwatch(work)
    failed = []
    removed = []
    for row in work["pages"]:
        if not row.get("parked"):
            continue
        try:
            old = _visu_named(work["proj"], row["parked"], work.get("home"))
            if old is not None:
                old.remove()
                removed.append(row["name"])
        except Exception as exc:
            failed.append("%s (%s)" % (row["parked"], h.safe_text(exc)[:160]))
    out = {"token": token, "action": action, "replaced": removed,
           "state": "The new pages stay."}
    if mine:
        out["changed_by_person"] = mine
    if failed:
        out["left_in_place"] = failed
        out["state"] = ("The new pages stay. The old pages could not be deleted: %s. Delete "
                        "them in CODESYS." % "; ".join(failed))
    return out


def _take_back_all(why, only_expired=False):
    now = time.time()
    for token in list(HELD.keys()):
        work = HELD[token]
        if only_expired and now < work["until"]:
            continue
        del HELD[token]
        _ended(token, "take_back")
        state = _take_back(work)[1]
        NOTES.append("A build of the pages %s was held to be compared with its plan and was "
                     "not finished %s. It was taken back. %s"
                     % (", ".join(row["name"] for row in work["pages"]), why, state))


def before_command(op, args, gave_way=False):
    """A hold that waited longer than it may is taken back before the next
    command runs, and that command is told."""
    if op in ("ping", "hmi.finish_pages"):
        return None
    if HELD:
        _take_back_all("in time", only_expired=True)
    if gave_way:
        return None
    notes = NOTES[:]
    del NOTES[:]
    return notes or None


def when_idle():
    if HELD:
        _take_back_all("in time", only_expired=True)
    return None


def when_stopping():
    _take_back_all("before the watcher stopped")
    notes = NOTES[:]
    del NOTES[:]
    return notes or None


def holding():
    """A command that gives way (a page that looks at the project, a review
    step) is not run while pages are held: it would see the old page and
    the new one side by side."""
    now = time.time()
    for token in list(HELD.keys()):
        work = HELD[token]
        if now < work["until"]:
            return ["Pages of an HMI build are held in CODESYS while they are compared "
                    "with the plan, so this command was not run. Nothing was changed. Try "
                    "again in a few seconds."]
    return None


_registry.before(before_command)
_registry.idle(when_idle)
_registry.stopping(when_stopping)
_registry.holding(holding)
