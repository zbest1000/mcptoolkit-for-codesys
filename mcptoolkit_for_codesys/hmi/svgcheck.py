"""The check a custom SVG symbol has to pass before it is used.

An SVG file can carry scripts, links to other files and to the network,
and entity tricks that make a parser read local files or use all memory.
A symbol needs none of that, so this is an allow-list: a short list of
shape elements, a short list of attributes and a strict form for every
value. Anything else is refused with the reason and what to do about it.
Nothing is ever cleaned or dropped silently: a file that is refused stays
refused until its author changes it.

The text is read with the XML parser of the standard library (expat), not
with pattern matching. A DOCTYPE ends the reading at once, so no entity
is ever declared or expanded, and no external entity is ever fetched.

A symbol colours itself by role, not by colour: `currentColor` or
`var(--line)` is the equipment line colour, `var(--state)` is the fill
that tells stopped from running, greys are kept as they are. A colour
other than a grey is refused, because on an ISA-101 screen colour belongs
to alarms.
"""
from __future__ import annotations

import re
from html import escape
from typing import Any
from xml.parsers import expat

from . import symbols, tokens

SVG_NS = "http://www.w3.org/2000/svg"
MAX_CHARS = 30000
MAX_ELEMENTS = 400
MAX_DEPTH = 12
MAX_PROBLEMS = 12

_NUM = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
_NUMBER = re.compile(r"^%s$" % _NUM)
_NUMBERS = re.compile(r"^\s*%s(?:[\s,]+%s)*\s*$" % (_NUM, _NUM))
_PATH = re.compile(r"^\s*[Mm][MmLlHhVvCcSsQqTtAaZz0-9eE+\-.,\s]*$")
# One transform, then more of them, each after a comma or white space. The
# separator is never optional between two items, so a list that ends in
# something else is refused at once instead of being tried in every split.
_ONE_TRANSFORM = (r"(?:translate|rotate|scale|matrix|skewX|skewY)\s*\(\s*%s(?:[\s,]+%s){0,5}\s*\)"
                  % (_NUM, _NUM))
_TRANSFORM = re.compile(r"^\s*%s(?:(?:\s*,\s*|\s+)%s)*\s*$" % (_ONE_TRANSFORM, _ONE_TRANSFORM))
# No attribute but path data and a point list is long, and no number has
# this many digits. Both are refused before a pattern is tried on them.
MAX_VALUE_CHARS = 2000
MAX_DIGITS = 40
_LONG_NUMBER = re.compile(r"\d{%d}" % (MAX_DIGITS + 1))
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,40}$")
_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_NAME = re.compile(r"^[a-z][a-z0-9_]{1,39}$")

PAINT_ROLES = ("none", "currentColor", "var(--line)", "var(--state)")

_GEOMETRY = {
    "path": ("d",), "rect": ("x", "y", "width", "height", "rx", "ry"),
    "circle": ("cx", "cy", "r"), "ellipse": ("cx", "cy", "rx", "ry"),
    "line": ("x1", "y1", "x2", "y2"), "polyline": ("points",), "polygon": ("points",),
    "g": (), "svg": ("viewBox", "width", "height", "version", "preserveAspectRatio"),
}
_PAINT = ("fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-linecap",
          "stroke-linejoin", "stroke-dasharray", "stroke-miterlimit", "stroke-opacity",
          "opacity")
_COMMON = ("id", "transform") + _PAINT
ELEMENTS = tuple(_GEOMETRY)

_WHY_NOT = {
    "script": "A symbol runs no script.",
    "foreignObject": "A symbol holds no HTML.",
    "image": "A symbol shows no other picture: draw it with shapes.",
    "use": "A symbol refers to nothing: repeat the shape instead.",
    "a": "A symbol has no links.",
    "style": "A symbol has no style sheet: put fill and stroke on the shapes.",
    "text": "A symbol has no text: the screen writes the tag and the state word.",
    "tspan": "A symbol has no text: the screen writes the tag and the state word.",
    "linearGradient": "A symbol has no gradient: an ISA-101 screen is flat.",
    "radialGradient": "A symbol has no gradient: an ISA-101 screen is flat.",
    "filter": "A symbol has no filter effect: an ISA-101 screen has no shadow or glow.",
    "animate": "A symbol does not move.", "animateTransform": "A symbol does not move.",
    "animateMotion": "A symbol does not move.", "set": "A symbol does not move.",
    "defs": "A symbol defines nothing to refer to: draw each shape where it is.",
    "metadata": "Remove the metadata block of the drawing program.",
    "title": "Remove <title>: the symbol's name is given with it.",
    "desc": "Remove <desc>: the symbol's name is given with it.",
}


