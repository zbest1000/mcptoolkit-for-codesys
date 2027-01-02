"""Change one part of a ladder, function block or continuous function chart
that is already in a project, and leave everything else as it is.

The idea is by MoonSigh99 (issue 8): take the PLCopenXML CODESYS exports,
change the one place in it, and let CODESYS import it again. The caller
names networks, boxes and pins and never sees the XML. What comes from that
work: a pin is bound by the name of the box, a new box gets its instance
declared, the declaration with its free comments is put back as text, the
number of a network is in the ids of its elements, and the old program is
set aside under a name with a plain ending.

How it works here. `edit` takes the export, works on its elements in place
and returns a new file. A network that no operation names keeps its elements
with every attribute and all vendor data; only its ids change when networks
before it come or go. Nothing is written in this module.

Numbers of elements (localId)
-----------------------------
In a function block diagram CODESYS keeps no mark between networks. The
number of the network is in the id: what is in network n has the ids
n * 10 000 000 000 + k, with k = 0, 1, 2, ... in the order of the file
(FBD_RANGE in plcopen.py). Network 1 is the first one. So

  - an id that is not renumbered after a network was put in front of it
    lands in the wrong network, without an error;
  - an empty network is only a gap in the numbers. A gap is kept. An empty
    network at the end is not in the file at all and CODESYS drops an empty
    title, so a diagram that would end in one is refused;
  - one element comes before all networks, the "implementation attributes".
    It has the id of the first element of network 1 and counts along.

A ladder has one count through all rungs, a left rail (0) and a right rail,
and every rung starts with a comment, a label if it has one, and a title. A
continuous chart has one count and no networks.

What the PLCopenXML of CODESYS does not hold
--------------------------------------------
Some things are in the project and not in the export, so an import would
drop them without a word. `native_view` reads them from the native export of
CODESYS. `not_carried` names those that are known, before anything is
written. `native_differences` compares the native exports from before and
after, so that something nobody knew of is found as well.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from . import plcopen
from .plcopen import (
    CFC_ARITY, CFC_BLOCKS, CFC_OPERATORS, FBD_RANGE, NS, DiagramError, _all_text, _Box, _children,
    _find, _id_of, _is_target, _local, _named, _NAME, _split_not, _text, _TYPE_NAME,
    _vendor_kind, _wires,
)

# SP19 and SP20 export a ladder in this namespace and do not import it.
_NS_LADDER = "http://www.plcopen.org/xml/tc6_0201"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}"
_WORD = {"LD": "rung", "FBD": "network"}

NETWORK_OPS = ("add_network", "replace_network", "delete_network", "move_network",
               "set_title", "set_comment")
CHART_OPS = ("add", "remove", "connect")
OPS = ("bind", "add_block") + NETWORK_OPS + CHART_OPS
_KEYS = {
    "bind": ("block", "pin", "element", "to"),
    "add_network": ("at", "content"),
    "replace_network": ("network", "content"),
    "delete_network": ("network",),
    "move_network": ("network", "at"),
    "set_title": ("network", "title"),
    "set_comment": ("network", "comment"),
    "add_block": ("type", "instance", "inputs", "outputs", "declare", "at", "title", "comment",
                  "input", "output", "page", "x", "y", "order"),
    "add": ("chart", "page", "order"),
    "remove": ("element",),
    "connect": ("from", "to", "negate"),
}


class NotCarried(DiagramError):
    """The program holds something the PLCopenXML of CODESYS does not."""


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------
class _File:
    """An export taken apart: the tree, the program in it and its body."""

    def __init__(self, xml: str, name: str | None = None):
        try:
            self.root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
        except ET.ParseError as exc:
            raise DiagramError("The export is not XML: %s" % exc)
        self.pou = None
        for el in self.root.iter():
            if el.tag.startswith("{%s}" % _NS_LADDER):
                el.tag = "{%s}%s" % (NS, _local(el.tag))
        for el in self.root.iter("{%s}pou" % NS):
            if name is None or (el.get("name") or "").lower() == name.lower():
                self.pou = el
                break
        if self.pou is None:
            raise DiagramError(
                "%s is not exported as a program, function block or function. Only the diagram "
                "of one of these can be changed in parts." % (name or "The object"))
        self.lang, self.content = "none", None
        body = _find(self.pou, "body")
        if body is not None and len(body):
            self.lang, self.content = _local(body[0].tag), body[0]
            if self.lang == "ST":
                for el in body.iter():
                    if _local(el.tag) == "CFC":
                        self.lang, self.content = "CFC", el
                        break

    def text(self) -> str:
        """The file as CODESYS takes it: the program without the objects
        under it. They are objects of their own and move to the program
        that is written."""
        for child in list(self.pou):
            if _local(child.tag) in ("actions", "transitions"):
                self.pou.remove(child)
            elif _local(child.tag) == "addData":
                for data in list(child):
                    if (data.get("name") or "").rsplit("/", 1)[-1] in ("method", "property"):
                        child.remove(data)
        # SP19 and SP20 write this on every output in a ladder and refuse
        # it on import. It says nothing. Only the left rail needs it.
        if self.lang == "LD":
            for top in self.content:
                if _local(top.tag) == "leftPowerRail":
                    continue
                for el in top.iter():
                    if _local(el.tag) == "connectionPointOut" and el.get("formalParameter") == "none":
                        del el.attrib["formalParameter"]
        out = ['<?xml version="1.0" encoding="utf-8"?>\n']
        _serialise(self.root, "", out)
        return "".join(out)


def _serialise(el: ET.Element, space: str, out: list[str]) -> None:
    """An element as text, without prefixes: CODESYS and the checks in
    graph_h.py know the elements by their plain names."""
    own, tag = el.tag[1:].split("}", 1) if el.tag.startswith("{") else ("", el.tag)
    out.append("<" + tag)
    if own != space:
        out.append(" xmlns=%s" % quoteattr(own))
    for key, value in el.attrib.items():
        if key.startswith(_XML_SPACE):
            key = "xml:" + key[len(_XML_SPACE):]
        elif key.startswith("{"):
            raise DiagramError("The export has an attribute this cannot write again (%s)." % key)
        out.append(" %s=%s" % (key, quoteattr(value)))
    if el.text or len(el):
        out.append(">" + escape(el.text or "", {"\r": "&#13;"}))
        for child in el:
            _serialise(child, own, out)
            out.append(escape(child.tail or "", {"\r": "&#13;"}))
        out.append("</%s>" % tag)
    else:
        out.append(" />")


def _dump(el: ET.Element, skip: tuple = ()) -> str:
    """An element with everything in it. Space between elements does not
    count."""
    text = el.text or ""
    return "<%s %s>%s%s</>" % (
        _local(el.tag),
        " ".join("%s=%s" % (k, quoteattr(v)) for k, v in sorted(el.attrib.items()) if k not in skip),
        escape(text if text.strip() else ""), "".join(_dump(c, skip) for c in el))


def fingerprint(xml: str, name: str | None = None) -> str | None:
    """A mark of the diagram in an export: everything in its body, and
    nothing else. The declaration, the objects under the program and the
    time of the export do not change it. None without a diagram."""
    file = _File(xml, name)
    if file.content is None or file.lang not in ("LD", "FBD", "SFC", "CFC"):
        return None
    return hashlib.sha256((file.lang + _dump(file.content)).encode("utf-8")).hexdigest()[:24]


def _elements(body: str, tag: str) -> list[ET.Element]:
    """The elements a writer of plcopen.py made, from the text it made."""
    root = ET.fromstring(('<body xmlns="%s">%s</body>' % (NS, body)).encode("utf-8"))
    return list(next(el for el in root.iter() if _local(el.tag) == tag))


def _tag(name: str) -> str:
    return "{%s}%s" % (NS, name)


# ---------------------------------------------------------------------------
# The declaration
# ---------------------------------------------------------------------------
def _blanked(code: str) -> str:
    """The text with comments, strings and pragmas as spaces, each
    character still in its place."""
    out, i, n = list(code), 0, len(code)

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] not in "\r\n":
                out[k] = " "
    while i < n:
        two, start = code[i:i + 2], i
        if two in ("(*", "/*"):
            close, depth, i = {"(*": "*)", "/*": "*/"}[two], 1, i + 2
            while i < n and depth:
                if code[i:i + 2] == two:
                    depth, i = depth + 1, i + 2
                elif code[i:i + 2] == close:
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
            blank(start, i)
        elif two == "//":
            while i < n and code[i] != "\n":
                i += 1
            blank(start, i)
        elif code[i] in "'\"":
            i += 1
            while i < n and code[i] != code[start]:
                i += 2 if code[i] == "$" else 1
            i += 1
            blank(start, i)
        elif code[i] == "{":
            while i < n and code[i] != "}":
                i += 1
            i += 1
            blank(start, i)
        else:
            i += 1
    return "".join(out)


_VAR_BLOCK = re.compile(r"\b(VAR(?:_[A-Z_]+)?)\b(.*?)\bEND_VAR\b", re.S | re.I)


def declared(declaration: str) -> dict[str, str]:
    """Name (lower case) to type, for the variables of a declaration."""
    out: dict[str, str] = {}
    for m in _VAR_BLOCK.finditer(_blanked(declaration or "")):
        text = re.sub(r"^\s*(?:(?:CONSTANT|RETAIN|PERSISTENT)\b\s*)*", "", m.group(2), flags=re.I)
        for part in text.split(";"):
            names, colon, rest = part.partition(":")
            if not colon:
                continue
            kind = " ".join(re.split(r":=|\(", rest, maxsplit=1)[0].split())
            for name in names.split(","):
                name = re.sub(r"\s+AT\s+%\S+", "", name.strip(), flags=re.I).strip()
                if _NAME.match(name):
                    out[name.lower()] = kind
    return out


def declare(declaration: str, name: str, type_name: str) -> str:
    """The declaration with one variable more, at the end of its first
    plain VAR block. Everything else, free comments included, stays as it
    is, character for character."""
    end = "\r\n" if "\r\n" in declaration else "\n"
    line = "\t%s : %s;" % (name, type_name)
    for m in _VAR_BLOCK.finditer(_blanked(declaration)):
        if m.group(1).upper() != "VAR" or re.match(r"\s*(CONSTANT|RETAIN|PERSISTENT)\b",
                                                   m.group(2), re.I):
            continue
        at = m.end() - len("END_VAR")
        start = declaration.rfind("\n", 0, at) + 1
        if not declaration[start:at].strip():
            return declaration[:start] + line + end + declaration[start:]
        return declaration[:at] + end + line + end + declaration[at:]
    return declaration.rstrip() + end + "VAR" + end + line + end + "END_VAR" + end


# ---------------------------------------------------------------------------
# Values and pins
# ---------------------------------------------------------------------------
def _value(value: Any, where: str) -> tuple[str | None, bool]:
    """(variable or literal, negated). None is nothing."""
    flip = False
    if isinstance(value, dict) and list(value) == ["not"]:
        value, flip = value["not"], True
    if value is None:
        if flip:
            raise DiagramError("%s: nothing cannot be negated." % where)
        return None, False
    if isinstance(value, (dict, list)) or not _text(value):
        raise DiagramError("%s is a variable, a value, 'NOT x', {not: value}, or null for "
                           "nothing." % where)
    problems: list[str] = []
    text, negated = _split_not(value, where, problems)
    if problems:
        raise DiagramError(" ".join(problems))
    return text, negated != flip


def _faces(interfaces: dict[str, Any] | None) -> dict[str, Any]:
    out = dict((k.lower(), v) for k, v in (interfaces or {}).items()
               if isinstance(v, dict) and not v.get("extends"))
    for name, (ins, outs) in CFC_BLOCKS.items():
        out[name.lower()] = {"kind": "function_block", "inputs": list(ins), "outputs": list(outs),
                             "in_outs": []}
    return out


def _all_pins(face: dict[str, Any]) -> list[str]:
    return list(face.get("inputs") or []) + list(face.get("in_outs") or [])


def _in_order(names: list[str], pin: str, known: list[str]) -> int:
    """Where a pin goes among the pins that are shown, by the order the
    type declares them in."""
    order = [k.upper() for k in known]
    mine = order.index(pin.upper())
    for i, name in enumerate(names):
        if name.upper() in order and order.index(name.upper()) > mine:
            return i
    return len(names)


def _flag(el: ET.Element, key: str, on: bool) -> None:
    if on:
        el.set(key, "true")
    elif el.get(key) is not None:
        del el.attrib[key]


def _check_in_out(called: str, pin: str, text: str | None, negated: bool) -> None:
    """An in-out pin is the variable itself, not its value."""
    if negated or text is None or not _is_target(text):
        raise DiagramError("Pin %s of %s is an in-out pin: 'to' is a variable. A negation, a value "
                           "or nothing cannot be on it." % (pin, called))


# ---------------------------------------------------------------------------
# Ladder and function block diagram
# ---------------------------------------------------------------------------
class _Part:
    """One network: its elements in the order of the file."""

    def __init__(self, items: list[ET.Element], old: int | None):
        self.items = items
        self.old = old                  # its number in the export, or None when it is new
        self.touched: set[str] = set()  # "title", "comment", "body"

    def head(self, what: str) -> ET.Element | None:
        for el in self.items:
            if what == "title" and _vendor_kind(el) == "title":
                return el
            if what in ("comment", "label") and _local(el.tag) == what:
                return el
        return None

    def body(self) -> list[ET.Element]:
        heads = [self.head(w) for w in ("comment", "label", "title")]
        return [el for el in self.items if el not in heads]

    def by_id(self) -> dict[int, ET.Element]:
        return dict((_id_of(el), el) for el in self.items if _id_of(el) is not None)

    def sinks(self, ref: int, pin: str | None = None,
              box: _Box | None = None) -> list[ET.Element]:
        """The elements that take the value of `ref`, one entry per wire."""
        out = []
        for el in self.items:
            if _vendor_kind(el) == "branch":
                continue
            for point in el.iter():
                if _local(point.tag) == "connectionPointIn":
                    for r, p in _wires(point):
                        if r == ref and (pin is None or box is None or box.output(p)[0] == pin):
                            out.append(el)
        return out


class _Networks:
    def __init__(self, file: _File, native: dict[str, Any] | None, faces: dict[str, Any]):
        self.file, self.lang, self.content, self.faces = file, file.lang, file.content, faces
        self.word = _WORD[self.lang]
        self.front: list[ET.Element] = []       # the left rail, or the attributes of the diagram
        self.back: list[ET.Element] = []        # the right rail
        self.parts = self._ranged() if self.lang == "FBD" else self._titled()
        if native is not None and native.get("networks") is not None:
            count = len(native["networks"])
            if self.lang == "FBD":
                # Empty networks at the end are not in the file.
                while len(self.parts) < count:
                    self.parts.append(_Part([], len(self.parts) + 1))
            else:
                # A commented out rung is not in the file. It gets its place
                # here, so that it can be named and deleted.
                out = [i for i, rows in enumerate(native["networks"])
                       if ("OutCommented", "True") in [_field(r) for r in rows]]
                if len(self.parts) + len(out) == count:
                    for i in out:
                        self.parts.insert(i, _Part([], None))
                    for i, part in enumerate(self.parts):
                        part.old = i + 1
            if count != len(self.parts):
                raise DiagramError("The export of CODESYS has %d %ss and the program %d. It is not "
                                   "changed." % (len(self.parts), self.word, count))
        # New elements get numbers far from any CODESYS gives, until `_number`.
        self.next = 10 ** 18
        self.before = [self._canon(p) for p in self.parts]
        self.labels_before = self._label_problems()
        self.plan: list[str] = []
        self.notes: list[str] = []
        self.declares: list[tuple[str, str]] = []

    # -- taking the body apart
    def _ranged(self) -> list[_Part]:
        found: dict[int, list[ET.Element]] = {}
        for el in self.content:
            if _vendor_kind(el) == "attributes":
                self.front.append(el)
                continue
            number = (_id_of(el) or 0) // FBD_RANGE
            if number < 1:
                raise DiagramError("The export has an element whose id names no network (%s). The "
                                   "diagram is not changed." % el.get("localId"))
            found.setdefault(number, []).append(el)
        return [_Part(found.get(n, []), n) for n in range(1, max(found or {0: 0}) + 1)]

    def _titled(self) -> list[_Part]:
        parts: list[_Part] = []
        open_head = False
        for el in self.content:
            tag = _local(el.tag)
            if tag == "leftPowerRail":
                self.front.append(el)
                continue
            if tag == "rightPowerRail":
                self.back.append(el)
                continue
            if tag in ("comment", "label") or _vendor_kind(el) == "title":
                if not open_head:
                    parts.append(_Part([], len(parts) + 1))
                    open_head = True
                parts[-1].items.append(el)
                if _vendor_kind(el) == "title":
                    open_head = False
                continue
            if open_head or not parts:
                raise DiagramError("The export has a rung without a title element. The diagram is "
                                   "not changed.")
            parts[-1].items.append(el)
        if open_head:
            raise DiagramError("The export ends with a comment that belongs to no rung. The "
                               "diagram is not changed.")
        return parts

    def _canon(self, part: _Part) -> str:
        """A network as text in which ids count from its first element, for
        comparing it with itself after it was given other ids."""
        place = dict((el.get("localId"), "#%d" % i) for i, el in enumerate(part.items))
        rails = [el.get("localId") for el in self.front + self.back]
        twin = copy.deepcopy(part.items)
        for top in twin:
            for el in top.iter():
                for key in ("localId", "refLocalId"):
                    value = el.get(key)
                    if value is not None:
                        el.set(key, place.get(value) or ("rail" if value in rails else "outside"))
        return "".join(_dump(el) for el in twin)

    def fresh(self) -> int:
        self.next += 10
        return self.next

    # -- finding what an operation names
    def part(self, number: Any, key: str = "network", more: int = 0) -> int:
        if not isinstance(number, int) or isinstance(number, bool) \
                or not 1 <= number <= len(self.parts) + more:
            raise DiagramError("'%s' is the number of a %s, from 1 to %d, not %r." % (
                key, self.word, len(self.parts) + more, number))
        return number - 1

    def find(self, ref: Any) -> tuple[_Part, ET.Element]:
        """The element with this id, as pou.read_diagram gives it."""
        text = str(ref).strip()
        if isinstance(ref, bool) or not text.isdigit():
            raise DiagramError("'element' is the id of an element as pou.read_diagram gives it, "
                               "not %r." % (ref,))
        for part in self.parts:
            if part.old is not None and "new" not in part.touched and int(text) in part.by_id():
                return part, part.by_id()[int(text)]
        raise DiagramError("There is no element with the id %s. Read the diagram again with "
                           "pou.read_diagram." % text)

    def box(self, ref: Any) -> tuple[_Part, ET.Element]:
        """A box by its id or by the name of its instance."""
        if ref is None or isinstance(ref, (dict, list, bool)):
            raise DiagramError("'block' is the id of a box or the name of its instance.")
        if str(ref).strip().isdigit():
            part, el = self.find(ref)
            if _local(el.tag) != "block":
                raise DiagramError("%s is not a box." % _named(el))
            return part, el
        found = [(p, el) for p in self.parts for el in p.items if _local(el.tag) == "block"
                 and (el.get("instanceName") or "").lower() == str(ref).strip().lower()]
        if len(found) != 1:
            raise DiagramError(
                "There is no box with the instance %s. Boxes are named by their instance or by "
                "their id in pou.read_diagram." % ref if not found else
                "The instance %s is called by %d boxes. Name the box by its id: %s."
                % (ref, len(found), ", ".join(el.get("localId") or "" for _, el in found)))
        return found[0]

    def number(self, part: _Part) -> int:
        return self.parts.index(part) + 1

    # -- operations on whole networks
    def _made(self, content: Any) -> _Part:
        """A network from the description pou.write_ladder and
        pou.write_fbd take."""
        problems: list[str] = []
        out: list[str] = []
        if self.lang == "LD":
            plcopen._ld_rung(0, content, plcopen._Ids(1), out, [], problems)
        else:
            plcopen._fbd_network(0, content, out, problems)
        if problems:
            raise DiagramError(" ".join(problems).replace("rungs[0]", "content")
                               .replace("networks[0]", "content"))
        part = _Part(_elements("<%s>%s</%s>" % (self.lang, "".join(out), self.lang), self.lang), None)
        part.touched = {"new", "title", "comment", "body"}
        rail = self.front[0].get("localId") if self.lang == "LD" and self.front else None
        for el in part.items:
            for c in el.iter():
                if c.get("refLocalId") == "0" and rail is not None:
                    c.set("refLocalId", rail)
        return part

    def add_network(self, op: dict[str, Any]) -> None:
        at = len(self.parts) if op.get("at") is None else self.part(op["at"], "at", 1)
        self.parts.insert(at, self._made(op.get("content")))
        self.plan.append("Add %s %d%s." % (self.word, at + 1, self._said(self.parts[at])))

    def replace_network(self, op: dict[str, Any]) -> None:
        at = self.part(op.get("network"))
        was = self._said(self.parts[at])
        self.parts[at] = self._made(op.get("content"))
        self.plan.append("Replace %s %d%s." % (self.word, at + 1, was))

    def delete_network(self, op: dict[str, Any]) -> None:
        at = self.part(op.get("network"))
        if len(self.parts) == 1:
            raise DiagramError("This is the only %s. Use replace_network, or codesys.pou.delete "
                               "for the whole program." % self.word)
        part = self.parts.pop(at)
        self.plan.append("Delete %s %d%s." % (self.word, at + 1, self._said(part)))

    def move_network(self, op: dict[str, Any]) -> None:
        at, to = self.part(op.get("network")), self.part(op.get("at"), "at")
        part = self.parts.pop(at)
        self.parts.insert(to, part)
        self.plan.append("Move %s %d%s to %d." % (self.word, at + 1, self._said(part), to + 1))

    def _said(self, part: _Part) -> str:
        title = part.head("title")
        text = _all_text(_find(title, "alternativeText")) if title is not None else ""
        names = [el.get("instanceName") or el.get("typeName") or "" for el in part.items
                 if _local(el.tag) == "block"]
        return " ('%s')" % text if text else " (%s)" % ", ".join(names) if names else ""

    def set_title(self, op: dict[str, Any]) -> None:
        self._set_head(op, "title")

    def set_comment(self, op: dict[str, Any]) -> None:
        self._set_head(op, "comment")

    def _set_head(self, op: dict[str, Any], what: str) -> None:
        at, text = self.part(op.get("network")), op.get(what)
        if not isinstance(text, str):
            raise DiagramError("'%s' is a text. An empty one removes it." % what)
        part = self.parts[at]
        el = part.head(what)
        if el is None and text:
            # CODESYS writes a comment and a title, both or none, in the
            # order comment, label, title.
            made = _elements("<X>%s</X>" % plcopen._head(
                plcopen._Ids(self.fresh()), {}, what, [], True), "X")
            if part.head("comment") is None:
                part.items.insert(0, made[0])
            if part.head("title") is None:
                part.items.insert(1 if part.head("label") is None else 2, made[-1])
            el = part.head(what)
        if el is not None:
            holder = _find(el, "content" if what == "comment" else "alternativeText")
            holder = holder[0] if holder is not None and len(holder) else holder
            if holder is None:
                raise DiagramError("The %s of %s %d is in a form this does not change."
                                   % (what, self.word, at + 1))
            for c in list(holder):
                holder.remove(c)
            holder.text = text
            heads = [part.head("comment"), part.head("title")]
            if self.lang == "FBD" and not [
                    h for h, key in zip(heads, ("content", "alternativeText"))
                    if h is not None and _all_text(_find(h, key))]:
                # Without a text CODESYS writes neither of the two.
                part.items = [i for i in part.items if i not in heads]
        part.touched.add(what)
        self.plan.append("%s the %s of %s %d." % ("Set" if text else "Remove", what, self.word, at + 1))

    # -- one pin, contact or coil
    def bind(self, op: dict[str, Any]) -> None:
        if (op.get("block") is None) == (op.get("element") is None):
            raise DiagramError("bind takes 'block' and 'pin', or 'element' for a contact, a coil "
                               "or a variable.")
        if "to" not in op:
            raise DiagramError("bind needs 'to': a variable, a value, or null for nothing.")
        text, negated = _value(op["to"], "to")
        if op.get("element") is not None:
            if op.get("pin") is not None:
                raise DiagramError("'pin' goes with 'block'.")
            self._bind_element(*self.find(op["element"]), text, negated)
            return
        part, el = self.box(op["block"])
        pin = op.get("pin")
        if not isinstance(pin, str) or not pin.strip():
            raise DiagramError("bind needs 'pin', the name of a pin of the box.")
        pin = pin.strip()
        box = _Box(el)
        self._plain(box, el)
        ins = [n for n, _ in box.inputs if n.upper() == pin.upper()]
        outs = [n for n, _ in box.outputs if n.upper() == pin.upper()]
        face = self._face(el)
        if not ins and not outs:
            known = face or {}
            ins = [p for p in _all_pins(known) if p.upper() == pin.upper()]
            outs = [p for p in known.get("outputs") or [] if p.upper() == pin.upper()]
            if not ins and not outs:
                raise DiagramError(
                    "%s has no pin '%s'. It shows: %s.%s" % (
                        _named(el), pin, ", ".join(n for n, _ in box.inputs + box.outputs),
                        " Its pins are: %s." % ", ".join(_all_pins(known) + list(known["outputs"]))
                        if known else " The type is not known in the project, so a pin that is "
                        "not shown cannot be added. Build the project first."))
        if ins:
            if ins[0].upper() in [p.upper() for p in (face or {}).get("in_outs") or []]:
                _check_in_out(_named(el), ins[0], text, negated)
            self._bind_input(part, el, box, ins[0], text, negated)
        else:
            self._bind_output(part, el, box, outs[0], text, negated)
        part.touched.add("body")
        self.plan.append("%s %d: bind %s.%s to %s." % (
            self.word.capitalize(), self.number(part), el.get("instanceName") or el.get("typeName"),
            (ins or outs)[0], ("NOT " if negated else "") + text if text is not None else "nothing"))

    def _plain(self, box: _Box, el: ET.Element) -> None:
        if box.in_outs:
            raise DiagramError("%s has in-out pins in a form this does not change." % _named(el))

    def _face(self, el: ET.Element) -> dict[str, Any] | None:
        kind = (el.get("typeName") or "").upper()
        if kind in CFC_OPERATORS and not el.get("instanceName"):
            box = _Box(el)
            shown = [n for n, _ in box.inputs if n.upper() != "EN"]
            # CODESYS counts EN as the first input: an operator that shows
            # it has In2, In3, ... and its result is Out2 behind ENO.
            first = re.match(r"In(\d+)$", shown[0]) if shown else None
            start = int(first.group(1)) if first else 1
            most = CFC_ARITY[kind][1]
            return {"kind": "operator", "in_outs": [],
                    "outputs": [n for n, _ in box.outputs if n.upper() != "ENO"] or ["Out1"],
                    "inputs": ["In%d" % (start + i) for i in range(len(shown) + (most is None))]}
        return self.faces.get(kind.lower())

    def _source(self, part: _Part, ref: int) -> ET.Element | None:
        """The value that stands at the other end of a wire, or None when
        the wire comes from a box, a contact or the rail."""
        el = part.by_id().get(ref)
        return el if el is not None and _local(el.tag) == "inVariable" else None

    def _bind_input(self, part: _Part, el: ET.Element, box: _Box, pin: str, text: str | None,
                    negated: bool) -> None:
        var = dict(box.inputs).get(pin)
        point = _find(var, "connectionPointIn") if var is not None else None
        refs = _wires(point)
        source = self._source(part, refs[0][0]) if len(refs) == 1 else None
        if refs and source is None:
            feeds = [part.by_id().get(r) for r, _ in refs]
            raise DiagramError(
                "Pin %s of %s carries %s, not a variable. Changing that changes the logic of the "
                "%s: use replace_network." % (
                    pin, _named(el), ", ".join(_named(f) if f is not None else "the rail of the rung"
                                               for f in feeds), self.word))
        if text is None:
            self._unbind_input(part, el, box, pin, var, source)
            return
        edge = [e.get("edge") for e in (var, source) if e is not None
                and e.get("edge") not in (None, "none")]
        if edge and negated:
            raise DiagramError("Pin %s of %s looks for a %s edge, which cannot be negated."
                               % (pin, _named(el), edge[0]))
        if var is None:
            outer = _find(el, "inputVariables")
            if self.lang == "FBD" and pin.upper() == "EN":
                raise DiagramError("EN is not written in a function block diagram.")
            var = ET.Element(_tag("variable"), {"formalParameter": pin})
            outer.insert(_in_order([n for n, _ in box.inputs], pin, _all_pins(self._face(el) or {})),
                         var)
        if point is None:
            point = ET.SubElement(var, _tag("connectionPointIn"))
        if source is None or len(part.sinks(refs[0][0])) > 1:
            ref = self.fresh()
            source = _elements("<X>%s</X>" % plcopen._in_variable(plcopen._Ids(ref), text)[1], "X")[0]
            part.items.insert(part.items.index(el), source)
            for c in list(point):
                if _local(c.tag) == "connection":
                    point.remove(c)
            ET.SubElement(point, _tag("connection"), {"refLocalId": str(ref)})
        _find(source, "expression").text = text
        # CODESYS keeps a negation on the variable or on the pin. One of
        # the two says it.
        on_source = source.get("negated") == "true"
        _flag(source, "negated", negated and on_source)
        _flag(var, "negated", negated and not on_source)

    def _unbind_input(self, part: _Part, el: ET.Element, box: _Box, pin: str,
                      var: ET.Element | None, source: ET.Element | None) -> None:
        kind = (el.get("typeName") or "").upper()
        if var is None:
            return
        if not el.get("instanceName"):
            names = [n for n, _ in box.inputs if n.upper() != "EN"]
            if kind not in CFC_OPERATORS or pin != names[-1] or len(names) <= CFC_ARITY[kind][0]:
                raise DiagramError(
                    "%s needs a value at pin %s. Only a function block can leave an input open, "
                    "and an operator its last input when it has one more than it needs."
                    % (_named(el), pin))
        # A pin that is there without a wire does not survive: CODESYS puts
        # the value of the next pin on it, or wires it to the rung (proven
        # on SP22). Left out, the input is open and keeps its last value.
        _find(el, "inputVariables").remove(var)
        if source is not None and not part.sinks(_id_of(source)):
            part.items.remove(source)

    def _bind_output(self, part: _Part, el: ET.Element, box: _Box, pin: str, text: str | None,
                     negated: bool) -> None:
        if negated or (text is not None and not _is_target(text)):
            raise DiagramError("Pin %s of %s is an output: 'to' is the variable it is written to."
                               % (pin, _named(el)))
        var = dict(box.outputs).get(pin)
        sinks = part.sinks(_id_of(el), pin, box) if var is not None else []
        others = [s for s in sinks if _local(s.tag) != "outVariable"]
        if others:
            raise DiagramError("Pin %s of %s goes on to %s. Changing that changes the logic of the "
                               "%s: use replace_network, or 'element' for the variable of a coil."
                               % (pin, _named(el), ", ".join(_named(s) for s in others), self.word))
        if len(sinks) > 1:
            raise DiagramError("Pin %s of %s is written to several variables. Name the one to change "
                               "as 'element': %s." % (pin, _named(el), ", ".join(
                                   "%s (%s)" % (s.get("localId"), _all_text(_find(s, "expression")))
                                   for s in sinks)))
        if sinks:
            if text is not None:
                _find(sinks[0], "expression").text = text
            elif not el.get("instanceName"):
                raise DiagramError("The result of %s has to go somewhere. Use delete_network to take "
                                   "the whole network out." % _named(el))
            else:
                part.items.remove(sinks[0])
            return
        outer = _find(el, "outputVariables")
        if text is None:
            if var is None:
                return
            if self.lang == "LD":
                # A box in a rung with an output that is shown and not used
                # does not build when it comes from a file (proven on SP22).
                outer.remove(var)
                return
        if var is None:
            var = ET.Element(_tag("variable"), {"formalParameter": pin})
            outer.insert(_in_order([n for n, _ in box.outputs], pin,
                                   (self._face(el) or {}).get("outputs") or []), var)
        point = _find(var, "connectionPointOut")
        if point is None:
            point = ET.SubElement(var, _tag("connectionPointOut"))
        target = _find(point, "expression")
        if target is not None:
            point.remove(target)
        if text is not None:
            ET.SubElement(point, _tag("expression")).text = text

    def _bind_element(self, part: _Part, el: ET.Element, text: str | None, negated: bool) -> None:
        tag = _local(el.tag)
        holder = _find(el, {"contact": "variable", "coil": "variable", "inVariable": "expression",
                            "outVariable": "expression"}.get(tag, "-"))
        if holder is None:
            raise DiagramError("%s has no variable. 'element' is the id of a contact, a coil or a "
                               "variable." % _named(el))
        if text is None:
            raise DiagramError("%s needs a variable. Use 'block' and 'pin' to leave a pin open."
                               % _named(el))
        if tag in ("coil", "outVariable"):
            if negated or not _is_target(text):
                raise DiagramError("%s is written: 'to' is a variable." % _named(el))
        else:
            if negated and el.get("edge") not in (None, "none"):
                raise DiagramError("%s looks for an edge, which cannot be negated." % _named(el))
            _flag(el, "negated", negated)
        was = _all_text(holder)
        holder.text = text
        part.touched.add("body")
        self.plan.append("%s %d: change the %s %s to %s." % (
            self.word.capitalize(), self.number(part),
            {"inVariable": "value", "outVariable": "output"}.get(tag, tag), was,
            ("NOT " if negated else "") + text))

    # -- a function block call in a network of its own
    def add_block(self, op: dict[str, Any]) -> None:
        kind, instance, inputs, outputs, face = _block_of(op, self.faces, self.notes)
        net: dict[str, Any] = dict((k, op[k]) for k in ("title", "comment") if op.get(k) is not None)
        node: dict[str, Any] = {"block": kind, "instance": instance}
        for key in ("page", "x", "y", "order"):
            if op.get(key) is not None:
                raise DiagramError("'%s' is for a continuous function chart." % key)
        if self.lang == "FBD":
            if op.get("input") is not None or op.get("output") is not None:
                raise DiagramError("'input' and 'output' are for a ladder, where the rung runs "
                                   "through the box.")
            shown = list(face["outputs"]) if face else list(outputs)
            node.update(inputs=inputs, outputs=outputs, pins=shown)
            if shown:
                node["output"] = shown[0]
            net["expr"] = node
        else:
            power = plcopen.POWER_PINS.get(kind.upper(), (None, None))
            pin_in, pin_out = op.get("input") or power[0], op.get("output") or power[1]
            if not pin_in or not pin_out:
                raise DiagramError("In a ladder the rung runs through the box. Say which of its "
                                   "pins carry the rung, with 'input' and 'output'.")
            first = [p for p in inputs if p.upper() == str(pin_in).upper()]
            last = [p for p in outputs if p.upper() == str(pin_out).upper()]
            if not last:
                raise DiagramError("In a ladder a rung ends in a coil. Give 'outputs' a variable for "
                                   "%s; it becomes the coil." % pin_out)
            logic: list[Any] = []
            if first:
                text, negated = _value(inputs.pop(first[0]), "inputs.%s" % first[0])
                if text is not None:
                    logic.append({"contact": text, "negated": negated})
            coil = outputs.pop(last[0])
            node.update(inputs=inputs, outputs=outputs, input=pin_in, output=pin_out)
            net.update(logic={"and": logic + [node]}, coils=[coil])
        at = len(self.parts) if op.get("at") is None else self.part(op["at"], "at", 1)
        self.parts.insert(at, self._made(net))
        self.plan.append("Add %s %d with %s %s." % (self.word, at + 1, kind, instance))
        if op.get("declare") is not False:
            self.declares.append((instance, kind))

    # -- closing
    def _label_problems(self) -> set[str]:
        labels: dict[str, int] = {}
        out = set()
        for n, part in enumerate(self.parts):
            label = part.head("label")
            name = (label.get("label") or "") if label is not None else None
            if name is not None:
                if name.lower() in labels:
                    out.add("The label %s is there twice." % name)
                labels[name.lower()] = n
        for part in self.parts:
            for el in part.items:
                if _local(el.tag) == "jump" and (el.get("label") or "").lower() not in labels:
                    out.add("There is a jump to %s and no %s has that label."
                            % (el.get("label"), self.word))
        return out

    def finish(self) -> dict[str, Any]:
        new = sorted(self._label_problems() - self.labels_before)
        if new:
            raise DiagramError(" ".join(new))
        if self.lang == "FBD" and not self.parts[-1].items:
            raise DiagramError(
                "Network %d is empty and would be the last one. The export of CODESYS does not hold "
                "an empty network at the end, so it would be lost. Take it out with delete_network, "
                "or give it a title with set_title." % len(self.parts))
        kept = []
        for n, part in enumerate(self.parts):
            if part.old is None or "new" in part.touched:
                continue
            kept.append((part.old, n + 1, sorted(part.touched)))
            if not part.touched and self._canon(part) != self.before[part.old - 1]:
                raise DiagramError("%s %d was changed and is not named by an operation. Nothing was "
                                   "written." % (self.word.capitalize(), part.old))
        self._number()
        for el in list(self.content):
            self.content.remove(el)
        for el in self.front:
            self.content.append(el)
        for part in self.parts:
            for el in part.items:
                self.content.append(el)
        for el in self.back:
            self.content.append(el)
        return {"kept": kept, "count": len(self.parts)}

    def _number(self) -> None:
        """New ids in the order of the file. See the head of this module
        for how CODESYS numbers the two languages."""
        rails = dict((el.get("localId"), el.get("localId")) for el in self.front + self.back)
        last = 0
        for n, part in enumerate(self.parts):
            if self.lang == "FBD":
                last = (n + 1) * FBD_RANGE - 1
                if n == 0:
                    for el in self.front:
                        last += 1
                        el.set("localId", str(last))
            ids = {} if self.lang == "FBD" else dict(rails)
            for el in part.items:
                last += 1
                ids[el.get("localId")] = str(last)
            for top in part.items:
                for el in top.iter():
                    if el.get("localId") is not None:
                        el.set("localId", ids[el.get("localId")])
                    if el.get("refLocalId") is not None:
                        if el.get("refLocalId") not in ids:
                            raise DiagramError("%s %d has a wire to an element outside it (id %s). "
                                               "The diagram is not changed."
                                               % (self.word.capitalize(), n + 1, el.get("refLocalId")))
                        el.set("refLocalId", ids[el.get("refLocalId")])


def _block_of(op: dict[str, Any], faces: dict[str, Any], notes: list[str]) -> tuple:
    """What add_block was given: (type, instance, inputs, outputs, the pins
    of the type or None)."""
    kind, instance = op.get("type"), op.get("instance")
    if not isinstance(kind, str) or not _TYPE_NAME.match(kind.strip()) \
            or kind.strip().upper() in CFC_OPERATORS:
        raise DiagramError("add_block needs 'type', the name of a function block.")
    if not isinstance(instance, str) or not _NAME.match(instance.strip()) or "__" in instance:
        raise DiagramError("add_block needs 'instance', the name of a variable: letters, digits and "
                           "_, and not two _ in a row.")
    kind, instance = kind.strip(), instance.strip()
    out = []
    for key in ("inputs", "outputs"):
        given = op.get(key) or {}
        if not isinstance(given, dict) or not all(isinstance(p, str) and p for p in given):
            raise DiagramError("'%s' is an object of pin names and what is on them." % key)
        out.append(dict((p, v) for p, v in given.items() if v is not None))
    face = faces.get(kind.lower())
    if face is None:
        notes.append("The pins of %s are not known in the project, so they were not checked. Build "
                     "the project and read the diagram to see them." % kind)
        return kind, instance, out[0], out[1], None
    if face.get("kind") != "function_block":
        raise DiagramError("%s is not a function block." % kind)
    for key, given, pins in (("input", out[0], _all_pins(face)),
                             ("output", out[1], face.get("outputs") or [])):
        for pin in given:
            if pin.upper() not in [p.upper() for p in pins]:
                raise DiagramError("%s has no %s '%s'. It has: %s."
                                   % (kind, key, pin, ", ".join(pins) or "none"))
    for pin in out[0]:
        if pin.upper() in [p.upper() for p in face.get("in_outs") or []]:
            _check_in_out(instance, pin, *_value(out[0][pin], "inputs.%s" % pin))
    # As the type declares them.
    ins = dict((p, out[0][g]) for p in _all_pins(face) for g in out[0] if g.upper() == p.upper())
    return kind, instance, ins, out[1], face


# ---------------------------------------------------------------------------
# Continuous function chart
# ---------------------------------------------------------------------------
class _Chart:
    def __init__(self, file: _File, faces: dict[str, Any], interfaces: dict[str, Any] | None):
        self.file, self.content, self.faces, self.interfaces = file, file.content, faces, interfaces
        self.by: dict[int, ET.Element] = {}
        for el in self.content:
            if _id_of(el) is None or _id_of(el) in self.by:
                raise DiagramError("The export has an element without an id of its own. The chart is "
                                   "not changed.")
            self.by[_id_of(el)] = el
        self.names: dict[str, int] = {}         # the names of pou.read_diagram's `chart`
        plcopen._cfc_read(self.content, self.names)
        self.names = dict((k.lower(), int(v)) for k, v in self.names.items())
        pages = [(int(float(plcopen._cfc_vendor_data(el, plcopen._CFC_PAGE).get("index") or 0)), el)
                 for el in self.content if self._is_page(el)]
        self.pages = [el for _, el in sorted(pages, key=lambda p: p[0])]
        self.old = dict((i, self._sign(el)) for i, el in self.by.items()
                        if _local(el.tag) != "connector")
        self.order_before = self._ordered()
        self.fed = set(i for i, el in self.by.items() if _local(el.tag) != "connector" and self._fed(el))
        self.touched: set[int] = set()
        self.plan: list[str] = []
        self.notes: list[str] = []
        self.declares: list[tuple[str, str]] = []
        # Where the elements stood that an operation changed or removed.
        self.places = dict((i, self._place(el)) for i, el in self.by.items())
        self.problems_before = self._problems()

    def _problems(self) -> set[str]:
        """Names in the chart that lead nowhere or to two places, and
        in-out pins without a variable."""
        out = set()
        labels: list[str] = []
        sources: list[str] = []
        for el in self.by.values():
            tag = _local(el.tag)
            if tag == "label":
                labels.append((el.get("label") or "").lower())
            elif self._mark(el) == "sourceConnectionMark":
                sources.append(_all_text(_find(el, "alternativeText")).lower())
        for i, el in self.by.items():
            tag = _local(el.tag)
            if tag == "jump" and (el.get("label") or "").lower() not in labels:
                out.add("There is a jump to %s and no label of that name." % el.get("label"))
            elif self._mark(el) == "sinkConnectionMark":
                name = _all_text(_find(el, "alternativeText"))
                if name.lower() not in sources:
                    out.add("A mark reads %s and no mark of that name gets a value." % name)
            for var in _children(el, "inOutVariables") if tag == "block" else ():
                if not self._fed(var):
                    out.add("The in-out pin %s of %s has no variable."
                            % (var.get("formalParameter"), self._called(i)))
        for names, what in ((labels, "label"), (sources, "mark that gets a value")):
            for name in set(n for n in names if names.count(n) > 1):
                out.add("There are two elements of the kind %s with the name %s." % (what, name))
        return out

    @staticmethod
    def _mark(el: ET.Element) -> str | None:
        return _all_text(plcopen._cfc_vendor_data(el, plcopen._CFC_ELEMENT)) \
            if _local(el.tag) == "vendorElement" else None

    @staticmethod
    def _is_page(el: ET.Element) -> bool:
        return _local(el.tag) == "vendorElement" \
            and plcopen._cfc_vendor_data(el, plcopen._CFC_PAGE) is not None

    @staticmethod
    def _place(el: ET.Element) -> tuple[int, int]:
        pos = _find(el, "position")
        try:
            return int(float(pos.get("x"))), int(float(pos.get("y")))
        except (AttributeError, TypeError, ValueError):
            return -1, -1

    @staticmethod
    def _fed(el: ET.Element) -> bool:
        """Whether a wire goes into an element."""
        return any(_local(c.tag) == "connection" for c in el.iter())

    def _through(self, ref: int) -> tuple[int | None, str]:
        """Where a wire comes from: the connector's own source."""
        el = self.by.get(ref)
        if el is None or _local(el.tag) != "connector":
            return ref, ""
        inner = [c for c in el.iter() if _local(c.tag) == "connection"]
        if len(inner) != 1:
            return None, ""
        return int(inner[0].get("refLocalId") or -1), inner[0].get("formalParameter") or ""

    def _sign(self, el: ET.Element) -> str:
        """An element with all it holds and what it is wired to. Its place
        in the run order is compared apart."""
        wires = [self._through(int(c.get("refLocalId"))) for c in el.iter()
                 if _local(c.tag) == "connection"]
        return _dump(el, ("localId", "refLocalId", "executionOrderId")) + repr(wires)

    def _ordered(self) -> list[int]:
        return sorted([i for i, el in self.by.items() if el.get("executionOrderId") is not None],
                      key=lambda i: int(self.by[i].get("executionOrderId") or 0))

    def _order(self, ref: int) -> int | None:
        value = self.by[ref].get("executionOrderId")
        return int(value) if value is not None else None

    def fresh(self) -> int:
        return max(list(self.by) + [-1]) + 1

    # -- finding
    def element(self, ref: Any, key: str = "element") -> int:
        text = str(ref).strip() if isinstance(ref, (str, int)) and not isinstance(ref, bool) else ""
        found = None
        if text.isdigit():
            found = int(text) if int(text) in self.by else None
        elif text.lower() in self.names:
            found = self.names[text.lower()] if self.names[text.lower()] in self.by else None
        else:
            hits = [i for i, el in self.by.items()
                    if text and (el.get("instanceName") or "").lower() == text.lower()]
            if len(hits) > 1:
                raise DiagramError("The instance %s is called by %d boxes. Name the box by its id: %s."
                                   % (text, len(hits), ", ".join(str(h) for h in hits)))
            found = hits[0] if hits else None
        if found is None or _local(self.by[found].tag) == "connector" or self._is_page(self.by[found]):
            raise DiagramError("'%s': there is no element %r. Elements are named by their id, or by "
                               "the name they have in `chart`, as pou.read_diagram gives them."
                               % (key, ref))
        return found

    def _end(self, text: Any, key: str) -> tuple[int, str | None]:
        """'ton1.Q' or 'ton1': (element, pin)."""
        if not isinstance(text, (str, int)) or isinstance(text, bool):
            raise DiagramError("connect needs '%s', an element and its pin, such as 'ton1.Q'." % key)
        text = str(text).strip()
        try:
            return self.element(text, key), None
        except DiagramError:
            name, dot, pin = text.rpartition(".")
            if not dot or not pin:
                raise
            return self.element(name, key), pin

    def _called(self, ref: int) -> str:
        el = self.by[ref]
        return el.get("instanceName") or el.get("typeName") or _all_text(_find(el, "expression")) \
            or _all_text(_find(el, "alternativeText")) or el.get("label") or _local(el.tag)

    def _users(self, ref: int, pin: str | None = None) -> list[tuple[int, ET.Element, int]]:
        """(element, its connectionPointIn, connector) of every wire that
        comes from `ref`."""
        out = []
        for i, el in self.by.items():
            if _local(el.tag) == "connector":
                continue
            for point in el.iter():
                if _local(point.tag) != "connectionPointIn":
                    continue
                for c in point:
                    if _local(c.tag) == "connection":
                        source, formal = self._through(int(c.get("refLocalId")))
                        if source == ref and (pin is None or formal.upper() == pin.upper()):
                            out.append((i, point, int(c.get("refLocalId"))))
        return out

    # -- wires
    def _cut(self, point: ET.Element) -> int | None:
        """Take the wire out of a pin. Returns what it came from."""
        source = None
        for c in list(point):
            if _local(c.tag) != "connection":
                continue
            ref = int(c.get("refLocalId"))
            source = self._through(ref)[0]
            point.remove(c)
            if _local(self.by[ref].tag) == "connector" and not [
                    1 for el in self.by.values() for x in el.iter()
                    if _local(x.tag) == "connection" and x.get("refLocalId") == str(ref)]:
                self._drop(ref)
        return source

    def _drop(self, ref: int) -> None:
        self.content.remove(self.by.pop(ref))

    def _wire(self, source: int, formal: str, point: ET.Element) -> None:
        # CODESYS keeps a wire only when it runs through a connector of its
        # own that names the output it comes from.
        ref = self.fresh()
        el = _elements('<X><connector localId="%d" name="">%s<connectionPointIn><connection '
                       'refLocalId="%d" formalParameter=%s/></connectionPointIn></connector></X>'
                       % (ref, plcopen.POS, source, quoteattr(formal)), "X")[0]
        self._add(el)
        ET.SubElement(point, _tag("connection"), {"refLocalId": str(ref)})

    def _add(self, el: ET.Element) -> None:
        self.content.append(el)
        self.by[_id_of(el)] = el

    def _input(self, ref: int, pin: str | None) -> tuple[ET.Element, ET.Element]:
        """(what carries the negation, the connectionPointIn) of an input
        of an element."""
        el = self.by[ref]
        rows = [(v.get("formalParameter") or "", v) for v in
                _children(el, "inputVariables") + _children(el, "inOutVariables")]
        if _local(el.tag) in ("block", "vendorElement"):
            if _local(el.tag) == "vendorElement" and len(rows) == 1 and pin is None:
                return rows[0][1], _find(rows[0][1], "connectionPointIn")
            found = [v for n, v in rows if pin is not None and n.upper() == pin.upper()]
            if not found:
                raise DiagramError("%s has no input '%s' in the chart. It shows: %s." % (
                    self._called(ref), pin or "", ", ".join(n for n, _ in rows) or "none"))
            return found[0], _find(found[0], "connectionPointIn")
        point = _find(el, "connectionPointIn")
        if point is None or pin is not None:
            raise DiagramError("No wire can go into %s%s." % (self._called(ref),
                                                              "." + pin if pin else ""))
        return el, point

    def _output(self, ref: int, pin: str | None) -> str:
        """The name a connector gives the output of an element."""
        el, tag = self.by[ref], _local(self.by[ref].tag)
        if tag == "inVariable":
            formal = _all_text(_find(el, "expression"))
        elif tag == "vendorElement" and _children(el, "outputVariables"):
            formal = _children(el, "outputVariables")[0].get("formalParameter") or ""
        elif tag == "block":
            shown = [v.get("formalParameter") or "" for v in _children(el, "outputVariables")]
            call = _all_text(plcopen._cfc_vendor_data(el, plcopen._CFC_CALL))
            results = [p for p in shown if p.upper() != "ENO"]
            if pin is None:
                main = [p for p in results if p in ("Q", "Q1")] if call == "functionblock" else results
                if len(main) != 1:
                    raise DiagramError("Say which output of %s: %s." % (self._called(ref),
                                                                       ", ".join(shown)))
                pin = main[0]
            found = [p for p in shown if p.upper() == pin.upper()]
            if not found:
                raise DiagramError("%s has no output '%s' in the chart. It shows: %s." % (
                    self._called(ref), pin, ", ".join(shown) or "none"))
            # The result of an operator has no name on a wire.
            return "" if call == "operator" and found[0].upper() != "ENO" else found[0]
        else:
            raise DiagramError("No wire can come from %s." % self._called(ref))
        if pin is not None:
            raise DiagramError("%s has no pin '%s'." % (self._called(ref), pin))
        return formal

    def _page(self, ref: int) -> int:
        """The page of an element, from 1. 0 in a chart without pages."""
        page = plcopen._cfc_page_of(self.by[ref])[0]
        for i, el in enumerate(self.pages):
            if el.get("localId") == page:
                return i + 1
        return 0

    def connect(self, op: dict[str, Any]) -> None:
        source, out_pin = self._end(op.get("from"), "from")
        target, in_pin = self._end(op.get("to"), "to")
        if op.get("negate") is not None and not isinstance(op["negate"], bool):
            raise DiagramError("'negate' is true or false.")
        formal = self._output(source, out_pin)
        holder, point = self._input(target, in_pin)
        if _local(self.by[target].tag) == "block" and holder in _children(self.by[target], "inOutVariables"):
            from_variable = _local(self.by[source].tag) == "inVariable"
            _check_in_out(self._called(target), in_pin or "", formal if from_variable else "x",
                          bool(op.get("negate")) or self.by[source].get("negated") == "true")
        if self._page(source) != self._page(target):
            raise DiagramError("%s is on page %d and %s on page %d. A wire stays on its page; two "
                               "marks of one name join pages." % (
                                   self._called(source), self._page(source), self._called(target),
                                   self._page(target)))
        before = self._cut(point)
        self._wire(source, formal, point)
        _flag(holder, "negated", bool(op.get("negate")))
        self.touched.add(target)
        self.plan.append("Connect %s to %s%s%s." % (
            op["from"], op["to"], ", negated" if op.get("negate") else "",
            ", in place of the wire from %s" % self._called(before) if before is not None else ""))
        if before is not None and not self._users(before):
            self.notes.append("Nothing reads %s (id %d) any more. It is still in the chart; 'remove' "
                              "takes it out." % (self._called(before), before))

    def remove(self, op: dict[str, Any]) -> None:
        ref = self.element(op.get("element"))
        called = self._called(ref)
        for i, point, _ in self._users(ref):
            self._cut(point)
            # A negation belongs to what came in. An open pin has none.
            for holder in self.by[i].iter():
                if point in list(holder):
                    _flag(holder, "negated", False)
            self.touched.add(i)
        for point in [p for p in self.by[ref].iter() if _local(p.tag) == "connectionPointIn"]:
            self._cut(point)
        self._drop(ref)
        self.touched.add(ref)
        self.plan.append("Remove %s (id %d) and its wires." % (called, ref))

    # -- new elements
    def add(self, op: dict[str, Any]) -> dict[str, int]:
        """A piece of chart in the form pou.write_cfc takes, beside what is
        there. Returns the ids its elements got."""
        chart = op.get("chart")
        if not isinstance(chart, dict) or chart.get("pages") is not None:
            raise DiagramError("add needs 'chart', the new elements and the wires between them, in "
                               "the form codesys.pou.write_cfc takes, without 'pages'.")
        page = op.get("page")
        if page is not None and (not self.pages or not isinstance(page, int)
                                 or isinstance(page, bool) or not 1 <= page <= len(self.pages)):
            raise DiagramError("'page' is the number of a page, and the chart has %d." % len(self.pages))
        chart = dict((k, [dict(i) if isinstance(i, dict) else i for i in v] if isinstance(v, list)
                      else v) for k, v in chart.items())
        if self.pages:
            chart["pages"] = self._page_rows()
            for key in plcopen._CFC_LISTS:
                for item in chart.get(key) or []:
                    if isinstance(item, dict) and page is not None:
                        item.setdefault("page", page)
        given = [i for key in plcopen._CFC_LISTS for i in chart.get(key) or []
                 if isinstance(i, dict) and i.get("x") is not None]
        for key in ("jumps", "labels", "returns"):
            if chart.get(key):
                raise DiagramError("'%s' cannot be added to a chart. What a jump or a return leaves "
                                   "out depends on the run order of the whole chart: use "
                                   "codesys.pou.write_cfc." % key)
        for item in [i for key in plcopen._CFC_LISTS for i in chart.get(key) or []]:
            if isinstance(item, dict) and item.get("id") and str(item["id"]).lower() in self.names \
                    and self.names[str(item["id"]).lower()] in self.by:
                raise DiagramError("The chart already has an element called %s." % item["id"])
        plan = plcopen._cfc_plan(chart, self.interfaces)
        self.notes.extend(plan["notes"])
        nodes = plan["nodes"]
        there = [self._node(i) for i, el in self.by.items()
                 if _local(el.tag) != "connector" and not self._is_page(el)]
        if not given:
            # Below everything that is on the page.
            for number in set(n["page"] for n in nodes):
                mine = [n for n in nodes if n["page"] == number]
                low = max([o["y"] + o["h"] for o in there if o["page"] == number] or [-1]) + 1
                down = low - min(n["y"] for n in mine)
                for n in mine:
                    n["y"] += max(0, down)
        for n in nodes:
            outside = plcopen._cfc_outside(n, plan["pages"])
            on = [o for o in there if o["page"] == n["page"] and plcopen._cfc_overlap(n, o)]
            if outside or on:
                raise DiagramError(
                    "%s would stand at x %d, y %d. %s Give 'x' and 'y'." % (
                        n["where"], n["x"], n["y"], outside or "%s is there already."
                        % self._called(on[0]["ref"])))
        base = self.fresh()
        made = _elements(plcopen._cfc_xml(plan), "CFC")
        count = len(plan["pages"])
        first = self._order_at(op.get("order"), len([n for n in nodes if "order" in n
                                                     and n["kind"] in plcopen._CFC_RUN]))
        for el in made:
            if _id_of(el) < count:
                continue
            for c in el.iter():
                for key in ("localId", "refLocalId"):
                    if c.get(key) is not None:
                        c.set(key, str(int(c.get(key)) + base))
                if _local(c.tag) == "pageInfo":
                    c.set("pageId", self.pages[int(c.get("pageId"))].get("localId"))
            if el.get("executionOrderId") is not None:
                el.set("executionOrderId", str(int(el.get("executionOrderId")) - 1 + first))
            self._add(el)
        ids = dict((n["id"], n["n"] + base) for n in nodes if n.get("id"))
        self.names.update((k.lower(), v) for k, v in ids.items())
        said = [n.get("instance") or n.get("type") or n.get("text") for n in nodes
                if n["kind"] == "block"] or [n.get("text") for n in nodes]
        self.plan.append("Add %s." % ", ".join(str(s) for s in said))
        return ids

    def _order_at(self, order: Any, count: int) -> int:
        """Make room for `count` elements in the run order."""
        last = max([self._order(i) for i in self._ordered()] or [0])
        if order is None:
            return last + 1
        if not isinstance(order, int) or isinstance(order, bool) or not 1 <= order <= last + 1:
            raise DiagramError("'order' is a place in the run order, from 1 to %d." % (last + 1))
        for i in self._ordered():
            if self._order(i) >= order:
                self.by[i].set("executionOrderId", str(self._order(i) + count))
        return order

    def _page_rows(self) -> list[dict[str, Any]]:
        out = []
        for el in self.pages:
            data = plcopen._cfc_vendor_data(el, plcopen._CFC_PAGE)
            out.append(dict((k, int(float(data.get(a)))) for k, a in (
                ("width", "width"), ("height", "height"), ("margin", "marginwidth"))))
        return out

    def _node(self, ref: int) -> dict[str, Any]:
        """An element that is there, as the layout of the writer sees it."""
        el, tag = self.by[ref], _local(self.by[ref].tag)
        x, y = self._place(el)
        node: dict[str, Any] = {"ref": ref, "x": x, "y": y, "page": self._page(ref), "kind": tag,
                                "text": self._called(ref)}
        if tag == "block":
            call = _all_text(plcopen._cfc_vendor_data(el, plcopen._CFC_CALL))
            node.update(call=call, type=el.get("typeName") or "", instance=el.get("instanceName") or "",
                        fb=call == "functionblock")
            for key, name in (("ins", "inputVariables"), ("outs", "outputVariables"),
                              ("inouts", "inOutVariables")):
                node[key] = [v.get("formalParameter") or "" for v in _children(el, name)]
        elif tag == "comment":
            node["text"] = _all_text(_find(el, "content"))
        plcopen._cfc_size(node)
        return node

    def _variable(self, side: str, text: str, box: int, row: int) -> int:
        """A variable beside a pin of a box, at the first free place."""
        b, page = self._node(box), self._page(box)
        item: dict[str, Any] = {"id": "v", "expression": text}
        chart: dict[str, Any] = {side: [item]}
        if side == "outputs":
            # The writer wants a wire into it. The wire is put in by the caller.
            chart.update(inputs=[{"id": "w", "expression": "0"}], wires=[{"from": "w", "to": "v"}])
        if self.pages:
            chart["pages"] = self._page_rows()
            item.update(page=page, area="left" if side == "inputs" else "right")
            for other in chart.get("inputs") or []:
                other["page"] = page
        size = {"kind": "input", "text": text}
        plcopen._cfc_size(size)
        if self.pages:
            one = chart["pages"][page - 1]
            x = 2 if side == "inputs" else one["width"] - one["margin"] + 1
        else:
            x = max(0, b["x"] - size["w"] - 2) if side == "inputs" else b["x"] + b["w"] + 2
        there = [self._node(i) for i, el in self.by.items()
                 if _local(el.tag) != "connector" and not self._is_page(el)]
        y = b["y"] + b["first"] + row
        while [o for o in there if o["page"] == page
               and plcopen._cfc_overlap(dict(size, x=x, y=y), o)]:
            y += 1
        item.update(x=x, y=y)
        plan = plcopen._cfc_plan(chart, None)
        el = [e for e in _elements(plcopen._cfc_xml(plan), "CFC")
              if _local(e.tag) == ("inVariable" if side == "inputs" else "outVariable")][0]
        for point in el.iter():
            for c in list(point):
                if _local(c.tag) == "connection":
                    point.remove(c)
        ref = self.fresh()
        el.set("localId", str(ref))
        for c in el.iter():
            if _local(c.tag) == "pageInfo":
                c.set("pageId", self.pages[page - 1].get("localId"))
        if side == "outputs":
            # Right behind the box it takes the value from.
            el.set("executionOrderId", str(self._order_at((self._order(box) or 0) + 1, 1)))
        self._add(el)
        return ref

    # -- one pin
    def bind(self, op: dict[str, Any]) -> None:
        if (op.get("block") is None) == (op.get("element") is None):
            raise DiagramError("bind takes 'block' and 'pin', or 'element' for a variable.")
        if "to" not in op:
            raise DiagramError("bind needs 'to': a variable, a value, or null for nothing.")
        text, negated = _value(op["to"], "to")
        if op.get("element") is not None:
            if op.get("pin") is not None:
                raise DiagramError("'pin' goes with 'block'.")
            self._bind_element(self.element(op["element"]), text, negated)
            return
        ref, pin = self.element(op["block"], "block"), op.get("pin")
        el = self.by[ref]
        if _local(el.tag) != "block" or not isinstance(pin, str) or not pin.strip():
            raise DiagramError("bind needs 'block', a box, and 'pin', the name of one of its pins.")
        pin = pin.strip()
        outs = [v.get("formalParameter") or "" for v in _children(el, "outputVariables")]
        if pin.upper() in [p.upper() for p in outs] and pin.upper() not in [
                (v.get("formalParameter") or "").upper() for v in _children(el, "inputVariables")]:
            self._bind_output(ref, pin, text, negated)
        else:
            self._bind_input(ref, pin, text, negated)
        self.plan.append("Bind %s.%s to %s." % (
            self._called(ref), pin, ("NOT " if negated else "") + text if text is not None else "nothing"))

    def _bind_input(self, ref: int, pin: str, text: str | None, negated: bool) -> None:
        holder, point = self._input(ref, pin)
        if holder in _children(self.by[ref], "inOutVariables"):
            _check_in_out(self._called(ref), pin, text, negated)
        self.touched.add(ref)
        refs = [int(c.get("refLocalId")) for c in point if _local(c.tag) == "connection"]
        source = self._through(refs[0])[0] if refs else None
        own = source is not None and _local(self.by[source].tag) == "inVariable" \
            and len(self._users(source)) == 1
        _flag(holder, "negated", negated)
        if own and text is not None:
            _flag(self.by[source], "negated", False)
            self._rename(source, text)
            return
        self._cut(point)
        if own:
            self._drop(source)
            self.touched.add(source)
        if text is not None:
            el = self.by[ref]
            rows = _children(el, "inputVariables") + _children(el, "inOutVariables")
            self._wire(self._variable("inputs", text, ref, rows.index(holder)), text, point)

    def _bind_output(self, ref: int, pin: str, text: str | None, negated: bool) -> None:
        if negated or (text is not None and not _is_target(text)):
            raise DiagramError("Pin %s of %s is an output: 'to' is the variable it is written to."
                               % (pin, self._called(ref)))
        formal = self._output(ref, pin)
        users = [i for i, _, _ in self._users(ref, formal)]
        written = [i for i in users if _local(self.by[i].tag) == "outVariable"]
        others = [i for i in users if i not in written]
        if text is None and others:
            raise DiagramError("Pin %s of %s goes on to %s, so it is not open when its variable goes. "
                               "Use 'remove' for the variable, or 'connect' to put another wire into "
                               "what reads the pin." % (pin, self._called(ref), ", ".join(
                                   "%s (id %d)" % (self._called(i), i) for i in others)))
        if len(written) > 1:
            raise DiagramError("Pin %s of %s is written to several variables. Name the one to change "
                               "as 'element': %s." % (pin, self._called(ref), ", ".join(
                                   "%d (%s)" % (i, self._called(i)) for i in written)))
        if written and text is not None:
            self._rename(written[0], text)
        elif written:
            self._cut(_find(self.by[written[0]], "connectionPointIn"))
            self._drop(written[0])
            self.touched.add(written[0])
        elif text is not None:
            row = [v.get("formalParameter") or "" for v in _children(self.by[ref], "outputVariables")]
            made = self._variable("outputs", text, ref, [p.upper() for p in row].index(pin.upper()))
            self._wire(ref, formal, _find(self.by[made], "connectionPointIn"))

    def _rename(self, ref: int, text: str) -> None:
        _find(self.by[ref], "expression").text = text
        self.touched.add(ref)
        if _local(self.by[ref].tag) == "inVariable":
            # The connector names the variable it comes from.
            for i, _, connector in self._users(ref):
                self.touched.add(i)
                for c in self.by[connector].iter():
                    if _local(c.tag) == "connection":
                        c.set("formalParameter", text)

    def _bind_element(self, ref: int, text: str | None, negated: bool) -> None:
        el, was = self.by[ref], self._called(ref)
        tag = _local(el.tag)
        if tag not in ("inVariable", "outVariable") or text is None:
            raise DiagramError("'element' is the id of a variable and 'to' what stands there "
                               "instead. 'remove' takes an element out.")
        if tag == "outVariable":
            if negated or not _is_target(text):
                raise DiagramError("%s is written: 'to' is a variable." % was)
        else:
            for i, point, _ in self._users(ref):
                for var in _children(self.by[i], "inOutVariables"):
                    if point in list(var):
                        _check_in_out(self._called(i), var.get("formalParameter") or "", text, negated)
            _flag(el, "negated", negated)
        self._rename(ref, text)
        self.plan.append("Change %s (id %d) to %s." % (was, ref, ("NOT " if negated else "") + text))

    def add_block(self, op: dict[str, Any]) -> None:
        kind, instance, inputs, outputs, _ = _block_of(op, self.faces, self.notes)
        for key in ("title", "comment", "at", "input", "output"):
            if op.get(key) is not None:
                raise DiagramError("'%s' is for a diagram with networks." % key)
        # The names inside this piece of chart are made up here, and every
        # variable is an element of its own: a variable that is called like
        # one of them would be taken for a pin.
        taken = set(self.names) | set(
            str(v).lower() for v in list(inputs.values()) + list(outputs.values()))
        serial = 0

        def made_up() -> str:
            nonlocal serial
            serial += 1
            while "new_%d" % serial in taken:
                serial += 1
            return "new_%d" % serial
        ident = made_up()
        box = {"id": ident, "type": kind, "instance": instance}
        for key in ("x", "y"):
            if op.get(key) is not None:
                box[key] = op[key]
        chart: dict[str, Any] = {"blocks": [box], "inputs": [], "outputs": [], "wires": []}
        for pin, value in inputs.items():
            text, negated = _value(value, "inputs.%s" % pin)
            row = {"id": made_up(), "expression": text}
            chart["inputs"].append(row)
            wire: dict[str, Any] = {"from": row["id"], "to": "%s.%s" % (ident, pin)}
            if negated:
                wire["negate"] = True
            chart["wires"].append(wire)
        for pin, value in outputs.items():
            text, negated = _value(value, "outputs.%s" % pin)
            if negated or text is None or not _is_target(text):
                raise DiagramError("outputs.%s is the variable the pin is written to." % pin)
            row = {"id": made_up(), "expression": text}
            chart["outputs"].append(row)
            chart["wires"].append({"from": "%s.%s" % (ident, pin), "to": row["id"]})
        self.add({"chart": chart, "page": op.get("page"), "order": op.get("order")})
        for key in ("blocks", "inputs", "outputs"):
            for row in chart[key]:
                self.names.pop(row["id"], None)
        if op.get("declare") is not False:
            self.declares.append((instance, kind))

    def finish(self) -> dict[str, Any]:
        for i, was in self.old.items():
            if i in self.touched:
                continue
            if i not in self.by or self._sign(self.by[i]) != was:
                raise DiagramError("The element %d was changed and is not named by an operation. "
                                   "Nothing was written." % i)
        for i, el in self.by.items():
            if i in self.fed and _local(el.tag) != "block" and not self._fed(el):
                raise DiagramError(
                    "%s (id %d) would be left without the wire that went into it, and CODESYS does "
                    "not import a chart with such an element. Remove it in the same change, or "
                    "connect it." % (self._called(i), i))
        new = sorted(self._problems() - self.problems_before)
        if new:
            raise DiagramError("%s Change or remove that in the same call." % " ".join(new))
        ordered = self._ordered()
        left = [i for i in self.order_before if i in self.by]
        if left != [i for i in ordered if i in self.old]:
            raise DiagramError("The run order of elements no operation names was changed. Nothing "
                               "was written.")
        if len(left) != len(self.order_before):
            # No holes where an element was.
            first = min(self._order(i) for i in ordered) if ordered else 1
            for k, i in enumerate(ordered):
                self.by[i].set("executionOrderId", str(min(first, 1) + k))
        rank = dict((i, k) for k, i in enumerate(ordered))
        for i in sorted(self.touched | (set(self.by) - set(self.old))):
            if i not in rank:
                continue
            for c in self.by[i].iter():
                if _local(c.tag) == "connection":
                    source = self._through(int(c.get("refLocalId")))[0]
                    if source in rank and rank[source] > rank[i]:
                        self.notes.append(
                            "%s runs before %s, which feeds it, so it uses the value of the cycle "
                            "before. 'order' on an added element places it in the run order."
                            % (self._called(i), self._called(source)))
        here = [self.places[i] for i in self.touched if i in self.places and i in self.by]
        gone = [p for i, p in self.places.items() if i not in self.by and i in self.touched]
        return {"places": sorted(set(here + gone)), "removed": sorted(set(gone))}


