"""The helper program of an HMI: Structured Text made from the screen
description.

A visualization element can show a variable, hide itself by an expression
and move by a whole number. Everything else a page needs is worked out by
one small program that the build writes and calls from a task:

- a value as REAL, whatever its type (`rV1 := TO_REAL(GVL.iCount);`),
- the place of a pointer in pixels (`iP1`), from a value and its range,
- which of several states shows (`iS1`: the first that is TRUE wins),
- how many alarm conditions of a priority are on (`iAlarms1` to 4).

It only reads the variables of the plant. A command is written by the
visualization itself, which may write a variable of a program where
another program may not.

The program is written again on every build, so it says at its top that it
is not to be edited. Every line is noted with the page and the widget it
serves: a compiler message about the program is led back to that widget.

The idea of one generated helper program per HMI follows
johannesPettersson80/codesys-mcp-toolkit (MIT licence). The code, the
variable set and the confirmation are ours.
"""
from __future__ import annotations

from typing import Any

DEFAULT_NAME = "PRG_HMI"
NOTE = ("(* Made by codesys.hmi.build from the screen description. It is written again "
        "on every build: change the description, not this program. *)")


REAL_MAX = 3.4e38


def st_real(value: Any) -> str:
    """A number as a REAL literal: always with a decimal point, and with
    an exponent where Python writes one (1.0E-7). A number that is not
    finite has no literal: ValueError."""
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError("%r is not a number a REAL can hold." % (value,))
    text = repr(number)
    if "e" in text:
        mantissa, exponent = text.split("e")
        if "." not in mantissa:
            mantissa += ".0"
        return "%sE%d" % (mantissa, int(exponent))
    if "." not in text:
        text += ".0"
    return text


def st_string(text: str) -> str:
    """A text as a STRING literal: `'` and `$` are written with a `$`, and
    a line break or a tab as $R, $N or $T."""
    out = str(text).replace("$", "$$").replace("'", "$'")
    out = out.replace("\r", "$R").replace("\n", "$N").replace("\t", "$T")
    return "'" + out + "'"


