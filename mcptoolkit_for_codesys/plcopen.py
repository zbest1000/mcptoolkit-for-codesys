"""Ladder, function block diagram, sequential and continuous function chart
as PLCopenXML.

CODESYS has no scripting calls for the content of a graphical program, but
it imports and exports PLCopenXML. This module writes that XML from a small
JSON description and reads exported XML back into one.

Checked against CODESYS V3.5 SP22, SP20 and SP19: what is written here
imports, compiles and runs in simulation.

The layout CODESYS accepts for a continuous function chart (a connector per
wire) and for SFC branches and step actions was worked out by
johannesPettersson80/codesys-mcp-toolkit (MIT licence). The code here is
written separately.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any
from xml.sax.saxutils import escape, quoteattr

NS = "http://www.plcopen.org/xml/tc6_0200"
XHTML = "http://www.w3.org/1999/xhtml"
POS = '<position x="0" y="0"/>'
RIGHT_RAIL = 2147483646

POU_TYPES = {"program": "program", "function_block": "functionBlock"}

# The power input and output of the standard function blocks in a rung.
POWER_PINS = {
    "TON": ("IN", "Q"), "TOF": ("IN", "Q"), "TP": ("IN", "Q"),
    "R_TRIG": ("CLK", "Q"), "F_TRIG": ("CLK", "Q"),
    "CTU": ("CU", "Q"), "CTD": ("CD", "Q"), "SR": ("SET1", "Q1"), "RS": ("SET", "Q1"),
}
COIL_KINDS = ("normal", "negated", "set", "reset")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class DiagramError(ValueError):
    """The description cannot be turned into a diagram."""


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value).strip()


_NOT = re.compile(r"(?:NOT\b|!)\s*(.*)$", re.IGNORECASE | re.DOTALL)
# A variable as it is read or written: a name with members, indexes and
# dereferences, or a direct address.
_VARIABLE = re.compile(r"^(?:%[IQM][XBWDL]?\d+(?:\.\d+)*"
                       r"|[A-Za-z_]\w*(?:\^|\.[A-Za-z_]\w*|\[[^\[\]]*\])*)$")
# A variable that can take a value: not an input address.
_TARGET = re.compile(r"^(?:%[QM][XBWDL]?\d+(?:\.\d+)*"
                     r"|[A-Za-z_]\w*(?:\^|\.[A-Za-z_]\w*|\[[^\[\]]*\])*)$")


def _negation(text: str) -> str | None:
    """What stands behind a leading NOT or !, without one pair of brackets
    around it. None when the text does not start with a negation."""
    found = _NOT.match(text)
    if not found:
        return None
    rest = found.group(1).strip()
    if rest.startswith("(") and rest.endswith(")"):
        depth = 0
        for i, ch in enumerate(rest):
            depth += 1 if ch == "(" else -1 if ch == ")" else 0
            if depth == 0 and i < len(rest) - 1:
                break
        else:
            rest = rest[1:-1].strip()
    return rest


def _split_not(value: Any, where: str | None = None,
               problems: list[str] | None = None) -> tuple[str, bool]:
    """(variable, negated). 'NOT x' and '!x' are the variable x, negated.
    A negation of anything that is not one variable is a problem: written
    as it stands it would be a variable with NOT in its name."""
    text = _text(value)
    rest = _negation(text)
    if rest is None:
        return text, False
    if _is_variable(rest):
        return rest, True
    if problems is not None:
        problems.append("%s: '%s' negates something that is not one variable. Use {not: ...} "
                        "or a NOT box." % (where, text))
    return text, False


def _is_operand(text: str) -> bool:
    return bool(re.match(r"^[A-Za-z_][\w.\[\],]*$", text))


def _is_variable(text: str) -> bool:
    return _is_operand(text) or bool(_VARIABLE.match(text))


def _is_target(text: str) -> bool:
    return _is_operand(text) or bool(_TARGET.match(text))


class _Ids:
    def __init__(self, start: int = 1):
        self.next = start

    def take(self) -> int:
        self.next += 1
        return self.next - 1


def _conn(ends: list[tuple[int, str | None]]) -> str:
    out = ""
    for ref, pin in ends:
        out += '<connection refLocalId="%d"%s/>' % (
            ref, " formalParameter=%s" % quoteattr(pin) if pin else "")
    return "<connectionPointIn>%s</connectionPointIn>" % out


def _in_variable(ids: _Ids, expression: str, negated: bool = False) -> tuple[int, str]:
    i = ids.take()
    return i, '<inVariable localId="%d"%s>%s<connectionPointOut/><expression>%s</expression></inVariable>' % (
        i, ' negated="true"' if negated else "", POS, escape(expression))


# ---------------------------------------------------------------------------
# Ladder
# ---------------------------------------------------------------------------
# The files are written the way CODESYS V3.5 SP22, SP20 and SP19 export
# them (tests/fixtures/diagrams): a comment and a title element in front of
# every rung, the label of a rung between the two, a second output of a box
# as a variable on the pin. That a ladder and a function block diagram can
# be read back as the description they were written from, and edited by
# writing them again, was shown by johannesPettersson80/codesys-mcp-toolkit
# (MIT licence). The code here is written separately.
_LD_RUNG_KEYS = ("title", "comment", "label", "logic", "coils", "coil", "jump", "return")
_LD_BLOCK_KEYS = ("block", "instance", "inputs", "input", "output", "outputs")
_LD_CONTACT_KEYS = ("contact", "negated", "edge")
_FBD_NET_KEYS = ("title", "comment", "label", "expr", "assign", "store", "jump", "return")
_FBD_BLOCK_KEYS = ("block", "instance", "inputs", "output", "outputs", "pins")
_EDGES = ("rising", "falling")
# CODESYS numbers what is in network n of a function block diagram from
# n * 10 000 000 000.
FBD_RANGE = 10000000000


def _unknown_keys(node: dict, allowed: tuple, where: str, problems: list[str]) -> None:
    unknown = sorted(str(k) for k in node if k not in allowed)
    if unknown:
        problems.append("%s: unknown key%s %s. Known: %s." % (
            where, "" if len(unknown) == 1 else "s", ", ".join(unknown), ", ".join(allowed)))


def _raise(problems: list[str]) -> None:
    if problems:
        raise DiagramError(" ".join(problems))


def _head(ids: _Ids, net: dict, where: str, problems: list[str], always: bool) -> str:
    """The comment, label and title in front of a network, in the order
    CODESYS exports them."""
    title, comment, label = net.get("title"), net.get("comment"), net.get("label")
    for key, value in (("title", title), ("comment", comment), ("label", label)):
        if value is not None and not isinstance(value, str):
            problems.append("%s.%s is not a text." % (where, key))
            return ""
    out = ""
    if label is not None:
        if not _NAME.match(label):
            problems.append("%s.label: '%s' is not a name: letters, digits and _ only."
                            % (where, label))
        out = '<label localId="%d" label=%s>%s</label>' % (ids.take(), quoteattr(label), POS)
    if not (title or comment or always):
        return out
    c, t = ids.take(), ids.take()
    return (
        '<comment localId="%d" height="0" width="0">%s<content><xhtml xmlns="%s">%s</xhtml>'
        '</content></comment>' % (c, POS, XHTML, escape(comment or ""))
        + out
        + '<vendorElement localId="%d">%s<alternativeText><xhtml xmlns="%s">%s</xhtml>'
          '</alternativeText><addData><data name="http://www.3s-software.com/plcopenxml/'
          'fbdelementtype" handleUnknown="implementation"><ElementType xmlns="">networktitle'
          '</ElementType></data></addData></vendorElement>' % (t, POS, XHTML, escape(title or "")))


def _box_pins(node: dict, main: str | None, wired: bool, where: str,
              problems: list[str], spell: Any = None) -> list[tuple[str, str | None]]:
    """The output pins of a box as (name, variable written on the pin).
    Pin names do not differ by case: Q and q are one pin."""
    spell = spell or (lambda pin, side: pin)
    given = node.get("outputs")
    if given is None:
        given = {}
    if not isinstance(given, dict):
        problems.append("%s.outputs is an object of pin names and the variables they are "
                        "written to." % where)
        given = {}
    on_pin: dict[str, Any] = {}
    for pin, target in given.items():
        if not pin or not isinstance(pin, str) or isinstance(target, (dict, list)) \
                or target is None or not _text(target):
            problems.append("%s.outputs.%s needs the variable the pin is written to." % (where, pin))
            continue
        if _negation(_text(target)) is not None:
            problems.append("%s.outputs.%s: '%s' is not a variable. A pin is written to a "
                            "variable." % (where, pin, _text(target)))
        if pin.upper() in on_pin:
            problems.append("%s.outputs.%s: the pin is there twice. Pin names do not differ "
                            "by case." % (where, pin))
            continue
        on_pin[pin.upper()] = (spell(pin, "out"), target)
    if wired and main.upper() in on_pin:
        problems.append("%s: output %s carries the signal on and cannot be written to a "
                        "variable on the pin as well." % (where, main))
    names = [main] + [name for key, (name, _) in on_pin.items() if key != main.upper()]
    shown = node.get("pins")
    if shown is not None:
        if not isinstance(shown, list) or not all(isinstance(p, str) and p for p in shown) \
                or len(set(p.upper() for p in shown)) != len(shown):
            problems.append("%s.pins is the list of output pins the box shows, each once." % where)
        else:
            listed = [p.upper() for p in shown]
            missing = [p for p in names if p.upper() not in listed
                       and (p.upper() != main.upper() or wired or p.upper() in on_pin)]
            if missing:
                problems.append("%s.pins leaves out %s, which the box uses." % (where, ", ".join(missing)))
            names = [spell(p, "out") for p in shown]
    return [(p, _text(on_pin[p.upper()][1]) if p.upper() in on_pin else None) for p in names]


def _box(local_id: int, type_name: str, instance: str | None,
         inputs: list[tuple[str, list[tuple[int, str | None]], bool, str | None]],
         outputs: list[tuple[str, str | None]], call_type: str | None = None) -> str:
    out = '<block localId="%d" typeName=%s%s>%s<inputVariables>' % (
        local_id, quoteattr(type_name),
        " instanceName=%s" % quoteattr(instance) if instance else "", POS)
    for pin, ends, negated, edge in inputs:
        out += '<variable formalParameter=%s%s%s>%s</variable>' % (
            quoteattr(pin), ' negated="true"' if negated else "",
            ' edge="%s"' % edge if edge else "", _conn(ends))
    out += "</inputVariables><inOutVariables/><outputVariables>"
    for pin, target in outputs:
        if target is None:
            out += "<variable formalParameter=%s><connectionPointOut/></variable>" % quoteattr(pin)
        else:
            # A variable written from a pin, as CODESYS exports it.
            out += ("<variable formalParameter=%s><connectionPointOut><expression>%s</expression>"
                    "</connectionPointOut></variable>" % (quoteattr(pin), escape(target)))
    out += "</outputVariables>"
    if call_type:
        # As CODESYS exports it. Without it the import guesses and warns.
        out += ('<addData><data name="http://www.3s-software.com/plcopenxml/fbdcalltype" '
                'handleUnknown="implementation"><CallType xmlns="">%s</CallType></data></addData>'
                % call_type)
    return out + "</block>"


def _box_head(node: dict, keys: tuple, where: str, problems: list[str]) -> tuple[str, str | None]:
    _unknown_keys(node, keys, where, problems)
    type_name = _text(node["block"]) if not isinstance(node["block"], (dict, list)) else ""
    if not type_name:
        problems.append("%s.block needs the name of the operator, function or function block." % where)
    instance = node.get("instance")
    if instance is not None and (not isinstance(instance, str) or not instance.strip()):
        problems.append("%s.instance is the name of the declared instance." % where)
        instance = None
    return type_name, instance


def _fbd_main(type_name: str, instance: str | None) -> str | None:
    """The output a box passes on when 'output' names none. None for a
    function block whose first output is neither Q nor Q1: it has to be
    named."""
    if not instance:
        return "Out1"
    known = CFC_BLOCKS.get(type_name.upper())
    if known is None:
        return "Q"
    return known[1][0] if known[1][0] in ("Q", "Q1") else None


def _box_spelling(type_name: str) -> Any:
    """Pin names of a standard function block as they are declared, so
    that `in` is written as IN. Other names are left as given."""
    known = CFC_BLOCKS.get(type_name.upper())

    def spell(pin: str, side: str) -> str:
        if known is not None:
            for name in known[0 if side == "in" else 1]:
                if name.upper() == pin.upper():
                    return name
        return pin
    return spell


def _box_known(node: dict, type_name: str, instance: str | None, where: str,
               problems: list[str], rung: tuple[str, str] | None = None) -> None:
    """A box of an operator or a standard function block, checked against
    what is known about it: an operator has no instance, takes In1, In2,
    ... and as many of them as it can, and has one result; a standard
    function block needs an instance and has the pins of its declaration.
    `rung` is (input, output) the rung passes through in a ladder."""
    kind = type_name.upper()
    raw = node.get("inputs")
    outs = []
    if isinstance(node.get("outputs"), dict):
        outs.extend(("outputs.%s" % p, p) for p in node["outputs"] if isinstance(p, str) and p)
    if rung is None and isinstance(node.get("output"), str):
        outs.append(("output", node["output"].strip()))
    if isinstance(node.get("pins"), list):
        outs.extend(("pins", p) for p in node["pins"] if isinstance(p, str) and p)
    if kind in CFC_OPERATORS:
        if instance:
            problems.append("%s: %s is an operator and has no instance." % (where, kind))
        names = ["In%d" % (i + 1) for i in range(len(raw))] if isinstance(raw, list) else \
            [p for p in raw if isinstance(p, str)] if isinstance(raw, dict) else []
        if rung is not None and rung[0].upper() != "EN":
            names = [rung[0]] + names
        if [n.upper() for n in names] != ["IN%d" % (i + 1) for i in range(len(names))]:
            problems.append("%s: the inputs of %s are In1, In2, ... in that order."
                            % (where, kind))
        elif raw is not None or names:
            least, most = CFC_ARITY[kind]
            if len(names) < least or (most is not None and len(names) > most):
                problems.append("%s: %s takes %s, not %d." % (
                    where, kind,
                    "%d input%s" % (least, "" if least == 1 else "s") if most == least
                    else "%d or more inputs" % least, len(names)))
        for key, pin in outs:
            if pin.upper() != "OUT1" and not (rung is not None and pin.upper() == rung[1].upper()):
                problems.append("%s.%s: %s has one result, Out1. It has no output '%s'."
                                % (where, key, kind, pin))
    elif kind in CFC_BLOCKS:
        ins, results = CFC_BLOCKS[kind]
        if not instance:
            problems.append("%s: %s is a function block and needs an 'instance', a variable of "
                            "that type in the declaration." % (where, kind))
        if isinstance(raw, list):
            problems.append("%s.inputs: the inputs of %s have names. Give an object of pin "
                            "names: %s." % (where, kind, ", ".join(ins)))
        elif isinstance(raw, dict):
            for pin in raw:
                if isinstance(pin, str) and pin and pin.upper() not in ins:
                    problems.append("%s.inputs.%s: %s has no input '%s'. Its inputs are: %s."
                                    % (where, pin, kind, pin, ", ".join(ins)))
        if rung is not None:
            if rung[0].upper() not in ins:
                problems.append("%s.input: %s has no input '%s'. Its inputs are: %s."
                                % (where, kind, rung[0], ", ".join(ins)))
            outs.append(("output", rung[1]))
        for key, pin in outs:
            if pin.upper() not in results:
                problems.append("%s.%s: %s has no output '%s'. Its outputs are: %s."
                                % (where, key, kind, pin, ", ".join(results)))


def _pin_named(node: dict, keys: tuple, where: str, problems: list[str]) -> bool:
    """False, with the problem said, when a key that names a pin is not a
    text."""
    fine = True
    for key in keys:
        value = node.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            problems.append("%s.%s is the name of a pin." % (where, key))
            fine = False
    return fine


def _box_inputs(node: dict, where: str, problems: list[str], needed: bool) -> list[tuple[str, Any]]:
    raw = node.get("inputs")
    if raw is None and not needed:
        return []
    if isinstance(raw, list):
        return [("In%d" % (i + 1), v) for i, v in enumerate(raw)]
    if isinstance(raw, dict):
        for pin in raw:
            if not pin or not isinstance(pin, str):
                problems.append("%s.inputs has a pin without a name." % where)
        return [(p, v) for p, v in raw.items() if p and isinstance(p, str)]
    problems.append("%s: block %s needs 'inputs', a list or an object of pin names."
                    % (where, _text(node.get("block"))))
    return []


def _ld_value(value: Any, where: str, problems: list[str]) -> tuple[str, bool]:
    """A value at an input of a box in a rung: (text, negated)."""
    flip = False
    if isinstance(value, dict) and list(value) == ["not"]:
        value, flip = value["not"], True
    if isinstance(value, (dict, list)) or value is None or not _text(value):
        problems.append("%s is a variable, a value, 'NOT x' or {not: value}." % where)
        return "", False
    text, negated = _split_not(value, where, problems)
    return text, negated != flip


def _ld_passes_straight(node: Any) -> bool:
    """True when `node` puts nothing on the rung: left out, or a series
    group with nothing in it, however deeply nested."""
    if node is None or node == "" or node is True:
        return True
    if isinstance(node, dict) and "and" in node and isinstance(node["and"], list):
        return all(_ld_passes_straight(part) for part in node["and"])
    return False


def _ld_logic(node: Any, ends: list, ids: _Ids, out: list[str], where: str,
              problems: list[str]) -> list:
    if node is None or node == "" or node is True:
        return ends
    if isinstance(node, str):
        name, negated = _split_not(node, where, problems)
        if _negation(name) is not None:
            return ends          # said by _split_not
        node = {"contact": name, "negated": negated}
    if not isinstance(node, dict):
        problems.append("%s: %r is not a contact, a block, 'and' or 'or'." % (where, node))
        return ends
    if "and" in node:
        _unknown_keys(node, ("and",), where, problems)
        if not isinstance(node["and"], list):
            problems.append("%s.and is a list." % where)
            return ends
        for i, part in enumerate(node["and"]):
            ends = _ld_logic(part, ends, ids, out, "%s.and[%d]" % (where, i), problems)
        return ends
    if "or" in node:
        _unknown_keys(node, ("or",), where, problems)
        if not isinstance(node["or"], list) or not node["or"]:
            problems.append("%s: 'or' needs at least one branch." % where)
            return ends
        result: list = []
        for i, part in enumerate(node["or"]):
            if _ld_passes_straight(part):
                problems.append("%s.or[%d]: an empty branch would bridge the others." % (where, i))
                continue
            result.extend(_ld_logic(part, ends, ids, out, "%s.or[%d]" % (where, i), problems))
        return result or ends
    if "contact" in node:
        _unknown_keys(node, _LD_CONTACT_KEYS, where, problems)
        name = "" if isinstance(node["contact"], (dict, list)) or node["contact"] is None \
            else _text(node["contact"])
        if not name:
            problems.append("%s: the contact has no variable." % where)
        elif _negation(name) is not None:
            problems.append("%s: '%s' is not a variable. For a normally closed contact give "
                            "the variable and negated: true." % (where, name))
        if node.get("negated") is not None and not isinstance(node["negated"], bool):
            problems.append("%s: 'negated' is true or false." % where)
        edge = node.get("edge")
        if edge not in (None,) + _EDGES:
            problems.append("%s: edge is 'rising' or 'falling'." % where)
            edge = None
        i = ids.take()
        out.append('<contact localId="%d" negated="%s"%s>%s%s<connectionPointOut/><variable>%s</variable></contact>' % (
            i, "true" if node.get("negated") is True else "false",
            ' edge="%s"' % edge if edge else "", POS, _conn(ends), escape(name)))
        return [(i, None)]
    if "block" in node:
        type_name, instance = _box_head(node, _LD_BLOCK_KEYS, where, problems)
        if not _pin_named(node, ("input", "output"), where, problems):
            return ends
        default = POWER_PINS.get(type_name.upper()) or (
            (None, None) if instance and type_name.upper() not in CFC_OPERATORS
            else ("EN", "ENO"))
        pin_in = (node.get("input") or "").strip() or default[0]
        pin_out = (node.get("output") or "").strip() or default[1]
        if not pin_in or not pin_out:
            problems.append("%s: say which pins of %s carry the rung, with 'input' and "
                            "'output'." % (where, type_name))
            return ends
        _box_known(node, type_name, instance, where, problems, (pin_in, pin_out))
        spell = _box_spelling(type_name)
        pin_in, pin_out = spell(pin_in, "in"), spell(pin_out, "out")
        inputs: list = [(pin_in, ends, False, None)]
        pre = []
        seen = [pin_in.upper()]
        for pin, value in _box_inputs(node, where, problems, False):
            if pin.upper() in seen:
                problems.append("%s.inputs.%s: the pin is used twice. %s is the pin the rung "
                                "comes in at. Pin names do not differ by case."
                                % (where, pin, pin_in))
                continue
            seen.append(pin.upper())
            pin = spell(pin, "in")
            if value is None:
                # Proven on SP22: CODESYS wires such a pin to the rung.
                problems.append("%s.inputs.%s: a pin without a wire is not written in a rung. "
                                "CODESYS would wire it to the rung. Leave the pin out."
                                % (where, pin))
                continue
            expression, negated = _ld_value(value, "%s.inputs.%s" % (where, pin), problems)
            vid, xml = _in_variable(ids, expression)
            pre.append(xml)
            inputs.append((pin, [(vid, None)], negated, None))
        out.extend(pre)
        i = ids.take()
        # The other outputs are variables written on the pin. CODESYS refuses
        # a second wired output of a box in a rung ("Block has too many
        # outputs").
        out.append(_box(i, type_name, instance, inputs,
                        _box_pins(node, pin_out, True, where, problems, spell)))
        return [(i, pin_out)]
    problems.append("%s: needs 'contact', 'block', 'and' or 'or'." % where)
    return ends


def _ld_rung(n: int, rung: Any, ids: _Ids, out: list[str], last: list[int],
             problems: list[str]) -> None:
    where = "rungs[%d]" % n
    if not isinstance(rung, dict):
        problems.append(where + " is not an object.")
        return
    _unknown_keys(rung, _LD_RUNG_KEYS, where, problems)
    coils = rung.get("coils") or ([rung["coil"]] if rung.get("coil") else [])
    if rung.get("coils") and rung.get("coil"):
        problems.append(where + " has both 'coils' and 'coil'. Put every coil in 'coils'.")
    if not isinstance(coils, list):
        problems.append(where + ".coils is a list.")
        coils = []
    ends_in = [k for k in ("coils", "jump", "return")
               if (coils if k == "coils" else rung.get(k))]
    if len(ends_in) != 1:
        problems.append(where + " needs 'coils': what the rung switches. In their place it "
                        "can have 'jump', the label to go on at, or 'return': true. One of "
                        "the three.")
    out.append(_head(ids, rung, where, problems, True))
    ends = _ld_logic(rung.get("logic"), [(0, None)], ids, out, where + ".logic", problems)
    if ends_in != ["coils"]:
        coils = []
    for c, coil in enumerate(coils):
        if isinstance(coil, str):
            coil = {"coil": coil}
        if not isinstance(coil, dict):
            problems.append("%s.coils[%d] is a variable name or {coil, kind}." % (where, c))
            continue
        _unknown_keys(coil, ("coil", "kind"), "%s.coils[%d]" % (where, c), problems)
        kind = coil.get("kind", "normal")
        if kind not in COIL_KINDS or not coil.get("coil") or isinstance(coil["coil"], (dict, list)):
            problems.append("%s.coils[%d] needs 'coil', and kind is one of %s."
                            % (where, c, ", ".join(COIL_KINDS)))
            continue
        if _negation(_text(coil["coil"])) is not None:
            problems.append("%s.coils[%d]: '%s' is not a variable. For a negated coil use "
                            "{coil: variable, kind: negated}." % (where, c, _text(coil["coil"])))
            continue
        i = ids.take()
        out.append('<coil localId="%d" negated="%s"%s>%s%s<connectionPointOut/><variable>%s</variable></coil>' % (
            i, "true" if kind == "negated" else "false",
            ' storage="%s"' % kind if kind in ("set", "reset") else "",
            POS, _conn(ends), escape(_text(coil["coil"]))))
        last.append(i)
    if ends_in == ["jump"]:
        target = rung["jump"]
        if not isinstance(target, str) or not _NAME.match(target):
            problems.append("%s.jump is the label of the rung to go on at." % where)
        else:
            out.append('<jump localId="%d" label=%s>%s%s</jump>' % (
                ids.take(), quoteattr(target), POS, _conn(ends)))
    if ends_in == ["return"]:
        if rung["return"] is not True:
            problems.append("%s.return is true." % where)
        out.append('<return localId="%d">%s%s</return>' % (ids.take(), POS, _conn(ends)))


def _labels_checked(nets: list, word: str, problems: list[str]) -> None:
    """Every jump has its label, and no label is there twice."""
    labels: dict[str, int] = {}
    for n, net in enumerate(nets):
        if isinstance(net, dict) and isinstance(net.get("label"), str):
            key = net["label"].lower()
            if key in labels:
                problems.append("%s[%d].label: %s is already the label of %s[%d]."
                                % (word, n, net["label"], word, labels[key]))
            labels.setdefault(key, n)
    for n, net in enumerate(nets):
        if isinstance(net, dict) and isinstance(net.get("jump"), str) \
                and _NAME.match(net["jump"]) and net["jump"].lower() not in labels:
            problems.append("%s[%d].jump: there is no %s with the label %s."
                            % (word, n, word[:-1], net["jump"]))


def ladder_body(rungs: list[dict[str, Any]]) -> str:
    if not isinstance(rungs, list) or not rungs:
        raise DiagramError("'rungs' needs at least one rung.")
    problems: list[str] = []
    ids = _Ids(1)
    out = ['<leftPowerRail localId="0">%s<connectionPointOut formalParameter="none"/></leftPowerRail>' % POS]
    last: list[int] = []
    for n, rung in enumerate(rungs):
        _ld_rung(n, rung, ids, out, last, problems)
    _labels_checked(rungs, "rungs", problems)
    _raise(problems)
    out.append('<rightPowerRail localId="%d">%s%s</rightPowerRail>' % (
        RIGHT_RAIL, POS, _conn([(i, None) for i in last])))
    return "<LD>%s</LD>" % "".join(out)


# ---------------------------------------------------------------------------
# Function block diagram
# ---------------------------------------------------------------------------
def _fbd_expr(node: Any, ids: _Ids, out: list[str], where: str, problems: list[str],
              wired: bool = True) -> tuple[tuple[int, str | None] | None, bool, str | None]:
    """Returns (where the value comes from, whether the consumer negates
    it, the edge the consumer looks for). `wired` is False for a box whose
    result goes nowhere."""
    if isinstance(node, dict) and "not" in node:
        _unknown_keys(node, ("not",), where, problems)
        end, negated, edge = _fbd_expr(node["not"], ids, out, where + ".not", problems)
        if edge:
            problems.append("%s: 'not' and 'edge' cannot be combined." % where)
        return end, not negated, edge
    if isinstance(node, dict) and "edge" in node:
        _unknown_keys(node, ("edge", "of"), where, problems)
        if node["edge"] not in _EDGES:
            problems.append("%s.edge is 'rising' or 'falling'." % where)
        value = node.get("of")
        if isinstance(value, (dict, list)) or value is None or not _text(value):
            problems.append("%s.of is the variable whose edge is looked for." % where)
            return None, False, None
        expression, negated = _split_not(value, where + ".of", problems)
        if negated:
            problems.append("%s: 'not' and 'edge' cannot be combined." % where)
        vid, xml = _in_variable(ids, expression)
        out.append(xml)
        return (vid, None), False, node["edge"] if node["edge"] in _EDGES else None
    if isinstance(node, dict) and "block" in node:
        type_name, instance = _box_head(node, _FBD_BLOCK_KEYS, where, problems)
        if not _pin_named(node, ("output",), where, problems):
            return None, False, None
        _box_known(node, type_name, instance, where, problems)
        spell = _box_spelling(type_name)
        inputs = []
        seen: list[str] = []
        for pin, value in _box_inputs(node, where, problems, True):
            if pin.upper() in seen:
                problems.append("%s.inputs.%s: the pin is used twice. Pin names do not differ "
                                "by case." % (where, pin))
                continue
            seen.append(pin.upper())
            pin = spell(pin, "in")
            if pin.upper() == "EN":
                problems.append("%s.inputs.EN: EN and ENO are not written in a function block "
                                "diagram. CODESYS takes EN for an ordinary input there." % where)
                continue
            if value is None:
                # Proven on SP22: CODESYS moves the next value onto such a pin.
                problems.append("%s.inputs.%s: a pin without a wire is not written. CODESYS "
                                "would put the value of the next pin on it. Leave the pin out."
                                % (where, pin))
                continue
            end, negated, edge = _fbd_expr(value, ids, out, "%s.%s" % (where, pin), problems)
            inputs.append((pin, [end] if end else [], negated, edge))
        main = (node.get("output") or "").strip() or _fbd_main(type_name, instance)
        if main is None:
            # A function block whose first output is not Q or Q1.
            results = CFC_BLOCKS[type_name.upper()][1]
            if wired:
                problems.append("%s: say which output of %s is passed on, with 'output': %s."
                                % (where, type_name, ", ".join(results)))
            main = results[0]
        main = spell(main, "out")
        pins = _box_pins(node, main, wired, where, problems, spell)
        if [p for p, _ in pins if p.upper() == "ENO"]:
            problems.append("%s: EN and ENO are not written in a function block diagram." % where)
        i = ids.take()
        # Stated where it is certain. For any other box CODESYS works it
        # out from the type and says so in a warning.
        call = ("functionblock" if instance
                else "operator" if type_name.upper() in CFC_OPERATORS else None)
        out.append(_box(i, type_name, instance, inputs, pins, call))
        return (i, main), False, None
    if isinstance(node, (dict, list)) or node is None or not _text(node):
        problems.append("%s: %r is not a variable, a value, 'not', 'edge' or a block." % (where, node))
        return None, False, None
    expression, negated = _split_not(node, where, problems)
    vid, xml = _in_variable(ids, expression)
    out.append(xml)
    return (vid, None), negated, None


def _fbd_network(n: int, net: Any, out: list[str], problems: list[str]) -> None:
    where = "networks[%d]" % n
    if not isinstance(net, dict) or "expr" not in net:
        problems.append(where + " needs 'expr'.")
        return
    _unknown_keys(net, _FBD_NET_KEYS, where, problems)
    ids = _Ids((n + 1) * FBD_RANGE)
    targets = net.get("assign")
    if targets is None or targets == "" or targets == []:
        targets = []
    elif not isinstance(targets, list):
        targets = [targets]
    for target in targets:
        if isinstance(target, (dict, list)) or target is None or not _text(target):
            problems.append(where + ".assign is a variable, or a list of variables that all "
                                    "take the result.")
            targets = []
            break
        if _negation(_text(target)) is not None:
            problems.append("%s.assign: '%s' is not a variable. A variable takes the result; "
                            "negate the expression with {not: ...}." % (where, _text(target)))
    ends_in = [k for k in ("assign", "jump", "return") if (targets if k == "assign" else net.get(k))]
    expr = net["expr"]
    call = isinstance(expr, dict) and "block" in expr and bool(expr.get("instance"))
    if len(ends_in) > 1:
        problems.append(where + " has more than one of 'assign', 'jump' and 'return'.")
    elif not ends_in and not call:
        problems.append(where + " needs 'assign': the variable that takes the result.")
    store = net.get("store")
    if store is not None and (store not in ("set", "reset") or ends_in != ["assign"]):
        problems.append(where + ".store is 'set' or 'reset', and goes with 'assign'.")
        store = None
    out.append(_head(ids, net, where, problems, False))
    if call and ends_in == ["assign"] and isinstance(expr.get("outputs"), dict):
        # The main output named among the outputs as well: one more
        # variable that takes it.
        main = expr.get("output") if isinstance(expr.get("output"), str) and expr["output"].strip() \
            else _fbd_main(_text(expr.get("block") or ""), "x")
        same = [p for p in expr["outputs"] if isinstance(p, str) and main is not None
                and p.upper() == main.strip().upper()]
        if len(same) == 1:
            extra = expr["outputs"][same[0]]
            expr = dict(expr, outputs=dict((p, v) for p, v in expr["outputs"].items()
                                           if p != same[0]))
            if extra is None or isinstance(extra, (dict, list)) or not _text(extra):
                problems.append("%s.expr.outputs.%s needs the variable the pin is written to."
                                % (where, same[0]))
            elif store:
                # The extra variable would be set or reset as well, unasked.
                problems.append(
                    "%s.expr.outputs.%s names the pin 'assign' already takes. With 'store', "
                    "list every variable in 'assign'." % (where, same[0]))
            elif _negation(_text(extra)) is not None:
                problems.append("%s.expr.outputs.%s: '%s' is not a variable."
                                % (where, same[0], _text(extra)))
            else:
                targets = targets + [extra]
    end, negated, edge = _fbd_expr(expr, ids, out, where + ".expr", problems, bool(ends_in))
    if edge:
        problems.append(where + ".expr: an edge is looked for at the input of a box.")
    if end is None:
        return
    if ends_in == ["assign"]:
        for target in targets:
            out.append('<outVariable localId="%d"%s%s>%s%s<expression>%s</expression></outVariable>' % (
                ids.take(), ' negated="true"' if negated else "",
                ' storage="%s"' % store if store else "", POS, _conn([end]),
                escape(_text(target))))
        return
    if ends_in and negated:
        problems.append("%s.expr: the signal into a %s cannot be negated. Use a NOT box."
                        % (where, ends_in[0]))
    if ends_in == ["jump"]:
        target = net["jump"]
        if not isinstance(target, str) or not _NAME.match(target):
            problems.append("%s.jump is the label of the network to go on at." % where)
        else:
            out.append('<jump localId="%d" label=%s>%s%s</jump>' % (
                ids.take(), quoteattr(target), POS, _conn([end])))
    if ends_in == ["return"]:
        if net["return"] is not True:
            problems.append("%s.return is true." % where)
        out.append('<return localId="%d">%s%s</return>' % (ids.take(), POS, _conn([end])))


def fbd_body(networks: list[dict[str, Any]]) -> str:
    if not isinstance(networks, list) or not networks:
        raise DiagramError("'networks' needs at least one network.")
    problems: list[str] = []
    out: list[str] = []
    for n, net in enumerate(networks):
        _fbd_network(n, net, out, problems)
    _labels_checked(networks, "networks", problems)
    _raise(problems)
    return "<FBD>%s</FBD>" % "".join(out)


# ---------------------------------------------------------------------------
# Sequential function chart
# ---------------------------------------------------------------------------
_SFC_DATA = ('<addData><data name="http://www.3s-software.com/plcopenxml/sfc/element" '
             'handleUnknown="implementation"><attributes xmlns="">%s</attributes></data></addData>')
_A_NAME = "38391c6d-6d4a-42f8-8ee7-9f45e5adafa8"


def _attr(guid: str, value: str) -> str:
    return '<attribute guid="%s">%s</attribute>' % (guid, escape(value))


_A_INITIAL = "6844a48e-46c2-4cc8-a185-a478f3b99cc0"


def _step_data(name: str, extra: str = "", initial: bool = False, after: str = "") -> str:
    # CODESYS exports the initial flag as TRUE on the initial step only
    # (seen on SP22, SP20 and SP19).
    return _SFC_DATA % (extra + _attr(_A_NAME, name) + _attr("01580b27-6378-448b-8ecb-0e4b795b58d6", "FALSE")
                        + _attr("bc882c11-1e91-4dd8-a6b8-2075724ed18b", "0")
                        + _attr(_A_INITIAL, "TRUE" if initial else "FALSE")
                        + _attr("62e1754b-7629-4e63-9cec-10ae0c536f1f", "FALSE") + after)


def _transition_data(text: str) -> str:
    return _SFC_DATA % (_attr(_A_NAME, text) + _attr("01580b27-6378-448b-8ecb-0e4b795b58d6", "FALSE")
                        + _attr("bc882c11-1e91-4dd8-a6b8-2075724ed18b", "0")
                        + _attr("62e1754b-7629-4e63-9cec-10ae0c536f1f", "FALSE")
                        + _attr("8294df19-5962-4dee-a874-1051dabb0e3e", "0"))


SFC_SETTINGS = (
    '<addData><data name="http://www.3s-software.com/plcopenxml/sfcsettings" '
    'handleUnknown="implementation"><SFCSettings><LibTitle>IecSfc</LibTitle>'
    '<LibCompany>System</LibCompany><LibVersion>4.4.0.0</LibVersion>'
    '<LibNamespace>IecSfc</LibNamespace><CalcActiveTransOnly>false</CalcActiveTransOnly>'
    '<UseDefaults>true</UseDefaults></SFCSettings></data></addData>')

SFC_ENTRY = "a6b08bd8-b696-47e3-9cbf-7408b61c9ff8"
SFC_EXIT = "a2621e18-7de3-4ea6-ae6d-89e9e0b7befd"
# The shortest and the longest time a step is meant to be active. Found by
# setting each on a step and watching the chart in simulation on SP22,
# SP20 and SP19: a step stays active for its shortest time whatever its
# transition says, and SFCError comes on when the longest time is passed.
SFC_MIN = "cacf1a68-236e-47c2-b7b1-1cf9199718cb"
SFC_MAX = "b693554c-1b01-4a8d-afde-9e3a46f7465d"
SFC_QUALIFIERS = ("N", "S", "R", "P")
# Qualifiers with a time. CODESYS keeps the time in the `duration` of the
# action in its block.
SFC_TIMED = ("L", "D", "SD", "DS", "SL")
# CODESYS does not build P0 and P1 in an action block ("'P1' is not a
# valid qualifier", SP22, SP20 and SP19). They are written as the exit
# and the entry action of the step. codesys-mcp-toolkit (MIT licence)
# maps them the same way.
_SFC_MAPPED = {"P1": "entry", "P0": "exit"}
_SFC_KEYS = ("step", "transition", "jump", "alternative", "parallel")
_SFC_STEP_KEYS = ("step", "initial", "entry", "exit", "min", "max", "actions")
_SFC_ACTION_KEYS = ("qualifier", "time", "name", "code")
_TIME = re.compile(r"^(T|TIME)#\d+(\.\d+)?(MS|US|NS|D|H|M|S)(_?\d+(\.\d+)?(MS|US|NS|D|H|M|S))*$",
                   re.IGNORECASE)
# The flags of a chart that can be switched on, and the element of the
# settings each is kept in. Each was switched on and used in simulation
# on SP22, SP20 and SP19. The other flags are left as they are.
SFC_FLAGS = {"SFCEnableLimit": "EnableLimit", "SFCInit": "Init", "SFCQuitError": "QuitError",
             "SFCError": "Error", "SFCErrorStep": "ErrorStep"}
_SFC_FLAG_ELEMENTS = ("EnableLimit", "Init", "Reset", "QuitError", "Pause", "Error", "Trans",
                      "ErrorStep", "ErrorPOU", "CurrentStep", "Tip", "TipMode", "MaxFlags",
                      "SFCErrorAnalyzation", "SFCErrorAnalyzationTable", "CurrentSteps",
                      "MetaSteps")


def _sfc_flags(flags: Any, problems: list[str]) -> list[str]:
    """The flags as they are spelled in SFC_FLAGS, in that order."""
    if flags is None:
        return []
    if not isinstance(flags, list):
        problems.append("'flags' is a list of flag names: %s." % ", ".join(SFC_FLAGS))
        return []
    known = dict((name.lower(), name) for name in SFC_FLAGS)
    found = []
    for i, flag in enumerate(flags):
        name = known.get(_text(flag).lower())
        if name is None:
            problems.append("flags[%d]: '%s' is not a flag this tool can switch on. It is "
                            "one of %s." % (i, flag, ", ".join(SFC_FLAGS)))
        elif name not in found:
            found.append(name)
    return [name for name in SFC_FLAGS if name in found]


def sfc_settings(flags: list[str] | None = None) -> str:
    """The settings of a chart. A flag in `flags` is declared by CODESYS
    and in use: the program then has a variable of that name."""
    problems: list[str] = []
    names = _sfc_flags(flags, problems)
    if problems:
        raise DiagramError(" ".join(problems))
    if not names:
        return SFC_SETTINGS
    used = [SFC_FLAGS[name] for name in names]
    return SFC_SETTINGS.replace(
        "<UseDefaults>true</UseDefaults>",
        "<UseDefaults>false</UseDefaults><Flags>%s</Flags>" % "".join(
            '<%s Declare="true" Use="%s"/>' % (el, "true" if el in used else "false")
            for el in _SFC_FLAG_ELEMENTS))


def _sfc_step_plan(item: dict[str, Any], where: str, problems: list[str],
                   notes: list[str]) -> dict[str, Any]:
    """The code and the times of one step, checked."""
    name = _text(item["step"])
    plan: dict[str, Any] = {"kind": "step", "name": name, "where": where, "entry": None,
                            "exit": None, "min": None, "max": None, "actions": []}
    unknown = sorted(k for k in item if k not in _SFC_STEP_KEYS)
    if unknown:
        problems.append("%s: a step has no '%s'. It can have: %s."
                        % (where, "', '".join(unknown), ", ".join(_SFC_STEP_KEYS[1:])))
    if item.get("initial") is not None and not isinstance(item["initial"], bool):
        problems.append("%s: 'initial' is true or false." % where)
    for key in ("entry", "exit"):
        value = item.get(key)
        if value is None or value == "":
            continue
        here = "%s.%s" % (where, key)
        if isinstance(value, str):
            plan[key] = {"name": None, "code": value, "where": here}
        elif isinstance(value, dict) and not [k for k in value if k not in ("name", "code")] \
                and value.get("name") and (value.get("code") is None or isinstance(value["code"], str)):
            if not _NAME.match(_text(value["name"])):
                problems.append("%s: '%s' is not a name." % (here, value["name"]))
            else:
                plan[key] = {"name": _text(value["name"]), "code": value.get("code"), "where": here}
        else:
            problems.append("%s: '%s' is Structured Text, or {name, code} to give the action "
                            "a name." % (where, key))
    for key in ("min", "max"):
        value = item.get(key)
        if value is None or value == "":
            continue
        if not isinstance(value, str) or not _TIME.match(value.strip()):
            problems.append("%s: '%s' is a time such as T#5S." % (where, key))
        else:
            plan[key] = value.strip()
    actions = item.get("actions") or []
    if not isinstance(actions, list):
        problems.append("%s: 'actions' is a list of {qualifier, code}." % where)
        actions = []
    for k, action in enumerate(actions):
        here = "%s.actions[%d]" % (where, k)
        if not isinstance(action, dict):
            problems.append("%s needs 'code': Structured Text." % here)
            continue
        fine = True
        unknown = sorted(key for key in action if key not in _SFC_ACTION_KEYS)
        if unknown:
            problems.append("%s: an action has no '%s'. It can have: %s."
                            % (here, "', '".join(unknown), ", ".join(_SFC_ACTION_KEYS)))
            fine = False
        given = _text(action.get("name") or "")
        if given and not _NAME.match(given):
            problems.append("%s: '%s' is not a name." % (here, action["name"]))
            fine = False
        code = action.get("code")
        if not isinstance(code, str) and not (code is None and given):
            problems.append(
                "%s needs 'code': Structured Text. Only an action with a 'name' that "
                "another step gives the code for can leave it out." % here)
            fine = False
        qualifier = _text(action.get("qualifier") or "N").upper()
        time = action.get("time")
        if qualifier not in SFC_QUALIFIERS + SFC_TIMED + tuple(_SFC_MAPPED):
            problems.append("%s: qualifier is one of %s." % (
                here, ", ".join(SFC_QUALIFIERS + SFC_TIMED + ("P0", "P1"))))
            fine = False
        elif qualifier in SFC_TIMED:
            if not isinstance(time, str) or not _TIME.match(time.strip()):
                problems.append("%s: qualifier %s needs 'time', for example T#5S."
                                % (here, qualifier))
                fine = False
        elif time not in (None, ""):
            problems.append("%s: qualifier %s takes no 'time'. Only %s have one."
                            % (here, qualifier, ", ".join(SFC_TIMED)))
            fine = False
        if not fine:
            continue
        use = {"name": given or None, "code": code, "where": here, "qualifier": qualifier,
               "time": time.strip() if qualifier in SFC_TIMED else None}
        if qualifier in _SFC_MAPPED:
            key = _SFC_MAPPED[qualifier]
            if plan[key] is not None:
                problems.append(
                    "%s: qualifier %s is written as the %s action of the step, and step %s "
                    "already has one at %s. A step has one %s action: put the code together."
                    % (here, qualifier, key, name, plan[key]["where"], key))
                continue
            plan[key] = use
            notes.append("%s: qualifier %s was written as the %s action of step %s. CODESYS "
                         "does not build %s in an action block." % (here, qualifier, key, name,
                                                                   qualifier))
        else:
            plan["actions"].append(use)
    return plan


def _sfc_plan(sequence: Any) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
    """Check a chart and name every problem it has, each with its place.

    Returns (chart, named, notes): the chart with its steps checked and
    the closing jump added, the actions the caller named by lower-case
    name, and what was written in another way than it was given.
    """
    if not isinstance(sequence, list) or not sequence:
        raise DiagramError("'sequence' needs steps and transitions.")
    problems: list[str] = []
    notes: list[str] = []
    steps: list[tuple[str, str, dict[str, Any], bool]] = []

    def kind_of(item: Any) -> str | None:
        kinds = [k for k in _SFC_KEYS if isinstance(item, dict) and k in item]
        return kinds[0] if len(kinds) == 1 else None

    def paths_of(item: dict[str, Any], kind: str) -> list[list] | None:
        paths = item[kind]
        if not isinstance(paths, list) or len(paths) < 2 or \
                any(not isinstance(p, list) or not p for p in paths):
            return None
        return paths

    def collect(seq: list, where: str, inside: bool) -> None:
        for i, item in enumerate(seq):
            here = "%s[%d]" % (where, i)
            kind = kind_of(item)
            if kind == "step":
                steps.append((_text(item["step"]), here, item, inside))
            elif kind in ("alternative", "parallel"):
                for k, path in enumerate(paths_of(item, kind) or []):
                    collect(path, "%s.%s[%d]" % (here, kind, k), True)

    collect(sequence, "sequence", False)
    places: dict[str, str] = {}
    for name, here, item, _ in steps:
        if not isinstance(item["step"], str):
            problems.append("%s: the name of a step is a text." % here)
        elif not _NAME.match(name):
            problems.append("%s: '%s' is not a step name: letters, digits and _ only."
                            % (here, name))
        elif name.lower() in places:
            problems.append("%s: Step names have to be different. %s is also the step at %s."
                            % (here, name, places[name.lower()]))
        else:
            places[name.lower()] = here
    marked = [(name, here, inside) for name, here, item, inside in steps
              if item.get("initial") is True]
    if len(marked) > 1:
        problems.append("A chart has one initial step, and 'initial' is set at %s. CODESYS "
                        "does not build a chart with more than one."
                        % " and at ".join(here for _, here, _ in marked))
    for name, here, inside in marked:
        if inside:
            problems.append("%s: the initial step cannot be inside a branch." % here)
    initial = marked[0][0] if marked else (steps[0][0] if steps else None)
    first = "The sequence starts with a step: the initial one."

    def walk(seq: list, before: str, where: str) -> tuple[str, list[dict[str, Any]]]:
        """One line of the chart. `before` is what stands above it: start,
        step, transition, jump, or the opening of a branch. Returns what
        the line ends with, and the line."""
        out: list[dict[str, Any]] = []
        for i, item in enumerate(seq):
            here = "%s[%d]" % (where, i)
            kind = kind_of(item)
            if kind is None:
                problems.append("%s is one of {step}, {transition}, {jump}, {alternative} "
                                "or {parallel}." % here)
                continue
            if before == "jump":
                problems.append("%s: nothing can follow a jump. A jump is the last item of "
                                "its line." % here)
                break
            if before == "start" and kind != "step":
                problems.append(first)
            if kind == "step":
                if before == "step":
                    problems.append("%s: after a step comes a transition, not step %s."
                                    % (here, item["step"]))
                elif before == "alternative-open":
                    problems.append(
                        "%s: step %s has to follow a transition. Each path of an alternative "
                        "branch starts with its own transition." % (here, item["step"]))
                plan = _sfc_step_plan(item, here, problems, notes)
                plan["initial"] = plan["name"] == initial
                out.append(plan)
                before = "step"
            elif kind == "transition":
                unknown = sorted(k for k in item if k != "transition")
                text = item["transition"]
                if unknown:
                    problems.append("%s: a transition has no '%s'." % (here, "', '".join(unknown)))
                if isinstance(text, (dict, list)) or text is None:
                    problems.append("%s: a transition is a BOOL expression as text, for "
                                    "example 'xStart AND NOT xStop'." % here)
                    text = "TRUE"
                elif not _text(text):
                    problems.append("%s: a transition needs a condition, for example TRUE." % here)
                if before == "transition":
                    problems.append("%s: Two transitions follow each other: a step goes "
                                    "between them." % here)
                elif before == "parallel-open":
                    problems.append("%s: a transition follows a step. Each path of a parallel "
                                    "branch starts with a step." % here)
                out.append({"kind": "transition", "text": _text(text)})
                before = "transition"
            elif kind == "jump":
                unknown = sorted(k for k in item if k != "jump")
                if unknown:
                    problems.append("%s: a jump has no '%s'." % (here, "', '".join(unknown)))
                if before == "alternative-open":
                    problems.append(
                        "%s: a jump cannot be the first item of an alternative path. A path "
                        "starts with its own transition, and the jump follows it." % here)
                elif before not in ("transition", "start"):
                    problems.append("%s: a jump follows a transition." % here)
                target = _text(item["jump"])
                if not isinstance(item["jump"], str) or target.lower() not in places:
                    problems.append("%s: the jump goes to '%s', which is not a step."
                                    % (here, item["jump"]))
                else:
                    # Spelled as the step is.
                    target = [n for n, _, _, _ in steps if n.lower() == target.lower()][0]
                out.append({"kind": "jump", "target": target})
                before = "jump"
            else:
                unknown = sorted(k for k in item if k != kind)
                if unknown:
                    problems.append("%s: a branch has no '%s'." % (here, "', '".join(unknown)))
                paths = paths_of(item, kind)
                alternative = kind == "alternative"
                if alternative and before not in ("step", "start"):
                    problems.append(
                        "%s: an alternative branch follows a step. Each of its paths starts "
                        "with its own transition." % here)
                if not alternative and before not in ("transition", "start"):
                    problems.append(
                        "%s: a parallel branch follows a transition. Each of its paths starts "
                        "and ends with a step." % here)
                if paths is None:
                    problems.append("%s: '%s' needs at least two paths, each a list." % (here, kind))
                    before = "transition" if alternative else "step"
                    continue
                ends, lines = [], []
                for k, path in enumerate(paths):
                    place = "%s.%s[%d]" % (here, kind, k)
                    end, line = walk(path, kind + "-open", place)
                    if alternative and end not in ("transition", "jump"):
                        problems.append("%s has to end with a transition or a jump." % place)
                    if not alternative and end != "step":
                        problems.append("%s has to end with a step." % place)
                    ends.append(end)
                    lines.append(line)
                out.append({"kind": kind, "paths": lines})
                if alternative:
                    before = "jump" if all(e == "jump" for e in ends) else "transition"
                else:
                    before = "step"
        return before, out

    end, chart = walk(sequence, "start", "sequence")
    if end in ("step", "start", "parallel-open", "alternative-open"):
        problems.append("The sequence ends with a transition, or a transition and a jump.")
    elif end == "transition" and steps:
        chart.append({"kind": "jump", "target": steps[0][0]})

    # One name is one action. Two steps that give the same name use the
    # same action: S on one step and R on a later one then start and stop
    # the same code.
    named: dict[str, dict[str, Any]] = {}

    def uses(seq: list[dict[str, Any]]):
        for item in seq:
            if item["kind"] == "step":
                for use in [item["entry"], item["exit"]] + item["actions"]:
                    if use is not None and use["name"]:
                        yield use
            elif item["kind"] in ("alternative", "parallel"):
                for path in item["paths"]:
                    for use in uses(path):
                        yield use

    for use in uses(chart):
        name, here, code = use["name"], use["where"], use["code"]
        if name.lower() in places:
            problems.append("%s: '%s' is also the name of the step at %s. An action needs a "
                            "name of its own." % (here, name, places[name.lower()]))
            continue
        known = named.get(name.lower())
        if known is None:
            named[name.lower()] = {"name": name, "code": code, "where": here, "uses": [here]}
            continue
        known["uses"].append(here)
        if code is None:
            continue
        if known["code"] is None:
            known["code"], known["where"] = code, here
        elif known["code"].strip() != code.strip():
            problems.append(
                "%s: action %s has other code here than at %s. One name is one action: give "
                "its code once, or the same code each time." % (here, name, known["where"]))
    for known in named.values():
        if known["code"] is None:
            problems.append("%s: action %s has no code. Give 'code' on one of the steps that "
                            "use it." % (known["uses"][0], known["name"]))
    if len(problems) == 1:
        raise DiagramError(problems[0])
    if problems:
        raise DiagramError("The chart has %d problems. %s" % (len(problems), " ".join(
            "(%d) %s" % (n + 1, text) for n, text in enumerate(problems))))
    return chart, named, notes


def sfc_notes(sequence: list[dict[str, Any]]) -> list[str]:
    """What `sfc` writes in another way than it was given."""
    return _sfc_plan(sequence)[2]


def sfc_parts(sequence: list[dict[str, Any]]) -> tuple[str, str]:
    """(body, actions): the chart, and the actions its steps call."""
    chart, named, _ = _sfc_plan(sequence)
    ids = _Ids(0)
    out: list[str] = []
    actions: list[str] = []
    written: dict[str, bool] = {}
    # Names this function makes up stay clear of the steps and of the
    # names the caller gave.
    taken: list[str] = []

    def all_steps(seq: list[dict[str, Any]]):
        for item in seq:
            if item["kind"] == "step":
                yield item["name"]
            elif item["kind"] in ("alternative", "parallel"):
                for path in item["paths"]:
                    for name in all_steps(path):
                        yield name

    taken.extend(name.lower() for name in all_steps(chart))
    taken.extend(named)

    def conns(ends: list[tuple[int, str | None]]) -> str:
        return "".join('<connection refLocalId="%d"%s/>' % (
            ref, ' formalParameter="%s"' % pin if pin else "") for ref, pin in ends)

    def define(name: str, code: str) -> None:
        actions.append('<action name=%s><body><ST><xhtml xmlns="%s">%s</xhtml></ST></body></action>'
                       % (quoteattr(name), XHTML, escape(code)))

    def action(name: str, code: str) -> str:
        """An action under a name made up here: never one that is taken."""
        unique, k = name, 1
        while unique.lower() in taken:
            k += 1
            unique = "%s%d" % (name, k)
        taken.append(unique.lower())
        define(unique, code)
        return unique

    def own(name: str) -> str:
        """The action the caller named. It is written once, however many
        steps use it: CODESYS makes a second action of a second
        definition, and a reset would then stop the wrong one."""
        known = named[name.lower()]
        if name.lower() not in written:
            written[name.lower()] = True
            define(known["name"], known["code"])
        return known["name"]

    def name_of(use: dict[str, Any], made_up: str) -> str:
        return own(use["name"]) if use["name"] else action(made_up, use["code"])

    def emit(seq: list[dict[str, Any]], cur: list[tuple[int, str | None]]) -> list[tuple[int, str | None]]:
        for item in seq:
            if item["kind"] == "step":
                name = item["name"]
                extra = times = ""
                if item["entry"]:
                    extra += _attr(SFC_ENTRY, name_of(item["entry"], name + "_entry"))
                if item["exit"]:
                    extra += _attr(SFC_EXIT, name_of(item["exit"], name + "_exit"))
                if item["min"]:
                    times += _attr(SFC_MIN, item["min"])
                if item["max"]:
                    times += _attr(SFC_MAX, item["max"])
                i = ids.take()
                out.append('<step localId="%d" name=%s%s>%s<connectionPointIn>%s</connectionPointIn>'
                           '<connectionPointOut formalParameter="sfc"/>%s</step>' % (
                               i, quoteattr(name), ' initialStep="true"' if item["initial"] else "",
                               POS, conns(cur), _step_data(name, extra, item["initial"], times)))
                called = ""
                for use in item["actions"]:
                    made = name_of(use, "%s_%s" % (name, use["qualifier"]))
                    called += ('<action localId="%d" qualifier="%s"%s><relPosition x="0" y="0"/>'
                               '<reference name=%s/><connectionPointOut/></action>'
                               % (ids.take(), use["qualifier"],
                                  " duration=%s" % quoteattr(use["time"]) if use["time"] else "",
                                  quoteattr(made)))
                if called:
                    out.append('<actionBlock localId="%d">%s<connectionPointIn><connection '
                               'refLocalId="%d"/></connectionPointIn>%s</actionBlock>'
                               % (ids.take(), POS, i, called))
                cur = [(i, "sfc")]
            elif item["kind"] == "transition":
                text = item["text"]
                cond, xml = _in_variable(ids, text)
                i = ids.take()
                out.append(xml)
                out.append('<transition localId="%d">%s<connectionPointIn>%s</connectionPointIn>'
                           '<condition><connectionPointIn><connection refLocalId="%d"/>'
                           '</connectionPointIn></condition>%s</transition>' % (
                               i, POS, conns(cur), cond, _transition_data(text)))
                cur = [(i, None)]
            elif item["kind"] == "jump":
                text = item["target"]
                i = ids.take()
                out.append('<jumpStep localId="%d" targetName=%s>%s<connectionPointIn>%s'
                           '</connectionPointIn>%s</jumpStep>' % (
                               i, quoteattr(text), POS, conns(cur),
                               _SFC_DATA % (_attr(_A_NAME, text)
                                            + _attr("01580b27-6378-448b-8ecb-0e4b795b58d6", "FALSE"))))
                # A path that ends in a jump still reaches the closing of
                # its branch, through the jump. CODESYS exports it so and
                # drops the path on import otherwise.
                cur = [(i, "sfc")]
            else:
                alternative = item["kind"] == "alternative"
                paths = item["paths"]
                tag = "selection" if alternative else "simultaneous"
                div = ids.take()
                out.append('<%sDivergence localId="%d">%s<connectionPointIn>%s</connectionPointIn>%s'
                           '</%sDivergence>' % (tag, div, POS, conns(cur),
                                               '<connectionPointOut formalParameter="sfc"/>' * len(paths),
                                               tag))
                # CODESYS tells the paths apart by their order.
                ends = [emit(path, [(div, "sfc" if alternative else None)]) for path in paths]
                conv = ids.take()
                out.append('<%sConvergence localId="%d">%s%s<connectionPointOut/></%sConvergence>' % (
                    tag, conv, POS,
                    "".join("<connectionPointIn>%s</connectionPointIn>"
                            % conns([(ref, "sfc") for ref, _ in end]) for end in ends), tag))
                cur = [(conv, None)]
        return cur

    emit(chart, [])
    return "<SFC>%s</SFC>" % "".join(out), ("<actions>%s</actions>" % "".join(actions)) if actions else ""


def sfc_body(sequence: list[dict[str, Any]]) -> str:
    return sfc_parts(sequence)[0]


# ---------------------------------------------------------------------------
# Continuous function chart
# ---------------------------------------------------------------------------
# What the chart file looks like was first worked out by
# johannesPettersson80/codesys-mcp-toolkit (MIT licence): a connector per
# wire, pages and the page of each element as vendor data, connection marks
# as vendor elements, and sizes from the text width in the editor's font.
# The code here is written separately, against exports of CODESYS V3.5
# SP22, SP20 and SP19 (tests/fixtures/diagrams).

# IEC operators. CODESYS calls them with call type 'operator' in a CFC.
CFC_OPERATORS = frozenset((
    "AND OR XOR NOT ADD SUB MUL DIV MOD EXPT MOVE GT GE LT LE EQ NE SEL MAX MIN "
    "LIMIT MUX SHL SHR ROL ROR ABS SQRT LN LOG EXP SIN COS TAN ASIN ACOS ATAN TRUNC"
).split())
# How many inputs an operator takes: (fewest, most). None is no limit.
CFC_ARITY: dict[str, tuple[int, int | None]] = {}
for _op in "NOT MOVE ABS SQRT LN LOG EXP SIN COS TAN ASIN ACOS ATAN TRUNC".split():
    CFC_ARITY[_op] = (1, 1)
for _op in "SUB DIV MOD EXPT GT GE LT LE EQ NE SHL SHR ROL ROR".split():
    CFC_ARITY[_op] = (2, 2)
for _op in "AND OR XOR ADD MUL MAX MIN".split():
    CFC_ARITY[_op] = (2, None)
CFC_ARITY.update({"SEL": (3, 3), "LIMIT": (3, 3), "MUX": (3, None)})
# The function blocks of the Standard library: inputs and outputs in the
# order they are declared. The first output is the one a wire takes when
# it names none, where that is Q or Q1.
CFC_BLOCKS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "TON": (("IN", "PT"), ("Q", "ET")),
    "TOF": (("IN", "PT"), ("Q", "ET")),
    "TP": (("IN", "PT"), ("Q", "ET")),
    "R_TRIG": (("CLK",), ("Q",)),
    "F_TRIG": (("CLK",), ("Q",)),
    "RS": (("SET", "RESET1"), ("Q1",)),
    "SR": (("SET1", "RESET"), ("Q1",)),
    "CTU": (("CU", "RESET", "PV"), ("Q", "CV")),
    "CTD": (("CD", "LOAD", "PV"), ("Q", "CV")),
    "CTUD": (("CU", "CD", "RESET", "LOAD", "PV"), ("QU", "QD", "CV")),
}
# A page as CODESYS makes it, in grid units.
CFC_PAGE = {"width": 72, "height": 96, "margin": 12}
_CFC = "http://www.3s-software.com/plcopenxml/cfc"
_CFC_CALL = "http://www.3s-software.com/plcopenxml/cfccalltype"
_CFC_PAGE = "http://www.3s-software.com/plcopenxml/cfcpage"
_CFC_PAGE_INFO = "http://www.3s-software.com/plcopenxml/cfcpageinfo"
_CFC_ELEMENT = "http://www.3s-software.com/plcopenxml/cfcelementtype"
_CFC_AREAS = {"left": "leftMargin", "content": "content", "right": "rightMargin"}
_FN_PIN = re.compile(r"^In(\d+)$", re.IGNORECASE)
_TYPE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
_CFC_LISTS = ("blocks", "inputs", "outputs", "marks", "jumps", "labels", "returns", "comments")
_CFC_KEYS = {
    "blocks": ("id", "type", "instance", "en", "inputs", "outputs", "in_outs", "order",
               "page", "x", "y"),
    "inputs": ("id", "expression", "negate", "page", "area", "x", "y"),
    "outputs": ("id", "expression", "store", "order", "page", "area", "x", "y"),
    "marks": ("id", "name", "kind", "page", "area", "x", "y"),
    "jumps": ("id", "label", "order", "page", "x", "y"),
    "labels": ("id", "label", "order", "page", "x", "y"),
    "returns": ("id", "order", "page", "x", "y"),
    "comments": ("id", "text", "page", "x", "y"),
}
# What runs in an order of its own: the others only carry a signal.
_CFC_RUN = ("block", "output", "jump", "label", "return")

# Width of the characters 32 to 126 in pixels, in Segoe UI 8.25 pt, the font
# of the CFC editor. Measured with System.Windows.Forms.TextRenderer at
# 96 dpi. The method is that of codesys-mcp-toolkit (MIT); the numbers are
# measured here.
_SEGOE = (3, 3, 4, 7, 6, 9, 9, 3, 3, 3, 5, 8, 3, 4, 3, 4, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 3, 3,
          8, 8, 8, 5, 11, 7, 7, 7, 8, 6, 6, 8, 8, 3, 4, 6, 5, 10, 8, 9, 6, 8, 7, 6, 5, 8, 7,
          11, 6, 5, 6, 3, 4, 3, 8, 5, 3, 6, 7, 5, 7, 6, 4, 7, 7, 3, 3, 6, 3, 9, 7, 7, 7, 7, 4,
          5, 4, 7, 5, 9, 5, 5, 5, 3, 3, 3, 8)
_CFC_UNIT = 16      # pixels in a grid unit at 100 %


def _px(text: str) -> int:
    """Width of a text in the editor, in pixels."""
    total = 0
    for ch in text:
        code = ord(ch)
        total += _SEGOE[code - 32] if 32 <= code <= 126 else (12 if code >= 0x2E80 else 7)
    return total


def _units(pixels: int) -> int:
    return -(-pixels // _CFC_UNIT)


def _cfc_size(node: dict[str, Any]) -> None:
    """Width and height of an element in grid units. The frame around a
    text (37 pixels for a variable, the rows above the pins of a box) was
    measured in the editor by codesys-mcp-toolkit (MIT)."""
    kind = node["kind"]
    if kind == "block":
        # The editor shows no names on the pins of an operator.
        shown = node["call"] != "operator"
        widest_in = max([_px(p) for p in node["ins"] + node["inouts"] if shown] or [0])
        widest_out = max([_px(p) for p in node["outs"] if shown] or [0])
        inner = max(_px(node["type"]), _px(node["instance"]), widest_in + widest_out + 16)
        node["w"] = max(4, _units(inner + 24))
        node["first"] = 2 if node["fb"] else 1
        node["h"] = node["first"] + max(len(node["ins"]) + len(node["inouts"]), len(node["outs"]), 1)
    elif kind == "comment":
        lines = node["text"].split("\n")
        node["w"] = max(6, _units(max(_px(line) for line in lines)) + 2)
        node["h"] = len(lines) + 1
    elif kind == "return":
        node["w"], node["h"] = _units(_px("RETURN") + 37), 1
    elif kind == "label":
        node["w"], node["h"] = _units(_px(node["text"] + ":") + 37), 1
    else:
        node["w"], node["h"] = _units(_px(node["text"]) + 37), 1


def _without_comments(code: str) -> str:
    """Structured Text without its comments. A (* *) comment can hold
    another one, and a text in quotes is not a comment."""
    out: list[str] = []
    i, depth, n = 0, 0, len(code)
    while i < n:
        two = code[i:i + 2]
        if depth:
            if two == "(*":
                depth, i = depth + 1, i + 2
            elif two == "*)":
                depth, i = depth - 1, i + 2
                if not depth:
                    out.append(" ")
            else:
                i += 1
        elif two == "(*":
            depth, i = 1, i + 2
        elif two == "//":
            while i < n and code[i] != "\n":
                i += 1
            out.append(" ")
        elif code[i] in "'\"":
            quote, k = code[i], i + 1
            while k < n and code[k] != quote:
                k += 2 if code[k] == "$" else 1
            out.append(code[i:k + 1])
            i = k + 1
        else:
            out.append(code[i])
            i += 1
    return "".join(out)


def interface_of(declaration: str) -> dict[str, Any] | None:
    """The pins a declaration gives its function block or function:
    {kind, name, inputs, outputs, in_outs}, each in the order declared.
    None when the text declares neither. A function block that extends
    another has `extends`, the name of its base: the pins here are then
    only its own, and those of the base come in front of them."""
    code = _without_comments(declaration or "")
    code = re.sub(r"\{\s*attribute\s+'hide'[^}]*\}", "{hide}", code, flags=re.I)
    code = re.sub(r"'(?:\$.|[^'$])*'", "''", code)
    head = re.match(r"\s*(?:\{[^}]*\}\s*)*(FUNCTION_BLOCK|FUNCTION)\b((?:\s+(?:PUBLIC|PRIVATE|"
                    r"PROTECTED|INTERNAL|FINAL|ABSTRACT))*)\s+([A-Za-z_]\w*)", code, re.I)
    if not head:
        return None
    out: dict[str, Any] = {
        "kind": "function_block" if head.group(1).upper() == "FUNCTION_BLOCK" else "function",
        "name": head.group(3), "inputs": [], "outputs": [], "in_outs": []}
    first = re.search(r"\bVAR(?:_[A-Z_]+)?\b", code[head.end():], re.I)
    base = re.search(r"\bEXTENDS\s+([A-Za-z_][\w.]*)",
                     code[head.end():head.end() + first.start() if first else len(code)], re.I)
    if base:
        out["extends"] = base.group(1)
    keys = {"VAR_INPUT": "inputs", "VAR_OUTPUT": "outputs", "VAR_IN_OUT": "in_outs"}
    for m in re.finditer(r"\b(VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT)\b(.*?)\bEND_VAR\b", code, re.S | re.I):
        text = re.sub(r"^\s*(?:(?:CONSTANT|RETAIN|PERSISTENT)\b\s*)*", "", m.group(2), flags=re.I)
        hidden = False
        for part in re.split(r"(\{[^}]*\})|;", text):
            if part is None:
                continue
            if part.startswith("{"):
                hidden = hidden or part == "{hide}"
                continue
            names, colon, _rest = part.partition(":")
            if colon and not hidden:
                for name in names.split(","):
                    name = re.sub(r"\s+AT\s+%\S+", "", name.strip(), flags=re.I).strip()
                    if _NAME.match(name):
                        out[keys[m.group(1).upper()]].append(name)
            if colon:
                hidden = False
    return out


def cfc_types(chart: Any) -> list[str]:
    """The types of the boxes of a chart whose pins are not in the table
    here: the names to ask the project about."""
    out: list[str] = []
    if not isinstance(chart, dict) or not isinstance(chart.get("blocks"), list):
        return out
    for b in chart["blocks"]:
        if not isinstance(b, dict):
            continue
        name = _text(b.get("type") or "")
        if not name or name.upper() in CFC_OPERATORS or name.upper() in CFC_BLOCKS:
            continue
        if name.lower() not in [n.lower() for n in out]:
            out.append(name)
    return out


def _cfc_int(value: Any, least: int = 0) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= least


def _cfc_names(value: Any) -> list[str] | None:
    """A list of pin names, or None when it is not one."""
    if not isinstance(value, list):
        return None
    names = [_text(v) for v in value]
    if [n for n in names if not _NAME.match(n)] or len(set(n.lower() for n in names)) != len(names):
        return None
    return names


def _cfc_plan(chart: Any, interfaces: dict[str, Any] | None = None) -> dict[str, Any]:
    """The checked chart: pages, nodes, wires and notes. Every problem is
    collected and reported at once, each with its place."""
    if not isinstance(chart, dict):
        raise DiagramError("'chart' is an object with 'blocks' and 'wires'.")
    problems: list[str] = []
    notes: list[str] = []
    known = dict((k.lower(), v) for k, v in (interfaces or {}).items() if isinstance(v, dict))
    for key in chart:
        if key not in _CFC_LISTS + ("pages", "wires"):
            problems.append("chart has no '%s'. It has: pages, %s, wires." % (key, ", ".join(_CFC_LISTS)))
    lists: dict[str, list] = {}
    for key in _CFC_LISTS + ("pages", "wires"):
        value = chart.get(key)
        if value is None:
            value = []
        if not isinstance(value, list):
            problems.append("chart.%s is a list." % key)
            value = []
        lists[key] = value
    if not lists["wires"] and not [k for k in _CFC_LISTS if lists[k]]:
        raise DiagramError("'chart' needs 'wires', and 'blocks' for the boxes they connect.")

    # --- pages
    pages: list[dict[str, Any]] = []
    for i, p in enumerate(lists["pages"]):
        where = "pages[%d]" % i
        page = dict(CFC_PAGE, name="", description="")
        if not isinstance(p, dict):
            problems.append(where + " is an object: {name, description, width, height, margin}.")
            pages.append(page)
            continue
        for key in p:
            if key not in ("name", "description", "width", "height", "margin"):
                problems.append("%s has no '%s'. A page has: name, description, width, height, "
                                "margin." % (where, key))
        for key in ("name", "description"):
            if p.get(key) is not None:
                page[key] = str(p[key])
        for key, least in (("width", 24), ("height", 8), ("margin", 2)):
            if p.get(key) is None:
                continue
            if not _cfc_int(p[key], least):
                problems.append("%s: '%s' is a whole number of grid units, %d or more."
                                % (where, key, least))
            else:
                page[key] = p[key]
        if page["width"] < 2 * page["margin"] + 8:
            problems.append("%s: a width of %d leaves no room between two margins of %d."
                            % (where, page["width"], page["margin"]))
        pages.append(page)
    paged = bool(pages)

    # --- elements
    nodes: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}

    def placed(item: dict[str, Any], node: dict[str, Any], where: str, area: str | None) -> None:
        node["page"] = 1 if paged else 0
        node["area"] = area if paged else None
        node["given"] = False
        if item.get("page") is not None:
            if not paged:
                problems.append("%s has a 'page', and the chart has no 'pages'." % where)
            elif not _cfc_int(item["page"], 1) or item["page"] > len(pages):
                problems.append("%s: page %s does not exist. The chart has %d page%s, counted "
                                "from 1." % (where, item["page"], len(pages),
                                             "" if len(pages) == 1 else "s"))
            else:
                node["page"] = item["page"]
        if item.get("area") is not None:
            if not paged:
                problems.append("%s has an 'area', and the chart has no 'pages'." % where)
            elif item["area"] not in _CFC_AREAS:
                problems.append("%s: 'area' is one of: left, content, right." % where)
            else:
                node["area"] = item["area"]
        x, y = item.get("x"), item.get("y")
        if x is None and y is None:
            return
        if not _cfc_int(x) or not _cfc_int(y):
            problems.append("%s: 'x' and 'y' go together and are whole numbers from 0, in grid "
                            "units." % where)
            return
        node["x"], node["y"], node["given"] = x, y, True

    def named(item: Any, key: str, i: int, optional_id: bool = False) -> tuple[dict, str] | None:
        where = "%s[%d]" % (key, i)
        if not isinstance(item, dict):
            problems.append("%s is an object with: %s." % (where, ", ".join(_CFC_KEYS[key])))
            return None
        ident = _text(item.get("id") or "")
        full = "%s (%s)" % (where, ident) if _NAME.match(ident) else where
        for k in item:
            if k not in _CFC_KEYS[key]:
                problems.append("%s has no '%s'. It can have: %s."
                                % (full, k, ", ".join(_CFC_KEYS[key])))
        if not ident and optional_id:
            return item, where
        if not _NAME.match(ident):
            problems.append(where + " needs an 'id': a name the wires use for it.")
            return None
        if ident.lower() in by_id:
            problems.append("The id %s is used twice (%s and %s)."
                            % (ident, by_id[ident.lower()]["where"], where))
            return None
        return item, full

    def add_node(node: dict[str, Any]) -> None:
        nodes.append(node)
        if node.get("id"):
            by_id[node["id"].lower()] = node

    for i, b in enumerate(lists["blocks"]):
        got = named(b, "blocks", i)
        if got is None:
            continue
        b, where = got
        kind = _text(b.get("type") or "")
        if not kind:
            problems.append("%s needs a 'type': TON, AND, ADD, ..." % where)
            continue
        if not _TYPE_NAME.match(kind):
            problems.append("%s: '%s' is not a type name." % (where, kind))
            continue
        instance = _text(b.get("instance") or "")
        if instance and not _is_operand(instance):
            problems.append("%s: '%s' is not an instance name." % (where, instance))
            continue
        node: dict[str, Any] = {"kind": "block", "id": _text(b["id"]), "where": where, "type": kind,
                                "instance": instance, "fb": bool(instance), "en": False,
                                "ins": [], "outs": [], "inouts": [], "pin_in": {}, "pin_out": {},
                                "result": None, "item": b, "face": None}
        face = known.get(kind.lower())
        if kind.upper() in CFC_BLOCKS:
            face = {"kind": "function_block", "inputs": list(CFC_BLOCKS[kind.upper()][0]),
                    "outputs": list(CFC_BLOCKS[kind.upper()][1]), "in_outs": []}
        if kind.upper() in CFC_OPERATORS:
            node["type"], node["call"] = kind.upper(), "operator"
            if instance:
                problems.append("%s: %s is an operator and has no instance." % (where, kind.upper()))
        elif instance:
            node["call"] = "functionblock"
            if face and face.get("kind") == "function":
                problems.append("%s: %s is a function and has no instance." % (where, kind))
                face = None
        else:
            node["call"] = "function"
            if face and face.get("kind") == "function_block":
                problems.append("%s: %s is a function block and needs an 'instance', a variable "
                                "of that type in the declaration." % (where, kind))
                face = None
        if face and face.get("extends"):
            # Only the pins of its own are known: not checked against them.
            node["base"] = _text(face["extends"])
            face = None
        node["face"] = face
        if b.get("en") is not None:
            if not isinstance(b["en"], bool):
                problems.append("%s: 'en' is true or false." % where)
            elif b["en"] and node["call"] == "function":
                problems.append("%s: EN and ENO on a function are not written. They are proven "
                                "for operators and function blocks only." % where)
            else:
                node["en"] = b["en"]
        for key in ("inputs", "outputs", "in_outs"):
            if b.get(key) is not None and _cfc_names(b[key]) is None:
                problems.append("%s: '%s' is a list of pin names, each once." % (where, key))
                b = dict(b, **{key: None})
                node["item"] = b
        if b.get("order") is not None and not _cfc_int(b["order"], 1):
            problems.append("%s: 'order' is a whole number from 1." % where)
        placed(b, node, where, "content")
        add_node(node)
    for i, item in enumerate(lists["inputs"]):
        got = named(item, "inputs", i)
        if got is None:
            continue
        item, where = got
        text = _text(item.get("expression") if item.get("expression") is not None else "")
        if not text:
            problems.append("%s needs an 'expression': the variable or value that is read." % where)
            continue
        if item.get("negate") is not None and not isinstance(item["negate"], bool):
            problems.append("%s: 'negate' is true or false." % where)
        node = {"kind": "input", "id": _text(item["id"]), "where": where, "text": text,
                "negate": item.get("negate") is True}
        placed(item, node, where, "left")
        add_node(node)
    for i, item in enumerate(lists["outputs"]):
        got = named(item, "outputs", i)
        if got is None:
            continue
        item, where = got
        text = _text(item.get("expression") or "")
        if not _is_target(text):
            problems.append("%s needs an 'expression': the variable that is written." % where)
            continue
        if item.get("store") not in (None, "set", "reset"):
            problems.append("%s: 'store' is set or reset." % where)
        if item.get("order") is not None and not _cfc_int(item["order"], 1):
            problems.append("%s: 'order' is a whole number from 1." % where)
        node = {"kind": "output", "id": _text(item["id"]), "where": where, "text": text,
                "store": item.get("store") if item.get("store") in ("set", "reset") else None,
                "item": item, "negate": False}
        placed(item, node, where, "right")
        add_node(node)
    for i, item in enumerate(lists["marks"]):
        got = named(item, "marks", i)
        if got is None:
            continue
        item, where = got
        text = _text(item.get("name") or "")
        if not _NAME.match(text):
            problems.append("%s needs a 'name'. The two marks of one name are joined." % where)
            continue
        if item.get("kind") not in (None, "source", "sink"):
            problems.append("%s: 'kind' is source (a wire goes in) or sink (wires come out)." % where)
        node = {"kind": "mark", "id": _text(item["id"]), "where": where, "text": text,
                "mark": item.get("kind") if item.get("kind") in ("source", "sink") else None,
                "item": item}
        placed(item, node, where, None)
        add_node(node)
    labels: dict[str, str] = {}
    for key in ("jumps", "labels", "returns"):
        for i, item in enumerate(lists[key]):
            got = named(item, key, i)
            if got is None:
                continue
            item, where = got
            if item.get("order") is not None and not _cfc_int(item["order"], 1):
                problems.append("%s: 'order' is a whole number from 1." % where)
            text = "RETURN"
            if key != "returns":
                text = _text(item.get("label") or "")
                if not _NAME.match(text):
                    problems.append("%s needs a 'label': the name of the place %s." % (
                        where, "to jump to" if key == "jumps" else "jumps go to"))
                    continue
                if key == "labels":
                    if text.lower() in labels:
                        problems.append("%s: the label %s is there already (%s)."
                                        % (where, text, labels[text.lower()]))
                    labels[text.lower()] = where
            node = {"kind": key[:-1], "id": _text(item["id"]), "where": where, "text": text,
                    "item": item}
            placed(item, node, where, "content")
            add_node(node)
    for node in nodes:
        if node["kind"] == "jump" and node["text"].lower() not in labels:
            problems.append("%s jumps to %s, and the chart has no label of that name. Add it to "
                            "'labels'." % (node["where"], node["text"]))
    for i, item in enumerate(lists["comments"]):
        got = named(item, "comments", i, optional_id=True)
        if got is None:
            continue
        item, where = got
        text = str(item.get("text") or "").replace("\r\n", "\n").strip()
        if not text:
            problems.append("%s needs a 'text'." % where)
            continue
        node = {"kind": "comment", "id": _text(item.get("id") or ""), "where": where, "text": text}
        placed(item, node, where, "content")
        add_node(node)

    # --- wires
    wires: list[dict[str, Any]] = []

    def end(text: Any, side: str, where: str) -> tuple[dict[str, Any], str] | None:
        text = _text(text if text is not None else "")
        if not text:
            problems.append("%s needs '%s'." % (where, side))
            return None
        whole = by_id.get(text.lower())
        head, dot, pin = text.partition(".")
        node = whole if whole is not None else by_id.get(head.lower())
        if node is None:
            # Not an element: a variable or a value that is read, or a
            # variable that is written. It becomes an element of its own.
            if side == "to" and not _is_target(text):
                problems.append("%s: '%s' is not a variable that can take a value." % (where, text))
                return None
            made = {"kind": "input" if side == "from" else "output", "id": "", "text": text,
                    "where": "%s '%s'" % (where, text), "negate": False, "store": None,
                    "item": {}, "page": None, "area": ("left" if side == "from" else "right")
                    if paged else None, "given": False}
            nodes.append(made)
            return made, ""
        if node["kind"] != "block":
            if whole is None:
                problems.append("%s: %s has no pins. Write '%s'." % (where, node["id"], node["id"]))
                return None
            if node["kind"] == "comment":
                problems.append("%s: %s is a comment. A comment has no wires." % (where, node["id"]))
                return None
            if node["kind"] == "label":
                problems.append("%s: %s is a label. A label has no wires." % (where, node["id"]))
                return None
            if side == "from" and node["kind"] in ("output", "return", "jump"):
                problems.append("%s: %s is %s. Nothing comes out of it." % (
                    where, node["id"], "an output" if node["kind"] == "output"
                    else "a " + node["kind"]))
                return None
            if side == "to" and node["kind"] == "input":
                problems.append("%s: %s is an input. Nothing goes into it." % (where, node["id"]))
                return None
            return node, ""
        return node, (pin if whole is None else "")

    for i, w in enumerate(lists["wires"]):
        where = "wires[%d]" % i
        if not isinstance(w, dict):
            problems.append(where + " is {from, to}.")
            continue
        for key in w:
            if key not in ("from", "to", "negate"):
                problems.append("%s has no '%s'. A wire has: from, to, negate." % (where, key))
        if w.get("negate") is not None and not isinstance(w["negate"], bool):
            problems.append("%s: 'negate' is true or false." % where)
        a, b = end(w.get("from"), "from", where), end(w.get("to"), "to", where)
        if a is None or b is None:
            continue
        wires.append({"from": a[0], "from_pin": a[1], "to": b[0], "to_pin": b[1], "where": where,
                      "negate": w.get("negate") is True, "ok": True})

    # --- the pins of each box
    for node in nodes:
        if node["kind"] == "block":
            _cfc_pins(node, wires, problems, notes)
    wires = [w for w in wires if w["ok"]]
    driven: dict[tuple[int, str], str] = {}
    for w in wires:
        dst = w["to"]
        key = (id(dst), w.get("to_xml", "").lower())
        if key in driven:
            problems.append("%s: %s already has a wire going into it (%s). An input takes one."
                            % (w["where"], _cfc_end_name(dst, w["to_pin"]), driven[key]))
            w["ok"] = False
            continue
        driven[key] = w["where"]
        if w["negate"]:
            if dst["kind"] != "block" and dst["kind"] != "output":
                problems.append("%s: 'negate' is for a wire into a box or an output."
                                % w["where"])
            elif dst["kind"] == "output":
                dst["negate"] = True
            elif w.get("to_side") == "inout":
                problems.append("%s: an in-out pin cannot be negated." % w["where"])
    wires = [w for w in wires if w["ok"]]

    # --- marks, outputs and returns
    sources: dict[str, dict[str, Any]] = {}
    for node in nodes:
        into = [w for w in wires if w["to"] is node]
        outof = [w for w in wires if w["from"] is node]
        if node["kind"] in ("output", "return", "jump") and not into:
            problems.append("%s has no wire going into it." % node["where"])
        if node["kind"] != "mark":
            continue
        kind = node["mark"]
        if into and outof:
            problems.append("%s has wires going in and coming out. A mark is either a source, "
                            "which takes one wire, or a sink, which gives the signal of the "
                            "source of the same name." % node["where"])
            continue
        seen = "source" if into else "sink" if outof else None
        if kind and seen and kind != seen:
            problems.append("%s is a %s by its 'kind' and a %s by its wires."
                            % (node["where"], kind, seen))
            continue
        kind = kind or seen
        if kind is None:
            problems.append("%s has no wire. Give it one, or say its 'kind': source or sink."
                            % node["where"])
            continue
        node["mark"] = kind
        if node["area"] is None and paged:
            node["area"] = "right" if kind == "source" else "left"
        if kind == "source":
            if not into:
                problems.append("%s is a source and has no wire going into it." % node["where"])
            if node["text"].lower() in sources:
                problems.append("%s: the mark %s already has a source (%s). A name has one."
                                % (node["where"], node["text"],
                                   sources[node["text"].lower()]["where"]))
            else:
                sources[node["text"].lower()] = node
    for node in nodes:
        if node["kind"] == "mark" and node["mark"] == "sink" and node["text"].lower() not in sources:
            problems.append("%s: the mark %s has no source. Add a mark of that name with a wire "
                            "going into it." % (node["where"], node["text"]))

    # --- pages: what the wires say about elements that name no page
    if paged:
        for node in nodes:
            if node["page"] is not None:
                continue
            ends = [w["to"] for w in wires if w["from"] is node] + \
                   [w["from"] for w in wires if w["to"] is node]
            node["page"] = ([n["page"] for n in ends if n["page"] is not None] or [1])[0]
        for w in wires:
            a, b = w["from"], w["to"]
            if a["page"] != b["page"]:
                problems.append(
                    "%s runs from page %d to page %d. A wire stays on its page. Join the pages "
                    "with two marks of one name: a wire into the mark on page %d, and a wire out "
                    "of the mark on page %d." % (w["where"], a["page"], b["page"], a["page"],
                                                 b["page"]))
    else:
        for node in nodes:
            node["page"] = 0

    # --- sizes, and the places that were given
    for node in nodes:
        _cfc_size(node)
    fixed = [n for n in nodes if n["given"]]
    for node in fixed:
        outside = _cfc_outside(node, pages)
        if outside:
            problems.append("%s is at x %d, y %d and is %d wide and %d high. %s"
                            % (node["where"], node["x"], node["y"], node["w"], node["h"], outside))
    for i, a in enumerate(fixed):
        for b in fixed[i + 1:]:
            if a["page"] == b["page"] and _cfc_overlap(a, b):
                problems.append(
                    "%s at x %d, y %d (%d wide, %d high) and %s at x %d, y %d (%d wide, %d high) "
                    "overlap%s." % (a["where"], a["x"], a["y"], a["w"], a["h"], b["where"], b["x"],
                                    b["y"], b["w"], b["h"],
                                    " on page %d" % a["page"] if paged else ""))

    # --- run order
    ordered = [n for n in nodes if n["kind"] in _CFC_RUN]
    with_order = [n for n in ordered if n["item"].get("order") is not None]
    if with_order and len(with_order) != len(ordered):
        missing = [n["where"] for n in ordered if n["item"].get("order") is None]
        problems.append("'order' is given for some elements and not for others: %s. Give it for "
                        "every box, output, jump, label and return, or for none; then they run "
                        "by the flow of the signals." % ", ".join(missing))
    elif not with_order and [n for n in ordered if n["kind"] in ("jump", "label", "return")]:
        problems.append("A chart with a jump, a label or a return needs an 'order' on every box, "
                        "output, jump, label and return: what runs between a jump and its label "
                        "is what the jump leaves out, and a return leaves out what runs after it.")
    elif with_order:
        taken: dict[int, str] = {}
        for n in with_order:
            if _cfc_int(n["item"]["order"], 1):
                if n["item"]["order"] in taken:
                    problems.append("%s and %s both have order %d."
                                    % (taken[n["item"]["order"]], n["where"], n["item"]["order"]))
                taken[n["item"]["order"]] = n["where"]
    if problems:
        raise DiagramError("The chart cannot be written: " + " ".join(problems))

    _cfc_layout(nodes, wires, pages)
    late = []
    for node in nodes:
        if node["given"]:
            continue
        outside = _cfc_outside(node, pages)
        if outside:
            late.append("%s was placed at x %d, y %d (%d wide, %d high). %s"
                        % (node["where"], node["x"], node["y"], node["w"], node["h"], outside))
    if late:
        raise DiagramError(
            "The chart does not fit its page%s: %s Make the page larger with 'width', 'height' "
            "or 'margin', give positions with 'x' and 'y', or move elements to another page and "
            "join them with marks." % ("s" if len(pages) > 1 else "", " ".join(late)))
    if with_order:
        ordered.sort(key=lambda n: n["item"]["order"])
    else:
        ordered = _cfc_flow(ordered, nodes, wires, notes)
    for i, node in enumerate(ordered):
        node["order"] = i + 1
    return {"pages": pages, "nodes": nodes, "wires": wires, "notes": notes}


def _cfc_end_name(node: dict[str, Any], pin: str) -> str:
    name = node.get("id") or "'%s'" % node.get("text", "")
    return "%s.%s" % (name, pin) if pin else name


def _cfc_pins(node: dict[str, Any], wires: list[dict[str, Any]], problems: list[str],
              notes: list[str]) -> None:
    """The pins of a box as they are written, and for each wire at the box
    the pin it ends at."""
    item, where, face = node["item"], node["where"], node["face"]
    into = [w for w in wires if w["to"] is node]
    outof = [w for w in wires if w["from"] is node]
    given = dict((k, _cfc_names(item.get(k)) if item.get(k) is not None else None)
                 for k in ("inputs", "outputs", "in_outs"))
    en = ["EN"] if node["en"] else []
    eno = ["ENO"] if node["en"] else []

    def bad(w: dict[str, Any], text: str) -> None:
        problems.append("%s: %s" % (w["where"], text))
        w["ok"] = False

    def pick(names: list[str], pin: str) -> str | None:
        for name in names:
            if name.lower() == pin.lower():
                return name
        return None

    def chosen(key: str, word: str, all_names: list[str]) -> list[str]:
        """The pins of one side: those the caller lists, else all."""
        if given[key] is None:
            return list(all_names)
        out = []
        for name in given[key]:
            real = pick(all_names, name)
            if real is None:
                problems.append("%s: %s has no %s '%s'. Its %ss are: %s."
                                % (where, node["type"], word, name, word,
                                   ", ".join(all_names) or "none"))
            else:
                out.append(real)
        return out

    if node["call"] == "operator":
        count = 0
        if given["inputs"] is not None:
            names = given["inputs"]
            if [n for n in names if not _FN_PIN.match(n)] or \
                    [int(_FN_PIN.match(n).group(1)) for n in names] != list(range(1, len(names) + 1)):
                problems.append("%s: the inputs of %s are In1, In2, ... in that order."
                                % (where, node["type"]))
            count = len(names)
        numbers = []
        for w in into:
            if node["en"] and w["to_pin"].lower() == "en":
                w["to_xml"], w["to_side"] = "EN", "in"
                continue
            m = _FN_PIN.match(w["to_pin"])
            if not w["to_pin"]:
                bad(w, "name the input of %s, for example '%s.In1'." % (node["id"], node["id"]))
            elif not m or int(m.group(1)) < 1:
                bad(w, "the inputs of %s are %sIn1, In2, ..." % (node["id"], "EN, " if node["en"] else ""))
            else:
                numbers.append(int(m.group(1)))
                # With EN in front CODESYS counts it as the first input.
                w["to_xml"], w["to_side"] = "In%d" % (int(m.group(1)) + len(en)), "in"
        if given["inputs"] is None:
            count = max(numbers or [0])
            if not count:
                problems.append("%s has no wire going into it." % where)
            for k in range(1, count + 1):
                if k not in numbers:
                    problems.append("%s.In%d has no wire: the inputs In1 to In%d all need one. "
                                    "To leave a pin open, list the pins in 'inputs'."
                                    % (node["id"], k, count))
        elif [k for k in numbers if k > count]:
            problems.append("%s: a wire goes to In%d, and 'inputs' lists %d."
                            % (where, max(numbers), count))
        least, most = CFC_ARITY[node["type"]]
        if count and (count < least or (most is not None and count > most)):
            problems.append("%s: %s takes %s, not %d." % (
                where, node["type"],
                "%d input%s" % (least, "" if least == 1 else "s") if most == least
                else "%d or more inputs" % least, count))
        node["ins"] = en + ["In%d" % (k + len(en)) for k in range(1, count + 1)]
        node["outs"] = eno + ["Out%d" % (1 + len(eno))]
        if given["outputs"] is not None or given["in_outs"] is not None:
            problems.append("%s: an operator has one result. 'outputs' and 'in_outs' are for "
                            "function blocks." % where)
        for w in outof:
            if node["en"] and w["from_pin"].lower() == "eno":
                w["from_xml"] = w["from_named"] = "ENO"
            elif w["from_pin"]:
                bad(w, "%s is an operator and has one result; write '%s'%s."
                    % (node["id"], node["id"], " or '%s.ENO'" % node["id"] if node["en"] else ""))
            else:
                # The connector names the result with an empty name.
                w["from_xml"], w["from_named"] = node["outs"][-1], ""
        return

    if face is not None:
        ins = chosen("inputs", "input", list(face.get("inputs") or []))
        inouts = chosen("in_outs", "in-out pin", list(face.get("in_outs") or []))
        if node["fb"]:
            outs = chosen("outputs", "output", list(face.get("outputs") or []))
        else:
            outs = []
    else:
        ins = list(given["inputs"] or [])
        inouts = list(given["in_outs"] or [])
        outs = list(given["outputs"] or []) if node["fb"] else []
        open_in, open_out = given["inputs"] is None, given["outputs"] is None and node["fb"]
        for w in into:
            if w["to_pin"] and _NAME.match(w["to_pin"]) and open_in \
                    and not pick(ins + inouts + en, w["to_pin"]):
                ins.append(w["to_pin"])
        for w in outof:
            if w["from_pin"] and _NAME.match(w["from_pin"]) and open_out \
                    and not pick(outs + eno, w["from_pin"]):
                outs.append(w["from_pin"])
        if open_in or open_out:
            why = "%s was not found in the project" % node["type"]
            if node.get("base"):
                why = "it extends %s, whose pins could not be read" % node["base"]
            notes.append("The pins of %s are not known here: %s. "
                         "%s was written with the pins the chart gives it%s. CODESYS checks them "
                         "when it builds." % (node["type"], why, node["id"],
                                              ": " + ", ".join(ins + inouts + outs)
                                              if ins + inouts + outs else ""))
    if not node["fb"]:
        if given["outputs"] is not None:
            problems.append("%s: a function has one result. 'outputs' is for function blocks."
                            % where)
        # CODESYS names the result of a function after the function.
        outs = [node["type"].split(".")[-1]]
    for w in into:
        if not w["to_pin"]:
            bad(w, "name the input of %s, for example '%s.%s'."
                % (node["id"], node["id"], (ins + inouts + ["IN"])[0]))
            continue
        real = pick(en + ins, w["to_pin"])
        side = "in"
        if real is None:
            real, side = pick(inouts, w["to_pin"]), "inout"
        if real is None:
            every = list((face or {}).get("inputs") or []) + list((face or {}).get("in_outs") or [])
            if face is not None and pick(every, w["to_pin"]):
                bad(w, "%s is left out of the pins listed for %s." % (w["to_pin"], node["id"]))
            else:
                bad(w, "%s (%s) has no input '%s'. Its inputs are: %s."
                    % (node["id"], node["type"], w["to_pin"], ", ".join(en + ins + inouts) or "none"))
            continue
        w["to_xml"], w["to_side"] = real, side
    for w in outof:
        pin = w["from_pin"]
        if not node["fb"]:
            if pin:
                bad(w, "%s is a function and has one result; write '%s'." % (node["id"], node["id"]))
            else:
                w["from_xml"] = w["from_named"] = outs[0]
            continue
        if not pin:
            first = (outs or [""])[0]
            if first.upper() not in ("Q", "Q1"):
                bad(w, "name the output of %s, for example '%s.%s'."
                    % (node["id"], node["id"], first or "Q"))
                continue
            pin = first
        real = pick(eno + outs, pin)
        if real is None:
            if face is not None and pick(list(face.get("outputs") or []), pin):
                bad(w, "%s is left out of the pins listed for %s." % (pin, node["id"]))
            elif pick(inouts, pin):
                bad(w, "%s is an in-out pin of %s. A wire out of an in-out pin is not written."
                    % (pin, node["id"]))
            else:
                bad(w, "%s (%s) has no output '%s'. Its outputs are: %s."
                    % (node["id"], node["type"], pin, ", ".join(eno + outs) or "none"))
            continue
        w["from_xml"] = w["from_named"] = real
    for names, word in ((en + ins + inouts, "input and in-out"), (eno + outs, "output")):
        seen: list[str] = []
        for name in names:
            if name.lower() in seen:
                problems.append("%s: the pin %s is among the %s pins twice.%s" % (
                    where, name, word, " EN and ENO come with 'en': true."
                    if name.upper() in ("EN", "ENO") and node["en"] else ""))
            seen.append(name.lower())
    node["ins"], node["inouts"], node["outs"] = en + ins, inouts, eno + outs


def _cfc_outside(node: dict[str, Any], pages: list[dict[str, Any]]) -> str:
    """Why an element is not inside its page, or '' when it is."""
    if not pages:
        return ""
    page = pages[node["page"] - 1]
    wide, high, margin = page["width"], page["height"], page["margin"]
    area = node["area"] or "content"
    low, top, name = {"left": (0, margin, "left margin"),
                      "right": (wide - margin, wide, "right margin"),
                      "content": (margin, wide - margin, "content area")}[area]
    out = []
    if node["x"] < low or node["x"] + node["w"] > top:
        out.append("The %s of page %d runs from x %d to x %d."
                   % (name, node["page"], low, top))
    if node["y"] + node["h"] > high:
        out.append("Page %d is %d high." % (node["page"], high))
    return " ".join(out)


def _cfc_overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return (a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"]
            and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"])


def _cfc_pin_row(node: dict[str, Any], side: str, pin: str) -> int:
    """The row of a pin of a placed element."""
    if node["kind"] != "block":
        return node["y"]
    if side == "out":
        return node["y"] + node["first"] + node["outs"].index(pin)
    if side == "inout":
        return node["y"] + node["first"] + len(node["ins"]) + node["inouts"].index(pin)
    return node["y"] + node["first"] + node["ins"].index(pin)


def _cfc_layout(nodes: list[dict[str, Any]], wires: list[dict[str, Any]],
                pages: list[dict[str, Any]]) -> None:
    """Places for the elements that have none, page by page. Boxes stand in
    columns by how many boxes come before them, level with the pin that
    feeds them. A variable that is read stands in front of the pin it
    feeds, one that is written behind its source. Places that were given
    are kept and nothing is put on top of them or of anything else."""
    for number in sorted(set(n["page"] for n in nodes)):
        here = [n for n in nodes if n["page"] == number]
        page = pages[number - 1] if pages else None
        taken = [n for n in here if n["given"]]

        def put(node: dict[str, Any], x: int, y: int) -> None:
            node["x"], node["y"] = max(0, x), max(0, y)
            while [o for o in taken if _cfc_overlap(node, o)]:
                node["y"] += 1
            taken.append(node)

        def in_margin(node: dict[str, Any]) -> bool:
            return page is not None and node["area"] in ("left", "right")

        boxes = [n for n in here if n["kind"] == "block"]
        # How many boxes come before a box: the longest way to it, with
        # the wire that closes a loop left out. A loop is entered at the
        # box nothing on the page feeds, else at the first one listed.
        feeds: dict[int, list[dict[str, Any]]] = dict((id(b), []) for b in boxes)
        fed: dict[int, list[dict[str, Any]]] = dict((id(b), []) for b in boxes)
        for w in wires:
            src, dst = w["from"], w["to"]
            if src["kind"] == "block" and dst["kind"] == "block" and src is not dst \
                    and src["page"] == number and dst["page"] == number \
                    and src not in feeds[id(dst)]:
                feeds[id(dst)].append(src)
                fed[id(src)].append(dst)
        state: dict[int, int] = {}
        after: list[dict[str, Any]] = []
        for start in [b for b in boxes if not feeds[id(b)]] + boxes:
            if id(start) in state:
                continue
            stack = [(start, iter(list(fed[id(start)])))]
            state[id(start)] = 1
            while stack:
                node, rest = stack[-1]
                for dst in rest:
                    if state.get(id(dst)) == 1:
                        feeds[id(dst)].remove(node)        # closes a loop
                    elif id(dst) not in state:
                        state[id(dst)] = 1
                        stack.append((dst, iter(list(fed[id(dst)]))))
                        break
                else:
                    stack.pop()
                    state[id(node)] = 2
                    after.append(node)
        depth: dict[int, int] = {}
        for node in reversed(after):
            depth[id(node)] = max([depth[id(s)] + 1 for s in feeds[id(node)]] or [0])
        columns = max([depth[id(b)] for b in boxes] or [-1]) + 1
        lead, body, trail = [2] * columns, [0] * columns, [2] * columns
        for b in boxes:
            d = depth[id(b)]
            body[d] = max(body[d], b["w"])
            for w in wires:
                if w["to"] is b and w["from"]["kind"] in ("input", "mark") \
                        and not w["from"]["given"] and not in_margin(w["from"]):
                    lead[d] = max(lead[d], w["from"]["w"] + 3)
                if w["from"] is b and w["to"]["kind"] in ("output", "mark", "return", "jump") \
                        and not w["to"]["given"] and not in_margin(w["to"]):
                    trail[d] = max(trail[d], w["to"]["w"] + 3)
        edge = page["margin"] + 1 if page else 2
        column_x = []
        x = edge
        for d in range(columns):
            x += lead[d]
            column_x.append(x)
            x += body[d] + trail[d]
        cursor = [2] * columns
        for b in sorted(boxes, key=lambda n: depth[id(n)]):
            if b["given"]:
                continue
            d = depth[id(b)]
            want = 2
            for w in wires:
                src = w["from"]
                if w["to"] is b and src["kind"] == "block" and "x" in src and src is not b \
                        and src["page"] == number and w["to_side"] == "in":
                    want = _cfc_pin_row(src, "out", w["from_xml"]) - b["first"] \
                        - b["ins"].index(w["to_xml"])
                    break
            put(b, column_x[d], max(cursor[d], want, 2))
            cursor[d] = b["y"] + b["h"] + 1
        floor = max([n["y"] + n["h"] for n in here if "x" in n] or [1]) + 1

        # What is read: in front of the first pin it feeds.
        loose = []
        for node in here:
            if node["given"] or node["kind"] not in ("input", "mark") or \
                    (node["kind"] == "mark" and node["mark"] != "sink"):
                continue
            target = None
            for w in wires:
                if w["from"] is node and w["to"]["kind"] == "block" and "x" in w["to"]:
                    target = w
                    break
            if target is None:
                # In front of what it feeds, when that has a place already.
                ahead = [w["to"] for w in wires if w["from"] is node and "x" in w["to"]]
                if ahead and not in_margin(node) and not in_margin(ahead[0]):
                    put(node, max(edge, ahead[0]["x"] - 3 - node["w"]), ahead[0]["y"])
                else:
                    loose.append(node)
                continue
            row = _cfc_pin_row(target["to"], target["to_side"], target["to_xml"])
            if in_margin(node):
                put(node, 2, row)
            else:
                put(node, max(edge, target["to"]["x"] - 3 - node["w"]), row)
        for node in loose:
            put(node, 2 if in_margin(node) else edge, floor)
            floor = node["y"] + 2
        # What is written: behind its source.
        for node in here:
            if node["given"] or node["kind"] not in ("output", "mark", "return", "jump") or \
                    (node["kind"] == "mark" and node["mark"] != "source"):
                continue
            feed = ([w for w in wires if w["to"] is node] or [None])[0]
            if feed is None or "x" not in feed["from"]:
                row, after = floor, edge
                floor += 2
            elif feed["from"]["kind"] == "block":
                src = feed["from"]
                row, after = _cfc_pin_row(src, "out", feed["from_xml"]), src["x"] + src["w"] + 3
            else:
                row, after = feed["from"]["y"], feed["from"]["x"] + feed["from"]["w"] + 3
            if in_margin(node):
                put(node, page["width"] - page["margin"] + 2, row)
            else:
                put(node, after, row)
        floor = max([n["y"] + n["h"] for n in here if "x" in n] or [1]) + 1
        for node in here:
            if node["kind"] in ("label", "comment") and not node["given"]:
                put(node, edge, floor)
                floor = node["y"] + node["h"] + 1


def _cfc_flow(ordered: list[dict[str, Any]], nodes: list[dict[str, Any]],
              wires: list[dict[str, Any]], notes: list[str]) -> list[dict[str, Any]]:
    """The run order by the flow of the signals: an element runs after
    what feeds it. An output runs right after its source. Where the chart
    has a loop, the box of the loop furthest to the top left runs first."""
    sources = dict((n["text"].lower(), n) for n in nodes
                   if n["kind"] == "mark" and n["mark"] == "source")

    def feeders(node: dict[str, Any], seen: tuple = ()) -> list[dict[str, Any]]:
        out = []
        for w in wires:
            if w["to"] is not node:
                continue
            src = w["from"]
            if src["kind"] == "mark":
                # The signal of a sink is that of the source of its name.
                src = sources.get(src["text"].lower())
                if src is None or id(src) in seen:
                    continue
                out.extend(feeders(src, seen + (id(src),)))
            elif src["kind"] == "block" and src is not node:
                out.append(src)
        return out

    needs = dict((id(n), feeders(n)) for n in ordered)

    def key(n: dict[str, Any]) -> tuple:
        return (0 if n["kind"] != "block" else 1, n["page"], n["x"], n["y"])

    done: list[dict[str, Any]] = []
    left = list(ordered)
    while left:
        ready = [n for n in left if not [f for f in needs[id(n)] if f in left]]
        if not ready:
            # A loop. One box of it has to run with a value of the cycle
            # before. A box that only waits for the loop is not cut at.
            def looped(n: dict[str, Any]) -> bool:
                seen, todo = set(), [f for f in needs[id(n)] if f in left]
                while todo:
                    f = todo.pop()
                    if f is n:
                        return True
                    if id(f) not in seen:
                        seen.add(id(f))
                        todo.extend(g for g in needs.get(id(f), ()) if g in left)
                return False

            ready = sorted([n for n in left if n["kind"] == "block" and looped(n)],
                           key=lambda n: (n["page"], n["x"], n["y"]))[:1]
            notes.append("The chart has a loop through %s. %s runs first there and uses the "
                         "value of the cycle before. Give 'order' to choose another place."
                         % (ready[0]["id"], ready[0]["id"]))
        pick = sorted(ready, key=key)[0]
        done.append(pick)
        left.remove(pick)
    return done


def _cfc_data(name: str, inner: str) -> str:
    return '<data name="%s" handleUnknown="implementation">%s</data>' % (name, inner)


def _cfc_xml(plan: dict[str, Any]) -> str:
    """The chart as CODESYS itself exports it, element for element."""
    pages, nodes, wires = plan["pages"], plan["nodes"], plan["wires"]
    parts: list[str] = []
    for i, page in enumerate(pages):
        # Layout of a page after codesys-mcp-toolkit (MIT).
        parts.append(
            '<vendorElement localId="%d">%s<alternativeText><xhtml xmlns="%s">page</xhtml>'
            '</alternativeText><addData>%s</addData></vendorElement>'
            % (i, POS, XHTML, _cfc_data(_CFC_PAGE, (
                '<page name=%s description=%s marginwidth="%d" width="%d" height="%d" '
                'index="%d" xmlns=""/>' % (quoteattr(page["name"]), quoteattr(page["description"]),
                                          page["margin"], page["width"], page["height"], i)))))
    for i, node in enumerate(nodes):
        node["n"] = len(pages) + i
    # CODESYS keeps a wire only when it runs through a connector of its
    # own that names the output it comes from. A plain reference from pin
    # to pin is dropped on import.
    for i, w in enumerate(wires):
        w["n"] = len(pages) + len(nodes) + i
        src = w["from"]
        name = src["text"] if src["kind"] in ("input", "mark") else w["from_named"]
        parts.append('<connector localId="%d" name="">%s<connectionPointIn><connection '
                     'refLocalId="%d" formalParameter=%s/></connectionPointIn></connector>'
                     % (w["n"], POS, src["n"], quoteattr(name)))

    def into(node: dict[str, Any], pin: str = "") -> dict[str, Any] | None:
        for w in wires:
            if w["to"] is node and w.get("to_xml", "").lower() == pin.lower():
                return w
        return None

    def point(row: int, wire: dict[str, Any] | None) -> str:
        return ('<connectionPointIn><relPosition x="0" y="%d"/>%s</connectionPointIn>'
                % (row, '<connection refLocalId="%d"/>' % wire["n"] if wire else ""))

    def extra(node: dict[str, Any], own: str = "") -> str:
        info = ""
        if pages:
            info = _cfc_data(_CFC_PAGE_INFO, '<pageInfo pageId="%d" pageArea="%s" xmlns=""/>'
                             % (node["page"] - 1, _CFC_AREAS[node["area"] or "content"]))
        return "<addData>%s%s</addData>" % (info, own) if info or own else ""

    for node in nodes:
        at = '<position x="%d" y="%d"/>' % (node["x"], node["y"])
        kind = node["kind"]
        if kind == "input":
            parts.append('<inVariable localId="%d"%s>%s<connectionPointOut><expression/>'
                         '</connectionPointOut><expression>%s</expression>%s</inVariable>'
                         % (node["n"], ' negated="true"' if node["negate"] else "", at,
                            escape(node["text"]), extra(node)))
        elif kind == "output":
            parts.append('<outVariable localId="%d" executionOrderId="%d"%s%s>%s%s'
                         '<expression>%s</expression>%s</outVariable>'
                         % (node["n"], node["order"], ' negated="true"' if node["negate"] else "",
                            ' storage="%s"' % node["store"] if node["store"] else "", at,
                            point(0, into(node)), escape(node["text"]), extra(node)))
        elif kind == "return":
            parts.append('<return localId="%d" executionOrderId="%d">%s%s%s</return>'
                         % (node["n"], node["order"], at, point(0, into(node)), extra(node)))
        elif kind == "jump":
            parts.append('<jump localId="%d" executionOrderId="%d" label=%s>%s%s%s</jump>'
                         % (node["n"], node["order"], quoteattr(node["text"]), at,
                            point(0, into(node)), extra(node)))
        elif kind == "label":
            parts.append('<label localId="%d" executionOrderId="%d" label=%s>%s%s</label>'
                         % (node["n"], node["order"], quoteattr(node["text"]), at, extra(node)))
        elif kind == "comment":
            parts.append('<comment localId="%d" height="0" width="0">%s<content><xhtml xmlns="%s">'
                         '%s</xhtml></content>%s</comment>'
                         % (node["n"], at, XHTML, escape(node["text"]), extra(node)))
        elif kind == "mark":
            # Layout of a connection mark after codesys-mcp-toolkit (MIT).
            name = quoteattr(node["text"])
            if node["mark"] == "source":
                pins = ('<inputVariables><variable formalParameter=%s>%s</variable>'
                        '</inputVariables>' % (name, point(0, into(node))))
            else:
                pins = ('<outputVariables><variable formalParameter=%s><connectionPointOut>'
                        '<expression/></connectionPointOut></variable></outputVariables>' % name)
            parts.append(
                '<vendorElement localId="%d">%s<alternativeText><xhtml xmlns="%s">%s</xhtml>'
                '</alternativeText>%s%s</vendorElement>'
                % (node["n"], at, XHTML, escape(node["text"]), pins, extra(node, _cfc_data(
                    _CFC_ELEMENT, '<ElementType xmlns="">%sConnectionMark</ElementType>'
                    % node["mark"]))))
        else:
            ins = ""
            for k, pin in enumerate(node["ins"]):
                wire = into(node, pin)
                ins += '<variable formalParameter=%s%s>%s</variable>' % (
                    quoteattr(pin), ' negated="true"' if wire and wire["negate"] else "",
                    point(k, wire))
            inouts = "".join(
                '<variable formalParameter=%s>%s<connectionPointOut><expression/>'
                '</connectionPointOut></variable>'
                % (quoteattr(pin), point(len(node["ins"]) + k, into(node, pin)))
                for k, pin in enumerate(node["inouts"]))
            outs = "".join(
                '<variable formalParameter=%s><connectionPointOut><relPosition x="0" y="%d"/>'
                '<expression/></connectionPointOut></variable>' % (quoteattr(pin), k)
                for k, pin in enumerate(node["outs"]))
            parts.append(
                '<block localId="%d" executionOrderId="%d" typeName=%s%s>%s<inputVariables>%s'
                '</inputVariables><inOutVariables>%s</inOutVariables><outputVariables>%s'
                '</outputVariables>%s</block>'
                % (node["n"], node["order"], quoteattr(node["type"]),
                   " instanceName=%s" % quoteattr(node["instance"]) if node["fb"] else "",
                   at, ins, inouts, outs, extra(node, _cfc_data(
                       _CFC_CALL, '<CallType xmlns="">%s</CallType>' % node["call"]))))
    return ('<ST><xhtml xmlns="%s"/></ST><addData>%s</addData>' % (XHTML, _cfc_data(
        _CFC, '<CFC%s>%s</CFC>' % (' page-oriented="true"' if pages else "", "".join(parts)))))


def cfc_body(chart: dict[str, Any], interfaces: dict[str, Any] | None = None) -> str:
    return _cfc_xml(_cfc_plan(chart, interfaces))


def cfc_notes(chart: dict[str, Any], interfaces: dict[str, Any] | None = None) -> list[str]:
    """What a caller should know about how a chart was written: pins that
    could not be checked, and where a loop was cut."""
    return _cfc_plan(chart, interfaces)["notes"]


def cfc_written(name: str, chart: dict, pou_type: str = "program",
                interfaces: dict[str, Any] | None = None) -> tuple[str, list[str]]:
    """The file for a chart, and the notes about how it was written."""
    plan = _cfc_plan(chart, interfaces)
    return document(name, pou_type, _cfc_xml(plan)), plan["notes"]


def cfc(name: str, chart: dict, pou_type: str = "program",
        interfaces: dict[str, Any] | None = None) -> str:
    """`interfaces` gives the pins of types that are not in the table of
    standard function blocks: {type name: {kind, inputs, outputs, in_outs}}."""
    return cfc_written(name, chart, pou_type, interfaces)[0]


# ---------------------------------------------------------------------------
# The file around a body
# ---------------------------------------------------------------------------
def document(name: str, pou_type: str, body: str, after_body: str = "",
             actions: str = "") -> str:
    if not _NAME.match(name or ""):
        raise DiagramError("'%s' is not a name: letters, digits and _ only." % name)
    if pou_type not in POU_TYPES:
        raise DiagramError("type is one of: %s." % ", ".join(sorted(POU_TYPES)))
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<project xmlns="%s">'
        '<fileHeader companyName="" productName="mcptoolkit-for-codesys" productVersion="1" '
        'creationDateTime="2000-01-01T00:00:00"/>'
        '<contentHeader name="diagram" modificationDateTime="2000-01-01T00:00:00">'
        '<coordinateInfo><fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld>'
        '<sfc><scaling x="1" y="1"/></sfc></coordinateInfo></contentHeader>'
        '<types><dataTypes/><pous><pou name=%s pouType="%s"><interface/>'
        '%s<body>%s</body>%s</pou></pous></types>'
        '<instances><configurations/></instances></project>'
        % (NS, quoteattr(name), POU_TYPES[pou_type], actions, body, after_body))


def ladder(name: str, rungs: list, pou_type: str = "program") -> str:
    return document(name, pou_type, ladder_body(rungs))


def fbd(name: str, networks: list, pou_type: str = "program") -> str:
    return document(name, pou_type, fbd_body(networks))


def sfc(name: str, sequence: list, pou_type: str = "program",
        flags: list[str] | None = None) -> str:
    body, actions = sfc_parts(sequence)
    return document(name, pou_type, body, sfc_settings(flags), actions)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(el: ET.Element, name: str) -> ET.Element | None:
    for child in el:
        if _local(child.tag) == name:
            return child
    return None


def _children(el: ET.Element, name: str) -> list[ET.Element]:
    found = _find(el, name)
    return list(found) if found is not None else []


def _all_text(el: ET.Element | None) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def _refs(el: ET.Element | None) -> list[dict[str, Any]]:
    out = []
    if el is None:
        return out
    for c in el.iter():
        if _local(c.tag) == "connection" and c.get("refLocalId") is not None:
            item: dict[str, Any] = {"id": int(c.get("refLocalId"))}
            if c.get("formalParameter"):
                item["pin"] = c.get("formalParameter")
            out.append(item)
    return out


_SKIP = ("leftPowerRail", "rightPowerRail")


def _element(el: ET.Element) -> dict[str, Any] | None:
    tag = _local(el.tag)
    if tag in _SKIP or el.get("localId") is None:
        return None
    if tag == "vendorElement":
        return None
    item: dict[str, Any] = {"id": int(el.get("localId")), "kind": tag}
    for attr, key in (("negated", "negated"), ("storage", "storage"), ("edge", "edge"),
                      ("typeName", "type"), ("instanceName", "instance"), ("name", "name"),
                      ("initialStep", "initial"), ("targetName", "target"),
                      ("label", "label")):
        value = el.get(attr)
        if value in (None, "false", "none"):
            continue
        item[key] = True if value == "true" else value
    for name, key in (("variable", "variable"), ("expression", "expression")):
        child = _find(el, name)
        if child is not None and _all_text(child):
            item[key] = _all_text(child)
    if tag == "comment":
        text = _all_text(_find(el, "content"))
        if not text:
            return None
        item["text"] = text
    if tag == "block":
        pins = {}
        for v in _children(el, "inputVariables"):
            refs = _refs(v)
            if v.get("negated") == "true":
                for r in refs:
                    r["negated"] = True
            if v.get("edge") not in (None, "none"):
                for r in refs:
                    r["edge"] = v.get("edge")
            pins[v.get("formalParameter")] = refs
        item["inputs"] = pins
        item["outputs"] = [v.get("formalParameter") for v in _children(el, "outputVariables")]
        # A variable written on an output pin, and a negated output pin.
        written, negated = {}, []
        for v in _children(el, "outputVariables"):
            point = _find(v, "connectionPointOut")
            target = _find(point, "expression") if point is not None else None
            if target is not None:
                written[v.get("formalParameter")] = _all_text(target)
            if v.get("negated") == "true":
                negated.append(v.get("formalParameter"))
        if written:
            item["written"] = written
        if negated:
            item["negated_outputs"] = negated
        in_outs = {}
        for v in _children(el, "inOutVariables"):
            in_outs[v.get("formalParameter")] = _refs(v)
        if in_outs:
            item["in_outs"] = in_outs
    elif tag == "transition":
        item["from"] = _wired_from(el)
        condition = _find(el, "condition")
        item["condition_from"] = _refs(condition)
        if condition is not None and not item["condition_from"]:
            # A transition object or text in the condition itself.
            for c in condition.iter():
                if _local(c.tag) == "reference" and c.get("name"):
                    item["condition_object"] = c.get("name")
                elif _local(c.tag) == "inline":
                    item["condition_inline"] = _all_text(c)
    else:
        refs = _wired_from(el)
        if refs:
            item["from"] = refs
    if tag == "actionBlock":
        calls = []
        for a in el:
            if _local(a.tag) != "action":
                continue
            ref = _find(a, "reference")
            call: dict[str, Any] = {"qualifier": a.get("qualifier") or "N"}
            if ref is not None and ref.get("name"):
                call["name"] = ref.get("name")
            else:
                call["inline"] = True
            for attr, key in (("duration", "time"), ("indicator", "indicator")):
                if a.get(attr):
                    call[key] = a.get(attr)
            other = _sfc_other_attributes(a)
            if other:
                call["other_attributes"] = other
            calls.append(call)
        item["actions"] = calls
    if tag in ("step", "transition", "jumpStep", "macroStep"):
        attributes = _sfc_attributes(el)
        for guid, key in ((SFC_ENTRY, "entry_action"), (SFC_EXIT, "exit_action"),
                          (SFC_MIN, "min"), (SFC_MAX, "max")):
            if attributes.get(guid):
                item[key] = attributes[guid]
        other = _sfc_other_attributes(el)
        if other:
            item["other_attributes"] = other
    pos = _find(el, "position")
    if pos is not None and (pos.get("x") != "0" or pos.get("y") != "0"):
        item["x"], item["y"] = int(float(pos.get("x"))), int(float(pos.get("y")))
    return item


def _wired_from(el: ET.Element) -> list[dict[str, Any]]:
    """What an element is wired to, from every connectionPointIn it has.
    The closing of an SFC branch has one per path."""
    out: list[dict[str, Any]] = []
    for child in el:
        if _local(child.tag) == "connectionPointIn":
            out.extend(_refs(child))
    return out


# What CODESYS writes on every SFC element, with the value it has when
# nothing is set. What the others mean is not known.
_SFC_PLAIN = {
    "01580b27-6378-448b-8ecb-0e4b795b58d6": "FALSE",
    "bc882c11-1e91-4dd8-a6b8-2075724ed18b": "0",
    "62e1754b-7629-4e63-9cec-10ae0c536f1f": "FALSE",
    "8294df19-5962-4dee-a874-1051dabb0e3e": "0",
}
# The name or text, the initial flag, parallel or not, the qualifier:
# each repeats what the element itself says.
_SFC_REPEATS = (_A_NAME, _A_INITIAL, "23bdaa98-72ec-41f7-817b-9dede5697086",
                "e174fc0d-80b0-4a9e-a530-ca239c249a50")


def _sfc_attributes(el: ET.Element) -> dict[str, str]:
    out: dict[str, str] = {}
    data = _find(el, "addData")
    if data is None:
        return out
    for a in data.iter():
        if _local(a.tag) == "attribute" and a.get("guid"):
            out[a.get("guid")] = (a.text or "").strip()
    return out


def _sfc_other_attributes(el: ET.Element) -> dict[str, str]:
    """Settings of an SFC element that this module cannot write."""
    out = {}
    for guid, value in _sfc_attributes(el).items():
        if guid in _SFC_REPEATS or guid in (SFC_ENTRY, SFC_EXIT, SFC_MIN, SFC_MAX):
            continue
        if _SFC_PLAIN.get(guid) == value:
            continue
        out[guid] = value
    return out


def _is_network_title(el: ET.Element) -> bool:
    return _local(el.tag) == "vendorElement" and "networktitle" in _all_text(_find(el, "addData"))


def _sfc_defined(pou: ET.Element, what: str) -> list[dict[str, Any]]:
    """The actions (or transition objects) an exported program has."""
    out = []
    for a in _children(pou, what):
        if not a.get("name"):
            continue
        item: dict[str, Any] = {"name": a.get("name")}
        body = _find(a, "body")
        if body is None or not len(body):
            item["language"] = "none"
        else:
            item["language"] = _local(body[0].tag)
            if item["language"] == "ST":
                if any(_local(d.tag) == "CFC" for d in body.iter()):
                    item["language"] = "CFC"
                else:
                    # The text as it stands, not trimmed: it is written back.
                    text = _find(body[0], "xhtml")
                    item["code"] = "".join((text if text is not None else body[0]).itertext())
        out.append(item)
    return out


def _sfc_flags_read(pou: ET.Element) -> tuple[list[str], list[str]]:
    """(flags, notes): the flags of the chart that are switched on, and
    what its settings hold that `sfc_settings` cannot write."""
    flags: list[str] = []
    notes: list[str] = []
    names = dict((el, name) for name, el in SFC_FLAGS.items())
    for el in pou.iter():
        if _local(el.tag) != "SFCSettings":
            continue
        for child in el:
            tag = _local(child.tag)
            if tag == "CalcActiveTransOnly" and (child.text or "").strip().lower() != "false":
                notes.append("The SFC settings of the program have 'calculate active "
                             "transitions only' switched on, which pou.write_sfc cannot write.")
            if tag != "Flags":
                continue
            for flag in child:
                state = (flag.get("Declare"), flag.get("Use"))
                if state == ("true", "false"):
                    continue
                element = _local(flag.tag)
                if state == ("true", "true") and element in names:
                    flags.append(names[element])
                else:
                    notes.append(
                        "The SFC settings of the program have the flag %s with Declare %s and "
                        "Use %s, which pou.write_sfc cannot write."
                        % (element, flag.get("Declare"), flag.get("Use")))
    return [name for name in SFC_FLAGS if name in flags], notes


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


_SFC_KNOWN = ("step", "transition", "jumpStep", "actionBlock", "inVariable",
              "selectionDivergence", "selectionConvergence",
              "simultaneousDivergence", "simultaneousConvergence")


_SFC_ELEMENT_DATA = "http://www.3s-software.com/plcopenxml/sfc/element"
_SFC_POINT = ("position", "connectionPointIn", "connectionPointOut", "addData")
# What each element of a chart may hold for `sfc` to write it again:
# (attributes, children). Taken from what CODESYS V3.5 SP22, SP20 and SP19
# export (tests/fixtures/diagrams) and from what `sfc` writes. Anything
# else is said, and the chart is then not returned in the write form.
_SFC_HOLDS: dict[str, tuple[tuple, tuple]] = {
    "step": (("localId", "name", "initialStep"), _SFC_POINT + ("connectionPointOutAction",)),
    "transition": (("localId",), ("position", "connectionPointIn", "condition", "addData")),
    "jumpStep": (("localId", "targetName"), ("position", "connectionPointIn", "addData")),
    "inVariable": (("localId",), ("position", "connectionPointOut", "expression")),
    "actionBlock": (("localId",), ("position", "connectionPointIn", "action")),
    "action": (("localId", "qualifier", "duration", "indicator"),
               ("relPosition", "reference", "connectionPointOut", "addData")),
    "selectionDivergence": (("localId", "name"), _SFC_POINT),
    "simultaneousDivergence": (("localId", "name"), _SFC_POINT),
    "selectionConvergence": (("localId",), _SFC_POINT),
    "simultaneousConvergence": (("localId",), _SFC_POINT),
    # A transition object or text in the condition is said where the
    # transition is read.
    "condition": ((), ("connectionPointIn", "reference", "inline")),
    "connectionPointIn": ((), ("connection", "relPosition")),
    "connectionPointOut": (("formalParameter",), ("relPosition",)),
    "connectionPointOutAction": (("formalParameter",), ("relPosition",)),
    "connection": (("refLocalId", "formalParameter"), ()),
    "position": (("x", "y"), ()),
    "relPosition": (("x", "y"), ()),
    "reference": (("name",), ()),
    "expression": ((), ()),
    "addData": ((), ("data",)),
    "data": (("name", "handleUnknown"), ("attributes",)),
    "attributes": ((), ("attribute",)),
    "attribute": (("guid",), ()),
}


def _sfc_extras(el: ET.Element, use: str, notes: list[str], top: bool = True) -> None:
    """Say what an element of a chart holds that `sfc` does not write: an
    attribute or a child that is not in _SFC_HOLDS, at any depth."""
    tag = _local(el.tag)
    held = _SFC_HOLDS.get(tag)
    if held is None:
        return
    at = "" if top else " in its <%s>" % tag
    for key, value in sorted(el.attrib.items()):
        key = _local(key)
        if key == "negated" and value == "false":
            continue
        if key == "name" and tag.endswith("Divergence"):
            if value.strip():
                notes.append("%s has the label %s, which pou.write_sfc cannot write."
                             % (use, value))
            continue
        if key not in held[0]:
            notes.append("%s has %s=\"%s\"%s, which pou.write_sfc cannot write."
                         % (use, key, value, at))
    if tag == "data" and el.get("name") != _SFC_ELEMENT_DATA:
        notes.append("%s has vendor data called %s, which pou.write_sfc cannot write."
                     % (use, el.get("name")))
        return
    if tag == "condition" and [c for c in el if _local(c.tag) in ("reference", "inline")]:
        return
    for child in el:
        name = _local(child.tag)
        if name not in held[1]:
            notes.append("%s has a <%s>%s, which pou.write_sfc cannot write." % (use, name, at))
        else:
            _sfc_extras(child, use, notes, False)


def _sfc_read(content: ET.Element, actions: list[dict[str, Any]]) -> tuple[
        list[dict[str, Any]] | None, list[str], dict[str, str]]:
    """(sequence, notes, used): the chart in the form `sfc` takes, what
    stands in the way, and the code of the actions the chart uses by name.

    The chart is walked along its wires from the step nothing leads to.
    A branch is matched to its closing by kind and by the order of the
    closing's inputs: every path has to arrive there, each on its own
    input, in the order the paths leave the opening. Every element has to
    be reached exactly once. There is a sequence only when all of that
    holds and nothing in the chart is left out of it.

    Walking a structured chart by recursion, with a path that ends in a
    jump still reaching the closing of its branch, follows
    johannesPettersson80/codesys-mcp-toolkit (MIT licence). The checks
    and the code are this project's.
    """
    notes: list[str] = []
    code = dict((a["name"].lower(), a) for a in actions)
    nodes: dict[int, dict[str, Any]] = {}
    order: list[int] = []
    for el in content:
        tag = _local(el.tag)
        if tag not in _SFC_KNOWN or not (el.get("localId") or "").isdigit():
            notes.append("The chart has an element of kind %s, which pou.write_sfc cannot "
                         "write." % tag)
            continue
        ident = int(el.get("localId"))
        if ident in nodes:
            notes.append("Two elements of the chart have the id %d." % ident)
            continue
        ins = [[int(c.get("refLocalId")) for c in point
                if _local(c.tag) == "connection" and (c.get("refLocalId") or "").isdigit()]
               for point in el if _local(point.tag) == "connectionPointIn"]
        nodes[ident] = {"el": el, "tag": tag, "ins": ins, "id": ident}
        order.append(ident)
        _sfc_extras(el, "Step %s" % el.get("name") if tag == "step"
                    else "The %s with id %d" % (tag, ident), notes)
    notes = sorted(set(notes), key=notes.index)

    def what(ident: int) -> str:
        node = nodes[ident]
        if node["tag"] == "step":
            return "step %s" % node["el"].get("name")
        return "the %s with id %d" % (node["tag"], ident)

    after: dict[int, list[int]] = {}
    blocks: dict[int, list[dict[str, Any]]] = {}
    lost: list[int] = []
    for ident in order:
        node = nodes[ident]
        wired = [ref for point in node["ins"] for ref in point]
        for ref in wired:
            if ref not in nodes:
                notes.append("%s is wired to the id %d, which is not in the chart."
                             % (_upper(what(ident)), ref))
        if node["tag"] == "inVariable":
            continue
        if node["tag"] == "actionBlock":
            if len(wired) == 1 and wired[0] in nodes and nodes[wired[0]]["tag"] == "step":
                blocks.setdefault(wired[0], []).append(node)
            else:
                lost.append(ident)
            continue
        for ref in wired:
            if ident not in after.setdefault(ref, []):
                after[ref].append(ident)
    if lost:
        notes.append("An action block does not hang on one step (id %s)."
                     % ", ".join(str(i) for i in lost))

    # How often each action is used, to tell a name made from the step
    # from one that is shared.
    count: dict[str, int] = {}
    for ident in order:
        node = nodes[ident]
        if node["tag"] == "step":
            attributes = _sfc_attributes(node["el"])
            for guid in (SFC_ENTRY, SFC_EXIT):
                if attributes.get(guid):
                    count[attributes[guid].lower()] = count.get(attributes[guid].lower(), 0) + 1
        elif node["tag"] == "actionBlock":
            for a in node["el"]:
                ref = _find(a, "reference") if _local(a.tag) == "action" else None
                if ref is not None and ref.get("name"):
                    count[ref.get("name").lower()] = count.get(ref.get("name").lower(), 0) + 1

    used: dict[str, str] = {}
    variables: list[int] = []
    initial: list[dict[str, Any]] = []

    def text_of(name: str, use: str) -> tuple[str, str] | None:
        known = code.get(name.lower())
        if known is None:
            notes.append("%s names %s, which is not an action of the program." % (use, name))
        elif known.get("language") != "ST":
            notes.append("%s runs the action %s, which is written in %s. pou.write_sfc "
                         "writes actions in Structured Text only."
                         % (use, name, known.get("language")))
        else:
            used[known["name"]] = known.get("code") or ""
            return known["name"], known.get("code") or ""
        return None

    def others(el: ET.Element, use: str) -> None:
        other = _sfc_other_attributes(el)
        if other:
            notes.append("%s has a setting this tool cannot write (%s)." % (
                use, ", ".join("%s = %s" % kv for kv in sorted(other.items()))))

    def step_item(node: dict[str, Any]) -> dict[str, Any]:
        el = node["el"]
        name = el.get("name") or ""
        item: dict[str, Any] = {"step": name}
        if el.get("initialStep") == "true":
            initial.append(item)
        others(el, "step %s" % name)
        attributes = _sfc_attributes(el)
        for key, guid in (("entry", SFC_ENTRY), ("exit", SFC_EXIT)):
            if not attributes.get(guid):
                continue
            found = text_of(attributes[guid], "Step %s (%s)" % (name, key))
            if found is None:
                continue
            # A name the writer makes from the step comes back as text
            # alone. Any other name is kept, and so is an action without
            # text: the writer leaves out an entry or exit that is ''.
            if found[1] and found[0] == "%s_%s" % (name, key) \
                    and count.get(found[0].lower()) == 1:
                item[key] = found[1]
            else:
                item[key] = {"name": found[0], "code": found[1]}
        for key, guid in (("min", SFC_MIN), ("max", SFC_MAX)):
            if attributes.get(guid):
                item[key] = attributes[guid]
        hung = blocks.get(node["id"], [])
        if len(hung) > 1:
            notes.append("Step %s has more than one action block." % name)
        calls = []
        for block in hung:
            seen.add(block["id"])
            for a in block["el"]:
                if _local(a.tag) != "action":
                    continue
                use = "Step %s" % name
                ref = _find(a, "reference")
                if ref is None or not ref.get("name"):
                    notes.append("%s has an action written inside its action block." % use)
                    continue
                qualifier = a.get("qualifier") or "N"
                if qualifier not in SFC_QUALIFIERS + SFC_TIMED:
                    notes.append("%s uses the qualifier %s, which pou.write_sfc cannot write."
                                 % (use, qualifier))
                if a.get("indicator"):
                    notes.append("%s: the action %s has an indicator, which pou.write_sfc "
                                 "cannot write." % (use, ref.get("name")))
                others(a, "%s: the action %s" % (use, ref.get("name")))
                found = text_of(ref.get("name"), use)
                if found is None:
                    continue
                call = {"qualifier": qualifier, "name": found[0], "code": found[1]}
                if a.get("duration"):
                    call["time"] = a.get("duration")
                calls.append(call)
        if calls:
            item["actions"] = calls
        return item

    def transition_item(node: dict[str, Any]) -> dict[str, Any]:
        el = node["el"]
        others(el, "the transition with id %d" % node["id"])
        condition = _find(el, "condition")
        refs = [r["id"] for r in _refs(condition)]
        if len(refs) == 1 and refs[0] in nodes and nodes[refs[0]]["tag"] == "inVariable":
            variables.append(refs[0])
            return {"transition": _all_text(_find(nodes[refs[0]]["el"], "expression"))}
        named = [c.get("name") for c in (condition.iter() if condition is not None else [])
                 if _local(c.tag) == "reference" and c.get("name")]
        notes.append("The transition with id %d is not a plain expression%s." % (
            node["id"], " (it uses the transition object %s)" % named[0] if named else ""))
        return {"transition": ""}

    seen: set[int] = set()
    broken: list[str] = []

    def follower(ident: int) -> int | None:
        nxt = after.get(ident, [])
        if len(nxt) > 1:
            broken.append("%s leads to %d elements (ids %s) without a branch."
                          % (_upper(what(ident)), len(nxt), ", ".join(str(i) for i in nxt)))
            return None
        return nxt[0] if nxt else None

    def line(start: int | None) -> tuple[list[dict[str, Any]], int | None, int | None]:
        """(items, last, closing): one line of the chart from `start`, the
        id of its last element, and the closing of a branch it runs into."""
        items: list[dict[str, Any]] = []
        last: int | None = None
        ident = start
        while ident is not None and not broken:
            node = nodes[ident]
            tag = node["tag"]
            if tag.endswith("Convergence"):
                return items, last, ident
            if ident in seen:
                broken.append("%s is reached a second time. A chart goes back only "
                              "through a jump." % _upper(what(ident)))
                break
            seen.add(ident)
            if tag == "step":
                items.append(step_item(node))
                last, ident = ident, follower(ident)
            elif tag == "transition":
                items.append(transition_item(node))
                last, ident = ident, follower(ident)
            elif tag == "jumpStep":
                others(node["el"], "the jump with id %d" % ident)
                items.append({"jump": node["el"].get("targetName") or ""})
                nxt = follower(ident)
                if nxt is not None and not nodes[nxt]["tag"].endswith("Convergence"):
                    broken.append("The jump with id %d leads on to %s." % (ident, what(nxt)))
                return items, ident, nxt
            else:
                others(node["el"], "the branch with id %d" % ident)
                kind = "alternative" if tag == "selectionDivergence" else "parallel"
                heads = after.get(ident, [])
                outs = len([c for c in node["el"] if _local(c.tag) == "connectionPointOut"])
                if len(heads) < 2 or (outs and outs != len(heads)) or len(set(heads)) != len(heads):
                    broken.append("The branch that opens at id %d has %d way%s out and %d "
                                  "path%s." % (ident, outs, "" if outs == 1 else "s", len(heads),
                                               "" if len(heads) == 1 else "s"))
                    break
                paths = [line(head) for head in heads]
                if broken:
                    break
                if any(not path[0] for path in paths):
                    broken.append("A path of the branch that opens at id %d is empty." % ident)
                    break
                closings = sorted(set(path[2] for path in paths if path[2] is not None))
                if not closings:
                    # No closing: every path has to end the chart itself.
                    items.append({kind: [path[0] for path in paths]})
                    return items, ident, None
                if len(closings) != 1 or any(path[2] is None for path in paths):
                    broken.append("The paths of the branch that opens at id %d do not all "
                                  "arrive at the same closing." % ident)
                    break
                closing = nodes[closings[0]]
                if closing["tag"] != tag.replace("Divergence", "Convergence"):
                    broken.append("The branch that opens at id %d as %s closes at id %d as %s."
                                  % (ident, tag, closing["id"], closing["tag"]))
                    break
                ends = [path[1] for path in paths]
                arriving = [point[0] if len(point) == 1 else None for point in closing["ins"]]
                if sorted(str(a) for a in arriving) != sorted(str(e) for e in ends):
                    broken.append("The closing with id %d does not take exactly one wire from "
                                  "each path of the branch that opens at id %d."
                                  % (closing["id"], ident))
                    break
                if arriving != ends:
                    broken.append(
                        "The paths of the branch that opens at id %d arrive at its closing "
                        "(id %d) in another order than they leave. Which path comes first "
                        "cannot be told." % (ident, closing["id"]))
                    break
                if closing["id"] in seen:
                    broken.append("The closing with id %d closes two branches." % closing["id"])
                    break
                seen.add(closing["id"])
                others(closing["el"], "the closing with id %d" % closing["id"])
                items.append({kind: [path[0] for path in paths]})
                last, ident = closing["id"], follower(closing["id"])
        return items, last, None

    def ends_in_a_jump(items: list[dict[str, Any]]) -> bool:
        if not items:
            return False
        if "jump" in items[-1]:
            return True
        return "alternative" in items[-1] and all(ends_in_a_jump(p) for p in items[-1]["alternative"])

    tops = [i for i in order if nodes[i]["tag"] == "step" and not [r for p in nodes[i]["ins"] for r in p]]
    if len(tops) != 1:
        notes.append("The chart has %d steps that nothing leads to. A chart pou.write_sfc "
                     "writes has one, its first." % len(tops))
        return None, notes, used
    sequence, _, closing = line(tops[0])
    if not broken and closing is not None:
        broken.append("The closing with id %d has no branch that opens before it." % closing)
    if not broken and not ends_in_a_jump(sequence):
        broken.append("The chart does not end in a jump.")
    notes.extend(broken)
    if not broken:
        missed = [i for i in order if i not in seen and nodes[i]["tag"] != "inVariable"]
        if missed:
            notes.append("%d element%s of the chart cannot be reached from its first step: %s."
                         % (len(missed), "" if len(missed) == 1 else "s",
                            ", ".join(what(i) for i in missed)))
        spare = [i for i in order if nodes[i]["tag"] == "inVariable" and variables.count(i) != 1]
        if spare:
            notes.append("%d expression%s of the chart %s not the condition of exactly one "
                         "transition (id %s)." % (len(spare), "" if len(spare) == 1 else "s",
                                                  "is" if len(spare) == 1 else "are",
                                                  ", ".join(str(i) for i in spare)))
        if len(initial) != 1:
            notes.append("The chart has %d initial steps. A chart has one." % len(initial))
        elif initial[0] is not sequence[0]:
            initial[0]["initial"] = True
    return (None if notes else sequence), notes, used


def _sfc_sequence(pou: ET.Element, content: ET.Element, actions: list[dict[str, Any]]) -> tuple[
        list[dict[str, Any]] | None, list[str], list[str]]:
    """(sequence, flags, notes) of an exported chart.

    There is a sequence only when writing it back with `sfc` gives the
    same chart. That is not taken on trust: the sequence is written and
    read again here, and has to come out the same, with the same code
    under the same action names.
    """
    flags, notes = _sfc_flags_read(pou)
    sequence, more, used = _sfc_read(content, actions)
    notes.extend(more)
    if sequence is None or notes:
        return None, flags, notes
    try:
        again = ET.fromstring(sfc("P", sequence, flags=flags).encode("utf-8"))
    except DiagramError as exc:
        return None, flags, ["pou.write_sfc would not take this chart: %s" % exc]
    body = [el for el in again.iter() if _local(el.tag) == "SFC"][0]
    made = _sfc_defined([el for el in again.iter() if _local(el.tag) == "pou"][0], "actions")
    twice, more, _ = _sfc_read(body, made)
    if more or twice != sequence:
        return None, flags, ["Writing this chart with pou.write_sfc would not give the same "
                             "chart again."]
    if dict((a["name"], a.get("code")) for a in made) != used:
        return None, flags, ["Writing this chart with pou.write_sfc would not give the same "
                             "actions again."]
    return sequence, flags, []


# ---------------------------------------------------------------------------
# Reading a continuous function chart
# ---------------------------------------------------------------------------
def _cfc_vendor_data(el: ET.Element, name: str) -> ET.Element | None:
    """The vendor element CODESYS stores under one name in an element."""
    for data in _children(el, "addData"):
        if data.get("name") == name and len(data):
            return data[0]
    return None


def _cfc_page_of(el: ET.Element) -> tuple[str | None, str | None]:
    info = _cfc_vendor_data(el, _CFC_PAGE_INFO)
    if info is None:
        return None, None
    return info.get("pageId"), info.get("pageArea")


def _cfc_element(el: ET.Element) -> dict[str, Any] | None:
    """One element of a chart as read_diagram lists it. Pages and marks,
    which CODESYS keeps as vendor elements, are listed too."""
    if el.get("localId") is None:
        return None
    tag = _local(el.tag)
    if tag == "vendorElement":
        item: dict[str, Any] = {"id": int(el.get("localId"))}
        page = _cfc_vendor_data(el, _CFC_PAGE)
        kind = _all_text(_cfc_vendor_data(el, _CFC_ELEMENT))
        if page is not None:
            item["kind"] = "page"
            for key in ("name", "description", "width", "height", "marginwidth", "index"):
                if page.get(key):
                    item[key] = page.get(key)
            return item
        item["kind"] = kind or "vendorElement"
        item["name"] = _all_text(_find(el, "alternativeText"))
        refs = _refs(_find(el, "inputVariables"))
        if refs:
            item["from"] = refs
    else:
        item = _element(el)
        if item is None:
            if tag != "comment":
                return None
            item = {"id": int(el.get("localId")), "kind": tag, "text": ""}
    if el.get("executionOrderId") is not None:
        item["order"] = int(el.get("executionOrderId"))
    pos = _find(el, "position")
    if pos is not None and "x" not in item:
        try:
            item["x"], item["y"] = int(float(pos.get("x"))), int(float(pos.get("y")))
        except (TypeError, ValueError):
            pass
    page_id, area = _cfc_page_of(el)
    if page_id is not None:
        item["page_id"], item["area"] = int(page_id) if page_id.isdigit() else page_id, area
    return item


def _cfc_dump(el: ET.Element, by: dict[str, ET.Element], follow: bool) -> str:
    """An element as text that does not depend on the ids or on the order
    of the file. With `follow`, a wire is written as what it comes from."""
    tag = _local(el.tag)
    attrs = []
    for key, value in sorted(el.attrib.items()):
        key = _local(key)
        if key == "localId":
            continue
        if tag == "connection" and key == "refLocalId":
            if follow:
                target = by.get(value)
                if target is None:
                    value = "nothing"
                elif _local(target.tag) == "connector":
                    inner = [c for c in target.iter() if _local(c.tag) == "connection"]
                    source = by.get(inner[0].get("refLocalId")) if len(inner) == 1 else None
                    value = "through %s from %s" % (
                        _cfc_dump(target, by, False),
                        _cfc_dump(source, by, False) if source is not None else "nothing")
                else:
                    value = "straight from %s" % _cfc_dump(target, by, False)
            else:
                continue
        elif tag == "pageInfo" and key == "pageId":
            target = by.get(value)
            value = _cfc_dump(target, by, False) if target is not None else "nothing"
        elif tag == "pageInfo" and key == "pageArea":
            value = value.lower()
        attrs.append("%s=%s" % (key, quoteattr(value)))
    inner = [_cfc_dump(c, by, follow) for c in el]
    if tag == "addData":
        inner.sort()
    text = (el.text or "").replace("\r\n", "\n").strip()
    return "<%s %s>%s%s</%s>" % (tag, " ".join(attrs), escape(text), "".join(inner), tag)


def _cfc_canon(content: ET.Element) -> list[tuple[str, str]]:
    """Everything a chart holds, in a form two files can be compared in:
    (what it is, its full text) per element, sorted."""
    by = dict((el.get("localId"), el) for el in content if el.get("localId") is not None)
    used = set()
    for el in content:
        if _local(el.tag) != "connector":
            for c in el.iter():
                if _local(c.tag) == "connection":
                    used.add(c.get("refLocalId"))
    out = [("the chart", " ".join("%s=%s" % (_local(k), v) for k, v in sorted(content.attrib.items())))]
    for el in content:
        tag = _local(el.tag)
        if tag == "connector":
            if el.get("localId") not in used:
                out.append(("a connector nothing is wired to", _cfc_dump(el, by, True)))
            continue
        what = "<%s>" % tag
        for key in ("typeName", "instanceName"):
            if el.get(key):
                what += " %s" % el.get(key)
        label = _all_text(_find(el, "expression")) or _all_text(_find(el, "alternativeText")) \
            or _all_text(_find(el, "content"))
        if label:
            what += " '%s'" % label[:40]
        out.append((what, _cfc_dump(el, by, True)))
    return sorted(out)


def cfc_same(sent: str, kept: str) -> list[str]:
    """What differs between two files that hold a chart: the elements of
    each that the other does not have in the same form. Empty when the
    charts are the same."""
    sides = []
    for xml in (sent, kept):
        try:
            root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
        except ET.ParseError as exc:
            return ["Not XML: %s" % exc]
        found = [el for el in root.iter() if _local(el.tag) == "CFC"]
        if not found:
            return ["One of the two is not a continuous function chart."]
        sides.append(_cfc_canon(found[0]))
    return _cfc_differences(sides[0], sides[1], "sent", "kept")


def _cfc_differences(a: list[tuple[str, str]], b: list[tuple[str, str]],
                     first: str, second: str) -> list[str]:
    left, right = list(a), list(b)
    for item in a:
        if item in right:
            right.remove(item)
            left.remove(item)
    out = []
    if left:
        out.append("Only in what was %s: %s." % (first, ", ".join(w for w, _ in left)))
    if right:
        out.append("Only in what was %s: %s." % (second, ", ".join(w for w, _ in right)))
    return out


def _cfc_ident(prefix: str, text: str, taken: set) -> str:
    base = prefix + re.sub(r"[^A-Za-z0-9_]", "_", text)
    if not _NAME.match(base):
        base = "e_" + base
    name, k = base, 1
    while name.lower() in taken:
        k += 1
        name = "%s_%d" % (base, k)
    taken.add(name.lower())
    return name


def _cfc_read(content: ET.Element, names: dict[str, str] | None = None
              ) -> tuple[dict[str, Any] | None, list[str]]:
    """An exported chart in the form `cfc` takes, or None and why not.
    `names` is filled with the id each element has in that form, and the
    localId it stands for.

    The chart is returned only when writing it gives the same chart
    again: it is written and compared, element for element and attribute
    for attribute, with what CODESYS exported. So nothing an export holds
    is dropped without a word."""
    notes: list[str] = []
    by: dict[str, ET.Element] = {}
    for el in content:
        if el.get("localId") is None:
            notes.append("An element <%s> without an id." % _local(el.tag))
        else:
            by[el.get("localId")] = el

    def integer(value: Any) -> int | None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return int(number) if number == int(number) else None

    # --- pages
    page_els = [el for el in content if _local(el.tag) == "vendorElement"
                and _cfc_vendor_data(el, _CFC_PAGE) is not None]
    page_els.sort(key=lambda el: integer(_cfc_vendor_data(el, _CFC_PAGE).get("index")) or 0)
    pages: list[dict[str, Any]] = []
    page_number: dict[str, int] = {}
    for i, el in enumerate(page_els):
        data = _cfc_vendor_data(el, _CFC_PAGE)
        if integer(data.get("index")) != i:
            notes.append("The pages are not numbered 0, 1, 2, ... in the file.")
        page: dict[str, Any] = {}
        for key in ("name", "description"):
            if data.get(key):
                page[key] = data.get(key)
        for key, attr in (("width", "width"), ("height", "height"), ("margin", "marginwidth")):
            value = integer(data.get(attr))
            if value is None:
                notes.append("Page %d has no whole number as %s." % (i + 1, attr))
            else:
                page[key] = value
        pages.append(page)
        page_number[el.get("localId")] = i + 1
    if (content.get("page-oriented") == "true") != bool(pages):
        notes.append("The chart is page-oriented and has no page, or has pages and is not "
                     "page-oriented.")
    areas = dict((v.lower(), k) for k, v in _CFC_AREAS.items())

    connectors: dict[str, tuple[str | None, str]] = {}
    items: list[dict[str, Any]] = []
    for el in content:
        tag = _local(el.tag)
        ident = el.get("localId")
        if ident is None or el in page_els:
            continue
        if tag == "connector":
            inner = [c for c in el.iter() if _local(c.tag) == "connection"]
            if len(inner) != 1:
                notes.append("A connector with %d wires going into it." % len(inner))
                connectors[ident] = (None, "")
            else:
                connectors[ident] = (inner[0].get("refLocalId"), inner[0].get("formalParameter") or "")
            continue
        item: dict[str, Any] = {"_el": el, "_id": ident}
        pos = _find(el, "position")
        x = integer(pos.get("x")) if pos is not None else None
        y = integer(pos.get("y")) if pos is not None else None
        if x is None or y is None or x < 0 or y < 0:
            notes.append("A <%s> without a place in whole grid units." % tag)
            x = y = 0
        item["x"], item["y"] = x, y
        page_id, area = _cfc_page_of(el)
        if pages:
            if page_id not in page_number:
                notes.append("A <%s> on no page of the chart." % tag)
            else:
                item["page"] = page_number[page_id]
            if (area or "").lower() not in areas:
                notes.append("A <%s> in the page area '%s'. This form has: left, content, right."
                             % (tag, area))
            else:
                item["area"] = areas[area.lower()]
        order = el.get("executionOrderId")
        if order is not None:
            item["order"] = integer(order)
        if tag == "inVariable":
            item["kind"] = "input"
            item["expression"] = _all_text(_find(el, "expression"))
            if el.get("negated") == "true":
                item["negate"] = True
        elif tag == "outVariable":
            item["kind"] = "output"
            item["expression"] = _all_text(_find(el, "expression"))
            if el.get("storage") in ("set", "reset"):
                item["store"] = el.get("storage")
            item["_in"] = [(None, _refs(_find(el, "connectionPointIn")), el.get("negated") == "true")]
        elif tag in ("return", "jump"):
            item["kind"] = tag
            if tag == "jump":
                item["label"] = el.get("label") or ""
            item["_in"] = [(None, _refs(_find(el, "connectionPointIn")), False)]
        elif tag == "label":
            item["kind"] = "label"
            item["label"] = el.get("label") or ""
        elif tag == "comment":
            item["kind"] = "comment"
            item["text"] = _all_text(_find(el, "content")).replace("\r\n", "\n")
        elif tag == "block":
            item["kind"] = "block"
            item["type"] = el.get("typeName") or ""
            if el.get("instanceName"):
                item["instance"] = el.get("instanceName")
            item["_call"] = _all_text(_cfc_vendor_data(el, _CFC_CALL))
            item["_ins"] = [(v.get("formalParameter") or "", _refs(v), v.get("negated") == "true")
                            for v in _children(el, "inputVariables")]
            item["_inouts"] = [(v.get("formalParameter") or "", _refs(v), v.get("negated") == "true")
                               for v in _children(el, "inOutVariables")]
            item["_outs"] = [v.get("formalParameter") or "" for v in _children(el, "outputVariables")]
        elif tag == "vendorElement":
            kind = _all_text(_cfc_vendor_data(el, _CFC_ELEMENT))
            if kind not in ("sourceConnectionMark", "sinkConnectionMark"):
                notes.append("An element of the kind '%s', which this form does not have."
                             % (kind or "vendorElement"))
                continue
            item["kind"] = "mark"
            item["name"] = _all_text(_find(el, "alternativeText"))
            item["mark"] = "source" if kind.startswith("source") else "sink"
            item["_in"] = [(None, _refs(v), v.get("negated") == "true")
                           for v in _children(el, "inputVariables")]
        else:
            notes.append("A <%s> element, which this form does not have." % tag)
            continue
        items.append(item)
    if notes:
        return None, notes

    def spot(item: dict[str, Any]) -> tuple:
        return (item.get("page", 0), item["y"], item["x"],
                item.get("expression") or item.get("name") or item.get("text") or "")

    def run(item: dict[str, Any]) -> tuple:
        return (item.get("order") if item.get("order") is not None else 1 << 30,) + spot(item)

    lists: dict[str, list[dict[str, Any]]] = {}
    for key, kind, order in (("blocks", "block", run), ("inputs", "input", spot),
                             ("outputs", "output", run), ("marks", "mark", spot),
                             ("jumps", "jump", run), ("labels", "label", run),
                             ("returns", "return", run), ("comments", "comment", spot)):
        lists[key] = sorted([i for i in items if i["kind"] == kind], key=order)
    taken: set = set()
    counts: dict[str, int] = {}
    for item in lists["blocks"]:
        if item.get("instance") and _NAME.match(item["instance"]) \
                and item["instance"].lower() not in taken:
            item["id"] = item["instance"]
            taken.add(item["id"].lower())
        else:
            base = re.sub(r"[^A-Za-z0-9_]", "_", item["type"]).lower() or "box"
            while True:
                counts[base] = counts.get(base, 0) + 1
                name = "%s%d" % (base, counts[base])
                if name.lower() not in taken and _NAME.match(name):
                    break
            item["id"] = name
            taken.add(name.lower())
    for item in lists["inputs"]:
        item["id"] = _cfc_ident("in_", item["expression"], taken)
    for item in lists["outputs"]:
        item["id"] = _cfc_ident("out_", item["expression"], taken)
    for item in lists["marks"]:
        item["id"] = _cfc_ident("src_" if item["mark"] == "source" else "sink_", item["name"], taken)
    for item in lists["jumps"]:
        item["id"] = _cfc_ident("jump_", item["label"], taken)
    for item in lists["labels"]:
        item["id"] = _cfc_ident("label_", item["label"], taken)
    for k, item in enumerate(lists["returns"]):
        item["id"] = _cfc_ident("return", str(k + 1), taken)
    for k, item in enumerate(lists["comments"]):
        item["id"] = _cfc_ident("note", str(k + 1), taken)
    by_el = dict((i["_id"], i) for i in items)
    if names is not None:
        names.update((i["id"], i["_id"]) for i in items)

    # --- the pins of the boxes, in the words of the write form
    for item in lists["blocks"]:
        ins = [p[0] for p in item["_ins"]]
        outs = list(item["_outs"])
        call = item["_call"]
        fb = bool(item.get("instance"))
        if call != ("functionblock" if fb else "operator" if item["type"].upper() in CFC_OPERATORS
                    else "function"):
            notes.append("The box %s (%s) is called as '%s'." % (item["id"], item["type"], call))
        en = bool(ins and outs and ins[0] == "EN" and outs[0] == "ENO")
        if en:
            item["en"] = True
            ins, outs = ins[1:], outs[1:]
        shift = 1 if en else 0
        item["_user"] = {}
        open_pin = [p for p in item["_ins"] if not p[1]]
        if call == "operator":
            if ins != ["In%d" % (k + 1 + shift) for k in range(len(ins))]:
                notes.append("The inputs of the operator %s are not named In1, In2, ..." % item["id"])
            for k, name in enumerate(ins):
                item["_user"][name] = "In%d" % (k + 1)
            if open_pin:
                item["inputs"] = ["In%d" % (k + 1) for k in range(len(ins))]
        elif fb:
            table = CFC_BLOCKS.get(item["type"].upper())
            if table is None or list(table[0]) != ins:
                item["inputs"] = ins
            if table is None or list(table[1]) != outs:
                item["outputs"] = outs
        else:
            item["inputs"] = ins
        if item["_inouts"]:
            item["in_outs"] = [p[0] for p in item["_inouts"]]

    def source(ref: dict[str, Any], where: str) -> str | None:
        if ref["id"] is None or str(ref["id"]) not in connectors:
            notes.append("A wire into %s that does not run through a connector." % where)
            return None
        src_id, formal = connectors[str(ref["id"])]
        src = by_el.get(src_id or "")
        if src is None or src["kind"] in ("output", "comment", "return", "jump", "label") or \
                (src["kind"] == "mark" and src["mark"] != "sink"):
            notes.append("A wire into %s that comes from nothing this form has." % where)
            return None
        if src["kind"] != "block":
            return src["id"]
        if src["_call"] == "functionblock":
            if not formal:
                notes.append("A wire into %s from %s that names no output." % (where, src["id"]))
                return None
            return "%s.%s" % (src["id"], formal)
        if formal == "ENO" and src.get("en"):
            return src["id"] + ".ENO"
        return src["id"]

    wires: list[dict[str, Any]] = []

    def wire(refs: list[dict[str, Any]], to: str, negated: bool) -> None:
        if not refs:
            if negated:
                notes.append("%s is negated and has no wire. This form negates a wire." % to)
            return
        if len(refs) != 1:
            notes.append("%d wires go into %s." % (len(refs), to))
            return
        src = source(refs[0], to)
        if src is not None:
            w = {"from": src, "to": to}
            if negated:
                w["negate"] = True
            wires.append(w)

    for item in lists["blocks"]:
        for name, refs, negated in item["_ins"]:
            wire(refs, "%s.%s" % (item["id"], item["_user"].get(name, name)), negated)
        for name, refs, negated in item["_inouts"]:
            wire(refs, "%s.%s" % (item["id"], name), negated)
    for key in ("outputs", "marks", "jumps", "returns"):
        for item in lists[key]:
            for _name, refs, negated in item.get("_in") or []:
                wire(refs, item["id"], negated)

    chart: dict[str, Any] = {}
    if pages:
        chart["pages"] = pages
    keep = {"blocks": ("id", "type", "instance", "en", "inputs", "outputs", "in_outs", "order"),
            "inputs": ("id", "expression", "negate"), "outputs": ("id", "expression", "store", "order"),
            "marks": ("id", "name"), "jumps": ("id", "label", "order"),
            "labels": ("id", "label", "order"), "returns": ("id", "order"),
            "comments": ("id", "text")}
    for key in _CFC_LISTS:
        rows = []
        for item in lists[key]:
            row = dict((k, item[k]) for k in keep[key] if item.get(k) is not None)
            if key == "marks":
                row["kind"] = item["mark"]
            if pages:
                row["page"] = item["page"]
                if key in ("inputs", "outputs", "marks"):
                    row["area"] = item["area"]
            row["x"], row["y"] = item["x"], item["y"]
            rows.append(row)
        if rows or key == "blocks":
            chart[key] = rows
    chart["wires"] = wires
    if notes:
        return None, notes
    for item in items:
        if pages and item["kind"] not in ("input", "output", "mark") and item["area"] != "content":
            notes.append("%s is in a margin of its page. This form keeps everything but inputs, "
                         "outputs and marks in the content area." % item["id"])
    if notes:
        return None, notes
    try:
        body = cfc_body(chart)
    except DiagramError as exc:
        return None, ["pou.write_cfc does not take this chart as it is. %s" % exc]
    written = ET.fromstring(('<body xmlns="%s">%s</body>' % (NS, body)).encode("utf-8"))
    again = [el for el in written.iter() if _local(el.tag) == "CFC"][0]
    differences = _cfc_differences(_cfc_canon(content), _cfc_canon(again), "exported", "written again")
    if differences:
        return None, ["Writing this chart with pou.write_cfc would not give the same chart "
                      "again. " + " ".join(differences)]
    return chart, []


# ---------------------------------------------------------------------------
# Ladder and function block diagram, read back in the form they are written in
# ---------------------------------------------------------------------------
class _NotThere(Exception):
    """Something in a diagram that the write form does not hold."""


_LD_FBD_TAGS = ("contact", "coil", "block", "inVariable", "outVariable", "jump", "return")
_BOX_DATA = ("fbdcalltype", "inputparamtypes", "outputparamtypes")


def _vendor_kind(el: ET.Element) -> str:
    """What a vendor element of a ladder or function block diagram is."""
    for data in el.iter():
        if _local(data.tag) == "data":
            name = data.get("name") or ""
            if name.endswith("/fbdelementtype") and "networktitle" in _all_text(data):
                return "title"
            if name.endswith("/ldparallelbranch"):
                # CODESYS describes the parallel branches of a rung a second
                # time here. The wires say the same, and CODESYS makes this
                # element again on import.
                return "branch"
            if name.endswith("/fbd/implementationattributes"):
                return "attributes"
    return ""


def _id_of(el: ET.Element) -> int | None:
    text = el.get("localId") or ""
    return int(text) if text.isdigit() else None


def _ld_fbd_networks(content: ET.Element, lang: str) -> tuple[list[dict[str, Any]], set, list[str]]:
    """(networks, ids of the power rails, notes). A network has `title`,
    `comment`, `label` and `elements`, the XML elements in it."""
    nets: list[dict[str, Any]] = []
    rails: set = set()
    notes: list[str] = []
    word = "rungs" if lang == "LD" else "networks"

    def fresh() -> dict[str, Any]:
        return {"title": "", "comment": "", "label": None, "elements": []}

    ids = [_id_of(el) for el in content if _vendor_kind(el) != "attributes"]
    ranged = lang == "FBD" and bool(ids) and all(i is not None and i >= FBD_RANGE for i in ids)
    if ranged:
        found: dict[int, dict[str, Any]] = {}
        for el in content:
            tag, kind = _local(el.tag), _vendor_kind(el)
            if kind == "attributes":
                continue
            net = found.setdefault(_id_of(el) // FBD_RANGE, fresh())
            if kind == "title":
                net["title"] = _all_text(_find(el, "alternativeText"))
            elif tag == "comment" and not net["comment"]:
                net["comment"] = _all_text(_find(el, "content"))
            elif tag == "label" and net["label"] is None:
                net["label"] = el.get("label") or ""
            else:
                net["elements"].append(el)
        for index in range(1, max(found) + 1 if found else 1):
            if index not in found:
                notes.append("Network %d of the diagram is empty, which the write form cannot "
                             "hold." % index)
        nets = [found[i] for i in sorted(found)]
        for n, net in enumerate(nets):
            if not net["elements"]:
                notes.append("%s[%d] has a title or a comment and nothing else." % (word, n))
        return nets, rails, notes
    current: dict[str, Any] | None = None
    waiting = fresh()
    for el in content:
        tag, kind = _local(el.tag), _vendor_kind(el)
        if tag in ("leftPowerRail", "rightPowerRail"):
            if _id_of(el) is not None:
                rails.add(_id_of(el))
        elif kind in ("branch", "attributes"):
            continue
        elif tag == "comment" and not waiting["comment"] and not _find_all(el, _LD_FBD_TAGS):
            waiting["comment"] = _all_text(_find(el, "content"))
        elif tag == "label" and waiting["label"] is None:
            waiting["label"] = el.get("label") or ""
        elif kind == "title":
            current = waiting
            current["title"] = _all_text(_find(el, "alternativeText"))
            nets.append(current)
            waiting = fresh()
        else:
            if current is None:
                current = waiting
                nets.append(current)
                waiting = fresh()
            current["elements"].append(el)
    if waiting["comment"] or waiting["label"] is not None:
        notes.append("The diagram ends with a comment or a label that belongs to no %s."
                     % word[:-1])
    for n, net in enumerate(nets):
        if not net["elements"]:
            notes.append("%s[%d] is empty, which the write form cannot hold." % (word, n))
    return nets, rails, notes


def _find_all(el: ET.Element, tags: tuple) -> list[ET.Element]:
    return [c for c in el if _local(c.tag) in tags]


def _wires(point: ET.Element | None) -> list[tuple[int, str | None]]:
    """The connections of one connectionPointIn: (id, pin of the source)."""
    out = []
    for c in (point if point is not None else ()):
        if _local(c.tag) == "connection" and (c.get("refLocalId") or "").isdigit():
            out.append((int(c.get("refLocalId")), c.get("formalParameter") or None))
    return out


def _positional(names: list[str], word: str, skip: str) -> list[str]:
    """CODESYS exports the pins of an operator in a rung without a name.
    They are In1, In2, ... and Out1 in the order they stand in."""
    out, n = [], 0
    for name in names:
        if name.upper() != skip:
            n += 1
        out.append(name or "%s%d" % (word, n))
    return out


class _Box:
    """A block element: its pins with what is wired to them."""

    def __init__(self, el: ET.Element):
        self.el = el
        self.type = el.get("typeName") or ""
        self.instance = el.get("instanceName") or None
        ins = _children(el, "inputVariables")
        outs = _children(el, "outputVariables")
        self.inputs = list(zip(_positional([v.get("formalParameter") or "" for v in ins], "In", "EN"),
                               ins))
        self.outputs = list(zip(_positional([v.get("formalParameter") or "" for v in outs], "Out", "ENO"),
                                outs))
        self.in_outs = _children(el, "inOutVariables")

    def output(self, pin: str | None) -> tuple[str | None, ET.Element | None]:
        """The output pin a connection means."""
        if not pin and len(self.outputs) == 1:
            return self.outputs[0]
        for name, var in self.outputs:
            if name == pin or (var.get("formalParameter") or "") == (pin or ""):
                return name, var
        return pin, None

    def written(self, var: ET.Element) -> str | None:
        """The variable an output pin is written to on the pin itself."""
        point = _find(var, "connectionPointOut")
        target = _find(point, "expression") if point is not None else None
        # A pin that is shown and not used has an empty one in some exports.
        return (_all_text(target) or None) if target is not None else None


def _extras(el: ET.Element, attrs: tuple, children: tuple) -> tuple:
    """What an element holds beyond what is read from it."""
    out = []
    for key in sorted(el.attrib):
        if key not in attrs and key not in ("localId", "height", "width"):
            out.append("%s=%s" % (key, el.get(key)))
    for child in el:
        tag = _local(child.tag)
        if tag == "position":
            continue
        if tag == "connectionPointOut":
            if child.get("formalParameter") not in (None, "none") or (
                    len(child) and "expression" not in children):
                out.append("connectionPointOut")
            continue
        if tag == "addData":
            for data in child:
                name = (data.get("name") or "").rsplit("/", 1)[-1]
                if name == "fbdcalltype":
                    continue
                if name in _BOX_DATA and not any(len(d) or (d.text or "").strip() for d in data):
                    continue
                out.append("addData " + name)
            continue
        if tag not in children:
            out.append(tag)
    return tuple(out)


class _Net:
    """One network of a ladder or function block diagram."""

    def __init__(self, net: dict[str, Any], rails: set):
        self.net = net
        self.rails = rails
        self.by: dict[int, ET.Element] = {}
        self.boxes: dict[int, _Box] = {}
        for el in net["elements"]:
            if _id_of(el) is not None:
                self.by[_id_of(el)] = el
                if _local(el.tag) == "block":
                    self.boxes[_id_of(el)] = _Box(el)
        # Which pins of what are wired on, and how often.
        self.taken: dict[tuple[int, str | None], int] = {}
        for el in net["elements"]:
            for point in el.iter():
                if _local(point.tag) == "connectionPointIn":
                    for ref, pin in _wires(point):
                        if ref in self.boxes:
                            pin = self.boxes[ref].output(pin)[0]
                        else:
                            pin = None
                        self.taken[(ref, pin)] = self.taken.get((ref, pin), 0) + 1

    def sinks(self) -> list[ET.Element]:
        wired = set(ref for ref, _ in self.taken)
        return [el for el in self.net["elements"] if _id_of(el) not in wired]

    def flags(self, ref: int, pin: str | None, at: ET.Element | None) -> tuple[bool, tuple]:
        """(negated, edges) of one wire. CODESYS keeps the negation of an
        input of a box on the pin, on the variable that feeds it or on the
        output pin of the box that feeds it, and an edge on the pin or on
        the variable."""
        negated = at is not None and at.get("negated") == "true"
        edges = [at.get("edge")] if at is not None and at.get("edge") not in (None, "none") else []
        src = self.by.get(ref)
        if src is not None and _local(src.tag) == "inVariable":
            negated = negated != (src.get("negated") == "true")
            if src.get("edge") not in (None, "none"):
                edges.append(src.get("edge"))
        elif ref in self.boxes:
            var = self.boxes[ref].output(pin)[1]
            if var is not None and var.get("negated") == "true":
                negated = not negated
        return negated, tuple(edges)


def _canon_net(net: dict[str, Any], rails: set, table: dict) -> dict[str, Any]:
    """A network with every element as a number that stands for the element
    and everything wired into it. Two networks hold the same when the
    numbers of their ends and their element counts are the same."""
    view = _Net(net, rails)
    memo: dict[int, int] = {}

    def number(key: tuple) -> int:
        return table.setdefault(key, len(table))

    def wires(point: ET.Element | None, at: ET.Element | None) -> tuple:
        out = []
        for ref, pin in _wires(point):
            if ref in view.boxes:
                pin = view.boxes[ref].output(pin)[0]
            else:
                pin = None
            negated, edges = view.flags(ref, pin, at)
            out.append((negated, edges, pin, sig(ref)))
        return tuple(out)

    def points(el: ET.Element) -> tuple:
        return tuple(wires(c, el) for c in el if _local(c.tag) == "connectionPointIn")

    def sig(ref: int) -> int:
        if ref in rails:
            return number(("rail",))
        if ref not in view.by:
            return number(("missing",))
        if ref in memo:
            return memo[ref]
        memo[ref] = number(("loop", ref))
        el = view.by[ref]
        tag = _local(el.tag)
        if tag in ("contact", "coil"):
            key: tuple = (tag, _all_text(_find(el, "variable")), el.get("negated") == "true",
                          el.get("edge") if el.get("edge") != "none" else None,
                          el.get("storage") if el.get("storage") != "none" else None,
                          tuple(wires(c, None) for c in el if _local(c.tag) == "connectionPointIn"),
                          _extras(el, ("negated", "edge", "storage"),
                                  ("connectionPointIn", "variable")))
        elif tag == "inVariable":
            # Negation and edge count at the wire that takes the value.
            key = (tag, _all_text(_find(el, "expression")),
                   _extras(el, ("negated", "edge"), ("expression",)))
        elif tag in ("outVariable", "jump", "return"):
            key = (tag, _all_text(_find(el, "expression")), el.get("label"),
                   el.get("storage") if el.get("storage") != "none" else None, points(el),
                   _extras(el, ("negated", "edge", "storage", "label"),
                           ("connectionPointIn", "expression")))
        elif tag == "block":
            box = view.boxes[ref]
            ins = tuple((name, wires(_find(var, "connectionPointIn"), var),
                         _extras(var, ("formalParameter", "negated", "edge"), ("connectionPointIn",)))
                        for name, var in box.inputs)
            outs = tuple((name, box.written(var),
                          var.get("negated") == "true" and (ref, name) not in view.taken,
                          _extras(var, ("formalParameter", "negated"), ("expression",)))
                         for name, var in box.outputs)
            in_outs = tuple(ET.tostring(v, encoding="unicode") for v in box.in_outs)
            key = (tag, box.type, box.instance, ins, outs, in_outs,
                   _extras(el, ("typeName", "instanceName"),
                           ("inputVariables", "inOutVariables", "outputVariables")))
        else:
            key = ("other", tag, re.sub(r'(localId|refLocalId)="\d+"', "",
                                        ET.tostring(el, encoding="unicode")))
        memo[ref] = number(key)
        return memo[ref]

    ends = []
    for el in view.sinks():
        loose = (el.get("negated"), el.get("edge")) if _local(el.tag) == "inVariable" else None
        ends.append((sig(_id_of(el)), loose) if _id_of(el) is not None else ("no id", _local(el.tag)))
    return {"title": net["title"] or "", "comment": net["comment"] or "", "label": net["label"],
            "count": len(net["elements"]), "ends": ends}


def _canon(content: ET.Element, lang: str, table: dict) -> list[dict[str, Any]]:
    nets, rails, _ = _ld_fbd_networks(content, lang)
    return [_canon_net(net, rails, table) for net in nets]


def _canon_differences(a: list[dict[str, Any]], b: list[dict[str, Any]], word: str,
                       first: str, second: str) -> list[str]:
    out = []
    if len(a) != len(b):
        out.append("%s has %d %s and %s has %d." % (_upper(first), len(a), word, second, len(b)))
    for n, (x, y) in enumerate(zip(a, b)):
        parts = [name for key, name in (("title", "its title"), ("comment", "its comment"),
                                        ("label", "its label"), ("count", "the number of its elements"),
                                        ("ends", "its logic")) if x[key] != y[key]]
        if parts:
            out.append("%s[%d] differs in %s." % (word, n, " and ".join(
                [", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)))
    return out


def _diagram_body(xml: Any) -> tuple[str, ET.Element | None]:
    try:
        root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ET.ParseError as exc:
        raise DiagramError("The export is not XML: %s" % exc)
    for el in root.iter():
        if _local(el.tag) == "pou":
            body = _find(el, "body")
            if body is not None and len(body):
                return _local(body[0].tag), body[0]
            break
    return "none", None


def diagram_same(sent: str, kept: str) -> list[str]:
    """What differs between a ladder or function block diagram as it was
    sent and as CODESYS exports it. An empty list when CODESYS kept every
    network with its title, comment, label, elements, wires, negations,
    edges and the variables written on pins. The numbering of the
    elements, and what CODESYS adds of its own, do not count."""
    lang, a = _diagram_body(sent)
    other, b = _diagram_body(kept)
    if lang not in ("LD", "FBD"):
        raise DiagramError("diagram_same compares ladder and function block diagrams.")
    if other != lang:
        return ["What was sent is %s and what CODESYS has is %s." % (lang, other)]
    table: dict = {}
    return _canon_differences(_canon(a, lang, table), _canon(b, lang, table),
                              "rungs" if lang == "LD" else "networks", "what was sent",
                              "what CODESYS kept")


def _named(el: ET.Element) -> str:
    """An element, for a note."""
    tag = _local(el.tag)
    text = _all_text(_find(el, "variable")) or _all_text(_find(el, "expression")) \
        or el.get("typeName") or el.get("label") or ""
    word = {"block": "box", "inVariable": "value", "outVariable": "output"}.get(tag, tag)
    return "the %s %s (id %s)" % (word, text, el.get("localId")) if text else \
        "a %s (id %s)" % (word, el.get("localId"))


def _value_read(text: str, negated: bool) -> Any:
    """A variable or value as the write form says it."""
    if not negated:
        return text
    return "NOT " + text if _is_variable(text) else {"not": text}


def _box_read(view: _Net, ref: int, main: str | None, default: str | None, where: str,
              node: dict[str, Any]) -> None:
    """The output side of a box into `node`: `output`, `outputs`, `pins`."""
    box = view.boxes[ref]
    if box.in_outs:
        raise _NotThere("%s: %s has in-out pins in a form that is not written."
                        % (where, _named(box.el)))
    on_pin: dict[str, str] = {}
    for name, var in box.outputs:
        target = box.written(var)
        if target is not None:
            on_pin[name] = target
    if main is None:
        # Nothing takes the result: the first pin is the main one.
        main = box.outputs[0][0] if box.outputs else default
    if main != default:
        node["output"] = main
    if on_pin:
        node["outputs"] = on_pin
    shown = [name for name, _ in box.outputs]
    if shown != [main] + [p for p in on_pin if p != main]:
        node["pins"] = shown


def _ld_rung_read(net: dict[str, Any], rails: set, where: str) -> dict[str, Any]:
    view = _Net(net, rails)
    used: dict[int, int] = {}
    for el in net["elements"]:
        if _local(el.tag) not in ("contact", "coil", "block", "inVariable", "jump", "return"):
            raise _NotThere("%s holds %s, which a rung cannot hold in the write form."
                            % (where, _named(el)))
    ends = [el for el in net["elements"] if _local(el.tag) in ("coil", "jump", "return")]
    if not ends:
        raise _NotThere("%s has no coil, jump or return." % where)

    def point(el: ET.Element) -> list[tuple[int, str | None]]:
        points = [c for c in el if _local(c.tag) == "connectionPointIn"]
        return _wires(points[0]) if points else []

    def value_of(ref: int) -> bool:
        return ref in view.by and _local(view.by[ref].tag) == "inVariable"

    def power(ref: int) -> list[int]:
        """What the rung comes from, into a contact or a box."""
        el = view.by[ref]
        if _local(el.tag) == "contact":
            return [r for r, _ in point(el)]
        if ref in view.boxes:
            pins = [(name, _wires(_find(var, "connectionPointIn")))
                    for name, var in view.boxes[ref].inputs]
            lines = [refs for name, refs in pins if refs and not all(value_of(r) for r, _ in refs)]
            if len(lines) != 1:
                raise _NotThere("%s: %s is not in the rung with exactly one of its pins."
                                % (where, _named(el)))
            return [r for r, _ in lines[0]]
        raise _NotThere("%s: the rung runs through %s." % (where, _named(el)))

    # A junction is the place the wires into an element come from: the
    # ids of what is wired there, in order. One id is the output of that
    # element. Two branches in a row meet in a junction with no element.
    above: dict[tuple, set] = {}

    def ancestors(junction: tuple) -> set:
        if junction not in above:
            above[junction] = set([junction])
            if len(junction) > 1:
                for ref in junction:
                    above[junction] |= ancestors((ref,))
            elif junction[0] not in rails:
                if junction[0] not in view.by:
                    raise _NotThere("%s has a wire to an element outside the rung (id %d)."
                                    % (where, junction[0]))
                above[junction] |= ancestors(tuple(power(junction[0])))
        return above[junction]

    def item(ref: int) -> Any:
        used[ref] = used.get(ref, 0) + 1
        el = view.by[ref]
        if _local(el.tag) == "contact":
            extra = _extras(el, ("negated", "edge"), ("connectionPointIn", "variable"))
            if extra:
                raise _NotThere("%s: %s has %s, which the write form does not hold."
                                % (where, _named(el), ", ".join(extra)))
            name = _all_text(_find(el, "variable"))
            negated = el.get("negated") == "true"
            edge = el.get("edge") if el.get("edge") != "none" else None
            if edge is None and _is_variable(name) and _negation(name) is None:
                return "NOT " + name if negated else name
            node: dict[str, Any] = {"contact": name}
            if negated:
                node["negated"] = True
            if edge:
                node["edge"] = edge
            return node
        box = view.boxes[ref]
        node = {"block": box.type}
        if box.instance:
            node["instance"] = box.instance
        default = POWER_PINS.get(box.type.upper()) or ((None, None) if box.instance else ("EN", "ENO"))
        inputs: dict[str, Any] = {}
        pin_in = None
        for name, var in box.inputs:
            refs = _wires(_find(var, "connectionPointIn"))
            if not refs:
                raise _NotThere("%s: pin %s of %s has no wire. Written again, CODESYS would "
                                "wire it to the rung." % (where, name, _named(el)))
            if all(value_of(r) for r, _ in refs):
                if len(refs) != 1 or var.get("edge") not in (None, "none"):
                    raise _NotThere("%s: pin %s of %s has more than one value or an edge."
                                    % (where, name, _named(el)))
                negated, edges = view.flags(refs[0][0], None, var)
                if edges:
                    raise _NotThere("%s: pin %s of %s looks for an edge." % (where, name, _named(el)))
                used[refs[0][0]] = used.get(refs[0][0], 0) + 1
                inputs[name] = _value_read(_all_text(_find(view.by[refs[0][0]], "expression")), negated)
            else:
                pin_in = name
                if var.get("negated") == "true" or var.get("edge") not in (None, "none"):
                    raise _NotThere("%s: the pin of %s the rung comes in at is negated or looks "
                                    "for an edge." % (where, _named(el)))
        if inputs:
            node["inputs"] = inputs
        if pin_in != default[0]:
            node["input"] = pin_in
        outs = [pin for (r, pin), _ in view.taken.items() if r == ref]
        if len(outs) != 1:
            raise _NotThere("%s: the rung leaves %s at more than one pin." % (where, _named(el)))
        _box_read(view, ref, outs[0], default[1], where, node)
        if "pins" in node:
            # Proven on SP22: a box in a rung with an output pin that is
            # neither wired nor written does not build when it comes from a
            # file ("Block has too many outputs").
            raise _NotThere("%s: %s shows an output pin that is not used. Written again it "
                            "would not build." % (where, _named(el)))
        return node

    def path(junction: tuple, stop: tuple) -> list[Any]:
        """What stands between two junctions, in series."""
        if junction == stop:
            return []
        if not junction:
            raise _NotThere("%s has an element with no wire into it." % where)
        if len(junction) == 1:
            ref = junction[0]
            if ref in rails or ref not in view.by:
                raise _NotThere("%s has a branch that does not close where it opened." % where)
            return path(tuple(power(ref)), stop) + [item(ref)]
        if len(set(junction)) != len(junction):
            raise _NotThere("%s has two wires between the same two elements." % where)
        common = set.intersection(*[ancestors((ref,)) for ref in junction])
        if not common:
            raise _NotThere("%s has paths that do not start at one place." % where)
        split = max(common, key=lambda j: len(ancestors(j)))
        if len(split) == 1 and split[0] in junction:
            raise _NotThere("%s has a branch that is only a wire, which bridges the others." % where)
        # Paths that share an element after the split are one branch with
        # a branch of its own inside: a AND (b OR c), beside d.
        groups: list[list[int]] = []
        for ref in junction:
            below = ancestors((ref,)) - ancestors(split)
            for group in groups:
                if any(below & (ancestors((other,)) - ancestors(split)) for other in group):
                    group.append(ref)
                    break
            else:
                groups.append([ref])
        if len(groups) < 2:
            raise _NotThere("%s has branches that do not close where they opened." % where)
        branches = []
        for group in groups:
            items = path(tuple(group), split)
            branches.append(items[0] if len(items) == 1 else {"and": items})
        return path(split, stop) + [{"or": branches}]

    first = point(ends[0])
    rail = None
    if first:
        for junction in ancestors(tuple(r for r, _ in first)):
            if len(junction) == 1 and junction[0] in rails:
                rail = junction[0]
    if rail is None:
        raise _NotThere("%s is not wired to the power rail." % where)
    for el in ends[1:]:
        if point(el) != first:
            raise _NotThere("%s has coils at different places of the rung. The write form "
                            "puts all coils at its end." % where)
    kinds = sorted(set(_local(el.tag) for el in ends))
    if len(kinds) > 1 or (kinds[0] != "coil" and len(ends) > 1):
        raise _NotThere("%s ends in more than one of coil, jump and return." % where)
    for ref, pin in first:
        if ref in view.boxes and view.boxes[ref].output(pin)[1] is not None and \
                view.boxes[ref].output(pin)[1].get("negated") == "true":
            raise _NotThere("%s: the output of %s is negated." % (where, _named(view.by[ref])))
    items = path(tuple(r for r, _ in first), (rail,))
    for ref, el in view.by.items():
        if el in ends:
            continue
        if used.get(ref, 0) != 1:
            raise _NotThere("%s: %s is %s." % (
                where, _named(el), "not part of the logic of the rung" if not used.get(ref)
                else "used at more than one place"))
    rung: dict[str, Any] = {}
    if net["title"]:
        rung["title"] = net["title"]
    if net["comment"]:
        rung["comment"] = net["comment"]
    if net["label"] is not None:
        rung["label"] = net["label"]
    if items:
        rung["logic"] = items[0] if len(items) == 1 else {"and": items}
    if kinds == ["coil"]:
        coils: list[Any] = []
        for el in ends:
            extra = _extras(el, ("negated", "storage"), ("connectionPointIn", "variable"))
            negated = el.get("negated") == "true"
            storage = el.get("storage") if el.get("storage") != "none" else None
            if extra or (negated and storage) or storage not in (None, "set", "reset"):
                raise _NotThere("%s: %s is of a kind the write form does not hold."
                                % (where, _named(el)))
            name = _all_text(_find(el, "variable"))
            kind = storage or ("negated" if negated else "normal")
            coils.append(name if kind == "normal" else {"coil": name, "kind": kind})
        rung["coils"] = coils
    else:
        el = ends[0]
        extra = _extras(el, ("label",), ("connectionPointIn",))
        if extra:
            raise _NotThere("%s: %s has %s, which the write form does not hold."
                            % (where, _named(el), ", ".join(extra)))
        if kinds == ["jump"]:
            rung["jump"] = el.get("label") or ""
        else:
            rung["return"] = True
    return rung


def _fbd_network_read(net: dict[str, Any], where: str) -> dict[str, Any]:
    view = _Net(net, set())
    used: dict[int, int] = {}
    for el in net["elements"]:
        if _local(el.tag) not in ("block", "inVariable", "outVariable", "jump", "return"):
            raise _NotThere("%s holds %s, which a network cannot hold in the write form."
                            % (where, _named(el)))

    def build(ref: int, pin: str | None, at: ET.Element | None) -> Any:
        if ref not in view.by:
            raise _NotThere("%s has a wire to an element outside the network (id %d)." % (where, ref))
        el = view.by[ref]
        used[ref] = used.get(ref, 0) + 1
        if used[ref] > 1:
            raise _NotThere("%s: %s feeds more than one place. The write form gives every "
                            "value and box one place." % (where, _named(el)))
        negated, edges = view.flags(ref, pin, at)
        if _local(el.tag) == "inVariable":
            extra = _extras(el, ("negated", "edge"), ("expression",))
            if extra:
                raise _NotThere("%s: %s has %s, which the write form does not hold."
                                % (where, _named(el), ", ".join(extra)))
            text = _all_text(_find(el, "expression"))
            if edges:
                if negated or len(edges) > 1 or edges[0] not in _EDGES:
                    raise _NotThere("%s: %s is negated and looks for an edge." % (where, _named(el)))
                return {"edge": edges[0], "of": text}
            return _value_read(text, negated)
        if ref not in view.boxes:
            raise _NotThere("%s: %s feeds another element." % (where, _named(el)))
        if edges:
            raise _NotThere("%s: an edge is looked for at the result of %s." % (where, _named(el)))
        node = box_read(ref, pin)
        return {"not": node} if negated else node

    def box_read(ref: int, main: str | None) -> dict[str, Any]:
        box = view.boxes[ref]
        el = box.el
        node: dict[str, Any] = {"block": box.type}
        if box.instance:
            node["instance"] = box.instance
        names = [name for name, _ in box.inputs]
        if [n for n in names if n.upper() == "EN"] or \
                [n for n, _ in box.outputs if n.upper() == "ENO"]:
            raise _NotThere("%s: %s has EN and ENO, which are not written in a function block "
                            "diagram." % (where, _named(el)))
        if len(set(names)) != len(names):
            raise _NotThere("%s: %s has two pins of one name." % (where, _named(el)))
        values = []
        for name, var in box.inputs:
            extra = _extras(var, ("formalParameter", "negated", "edge"), ("connectionPointIn",))
            if extra:
                raise _NotThere("%s: pin %s of %s has %s, which the write form does not hold."
                                % (where, name, _named(el), ", ".join(extra)))
            refs = _wires(_find(var, "connectionPointIn"))
            if len(refs) > 1:
                raise _NotThere("%s: pin %s of %s has more than one wire." % (where, name, _named(el)))
            if not refs:
                raise _NotThere("%s: pin %s of %s has no wire. Written again, CODESYS would put "
                                "the value of the next pin on it." % (where, name, _named(el)))
            values.append(build(refs[0][0], view.boxes[refs[0][0]].output(refs[0][1])[0]
                                if refs[0][0] in view.boxes else None, var))
        if not box.instance and names == ["In%d" % (i + 1) for i in range(len(names))]:
            node["inputs"] = values
        else:
            node["inputs"] = dict(zip(names, values))
        _box_read(view, ref, main, _fbd_main(box.type, box.instance), where, node)
        return node

    ends = view.sinks()
    kinds = sorted(set(_local(el.tag) for el in ends))
    if len(kinds) != 1 or (kinds[0] != "outVariable" and len(ends) > 1):
        raise _NotThere("%s has more than one result: %s. The write form gives a network one "
                        "expression." % (where, ", ".join(_named(el) for el in ends) or "none"))
    out: dict[str, Any] = {}
    if net["title"]:
        out["title"] = net["title"]
    if net["comment"]:
        out["comment"] = net["comment"]
    if net["label"] is not None:
        out["label"] = net["label"]
    first = ends[0]
    if kinds == ["block"]:
        used[_id_of(first)] = 1
        out["expr"] = box_read(_id_of(first), None)
        if not view.boxes[_id_of(first)].instance:
            raise _NotThere("%s: the result of %s goes nowhere." % (where, _named(first)))
    elif kinds[0] in ("outVariable", "jump", "return"):
        def source(el: ET.Element) -> list[tuple[int, str | None]]:
            points = [c for c in el if _local(c.tag) == "connectionPointIn"]
            return _wires(points[0]) if len(points) == 1 else []

        refs = source(first)
        if len(refs) != 1:
            raise _NotThere("%s: %s does not have exactly one wire into it." % (where, _named(first)))
        same = ("negated", "storage", "edge")
        for el in ends:
            extra = _extras(el, ("negated", "storage", "label"), ("connectionPointIn", "expression"))
            if extra:
                raise _NotThere("%s: %s has %s, which the write form does not hold."
                                % (where, _named(el), ", ".join(extra)))
            if source(el) != refs or [el.get(k) or "false" for k in same] != \
                    [first.get(k) or "false" for k in same]:
                raise _NotThere("%s has outputs that take different results or take them in "
                                "different ways." % where)
        ref = refs[0][0]
        pin = view.boxes[ref].output(refs[0][1])[0] if ref in view.boxes else None
        # Several outputs share one source: it is read once.
        expr = build(ref, pin, first)
        out["expr"] = expr
        if kinds == ["outVariable"]:
            targets = [_all_text(_find(el, "expression")) for el in ends]
            out["assign"] = targets[0] if len(targets) == 1 else targets
            storage = first.get("storage") if first.get("storage") != "none" else None
            if storage not in (None, "set", "reset"):
                raise _NotThere("%s: %s stores in a way the write form does not hold."
                                % (where, _named(first)))
            if storage:
                out["store"] = storage
        elif kinds == ["jump"]:
            out["jump"] = first.get("label") or ""
        else:
            out["return"] = True
    else:
        raise _NotThere("%s ends in %s." % (where, _named(first)))
    for ref, el in view.by.items():
        if el not in ends and used.get(ref, 0) != 1:
            raise _NotThere("%s: %s is not part of the expression of the network."
                            % (where, _named(el)))
    return out


def _write_form(content: ET.Element, lang: str) -> tuple[list[dict[str, Any]] | None, list[str]]:
    """(rungs or networks, notes). The form is only returned when writing
    it gives the same diagram again: every element is placed exactly once
    while reading, and the form is then written and compared with the
    export, network for network."""
    nets, rails, notes = _ld_fbd_networks(content, lang)
    word = "rungs" if lang == "LD" else "networks"
    form: list[dict[str, Any]] = []
    for n, net in enumerate(nets):
        if not net["elements"]:
            continue
        try:
            if lang == "LD":
                form.append(_ld_rung_read(net, rails, "%s[%d]" % (word, n)))
            else:
                form.append(_fbd_network_read(net, "%s[%d]" % (word, n)))
        except _NotThere as exc:
            notes.append(str(exc))
        except RecursionError:
            notes.append("%s[%d] is wired in a loop." % (word, n))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            # An export of a shape nobody has seen: said, not guessed at.
            notes.append("%s[%d] could not be read in the write form (%s: %s)."
                         % (word, n, type(exc).__name__, exc))
    if not nets and not notes:
        notes.append("The diagram is empty.")
    if notes:
        return None, notes
    try:
        again = ET.fromstring(ladder_body(form) if lang == "LD" else fbd_body(form))
    except DiagramError as exc:
        return None, ["The diagram cannot be written again as it is: %s" % exc]
    table: dict = {}
    differences = _canon_differences(_canon(again, lang, table), _canon(content, lang, table),
                                     word, "the diagram written again", "the export")
    if differences:
        return None, ["Writing the diagram back would not give the same diagram. "
                      + " ".join(differences)]
    return form, []


def parse(xml: str, name: str | None = None) -> dict[str, Any]:
    """What an exported graphical program contains.

    Returns the language and, per network, its elements: each has an `id`,
    a `kind` (contact, coil, block, inVariable, outVariable, step,
    transition, jumpStep, ...) and `from`, the ids it is wired to. `type`
    is spelled as the writers take it: program or function_block.

    A file that is not a diagram this can read is a DiagramError, whatever
    is wrong with it: an id that is not a number, a place without x or y.
    """
    try:
        return _parse(xml, name)
    except DiagramError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        raise DiagramError("The export is not a diagram this can read (%s: %s)."
                           % (type(exc).__name__, exc))


def _parse(xml: str, name: str | None = None) -> dict[str, Any]:
    try:
        root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ET.ParseError as exc:
        raise DiagramError("The export is not XML: %s" % exc)
    pou = None
    for el in root.iter():
        if _local(el.tag) == "pou" and (name is None or el.get("name") == name):
            pou = el
            break
    if pou is None:
        raise DiagramError("The export has no program%s." % (" called " + name if name else ""))
    body = _find(pou, "body")
    kinds = dict((spelled, kind) for kind, spelled in POU_TYPES.items())
    out: dict[str, Any] = {"name": pou.get("name"),
                           "type": kinds.get(pou.get("pouType"), pou.get("pouType"))}
    if body is None or not len(body):
        out.update(language="none", networks=[])
        return out
    lang = _local(body[0].tag)
    content = body[0]
    if lang == "ST":
        for data in body.iter():
            if _local(data.tag) == "CFC":
                lang, content = "CFC", data
                break
    out["language"] = lang
    if lang == "ST":
        out["text"] = _all_text(content)
        out["networks"] = []
        return out
    networks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    pending_comment = ""
    pending_label: dict[str, Any] | None = None

    # CODESYS numbers what is in an FBD network from n * 10 000 000 000.
    # Charts this module writes count 1, 2, 3 through every network, so
    # there the network titles are the only boundaries.
    ranged = lang == "FBD" and any(
        (el.get("localId") or "").isdigit() and int(el.get("localId")) >= 10000000000
        for el in content)

    def numbered(local_id: str | None) -> dict[str, Any] | None:
        if not ranged or not (local_id or "").isdigit():
            return None
        index = int(local_id) // 10000000000
        while len(networks) < index + 1:
            networks.append({"elements": []})
        return networks[index]

    for el in content:
        tag = _local(el.tag)
        if _is_network_title(el):
            current = numbered(el.get("localId"))
            if current is None:
                current = {"elements": []}
                networks.append(current)
            title = _all_text(_find(el, "alternativeText"))
            if title:
                current["title"] = title
            if pending_comment:
                current["comment"] = pending_comment
            pending_comment = ""
            if pending_label is not None:
                current["elements"].append(pending_label)
                pending_label = None
            continue
        if tag == "label" and lang == "LD":
            # CODESYS exports the label of a rung in front of its title.
            pending_label = _element(el)
            continue
        if tag == "comment" and lang in ("LD", "FBD"):
            text = _all_text(_find(el, "content"))
            home = numbered(el.get("localId"))
            if home is not None and text:
                home["comment"] = text
            else:
                pending_comment = text
            continue
        item = _cfc_element(el) if lang == "CFC" else _element(el)
        if item is None:
            continue
        current = numbered(el.get("localId")) or current
        if current is None:
            current = {"elements": []}
            networks.append(current)
        current["elements"].append(item)
    if lang in ("LD", "FBD"):
        # The number the editor shows. Empty networks are left out below.
        for index, net in enumerate(networks):
            net["number"] = index if ranged else index + 1
    out["networks"] = [n for n in networks if n["elements"] or n.get("title")]
    if lang in ("LD", "FBD"):
        form, notes = _write_form(content, lang)
        # `editable` says whether the diagram can be written back as it is.
        out["editable"] = form is not None
        if form is not None:
            out["rungs" if lang == "LD" else "fbd_networks"] = form
        else:
            out["not_represented"] = notes
    if lang == "CFC":
        chart, notes = _cfc_read(content)
        # `editable` says whether the chart can be written back as it is.
        out["editable"] = chart is not None
        if chart is not None:
            out["chart"] = chart
        else:
            out["not_represented"] = notes
    if lang == "SFC":
        actions = _sfc_defined(pou, "actions")
        if actions:
            out["actions"] = actions
        transitions = _sfc_defined(pou, "transitions")
        if transitions:
            out["transition_objects"] = transitions
        sequence, flags, notes = _sfc_sequence(pou, content, actions)
        if flags:
            out["flags"] = flags
        # `editable` says whether the chart can be written back as it is.
        out["editable"] = sequence is not None
        if sequence is not None:
            out["sequence"] = sequence
        else:
            out["not_represented"] = notes
    return out