# ---------------------------------------------------------------------------
# What only the project holds
# ---------------------------------------------------------------------------
# Numbers CODESYS gives anew, and what it works out from the rest.
_NATIVE_DERIVED = ("Id", "FBDValid", "ILValid", "Type", "Address", "SymbolComment", "Fixed", "LValue",
                   "Boolean", "IsInstance", "InputParam", "OutputParam", "BranchCounter", "ValidIds",
                   "Modifiable", "ProcessValue")


def _flat(el: ET.Element, path: str = "") -> list[str]:
    name = el.get("Name") or ""
    if name in _NATIVE_DERIVED:
        return []
    path = "%s/%s" % (path, name) if name else path
    if not len(el):
        return ["%s=%s" % (path, (el.text or "").strip())]
    out = []
    for i, c in enumerate(el):
        out.extend(_flat(c, "%s[%d]" % (path, i) if el.tag.startswith(("List", "Array", "Dict")) else path))
    return out


def _flat_json(value: Any, path: str = "") -> list[str]:
    if isinstance(value, dict):
        out = []
        for key in sorted(value):
            if key != "Id" and value[key] not in (None, "", False):
                out.extend(_flat_json(value[key], "%s/%s" % (path, key)))
        return out
    if isinstance(value, list):
        out = []
        for i, v in enumerate(value):
            out.extend(_flat_json(v, "%s[%d]" % (path, i)))
        return out
    return ["%s=%s" % (path, value)]