def st_value(value: Any) -> str:
    """A value of a mode or a command as ST."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return st_real(value)
    return str(value)


class Helper:
    """Collects what the pages need and writes the program."""

    def __init__(self, name: str = DEFAULT_NAME) -> None:
        self.name = name
        self._vars: list[tuple[str, str, str | None, dict[str, Any]]] = []
        self._body: list[tuple[str, dict[str, Any]]] = []
        self._keys: dict[tuple, str] = {}
        self._count: dict[str, int] = {}
        self.commands: list[dict[str, Any]] = []
        self._fixed: dict[str, tuple[str, str | None]] = {}
        self.where: dict[str, Any] = {}

    # ---- naming ---------------------------------------------------------
    def _new(self, prefix: str) -> str:
        self._count[prefix] = self._count.get(prefix, 0) + 1
        return "%s%d" % (prefix, self._count[prefix])

    def _declare(self, name: str, kind: str, init: str | None = None) -> None:
        self._vars.append((name, kind, init, dict(self.where)))

    def _line(self, text: str) -> None:
        self._body.append((text, dict(self.where)))

    def path(self, name: str) -> str:
        return "%s.%s" % (self.name, name)

    @property
    def used(self) -> bool:
        return bool(self._vars)

    # ---- what a page can ask for ------------------------------------------
    def fixed(self, name: str, kind: str, init: str | None = None) -> str:
        """A variable with a name of its own, declared once."""
        if name not in self._fixed:
            self._fixed[name] = (kind, init)
            self._declare(name, kind, init)
        return self.path(name)

    def real(self, variable: str) -> str:
        """`variable` as a REAL, for a value whose type is not known."""
        key = ("real", variable)
        if key not in self._keys:
            name = self._new("rV")
            self._declare(name, "REAL")
            self._line("%s := TO_REAL(%s);" % (name, variable))
            self._keys[key] = name
        return self.path(self._keys[key])

    def offset(self, variable: str, low: float, high: float, length: int,
               negative: bool = False) -> str:
        """Where a pointer stands on a scale of `length` pixels: 0 at `low`,
        `length` at `high`, never outside. `negative` counts upwards on the
        screen, where y grows downwards."""
        key = ("offset", variable, float(low), float(high), int(length), bool(negative))
        if key not in self._keys:
            name = self._new("iP")
            self._declare(name, "INT")
            span = float(high) - float(low)
            if span == 0:
                span = 1.0
            self._line("%s := %sREAL_TO_INT(LIMIT(0.0, (TO_REAL(%s) - %s) / %s, 1.0) * %s);"
                       % (name, "-" if negative else "", variable, st_real(low), st_real(span),
                          st_real(length)))
            self._keys[key] = name
        return self.path(self._keys[key])

    def flag(self, expression: str) -> str:
        """A BOOL that is TRUE while `expression` is."""
        key = ("flag", expression)
        if key not in self._keys:
            name = self._new("xB")
            self._declare(name, "BOOL")
            self._line("%s := %s;" % (name, expression))
            self._keys[key] = name
        return self.path(self._keys[key])

    def select(self, conditions: list[str], name: str | None = None) -> str:
        """An INT that is 1 for the first condition that is TRUE, 2 for the
        second, and 0 when none is."""
        key = ("select", tuple(conditions), name)
        if key not in self._keys:
            made = name or self._new("iS")
            self._declare(made, "INT")
            if not conditions:
                self._line("%s := 0;" % made)
            else:
                rows = []
                for i, condition in enumerate(conditions):
                    rows.append("%s %s THEN\n\t%s := %d;"
                                % ("IF" if i == 0 else "ELSIF", condition, made, i + 1))
                rows.append("ELSE\n\t%s := 0;\nEND_IF" % made)
                self._line("\n".join(rows))
            self._keys[key] = made
        return self.path(self._keys[key])

    def count(self, conditions: list[str], name: str | None = None) -> str:
        """An INT that counts the conditions that are TRUE."""
        key = ("count", tuple(conditions), name)
        if key not in self._keys:
            made = name or self._new("iC")
            self._declare(made, "INT")
            total = " + ".join("BOOL_TO_INT(%s)" % c for c in conditions) or "0"
            self._line("%s := %s;" % (made, total))
            self._keys[key] = made
        return self.path(self._keys[key])

    def assign(self, name: str, kind: str, expression: str) -> str:
        """A named variable that takes `expression` every cycle."""
        key = ("assign", name)
        if key not in self._keys:
            self._declare(name, kind)
            self._line("%s := %s;" % (name, expression))
            self._keys[key] = name
        return self.path(name)

    def command(self, variable: str, action: str = "tap", value: Any = None,
                text: str = "") -> int:
        """A command that runs after it was confirmed. Returns its number:
        the confirmation dialog is opened with it and runs the command
        when OK is pressed. `action` is tap (TRUE while OK is held), set,
        reset, toggle or write (`value`).

        The command is run by the dialog, not by this program: a
        visualization may write a variable of a program, another program
        may not."""
        for row in self.commands:
            if (row["variable"], row["action"], row["value"]) == (variable, action, value):
                return row["number"]
        number = len(self.commands) + 1
        self.commands.append({"number": number, "variable": variable, "action": action,
                              "value": value, "text": text, "where": dict(self.where)})
        return number

    def command_code(self) -> tuple[str, str]:
        """(what OK does when it is pressed, what it does when it is let
        go), as Structured Text for the confirmation dialog. The second is
        empty when no command is a tap."""
        down, up = [], []
        for row in self.commands:
            var, action, n = row["variable"], row["action"], row["number"]
            if action in ("tap", "set"):
                down.append("\t%d: %s := TRUE;" % (n, var))
            elif action == "reset":
                down.append("\t%d: %s := FALSE;" % (n, var))
            elif action == "toggle":
                down.append("\t%d: %s := NOT %s;" % (n, var, var))
            else:
                down.append("\t%d: %s := %s;" % (n, var, st_value(row["value"])))
            if action == "tap":
                up.append("\t%d: %s := FALSE;" % (n, var))

        def case(rows: list[str]) -> str:
            return "CASE iCommand OF\n%s\nEND_CASE" % "\n".join(rows) if rows else ""
        return case(down), case(up)

    def text(self) -> dict[str, Any]:
        """{name, declaration, implementation, lines}: `lines` maps a line
        number of the declaration ("d12") or of the implementation ("i7")
        to the page and widget it serves."""
        lines: dict[str, dict[str, Any]] = {}
        decl = ["PROGRAM %s" % self.name, "VAR", "\t" + NOTE]
        for name, kind, init, where in self._vars:
            decl.append("\t%s : %s%s;" % (name, kind, " := %s" % init if init is not None else ""))
            if where:
                lines["d%d" % len(decl)] = where
        decl.append("END_VAR")
        body: list[str] = []
        for text, where in self._body:
            first = len(body) + 1
            body.extend(text.split("\n"))
            if where:
                for n in range(first, len(body) + 1):
                    lines["i%d" % n] = where
        variables = {name: {"type": kind, "where": where}
                     for name, kind, _init, where in self._vars}
        return {"name": self.name, "declaration": "\n".join(decl),
                "implementation": "\n".join(body) if body else ";", "lines": lines,
                "variables": variables,
                "commands": [{k: v for k, v in row.items() if k != "where"}
                             for row in self.commands]}


class Inline(Helper):
    """For a page with an interface, such as a faceplate that takes its
    equipment as `inst`. A program cannot see the variables of a page, so
    nothing goes through the helper program here: what a component asks
    for comes back as an expression that stands in the element itself.
    Commands that are asked about first are numbered the same way and run
    in a confirmation dialog of the page's own."""

    @property
    def used(self) -> bool:
        return False

    def fixed(self, name: str, kind: str, init: str | None = None) -> str:
        raise ValueError("A page with an interface has no variables of its own in the "
                         "helper program.")

    def real(self, variable: str) -> str:
        return "TO_REAL(%s)" % variable

    def offset(self, variable: str, low: float, high: float, length: int,
               negative: bool = False) -> str:
        span = float(high) - float(low)
        if span == 0:
            span = 1.0
        return "%sREAL_TO_INT(LIMIT(0.0, (TO_REAL(%s) - %s) / %s, 1.0) * %s)" % (
            "-" if negative else "", variable, st_real(low), st_real(span), st_real(length))

    def flag(self, expression: str) -> str:
        return "(%s)" % expression

    def select(self, conditions: list[str], name: str | None = None) -> str:
        expression = "0"
        for i in range(len(conditions) - 1, -1, -1):
            expression = "SEL(%s, %s, %d)" % (conditions[i], expression, i + 1)
        return expression

    def count(self, conditions: list[str], name: str | None = None) -> str:
        return "(%s)" % (" + ".join("BOOL_TO_INT(%s)" % c for c in conditions) or "0")

    def assign(self, name: str, kind: str, expression: str) -> str:
        return "(%s)" % expression
