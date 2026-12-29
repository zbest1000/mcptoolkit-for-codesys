"""Ladder, function block diagram and sequential function chart as PLCopenXML.

CODESYS has no scripting calls for the content of a graphical program, but
it imports and exports PLCopenXML. This module writes that XML from a small
JSON description and reads exported XML back into one.

Checked against CODESYS V3.5 SP22: what is written here imports, compiles
and runs in simulation. Continuous function chart (CFC) is read only:
CODESYS drops the wires of an imported CFC.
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


def _split_not(value: Any) -> tuple[str, bool]:
    text = _text(value)
    if text.upper().startswith("NOT ") and _is_operand(text[4:].strip()):
        return text[4:].strip(), True
    if text.startswith("!") and _is_operand(text[1:].strip()):
        return text[1:].strip(), True
    return text, False


def _is_operand(text: str) -> bool:
    return bool(re.match(r"^[A-Za-z_][\w.\[\],]*$", text))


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


def _block(local_id: int, type_name: str, instance: str | None,
           inputs: list[tuple[str, list[tuple[int, str | None]], bool]],
           outputs: list[str]) -> str:
    out = '<block localId="%d" typeName=%s%s>%s<inputVariables>' % (
        local_id, quoteattr(type_name),
        " instanceName=%s" % quoteattr(instance) if instance else "", POS)
    for pin, ends, negated in inputs:
        out += '<variable formalParameter=%s%s>%s</variable>' % (
            quoteattr(pin), ' negated="true"' if negated else "", _conn(ends))
    out += "</inputVariables><inOutVariables/><outputVariables>"
    for pin in outputs:
        out += "<variable formalParameter=%s><connectionPointOut/></variable>" % quoteattr(pin)
    return out + "</outputVariables></block>"


def _title(ids: _Ids, title: str | None, comment: str | None) -> str:
    """The title and comment lines CODESYS shows above a network."""
    if not title and not comment:
        return ""
    c, t = ids.take(), ids.take()
    return (
        '<comment localId="%d" height="0" width="0">%s<content><xhtml xmlns="%s">%s</xhtml>'
        '</content></comment>' % (c, POS, XHTML, escape(comment or ""))
        + '<vendorElement localId="%d">%s<alternativeText><xhtml xmlns="%s">%s</xhtml>'
          '</alternativeText><addData><data name="http://www.3s-software.com/plcopenxml/'
          'fbdelementtype" handleUnknown="implementation"><ElementType xmlns="">networktitle'
          '</ElementType></data></addData></vendorElement>' % (t, POS, XHTML, escape(title or "")))


# ---------------------------------------------------------------------------
# Ladder
# ---------------------------------------------------------------------------
def _ld_passes_straight(node: Any) -> bool:
    """True when `node` puts nothing on the rung: left out, or a series
    group with nothing in it, however deeply nested."""
    if node is None or node == "" or node is True:
        return True
    if isinstance(node, dict) and "and" in node and isinstance(node["and"], list):
        return all(_ld_passes_straight(part) for part in node["and"])
    return False


def _ld_logic(node: Any, ends: list, ids: _Ids, out: list[str], where: str) -> list:
    if node is None or node == "" or node is True:
        return ends
    if isinstance(node, str):
        name, negated = _split_not(node)
        node = {"contact": name, "negated": negated}
    if not isinstance(node, dict):
        raise DiagramError("%s: %r is not a contact, a block, 'and' or 'or'." % (where, node))
    if "and" in node:
        for i, part in enumerate(node["and"]):
            ends = _ld_logic(part, ends, ids, out, "%s.and[%d]" % (where, i))
        return ends
    if "or" in node:
        if not node["or"]:
            raise DiagramError("%s: 'or' needs at least one branch." % where)
        result: list = []
        for i, part in enumerate(node["or"]):
            if _ld_passes_straight(part):
                raise DiagramError("%s.or[%d]: an empty branch would bridge the others." % (where, i))
            result.extend(_ld_logic(part, ends, ids, out, "%s.or[%d]" % (where, i)))
        return result
    if "contact" in node:
        name = _text(node["contact"])
        if not name:
            raise DiagramError("%s: the contact has no variable." % where)
        edge = node.get("edge")
        if edge not in (None, "rising", "falling"):
            raise DiagramError("%s: edge is 'rising' or 'falling'." % where)
        i = ids.take()
        out.append('<contact localId="%d" negated="%s"%s>%s%s<connectionPointOut/><variable>%s</variable></contact>' % (
            i, "true" if node.get("negated") else "false",
            ' edge="%s"' % edge if edge else "", POS, _conn(ends), escape(name)))
        return [(i, None)]
    if "block" in node:
        type_name = _text(node["block"])
        default = POWER_PINS.get(type_name.upper(), (None, None))
        pin_in = node.get("input") or default[0]
        pin_out = node.get("output") or default[1]
        if not pin_in or not pin_out:
            raise DiagramError("%s: say which pins of %s carry the rung, with 'input' and "
                               "'output'." % (where, type_name))
        inputs = [(pin_in, ends, False)]
        pre = []
        for pin, value in (node.get("inputs") or {}).items():
            expression, negated = _split_not(value)
            vid, xml = _in_variable(ids, expression)
            pre.append(xml)
            inputs.append((pin, [(vid, None)], negated))
        out.extend(pre)
        i = ids.take()
        # A box in a rung has one output: CODESYS refuses more ("Block has
        # too many outputs"). Read the others as instance.PIN.
        out.append(_block(i, type_name, node.get("instance"), inputs, [pin_out]))
        return [(i, pin_out)]
    raise DiagramError("%s: needs 'contact', 'block', 'and' or 'or'." % where)


def ladder_body(rungs: list[dict[str, Any]]) -> str:
    if not isinstance(rungs, list) or not rungs:
        raise DiagramError("'rungs' needs at least one rung.")
    ids = _Ids(1)
    out = ['<leftPowerRail localId="0">%s<connectionPointOut formalParameter="none"/></leftPowerRail>' % POS]
    last: list[int] = []
    for n, rung in enumerate(rungs):
        where = "rungs[%d]" % n
        if not isinstance(rung, dict):
            raise DiagramError(where + " is not an object.")
        coils = rung.get("coils") or ([rung["coil"]] if rung.get("coil") else [])
        if not coils:
            raise DiagramError(where + " needs 'coils': what the rung switches.")
        out.append(_title(ids, rung.get("title"), rung.get("comment")))
        ends = _ld_logic(rung.get("logic"), [(0, None)], ids, out, where + ".logic")
        for c, coil in enumerate(coils):
            if isinstance(coil, str):
                coil = {"coil": coil}
            kind = coil.get("kind", "normal")
            if kind not in COIL_KINDS or not coil.get("coil"):
                raise DiagramError("%s.coils[%d] needs 'coil', and kind is one of %s."
                                   % (where, c, ", ".join(COIL_KINDS)))
            i = ids.take()
            out.append('<coil localId="%d" negated="%s"%s>%s%s<connectionPointOut/><variable>%s</variable></coil>' % (
                i, "true" if kind == "negated" else "false",
                ' storage="%s"' % kind if kind in ("set", "reset") else "",
                POS, _conn(ends), escape(_text(coil["coil"]))))
            last.append(i)
    out.append('<rightPowerRail localId="%d">%s%s</rightPowerRail>' % (
        RIGHT_RAIL, POS, _conn([(i, None) for i in last])))
    return "<LD>%s</LD>" % "".join(out)


# ---------------------------------------------------------------------------
# Function block diagram
# ---------------------------------------------------------------------------
def _fbd_expr(node: Any, ids: _Ids, out: list[str], where: str,
              later: list[str]) -> tuple[tuple[int, str | None], bool]:
    """Returns (where the value comes from, whether the consumer negates it)."""
    if isinstance(node, dict) and "not" in node:
        end, negated = _fbd_expr(node["not"], ids, out, where + ".not", later)
        return end, not negated
    if isinstance(node, dict) and "block" in node:
        type_name = _text(node["block"])
        raw = node.get("inputs")
        if isinstance(raw, list):
            pairs = [("In%d" % (i + 1), v) for i, v in enumerate(raw)]
        elif isinstance(raw, dict):
            pairs = list(raw.items())
        else:
            raise DiagramError("%s: block %s needs 'inputs', a list or an object of pin names."
                               % (where, type_name))
        inputs = []
        for pin, value in pairs:
            end, negated = _fbd_expr(value, ids, out, "%s.%s" % (where, pin), later)
            inputs.append((pin, [end], negated))
        instance = node.get("instance")
        main = node.get("output") or ("Q" if instance else "Out1")
        outputs = [main] + [p for p in (node.get("outputs") or {}) if p != main]
        i = ids.take()
        out.append(_block(i, type_name, instance, inputs, outputs))
        # The other outputs are wired after the main one: CODESYS stops on an
        # assertion when a second output of a box is connected first.
        for pin, target in (node.get("outputs") or {}).items():
            o = ids.take()
            later.append('<outVariable localId="%d">%s%s<expression>%s</expression></outVariable>' % (
                o, POS, _conn([(i, pin)]), escape(_text(target))))
        return (i, main), False
    if isinstance(node, (dict, list)) or node is None:
        raise DiagramError("%s: %r is not a variable, a value, 'not' or a block." % (where, node))
    expression, negated = _split_not(node)
    vid, xml = _in_variable(ids, expression)
    out.append(xml)
    return (vid, None), negated


def fbd_body(networks: list[dict[str, Any]]) -> str:
    if not isinstance(networks, list) or not networks:
        raise DiagramError("'networks' needs at least one network.")
    ids = _Ids(1)
    out: list[str] = []
    for n, net in enumerate(networks):
        where = "networks[%d]" % n
        if not isinstance(net, dict) or "expr" not in net:
            raise DiagramError(where + " needs 'expr'.")
        out.append(_title(ids, net.get("title"), net.get("comment")))
        later: list[str] = []
        end, negated = _fbd_expr(net["expr"], ids, out, where + ".expr", later)
        target = net.get("assign")
        if target:
            i = ids.take()
            out.append('<outVariable localId="%d"%s>%s%s<expression>%s</expression></outVariable>' % (
                i, ' negated="true"' if negated else "", POS, _conn([end]), escape(_text(target))))
        elif not (isinstance(net["expr"], dict) and net["expr"].get("instance")):
            raise DiagramError(where + " needs 'assign': the variable that takes the result.")
        out.extend(later)
    return "<FBD>%s</FBD>" % "".join(out)


# ---------------------------------------------------------------------------
# Sequential function chart
# ---------------------------------------------------------------------------
_SFC_DATA = ('<addData><data name="http://www.3s-software.com/plcopenxml/sfc/element" '
             'handleUnknown="implementation"><attributes xmlns="">%s</attributes></data></addData>')
_A_NAME = "38391c6d-6d4a-42f8-8ee7-9f45e5adafa8"


def _attr(guid: str, value: str) -> str:
    return '<attribute guid="%s">%s</attribute>' % (guid, escape(value))


def _step_data(name: str) -> str:
    return _SFC_DATA % (_attr(_A_NAME, name) + _attr("01580b27-6378-448b-8ecb-0e4b795b58d6", "FALSE")
                        + _attr("bc882c11-1e91-4dd8-a6b8-2075724ed18b", "0")
                        + _attr("6844a48e-46c2-4cc8-a185-a478f3b99cc0", "TRUE")
                        + _attr("62e1754b-7629-4e63-9cec-10ae0c536f1f", "FALSE"))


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


def sfc_sequence(sequence: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """The checked sequence as (kind, text) pairs, ending in a jump."""
    if not isinstance(sequence, list) or not sequence:
        raise DiagramError("'sequence' needs steps and transitions.")
    items: list[tuple[str, str]] = []
    for i, item in enumerate(sequence):
        if not isinstance(item, dict) or len([k for k in ("step", "transition", "jump") if k in item]) != 1:
            raise DiagramError("sequence[%d] is one of {step}, {transition} or {jump}." % i)
        kind = [k for k in ("step", "transition", "jump") if k in item][0]
        items.append((kind, _text(item[kind])))
    steps = [t for k, t in items if k == "step"]
    for name in steps:
        if not _NAME.match(name):
            raise DiagramError("'%s' is not a step name: letters, digits and _ only." % name)
    if len(set(s.lower() for s in steps)) != len(steps):
        raise DiagramError("Step names have to be different.")
    if items[0][0] != "step":
        raise DiagramError("The sequence starts with a step: the initial one.")
    for i in range(len(items) - 1):
        kind, nxt = items[i][0], items[i + 1][0]
        if kind == "step" and nxt != "transition":
            raise DiagramError("After step %s comes a transition." % items[i][1])
        if kind == "transition" and nxt == "transition":
            raise DiagramError("Two transitions follow each other: a step goes between them.")
        if kind == "jump":
            raise DiagramError("A jump is the last item.")
    if items[-1][0] == "step":
        raise DiagramError("The sequence ends with a transition, or a transition and a jump.")
    if items[-1][0] == "transition":
        items.append(("jump", steps[0]))
    if items[-1][1] not in steps:
        raise DiagramError("The jump goes to '%s', which is not a step." % items[-1][1])
    for kind, text in items:
        if kind == "transition" and not text:
            raise DiagramError("A transition needs a condition, for example TRUE.")
    return items


def sfc_body(sequence: list[dict[str, Any]]) -> str:
    items = sfc_sequence(sequence)
    ids = _Ids(0)
    out: list[str] = []
    previous: int | None = None
    first = True
    for kind, text in items:
        if kind == "step":
            i = ids.take()
            out.append('<step localId="%d" name=%s%s>%s<connectionPointIn>%s</connectionPointIn>'
                       '<connectionPointOut formalParameter="sfc"/>%s</step>' % (
                           i, quoteattr(text), ' initialStep="true"' if first else "", POS,
                           '<connection refLocalId="%d"/>' % previous if previous is not None else "",
                           _step_data(text)))
            first = False
            previous = i
        elif kind == "transition":
            cond, xml = _in_variable(ids, text)
            i = ids.take()
            out.append(xml)
            out.append('<transition localId="%d">%s<connectionPointIn><connection refLocalId="%d" '
                       'formalParameter="sfc"/></connectionPointIn><condition><connectionPointIn>'
                       '<connection refLocalId="%d"/></connectionPointIn></condition>%s</transition>' % (
                           i, POS, previous, cond, _transition_data(text)))
            previous = i
        else:
            i = ids.take()
            out.append('<jumpStep localId="%d" targetName=%s>%s<connectionPointIn><connection '
                       'refLocalId="%d"/></connectionPointIn>%s</jumpStep>' % (
                           i, quoteattr(text), POS, previous,
                           _SFC_DATA % (_attr(_A_NAME, text)
                                        + _attr("01580b27-6378-448b-8ecb-0e4b795b58d6", "FALSE"))))
    return "<SFC>%s</SFC>" % "".join(out)


# ---------------------------------------------------------------------------
# The file around a body
# ---------------------------------------------------------------------------
def document(name: str, pou_type: str, body: str, after_body: str = "") -> str:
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
        '<body>%s</body>%s</pou></pous></types>'
        '<instances><configurations/></instances></project>'
        % (NS, quoteattr(name), POU_TYPES[pou_type], body, after_body))


def ladder(name: str, rungs: list, pou_type: str = "program") -> str:
    return document(name, pou_type, ladder_body(rungs))


def fbd(name: str, networks: list, pou_type: str = "program") -> str:
    return document(name, pou_type, fbd_body(networks))


def sfc(name: str, sequence: list, pou_type: str = "program") -> str:
    return document(name, pou_type, sfc_body(sequence), SFC_SETTINGS)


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
                      ("initialStep", "initial"), ("targetName", "target")):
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
            pins[v.get("formalParameter")] = refs
        item["inputs"] = pins
        item["outputs"] = [v.get("formalParameter") for v in _children(el, "outputVariables")]
    elif tag == "transition":
        item["from"] = _refs(_find(el, "connectionPointIn"))
        item["condition_from"] = _refs(_find(el, "condition"))
    else:
        refs = _refs(_find(el, "connectionPointIn"))
        if refs:
            item["from"] = refs
    pos = _find(el, "position")
    if pos is not None and (pos.get("x") != "0" or pos.get("y") != "0"):
        item["x"], item["y"] = int(float(pos.get("x"))), int(float(pos.get("y")))
    return item


def _is_network_title(el: ET.Element) -> bool:
    return _local(el.tag) == "vendorElement" and "networktitle" in _all_text(_find(el, "addData"))


def _sfc_sequence(elements: list[dict[str, Any]]) -> list[dict[str, str]] | None:
    """The chart as a plain sequence, when it is one line of steps."""
    by_id = dict((e["id"], e) for e in elements)
    chain = [e for e in elements if e["kind"] in ("step", "transition", "jumpStep")]
    if not chain or any(len(e.get("from") or []) > 1 for e in chain):
        return None
    if [e["kind"] for e in chain].count("jumpStep") > 1:
        return None
    out = []
    for e in chain:
        if e["kind"] == "step":
            out.append({"step": e.get("name", "")})
        elif e["kind"] == "transition":
            cond = [by_id[r["id"]].get("expression", "") for r in e.get("condition_from") or []
                    if r["id"] in by_id]
            if len(cond) != 1:
                return None
            out.append({"transition": cond[0]})
        else:
            out.append({"jump": e.get("target", "")})
    return out


def parse(xml: str, name: str | None = None) -> dict[str, Any]:
    """What an exported graphical program contains.

    Returns the language and, per network, its elements: each has an `id`,
    a `kind` (contact, coil, block, inVariable, outVariable, step,
    transition, jumpStep, ...) and `from`, the ids it is wired to.
    """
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
    out: dict[str, Any] = {"name": pou.get("name"), "type": pou.get("pouType")}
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
            continue
        if tag == "comment" and lang in ("LD", "FBD"):
            text = _all_text(_find(el, "content"))
            home = numbered(el.get("localId"))
            if home is not None and text:
                home["comment"] = text
            else:
                pending_comment = text
            continue
        item = _element(el)
        if item is None:
            continue
        current = numbered(el.get("localId")) or current
        if current is None:
            current = {"elements": []}
            networks.append(current)
        current["elements"].append(item)
    out["networks"] = [n for n in networks if n["elements"] or n.get("title")]
    if lang == "SFC":
        elements = [e for n in networks for e in n["elements"]]
        sequence = _sfc_sequence(elements)
        if sequence is not None:
            out["sequence"] = sequence
    return out