def native_view(text: str) -> dict[str, Any]:
    """The native export of a program, in parts that can be compared:
    `networks` or `items`, one list of 'field=value' each, and `rest`, what
    the program has beside its diagram and its declaration."""
    try:
        root = ET.fromstring(text.lstrip("\ufeff").encode("utf-8"))
    except ET.ParseError as exc:
        raise DiagramError("The native export is not XML: %s" % exc)
    meta = body = obj = None
    for el in root.iter():
        if el.get("Name") == "MetaObject" and meta is None:
            meta = el
        elif el.get("Name") == "Object" and obj is None:
            obj = el
    for el in obj if obj is not None else ():
        if el.get("Name") == "Implementation":
            body = el
    if meta is None or body is None:
        raise DiagramError("The native export is of a shape this does not know.")
    out: dict[str, Any] = {"networks": None, "items": None, "rest": []}
    for el in meta:
        if el.get("Name") in ("Properties", "EmbeddedTypeGuids"):
            out["rest"].extend(_flat(el))
    for el in obj:
        if el.get("Name") not in ("Implementation", "Interface", "UniqueIdGenerator",
                                  "ChildObjectGuids"):
            out["rest"].extend(_flat(el))
    for el in body:
        name = el.get("Name")
        if name == "NetworkList":
            out["networks"] = [_flat(c) for c in el]
        elif name == "ModelJson":
            try:
                model = json.loads(el.text or "{}")
            except ValueError as exc:
                raise DiagramError("The ladder in the native export cannot be read (%s)." % exc)
            out["networks"] = [_flat_json(n) for n in model.get("Networks") or []]
            out["rest"].extend(_flat_json(dict((k, v) for k, v in model.items() if k != "Networks")))
        elif name == "Items":
            out["items"] = _native_items(el)
        else:
            out["rest"].extend(_flat(el))
    return out


