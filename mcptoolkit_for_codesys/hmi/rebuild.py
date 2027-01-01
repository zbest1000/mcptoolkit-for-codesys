"""Building again without losing what was drawn by hand.

Beside the project file lies a record, `<project>.hmi.json`. For every
page a build made it holds the page's description, and for every element
the build made a hash of the element as CODESYS gave it back right after
the build.

At the next build the page is read. An element whose hash differs from
the recorded one was changed by hand. An element that is not in the record
was added by hand, whatever its name is: nothing is taken for the build's
own by its name. `decide()` then says what to take out and what to put in:

- only the elements of widgets whose plan changed are replaced;
- an element added by hand is never touched, and it is reported;
- a widget with an element changed by hand is a conflict. `on_conflict`
  says what happens: `fail` (the default) stops before anything is
  changed, `keep` leaves that widget as it is on the page, `overwrite`
  makes it again from the plan.

Nothing in here talks to CODESYS or decides on its own to delete a page.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any

FORMAT = 1
MODES = ("fail", "keep", "overwrite")
PLAIN = ""                # the name of the group of a page's plain `elements`
_OPAQUE = ("Rectangle", "RoundedRectangle", "Ellipse", "Polygon", "Button", "Image", "Pie")


def sidecar_path(project_path: str) -> str:
    """Where the record of a project lies: beside the project file."""
    base, _ext = os.path.splitext(str(project_path))
    return base + ".hmi.json"


def load(path: str) -> tuple[dict[str, Any] | None, str | None]:
    """(record, None), (None, None) when there is none, or (None, why)
    when the file is there and cannot be used."""
    if not os.path.exists(path):
        return None, None
    try:
        with open(path, "r", encoding="utf-8") as f:
            record = json.load(f)
    except (OSError, ValueError) as exc:
        return None, "it cannot be read (%s)" % exc
    if not isinstance(record, dict) or not isinstance(record.get("pages"), dict):
        return None, "it is not a record of codesys.hmi.build"
    if record.get("format") != FORMAT:
        return None, "it has format %r and this version reads format %d" % (
            record.get("format"), FORMAT)
    return record, None


def section(record: dict[str, Any] | None, home: str | None) -> dict[str, Any]:
    """The part of a record that belongs to the application `home`: its
    pages, its helper program and its alarms. A record holds one
    application at the top and any other under `others`, so two
    applications of one project that have pages of the same name do not
    share an entry. A record without `application` is from before and
    counts for the application that is built."""
    if not record:
        return {}
    if record.get("application") in (None, home) or home is None:
        return record
    return (record.get("others") or {}).get(home) or {}


def with_section(record: dict[str, Any] | None, home: str | None,
                 part: dict[str, Any], top: dict[str, Any]) -> dict[str, Any]:
    """The record with `part` as the section of `home`. `top` holds the
    keys every record has (format, about)."""
    old = record or {}
    if old.get("application") in (None, home) or home is None:
        out = dict(top, **part)
        out["application"] = home
        if old.get("others"):
            out["others"] = old["others"]
        return out
    out = dict(old)
    out["others"] = dict(old.get("others") or {}, **{home: part})
    return out


def helper_owners(record: dict[str, Any] | None, home: str | None, name: str) -> list[str]:
    """The other applications on the record whose helper program has this
    name."""
    if not record:
        return []
    sections = [(record.get("application"), record)]
    sections += list((record.get("others") or {}).items())
    return [str(app) for app, part in sections
            if app is not None and home is not None and app != home
            and str((part.get("helper") or {}).get("name") or "").lower() == name.lower()]


# What a page has beside its elements. Kept on the record, so that a change
# of one of them alone is seen.
SETTINGS = ("width", "height", "usage", "background", "interface")


def same_interface(a: Any, b: Any) -> bool:
    """Whether two interfaces declare the same, whatever their spaces are."""
    return " ".join(str(a or "").split()) == " ".join(str(b or "").split())


def same_settings(entry: dict[str, Any], page: dict[str, Any]) -> bool:
    """Whether the page has the settings it was built with. A record from
    before a setting was kept does not say, and counts as different."""
    for key in SETTINGS:
        if key not in entry:
            return False
        if key == "interface":
            if not same_interface(entry[key], page.get(key)):
                return False
        elif entry[key] != page.get(key):
            return False
    return True


def text_hash(declaration: str, implementation: str) -> str:
    """The hash of a program's text, whatever its line ends and the
    spaces at the end of its lines."""
    def plain(text: str) -> str:
        return "\n".join(line.rstrip() for line in
                         str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
                         .split("\n"))
    return _digest([plain(declaration), plain(implementation)])


def alarm_hash(row: dict[str, Any]) -> str:
    """The hash of an alarm as it was sent to codesys.alarm.write."""
    return _digest({k: v for k, v in row.items() if k != "id"})


def save(path: str, record: dict[str, Any]) -> None:
    """Write the record. The old file stays until the new one is complete."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def element_hash(row: dict[str, Any]) -> str:
    """The hash of an element as CODESYS gives it back. The id is left
    out: it changes when an element is made again."""
    return _digest({k: v for k, v in row.items() if k != "id"})


