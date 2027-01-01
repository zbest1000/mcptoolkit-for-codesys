"""A planned page with live values: what each element shows for a set of
variable values.

CODESYS draws a visualization as designed, without values. To see, and to
test, what a page shows in a given state, the bindings of the planned
elements are worked out here from values read with `online.read`: which
elements are hidden, which carry their alarm colours, what a text reads
and where a pointer stands. The result is elements again, so the same
renderer draws them.

Only the expressions this layer writes are understood: a variable, NOT,
AND, OR, a comparison with a number, and brackets. Anything else raises
ValueError, so a state is never guessed.
"""
from __future__ import annotations

import re
from typing import Any

from . import check
from .. import visu_svg

_TOKEN = re.compile(r"\s*(?:(<>|<=|>=|=|<|>|\(|\))|(-?\d+(?:\.\d+)?)|([A-Za-z_][\w.]*))")
_KEYS = ("text_variable", "variable", "alarm_variable", "invisible_variable",
         "move_x_variable", "move_y_variable")


def variables(elements: list[dict[str, Any]]) -> list[str]:
    """Every variable the bindings of the elements read."""
    out: list[str] = []
    for el in elements:
        for key in _KEYS:
            for path in check._vars_in(el.get(key)):
                if path not in out:
                    out.append(path)
    return out


def _number(value: Any) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if "#" in text:                       # INT#3, REAL#50, 16#1F as CODESYS writes them
        head, text = text.split("#", 1)
        if head.isdigit():
            return float(int(text, int(head)))
    if text.upper() in ("TRUE", "FALSE"):
        return 1.0 if text.upper() == "TRUE" else 0.0
    return float(text)


def evaluate(expression: str, values: dict[str, Any]) -> Any:
    """The value of a binding expression. Raises ValueError for a variable
    without a value and for an expression this layer does not write."""
    tokens: list[tuple[str, Any]] = []
    at = 0
    text = expression.strip()
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m:
            raise ValueError("The expression %r is not one this layer writes." % expression)
        at = m.end()
        if m.group(1):
            tokens.append(("op", m.group(1)))
        elif m.group(2):
            tokens.append(("num", float(m.group(2))))
        else:
            word = m.group(3)
            if word.upper() in ("NOT", "AND", "OR"):
                tokens.append(("op", word.upper()))
            elif word.upper() in ("TRUE", "FALSE"):
                tokens.append(("num", 1.0 if word.upper() == "TRUE" else 0.0))
            else:
                lookup = {k.lower(): v for k, v in values.items()}
                if word.lower() not in lookup:
                    raise ValueError("There is no value for %s." % word)
                tokens.append(("num", _number(lookup[word.lower()])))
    pos = [0]

    def peek() -> tuple[str, Any] | None:
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def take() -> tuple[str, Any]:
        pos[0] += 1
        return tokens[pos[0] - 1]

    def atom() -> float:
        tok = peek()
        if tok is None:
            raise ValueError("The expression %r ends early." % expression)
        take()
        if tok == ("op", "("):
            value = either()
            if peek() != ("op", ")"):
                raise ValueError("The expression %r lacks a bracket." % expression)
            take()
            return value
        if tok == ("op", "NOT"):
            return 0.0 if atom() else 1.0
        if tok[0] == "num":
            return tok[1]
        raise ValueError("The expression %r is not one this layer writes." % expression)

    def compare() -> float:
        left = atom()
        tok = peek()
        if tok and tok[0] == "op" and tok[1] in ("=", "<>", "<", ">", "<=", ">="):
            take()
            right = atom()
            return 1.0 if {"=": left == right, "<>": left != right, "<": left < right,
                           ">": left > right, "<=": left <= right,
                           ">=": left >= right}[tok[1]] else 0.0
        return left

    def both() -> float:
        value = compare()
        while peek() == ("op", "AND"):
            take()
            other = compare()
            value = 1.0 if value and other else 0.0
        return value

    def either() -> float:
        value = both()
        while peek() == ("op", "OR"):
            take()
            other = both()
            value = 1.0 if value or other else 0.0
        return value

    result = either()
    if pos[0] != len(tokens):
        raise ValueError("The expression %r is not one this layer writes." % expression)
    return result


def _format(text: str, value: Any) -> str:
    def fill(m: "re.Match[str]") -> str:
        kind = m.group(4).lower()
        spec = "%" + (m.group(1) or "") + (m.group(2) or "") \
            + ("." + m.group(3) if m.group(3) else "")
        if kind == "s":
            shown = str(value)
            # CODESYS reads a string back in quotes.
            if len(shown) >= 2 and shown[0] == shown[-1] and shown[0] in "'\"":
                shown = shown[1:-1]
            return shown
        if kind in "feg":
            return (spec + kind) % _number(value)
        return (spec + "d") % int(round(_number(value)))
    from .text import PLACEHOLDER
    return PLACEHOLDER.sub(fill, text, count=1).replace("%%", "%")


def state(elements: list[dict[str, Any]], values: dict[str, Any]) -> list[dict[str, Any]]:
    """The elements as they show with `values`: {name, visible, alarm, text,
    dx, dy} for each, in order. `alarm` is None for an element without an
    alarm colour."""
    out = []
    for el in elements:
        row: dict[str, Any] = {"name": el.get("name"), "visible": True, "alarm": None,
                               "text": el.get("text"), "dx": 0, "dy": 0}
        if el.get("invisible_variable"):
            row["visible"] = not evaluate(el["invisible_variable"], values)
        if el.get("alarm_variable"):
            row["alarm"] = bool(evaluate(el["alarm_variable"], values))
        if el.get("text_variable") and isinstance(el.get("text"), str):
            lookup = {k.lower(): v for k, v in values.items()}
            name = el["text_variable"].strip()
            if name.lower() in lookup:
                row["text"] = _format(el["text"], lookup[name.lower()])
        if isinstance(row["text"], str) and "%t[" in row["text"]:
            # The time of the panel is not a value of the program: its
            # place is shown, in the form the page asks for.
            row["text"] = re.sub(r"%t\[([^\]]*)\]",
                                 lambda m: re.sub(r"[A-Za-z]", "-", m.group(1)), row["text"])
        for key, axis in (("move_x_variable", "dx"), ("move_y_variable", "dy")):
            if el.get(key):
                row[axis] = int(round(evaluate(el[key], values)))
        out.append(row)
    return out


def apply(elements: list[dict[str, Any]], values: dict[str, Any]) -> list[dict[str, Any]]:
    """The elements to draw for `values`: hidden ones left out, alarm
    colours and texts put in, pointers moved."""
    out = []
    for el, row in zip(elements, state(elements, values)):
        if not row["visible"]:
            continue
        shown = dict(el)
        if row["alarm"]:
            for key, alarm_key in (("fill_color", "alarm_fill_color"),
                                   ("frame_color", "alarm_frame_color"),
                                   ("color", "alarm_color")):
                if el.get(alarm_key):
                    shown[key] = el[alarm_key]
        if row["text"] is not None:
            shown["text"] = row["text"]
            shown.pop("text_variable", None)
        if row["dx"] or row["dy"]:
            if shown.get("points"):
                shown["points"] = [[p[0] + row["dx"], p[1] + row["dy"]] for p in shown["points"]]
            else:
                shown["x"] = shown.get("x", 0) + row["dx"]
                shown["y"] = shown.get("y", 0) + row["dy"]
        out.append(shown)
    return out


def svg(elements: list[dict[str, Any]], values: dict[str, Any], name: str = "") -> str:
    """The page as an SVG picture for `values`."""
    return visu_svg.render(apply(elements, values), name)