def _native_items(el: ET.Element) -> list[tuple[str, list[tuple[int, int]]]]:
    """(text, the places of the elements it is about) for every element and
    wire of a chart. A wire is told by its two ends."""
    rows = [c for outer in el for c in outer] if len(el) == 1 and not el[0].get("Type") else list(el)
    pins: dict[str, tuple[str, tuple[int, int]]] = {}
    pages: dict[str, str] = {}
    texts = []
    for item in rows:
        own = dict((c.get("Name"), c) for c in item)
        if "SourcePinId" in own:
            continue
        bounds = (own["Bounds"].text or "") if "Bounds" in own else ""
        numbers = [int(b) for b in re.findall(r"-?\d+", bounds)] + [-1, -1]
        place = (numbers[0], numbers[1])
        flat = "\n".join(_flat(item))
        mine = [c for c in item if c.get("Name") == "Id"]
        if "MarginWidth" in own and mine:
            pages[mine[0].text or ""] = flat
        for path, c in _with_path(item, ""):
            if c.get("Name") == "Id":
                pins[c.text or ""] = ("%s of %s" % (path, flat), place)
        texts.append((item, flat, place))
    out = []
    for item, flat, place in texts:
        for c in item:
            if c.get("Name") == "OwningPageId":
                flat = flat.replace("OwningPageId=%s" % (c.text or "").strip(),
                                    "OwningPageId=(%s)" % pages.get((c.text or "").strip(), ""))
        flat = re.sub(r"ConnectedSrcConnMarkId=-?\d+", "", flat)
        out.append((flat, [place]))
    for item in rows:
        own = dict((c.get("Name"), c) for c in item)
        if "SourcePinId" not in own:
            continue
        ends = [pins.get((own[k].text or "").strip(), ("nothing", (-1, -1)))
                for k in ("SourcePinId", "DestPinId")]
        flat = [f for f in _flat(item) if "PinId=" not in f]
        out.append(("wire %s\nfrom %s\nto %s" % ("\n".join(flat), ends[0][0], ends[1][0]),
                    [ends[0][1], ends[1][1]]))
    return out