class SvgRefused(ValueError):
    """A custom symbol that is refused. `problems` lists every reason."""

    def __init__(self, problems: list[str]):
        ValueError.__init__(self, "The SVG is refused, and nothing of it is used. "
                            + " ".join(problems))
        self.problems = problems


class _Stop(Exception):
    pass


def _paint_problem(name: str, value: str) -> str | None:
    if value in PAINT_ROLES:
        return None
    if _HEX.match(value):
        digits = value[1:]
        if len(digits) == 3:
            digits = "".join(c * 2 for c in digits)
        if digits[0:2].lower() == digits[2:4].lower() == digits[4:6].lower():
            return None
        return ("%s=\"%s\" is a colour. A symbol is grey: use currentColor for the "
                "outline, var(--state) for the fill that shows the state, none, or a "
                "grey such as #BFBFBF. Colour belongs to alarms." % (name, value))
    return ("%s=\"%s\" is not allowed. Use none, currentColor, var(--line), "
            "var(--state) or a grey as #RRGGBB." % (name, _short(value)))


def _short(value: str) -> str:
    value = value.replace("\n", " ")
    return value if len(value) <= 40 else value[:37] + "..."


def _value_problem(element: str, name: str, value: str) -> str | None:
    """Why this attribute value is refused, or None."""
    if name not in ("d", "points") and len(value) > MAX_VALUE_CHARS:
        return ("%s has %d characters. An attribute other than `d` and `points` has at most "
                "%d." % (name, len(value), MAX_VALUE_CHARS))
    if _LONG_NUMBER.search(value):
        return ("%s=\"%s\" holds a number of more than %d digits."
                % (name, _short(value), MAX_DIGITS))
    if name in ("fill", "stroke"):
        return _paint_problem(name, value)
    if name == "d":
        return None if _PATH.match(value) else (
            "d=\"%s\" is not path data: it starts with M and holds path letters and "
            "numbers only." % _short(value))
    if name == "points":
        return None if _NUMBERS.match(value) else (
            "points=\"%s\" is not a list of numbers." % _short(value))
    if name == "transform":
        return None if _TRANSFORM.match(value) else (
            "transform=\"%s\" is not allowed. Use translate, rotate, scale, matrix, "
            "skewX or skewY with numbers." % _short(value))
    if name == "id":
        return None if _ID.match(value) else (
            "id=\"%s\" is not a plain name of letters, digits, - and _." % _short(value))
    if name == "viewBox":
        return None if _NUMBERS.match(value) else "viewBox=\"%s\" is not four numbers." % _short(value)
    if name == "fill-rule":
        return None if value in ("nonzero", "evenodd") else "fill-rule is nonzero or evenodd."
    if name == "stroke-linecap":
        return None if value in ("butt", "round", "square") else \
            "stroke-linecap is butt, round or square."
    if name == "stroke-linejoin":
        return None if value in ("miter", "round", "bevel") else \
            "stroke-linejoin is miter, round or bevel."
    if name == "stroke-dasharray":
        return None if value == "none" or _NUMBERS.match(value) else \
            "stroke-dasharray=\"%s\" is not a list of numbers." % _short(value)
    if name == "version":
        return None if value in ("1.0", "1.1", "1.2", "2.0") else "version=\"%s\" is not known." % _short(value)
    if name == "preserveAspectRatio":
        return None if re.match(r"^[A-Za-z]{1,12}(?: [A-Za-z]{1,8})?$", value) else \
            "preserveAspectRatio=\"%s\" is not allowed." % _short(value)
    # Every other allowed attribute is one plain number, without a unit.
    return None if _NUMBER.match(value.strip()) else (
        "%s=\"%s\" is not a plain number. Give lengths without a unit." % (name, _short(value)))


def _attribute_reason(element: str, name: str) -> str:
    low = name.lower()
    if low.startswith("on"):
        return "%s on <%s> is an event handler. A symbol runs no script." % (name, element)
    if low in ("href", "xlink:href", "src"):
        return "%s on <%s> is a link. A symbol refers to nothing outside itself." % (name, element)
    if low == "style":
        return ("style on <%s> is not allowed: write fill, stroke and stroke-width as "
                "attributes of their own." % element)
    if low == "class":
        return "class on <%s> is not allowed: there is no style sheet." % element
    return ("%s is not an attribute a symbol may have on <%s>. Allowed: %s."
            % (name, element, ", ".join(_GEOMETRY.get(element, ()) + _COMMON)))