def plan_hash(specs: list[dict[str, Any]]) -> str:
    """The hash of the elements a widget is planned as."""
    return _digest(specs)


def groups(page: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The planned elements of a page by widget, in the order they are
    drawn. Plain `elements` of the page are the group ''."""
    owner = {}
    for widget, names in page["widgets"].items():
        for name in names:
            owner[name] = widget
    out: dict[str, list[dict[str, Any]]] = {}
    for el in page["elements"]:
        out.setdefault(owner.get(el.get("name"), PLAIN), []).append(el)
    return out


def page_record(page: dict[str, Any], rows: list[dict[str, Any]],
                carried: dict[str, Any] | None = None,
                description: Any = None) -> dict[str, Any]:
    """What is written down about a page after a build: for every widget
    the hash of its plan, and for every element the hash of what was read
    back. `carried` are the widgets that were left as they were on the
    page ({widget: its entry of the record before}): they keep the hashes
    of the build that made them, so they are seen as changed again."""
    by_name = {row.get("name"): row for row in rows}
    carried = carried or {}
    widgets: dict[str, Any] = {}
    for widget, specs in groups(page).items():
        if widget in carried:
            continue
        widgets[widget] = {
            "plan": plan_hash(specs),
            "elements": {el["name"]: element_hash(by_name[el["name"]])
                         for el in specs if el.get("name") in by_name}}
    for widget, entry in carried.items():
        widgets[widget] = entry
    out = dict({key: page.get(key) for key in SETTINGS}, widgets=widgets)
    if description is not None:
        out["description"] = description
    return out


def _box(row: dict[str, Any]) -> tuple[float, float, float, float] | None:
    if row.get("points"):
        xs = [p[0] for p in row["points"]]
        ys = [p[1] for p in row["points"]]
        return min(xs), min(ys), max(xs), max(ys)
    try:
        return (row["x"], row["y"], row["x"] + row["width"], row["y"] + row["height"])
    except (KeyError, TypeError):
        return None


def _differs(before: str, row: dict[str, Any] | None) -> bool:
    return row is None or element_hash(row) != before


def _covers(specs: list[dict[str, Any]]) -> list[tuple[float, float, float, float]]:
    """The boxes of the elements that hide what lies under them."""
    out = []
    for el in specs:
        if el.get("type") not in _OPAQUE:
            continue
        paint = str(el.get("fill_color") or el.get("color") or el.get("image") or "")
        if el.get("type") != "Button" and paint.lower() in ("", "transparent"):
            continue
        box = _box(el)
        if box is not None:
            out.append(box)
    return out


def _meet(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def decide(page: dict[str, Any], record: dict[str, Any], rows: list[dict[str, Any]],
           on_conflict: str = "fail") -> dict[str, Any]:
    """What a build does to a page that an earlier build made. `page` is
    the new plan of the page, `record` what was written down about it,
    `rows` its elements as they are now. Returns

    - remove: names of elements to take off the page;
    - add: element descriptions to put on it, in drawing order;
    - rebuilt, untouched, not_rebuilt: widgets by what happens to them;
    - drawn_again: widgets that did not change and are made again all the
      same, because a rebuilt widget under them would cover them;
    - hand_edited: [{element, widget, what}], elements of the build that
      were changed or removed by hand;
    - hand_added: names of elements the build did not make;
    - conflicts: sentences, when the build must stop;
    - skip: names of elements that are not compared with the plan;
    - carried: the record entries of the widgets left as they are;
    - now_under: elements drawn or changed by hand that a rebuilt widget
      now covers. An element put on a page lies on top of the others, and
      a script cannot change the order.
    - gone: widgets of the build before that are no longer described.
    """
    if on_conflict not in MODES:
        raise ValueError("on_conflict is one of %s, got %r." % (", ".join(MODES), on_conflict))
    now: dict[Any, dict[str, Any]] = {}
    for row in rows:
        now.setdefault(row.get("name"), row)
    recorded = record.get("widgets") or {}
    ours = {name: widget for widget, entry in recorded.items()
            for name in entry.get("elements") or {}}
    hand_added = [row.get("name") for row in rows if row.get("name") not in ours]
    planned = groups(page)
    order = list(planned)
    out: dict[str, Any] = {
        "remove": [], "add": [], "rebuilt": [], "untouched": [], "not_rebuilt": [],
        "drawn_again": [], "hand_edited": [], "hand_added": hand_added, "conflicts": [],
        "skip": set(), "carried": {}, "now_under": [], "gone": []}

    def edits(widget: str) -> list[dict[str, Any]]:
        found = []
        for name, before in (recorded.get(widget, {}).get("elements") or {}).items():
            if _differs(before, now.get(name)):
                found.append({"element": name, "widget": widget,
                              "what": "removed" if name not in now else "changed"})
        return found

    again: list[str] = []
    for widget in order:
        specs = planned[widget]
        edited = edits(widget)
        out["hand_edited"].extend(edited)
        changed = widget not in recorded or recorded[widget].get("plan") != plan_hash(specs)
        if edited and on_conflict != "overwrite":
            # Left as it is on the page, whatever the plan says now.
            out["carried"][widget] = recorded[widget]
            out["skip"].update(el["name"] for el in specs)
            out["skip"].update(recorded[widget].get("elements") or {})
            out["not_rebuilt"].append({"widget": widget, "plan_changed": changed,
                                       "because": [e["element"] for e in edited]})
        elif edited or changed:
            again.append(widget)
    # What is put on a page lies on top. A widget that is drawn after a
    # rebuilt one and shares its place is made again too, so that the
    # order of the plan holds.
    grew = True
    while grew:
        grew = False
        for i, widget in enumerate(order):
            if widget in again or widget in out["carried"]:
                continue
            under = [c for other in order[:i] if other in again
                     for c in _covers(planned[other])]
            mine = [b for b in (_box(el) for el in planned[widget]) if b is not None]
            if any(_meet(c, b) for c in under for b in mine):
                again.append(widget)
                out["drawn_again"].append(widget)
                grew = True
    for widget in order:
        if widget in again:
            for name in recorded.get(widget, {}).get("elements") or {}:
                if name in now:
                    out["remove"].append(name)
            out["add"].extend(planned[widget])
            if widget not in out["drawn_again"]:
                out["rebuilt"].append(widget)
        elif widget not in out["carried"]:
            out["untouched"].append(widget)
    for widget in recorded:
        if widget in planned:
            continue
        edited = edits(widget)
        out["hand_edited"].extend(edited)
        if edited and on_conflict != "overwrite":
            out["carried"][widget] = recorded[widget]
            out["skip"].update(recorded[widget].get("elements") or {})
            out["not_rebuilt"].append({"widget": widget, "plan_changed": True,
                                       "no_longer_described": True,
                                       "because": [e["element"] for e in edited]})
        else:
            for name in recorded[widget].get("elements") or {}:
                if name in now:
                    out["remove"].append(name)
            out["gone"].append(widget)

    kept_names = {name: widget for widget, entry in out["carried"].items()
                  for name in entry.get("elements") or {}}
    for name in sorted({el["name"] for el in out["add"]} & (set(hand_added) | set(kept_names))):
        out["conflicts"].append(
            "The page has an element %s that the build did not make, and the build needs "
            "that name. Rename it in CODESYS." % name)
    if out["hand_edited"] and on_conflict == "fail":
        by_widget: dict[str, list[str]] = {}
        for row in out["hand_edited"]:
            by_widget.setdefault(row["widget"], []).append(
                "%s (%s)" % (row["element"], row["what"]))
        for widget, names in by_widget.items():
            shown = ", ".join(names[:6]) + (" and %d more" % (len(names) - 6)
                                            if len(names) > 6 else "")
            out["conflicts"].append("%s changed by hand since the last build: %s." % (
                "The widget %s was" % widget if widget else "The page's own elements were",
                shown))
    # What was drawn by hand and now lies under what was put on the page.
    all_covers = [c for widget in again for c in _covers(planned[widget])]
    for name in hand_added:
        box = _box(now[name]) if name in now else None
        if box is not None and any(_meet(c, box) for c in all_covers):
            out["now_under"].append(name)
    for name, widget in sorted(kept_names.items()):
        box = _box(now[name]) if name in now else None
        first = order.index(widget) if widget in order else len(order)
        earlier = [c for other in order[:first] if other in again
                   for c in _covers(planned[other])]
        if box is not None and any(_meet(c, box) for c in earlier):
            out["now_under"].append(name)
    return out


def expected(page: dict[str, Any], decision: dict[str, Any]) -> list[dict[str, Any]]:
    """The planned elements the page must show after the build: all but
    those of the widgets that were left as they are."""
    return [el for el in page["elements"] if el.get("name") not in decision["skip"]]


def summary(decision: dict[str, Any]) -> dict[str, Any]:
    """The decision as the build reports it."""
    out: dict[str, Any] = {"rebuilt": decision["rebuilt"], "untouched": decision["untouched"]}
    for key in ("drawn_again", "not_rebuilt", "hand_edited", "hand_added", "now_under", "gone"):
        if decision[key]:
            out[key] = decision[key]
    return out