def _with_path(el: ET.Element, path: str):
    for i, c in enumerate(el):
        here = "%s/%s%s" % (path, c.get("Name") or "", "" if c.get("Name") else i)
        yield here, c
        yield from _with_path(c, here)


def _field(row: str) -> tuple[str, str]:
    path, _, value = row.partition("=")
    return path.rsplit("/", 1)[-1], value


def not_carried(view: dict[str, Any], lang: str, kept: list[int] | None) -> list[str]:
    """What is in the program and not in its PLCopenXML, for the networks
    (by number) that stay. Found on CODESYS V3.5 SP22, SP20 and SP19 by
    changing each field and sending the program round."""
    word, out = _WORD.get(lang, "chart"), []
    for row in view["rest"]:
        field, value = _field(row)
        if field == "NetworkListComment" and value:
            out.append("The diagram has a comment of its own ('%s')." % value[:60])
        if field == "DefaultViewMode" and value and value.lower() != "fbd":
            out.append("The program is a network list shown as %s. An import would make another kind "
                       "of object of it." % value.upper())
    for number in kept or []:
        rows = view["networks"][number - 1] if view["networks"] is not None else []
        fields = [_field(r) for r in rows]
        if ("OutCommented", "True") in fields:
            out.append("%s %d is commented out, and its content is not in the export."
                       % (word.capitalize(), number))
        if ("ILActive", "True") in fields:
            out.append("%s %d is shown as instruction list." % (word.capitalize(), number))
        for row in rows:
            path, _, value = row.partition("=")
            if value and re.search(r"/(Operand|OutVariable|Instance|OutputItems\[\d+\]|"
                                   r"OutputItems/OutputItems\[\d+\])/Comment$", path):
                out.append("%s %d has a comment at a variable ('%s')."
                           % (word.capitalize(), number, value[:60]))
                break
    return out