def read_svg(text: Any) -> dict[str, Any]:
    """Read `text` as a symbol. Returns {ok, problems, view_box, elements,
    nodes}. `problems` is empty for a symbol that can be used; `nodes` is
    then the content as this module read it."""
    problems: list[str] = []
    nodes: list[tuple] = []
    state = {"depth": 0, "count": 0, "root": False, "view_box": None, "closed": False}

    def add(problem: str) -> None:
        if problem not in problems:
            problems.append(problem)
        if len(problems) >= MAX_PROBLEMS:
            problems.append("There are more problems; these are the first %d." % MAX_PROBLEMS)
            raise _Stop()

    def result() -> dict[str, Any]:
        return {"ok": not problems, "problems": problems, "view_box": state["view_box"],
                "elements": state["count"], "nodes": nodes if not problems else []}

    if not isinstance(text, str):
        problems.append("The SVG is given as text.")
        return result()
    if len(text) > MAX_CHARS:
        problems.append("The SVG has %d characters. A symbol has at most %d: simplify the "
                        "drawing, or export it as plain SVG without editor data."
                        % (len(text), MAX_CHARS))
        return result()
    if not text.strip():
        problems.append("The SVG is empty.")
        return result()
    if "\x00" in text:
        problems.append("The SVG holds a NUL character.")
        return result()

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    try:
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    except (AttributeError, expat.ExpatError):  # pragma: no cover -- old expat
        pass

    def doctype(*_args: Any) -> None:
        problems.append("The SVG has a DOCTYPE. A DOCTYPE can declare entities that make "
                        "a reader open files or use all memory, so reading stopped "
                        "there. Remove the <!DOCTYPE ...> line.")
        raise _Stop()

    def entity(*_args: Any) -> None:
        problems.append("The SVG declares an entity. Entities are not read. Remove the "
                        "declaration and write the text out.")
        raise _Stop()

    def comment(_data: str) -> None:
        add("The SVG has a comment. Remove comments: nothing unread is kept in a symbol.")

    def instruction(target: str, _data: str) -> None:
        add("The SVG has a processing instruction <?%s ...?>. Remove it." % _short(target))

    def cdata() -> None:
        add("The SVG has a CDATA section. Remove it: a symbol holds shapes only.")

    def chars(data: str) -> None:
        if data.strip():
            add("The SVG has text (%r). A symbol holds shapes only: the screen writes "
                "the tag and the state word." % _short(data.strip()))

    def start(name: str, attrs: dict[str, str]) -> None:
        space, _, local = name.rpartition(" ")
        state["count"] += 1
        state["depth"] += 1
        state["root"] = True
        if state["closed"]:
            add("The SVG has more than one root element.")
        if state["count"] > MAX_ELEMENTS:
            problems.append("The SVG has more than %d elements. Simplify the drawing."
                            % MAX_ELEMENTS)
            raise _Stop()
        if state["depth"] > MAX_DEPTH:
            problems.append("The SVG is nested more than %d levels deep. Flatten the groups."
                            % MAX_DEPTH)
            raise _Stop()
        if space != SVG_NS:
            if not space and local in ELEMENTS:
                add("<%s> has no namespace. The root element needs "
                    "xmlns=\"%s\"." % (local, SVG_NS))
            else:
                add("<%s> is not an SVG element (namespace %r). Export as plain SVG "
                    "without editor data." % (local, _short(space)))
            nodes.append(("start", local, {}))
            return
        if local not in ELEMENTS:
            add("<%s> is not allowed. %s Allowed elements: %s."
                % (local, _WHY_NOT.get(local, "A symbol is made of shapes only."),
                   ", ".join(ELEMENTS)))
            nodes.append(("start", local, {}))
            return
        if state["depth"] == 1:
            if local != "svg":
                add("The root element is <%s>. It has to be <svg>." % local)
        elif local == "svg":
            add("An <svg> inside the <svg> is not allowed. Use <g>.")
        kept = {}
        allowed = _GEOMETRY[local] + _COMMON
        for key, value in attrs.items():
            if " " in key:
                add("%s on <%s> is an attribute of another namespace (%s). Remove it."
                    % (key.rpartition(" ")[2], local, _short(key.rpartition(" ")[0])))
                continue
            if key not in allowed:
                add(_attribute_reason(local, key))
                continue
            problem = _value_problem(local, key, value)
            if problem:
                add("<%s> %s" % (local, problem))
                continue
            kept[key] = value.strip()
        if local == "svg" and state["depth"] == 1:
            box = [float(n) for n in re.split(r"[\s,]+", kept.get("viewBox", "").strip()) if n] \
                if "viewBox" in kept else []
            if len(box) != 4:
                add("The <svg> needs viewBox=\"0 0 WIDTH HEIGHT\": ports are given in "
                    "its units.")
            elif box[0] != 0 or box[1] != 0 or not (10 <= box[2] <= 2000) \
                    or not (10 <= box[3] <= 2000):
                add("The viewBox is %s. It has to start at 0 0 and be from 10 to 2000 "
                    "units wide and high." % kept["viewBox"])
            else:
                state["view_box"] = [box[2], box[3]]
        nodes.append(("start", local, kept))

    def end(name: str) -> None:
        state["depth"] -= 1
        if state["depth"] == 0:
            state["closed"] = True
        nodes.append(("end", name.rpartition(" ")[2]))

    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = entity
    parser.UnparsedEntityDeclHandler = entity
    parser.NotationDeclHandler = entity
    parser.CommentHandler = comment
    parser.ProcessingInstructionHandler = instruction
    parser.StartCdataSectionHandler = cdata
    parser.CharacterDataHandler = chars
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(text, True)
    except _Stop:
        return result()
    except expat.ExpatError as exc:
        problems.append("The SVG is not well-formed XML: %s. Nothing of it is used."
                        % str(exc))
        return result()
    if not state["root"]:
        problems.append("The SVG has no element.")
    elif not any(n[0] == "start" and n[1] not in ("svg", "g") for n in nodes):
        problems.append("The SVG draws nothing: it has no shape.")
    return result()