# What a new value on a pin changes in the native export: the value, its
# negation or edge, and the entry of a pin that comes or goes. The
# PLCopenXML holds all of it, and there every element and attribute of the
# diagram is compared with what was sent. So these are not looked at again
# here, and every other field of a network that was bound has to stay.
_BOUND_FIELDS = ("Operand", "Expression", "Flags", "Extensible", "$type", "Name", "Modifier",
                 "Negated", "Edge", "Storage", "OutputItems", "InputItems", "InputFlags")
_BOUND_CHART = ("Text", "Negated", "PretendsToBeConnected")


def _beside(rows: list[str], fields: tuple) -> dict[str, int]:
    """How often each row stands there, without the numbers in lists and
    without `fields`. An empty value is the same as none."""
    out: dict[str, int] = {}
    for row in rows:
        path, _, value = row.partition("=")
        path = re.sub(r"\[\d+\]", "[]", path)
        if value in ("", "False", "0") or path.rsplit("/", 1)[-1].replace("[]", "") in fields:
            continue
        out["%s=%s" % (path, value)] = out.get("%s=%s" % (path, value), 0) + 1
    return out


def _unexplained(x: list[str], y: list[str], fields: tuple) -> list[str]:
    a, b = _beside(x, fields), _beside(y, fields)
    return sorted(set(_field(r)[0] for r in set(a) | set(b) if a.get(r) != b.get(r)))


def native_differences(before: dict[str, Any], after: dict[str, Any], result: "Edited") -> list[str]:
    """What an edit changed that no operation named, by the native exports
    from before and after. Empty when nothing."""
    out = []
    a, b = list(before["rest"]), list(after["rest"])
    lost = [r for r in a if r not in b]
    if lost or sorted(a) != sorted(b):
        names = sorted(set(_field(r)[0] for r in (lost or [r for r in b if r not in a])))
        out.append("The program has other settings than before: %s." % ", ".join(names or ["order"]))
    if before["networks"] is not None:
        word = _WORD.get(result.language, "network")
        if after["networks"] is None:
            return out + ["CODESYS made another kind of diagram of it."]
        if len(after["networks"]) != result.count:
            return out + ["It should have %d %ss and has %d."
                          % (result.count, word, len(after["networks"]))]
        for old, new, touched in result.kept:
            if "body" in touched:
                fields = _unexplained(
                    before["networks"][old - 1], after["networks"][new - 1],
                    _BOUND_FIELDS + tuple(t.capitalize() for t in touched if t != "body"))
                if fields:
                    out.append("%s %d has more that is not as it was than the operations name: %s."
                               % (word.capitalize(), old, ", ".join(fields[:6])))
                continue
            drop = tuple("/%s=" % t.capitalize() for t in touched)
            x = [r for r in before["networks"][old - 1] if not r.startswith(drop)] if drop \
                else before["networks"][old - 1]
            y = [r for r in after["networks"][new - 1] if not r.startswith(drop)] if drop \
                else after["networks"][new - 1]
            if x != y:
                fields = sorted(set(_field(r)[0] for r in set(x) ^ set(y)))
                out.append("%s %d, which no operation names, is not as it was: %s."
                           % (word.capitalize(), old, ", ".join(fields[:6])))
    if before["items"] is not None:
        if after["items"] is None:
            return out + ["CODESYS made another kind of diagram of it."]
        have = [t for t, _ in after["items"]]
        lost = []
        for text, places in before["items"]:
            if text in have:
                have.remove(text)
            else:
                lost.append((text, places))
        for text, places in lost:
            if [p for p in places if p in result.places and p not in result.removed]:
                # An element an operation names, or a wire of it: what the
                # operation does not do to it has to stay.
                twins = [t for t in have if (text.startswith("wire"), places) in [
                    (t.startswith("wire"), p) for u, p in after["items"] if u == t]]
                fields = [_unexplained(_own(text), _own(t), _BOUND_CHART) for t in twins]
                if fields and [] not in fields:
                    out.append("%s at x %d, y %d has more that is not as it was than the operations "
                               "name: %s." % (("A wire" if text.startswith("wire") else "An element",)
                                              + places[-1] + (", ".join(fields[0][:6]),)))
            elif not [p for p in places if p in result.places]:
                out.append("An element at x %d, y %d, which no operation names, is not as it was."
                           % places[0] if not text.startswith("wire") else
                           "A wire at x %d, y %d, which no operation names, is not as it was."
                           % places[-1])
    return out