def check_svg(text: Any) -> list[str]:
    """Why `text` is refused as a symbol. Empty when it can be used."""
    return read_svg(text)["problems"]


def custom_symbol(name: Any, svg: Any, ports: Any = None, kind: str = "passive") -> dict[str, Any]:
    """A custom symbol, checked: {name, kind, svg, view_box, ports}. `ports`
    is {port: {"x": .., "y": .., "dir": "left" | "right" | "up" | "down"}}
    in viewBox units. Raises SvgRefused with every problem; the text is
    never changed."""
    problems: list[str] = []
    if not isinstance(name, str) or not _NAME.match(name):
        problems.append("The symbol name %r is not allowed: lower case letters, digits "
                        "and _, starting with a letter, 2 to 40 characters." % (name,))
    elif name in symbols.SYMBOLS:
        problems.append("The name %s is a symbol of the built-in set. Pick another name."
                        % name)
    if kind not in symbols.KINDS:
        problems.append("kind %r is not one of: %s." % (kind, ", ".join(symbols.KINDS)))
    read = read_svg(svg)
    problems.extend(read["problems"])
    box = read["view_box"]
    clean: dict[str, dict[str, Any]] = {}
    if ports is not None and not isinstance(ports, dict):
        problems.append("ports is an object: {name: {x, y, dir}}.")
    for port, spot in (ports or {}).items() if isinstance(ports, dict) else ():
        if not isinstance(port, str) or not _ID.match(port):
            problems.append("The port name %r is not a plain name." % (port,))
            continue
        if not isinstance(spot, dict) or set(spot) - {"x", "y", "dir"} \
                or spot.get("dir") not in symbols.DIRECTIONS \
                or any(isinstance(spot.get(k), bool) or not isinstance(spot.get(k), (int, float))
                       for k in ("x", "y")):
            problems.append("The port %s needs x, y (numbers) and dir (left, right, up or "
                            "down), got %r." % (port, spot))
            continue
        if box and not (0 <= spot["x"] <= box[0] and 0 <= spot["y"] <= box[1]):
            problems.append("The port %s at (%g, %g) is outside the viewBox of %g by %g."
                            % (port, spot["x"], spot["y"], box[0], box[1]))
            continue
        clean[port] = {"x": spot["x"], "y": spot["y"], "dir": spot["dir"]}
    if problems:
        raise SvgRefused(problems)
    return {"name": name, "kind": kind, "svg": svg, "view_box": box, "ports": clean,
            "nodes": read["nodes"]}


def render(symbol: dict[str, Any], size: int = 96, state: str | None = "off",
           palette: Any = None) -> str:
    """A checked custom symbol as the SVG that goes to the image pool, with
    its roles turned into the colours of the palette. The output is written
    by this module from what it read: no text of the file is passed on."""
    pal = palette if isinstance(palette, dict) else tokens.palette(palette)
    roles = {"currentColor": pal["line"], "var(--line)": pal["line"],
             "var(--state)": pal["equip_on"] if state == "on" else pal["equip_off"]}
    width, height = symbol["view_box"]
    out = []
    for node in symbol["nodes"]:
        if node[0] == "end":
            out.append("</%s>" % node[1])
            continue
        _kind, tag, attrs = node
        attrs = dict(attrs)
        if tag == "svg":
            attrs = {"xmlns": SVG_NS, "viewBox": "0 0 %g %g" % (width, height),
                     "width": "%d" % size, "height": "%d" % int(size * height / width + 0.5)}
        for key in ("fill", "stroke"):
            if key in attrs:
                attrs[key] = roles.get(attrs[key], attrs[key])
        out.append("<%s%s>" % (tag, "".join(' %s="%s"' % (k, escape(v, quote=True))
                                             for k, v in attrs.items())))
    return "".join(out)