def _own(text: str) -> list[str]:
    """The rows of an element, or of a wire without its two ends."""
    if text.startswith("wire "):
        text = text[len("wire "):].split("\nfrom ", 1)[0]
    return text.split("\n")


# ---------------------------------------------------------------------------
# The edit
# ---------------------------------------------------------------------------
class Edited:
    """What `edit` made."""

    def __init__(self, **kw: Any):
        self.language: str = kw["language"]
        self.xml: str = kw["xml"]
        self.plan: list[str] = kw["plan"]
        self.notes: list[str] = kw["notes"]
        # The declaration with the new instances, or None when it stays.
        self.declaration: str | None = kw["declaration"]
        # (number before, number after, what was changed in it)
        self.kept: list[tuple[int, int, list[str]]] = kw["kept"]
        self.count: int | None = kw["count"]
        # Where the elements of a chart stood that were changed or removed,
        # and where those stood that are gone.
        self.places: list[tuple[int, int]] = kw["places"]
        self.removed: list[tuple[int, int]] = kw["removed"]

    def same(self, sent: str, kept: str) -> list[str]:
        return plcopen.cfc_same(sent, kept) if self.language == "CFC" else plcopen.diagram_same(sent, kept)


def types_asked(xml: str, operations: Any, name: str | None = None) -> list[str]:
    """The types whose pins an edit needs from the project."""
    file, out = _File(xml, name), []
    wanted: list[Any] = []
    for op in operations if isinstance(operations, list) else []:
        if not isinstance(op, dict):
            continue
        if op.get("op") == "add_block":
            wanted.append(op.get("type"))
        elif op.get("op") == "add":
            wanted.extend(plcopen.cfc_types(op.get("chart")))
        elif op.get("op") == "bind" and file.content is not None:
            ref = str(op.get("block") or "").strip().lower()
            wanted.extend(el.get("typeName") for el in file.content if _local(el.tag) == "block"
                          and ref in (el.get("localId"), (el.get("instanceName") or "").lower()))
    for kind in wanted:
        if isinstance(kind, str) and _TYPE_NAME.match(kind.strip()) \
                and kind.strip().upper() not in CFC_OPERATORS and kind.strip().upper() not in CFC_BLOCKS \
                and kind.strip().lower() not in [o.lower() for o in out]:
            out.append(kind.strip())
    return out


def edit(xml: str, operations: Any, name: str | None = None, declaration: str | None = None,
         native: dict[str, Any] | None = None, interfaces: dict[str, Any] | None = None) -> Edited:
    """Apply the operations, in order, to an export. Raises DiagramError
    when one of them cannot be done, and NotCarried when the program holds
    something that would be lost; nothing is half done then, because
    nothing is written here.

    The number of a network counts as it stands when the operation runs.
    The id of an element is the one pou.read_diagram gave, throughout."""
    file = _File(xml, name)
    if file.lang == "SFC":
        raise DiagramError(
            "A sequential function chart is not changed in parts: its steps, branches and actions "
            "depend on each other. Read it with codesys.pou.read_diagram, change `sequence` and "
            "write it with codesys.pou.write_sfc.")
    if file.lang not in ("LD", "FBD", "CFC") or file.content is None:
        raise DiagramError("The program has no ladder, function block or continuous function chart "
                           "(language: %s)." % file.lang)
    if not isinstance(operations, list) or not operations:
        raise DiagramError("'operations' is a list with at least one operation.")
    faces = _faces(interfaces)
    work: Any = _Chart(file, faces, interfaces) if file.lang == "CFC" else \
        _Networks(file, native, faces)
    for i, op in enumerate(operations):
        what = op.get("op") if isinstance(op, dict) else None
        try:
            if what not in OPS:
                raise DiagramError("'op' is one of: %s." % ", ".join(OPS))
            if what in NETWORK_OPS and file.lang == "CFC":
                raise DiagramError("A continuous function chart has no networks. It takes: bind, "
                                   "add_block, %s." % ", ".join(CHART_OPS))
            if what in CHART_OPS and file.lang != "CFC":
                raise DiagramError("%s is for a continuous function chart. This diagram takes: bind, "
                                   "add_block, %s." % (what, ", ".join(NETWORK_OPS)))
            unknown = sorted(str(k) for k in op if k != "op" and k not in _KEYS[what])
            if unknown:
                raise DiagramError("%s has no %s. It takes: %s."
                                   % (what, ", ".join(unknown), ", ".join(_KEYS[what])))
            getattr(work, what)(op)
        except RecursionError:
            raise DiagramError("operations[%d]: this is nested too deep." % i)
        except DiagramError as exc:
            raise DiagramError("operations[%d]%s: %s" % (i, " (%s)" % what if what in OPS else "", exc))
    done = work.finish()
    if native is not None:
        kept = [old for old, _, _ in done.get("kept") or []]
        missing = not_carried(native, file.lang, kept)
        if missing:
            raise NotCarried(
                "%s CODESYS does not write this into PLCopenXML, which is the way a diagram is "
                "changed here, so it would be lost. Nothing was written. Change the diagram in the "
                "CODESYS editor, or take this out there first." % " ".join(missing))
    text = declaration
    for instance, kind in work.declares:
        if declaration is None:
            raise DiagramError("The declaration could not be read, so %s cannot be declared. Pass "
                               "declare: false and declare it yourself." % instance)
        there = declared(text or "").get(instance.lower())
        if there is None:
            text = declare(text or "", instance, kind)
            work.plan.append("Declare %s : %s." % (instance, kind))
        elif there.lower().split(".")[-1] == kind.lower().split(".")[-1]:
            work.notes.append("%s was declared already, as %s." % (instance, there))
        else:
            raise DiagramError("%s is declared already, as %s. Give the instance another name."
                               % (instance, there))
    return Edited(language=file.lang, xml=file.text(), plan=work.plan, notes=work.notes,
                  declaration=text if text != declaration else None, kept=done.get("kept") or [],
                  count=done.get("count"), places=done.get("places") or [],
                  removed=done.get("removed") or [])
