"""What installed libraries contain, read from disk.

CODESYS keeps a `browsercache` file next to every library in a managed
repository: an XML list of the library's objects with their kind and their
documentation comment. That is what the Library Manager shows. Reading it
needs no CODESYS, works for compiled libraries (whose source the script API
does not expose), and is fast enough to search every installed library.

It does not hold signatures: the parameter list of a function block is only
in the documentation text if the author wrote it there.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

DEFAULT_ROOTS = [r"C:\ProgramData\CODESYS\Managed Libraries"]
CACHE_NAME = "browsercache"

# Object type GUIDs, as CODESYS writes them in the cache.
_KINDS = {
    "6f9dac99-8de1-4efc-8465-68ac443b7d08": "pou",
    "2db5746d-d284-4425-9f7f-2663a34b0ebc": "type",
    "ffbfa93a-b94d-45fc-a329-229860183b1d": "global_variables",
    "6654496c-404d-479a-aad2-8551054e5f1e": "interface",
    "f8a58466-d7f6-439f-bbb8-d4600e41d099": "method",
    "f89f7675-27f1-46b3-8abb-b7da8e774ffd": "method",
    "5a3b8626-d3e9-4f37-98b5-66420063d91e": "property",
    "8ac092e5-3128-4e26-9e7e-11016c6684f2": "action",
    "738bea1e-99bb-4f04-90bb-a7a567e74e3a": "folder",
    "adb5cb65-8e1d-4a00-b70a-375ea27582f3": "library_manager",
    "085afe48-c5d8-4ea5-ab0d-b35701fa6009": "project_information",
}
_NOT_CODE = {"folder", "library_manager", "project_information", "other"}


@dataclass
class Element:
    name: str
    kind: str
    path: str                      # "TimerSwitch.GetDateTime"
    doc: str = ""
    children: list["Element"] = field(default_factory=list)

    def summary(self, with_doc: bool = False, doc_chars: int = 160) -> dict:
        out: dict = {"name": self.path, "kind": self.kind}
        first = first_line(self.doc)
        if with_doc and self.doc:
            out["documentation"] = self.doc
        elif first:
            out["summary"] = first[:doc_chars]
        return out


def first_line(doc: str) -> str:
    for line in (doc or "").splitlines():
        line = line.strip()
        if line and not line.startswith((".. ", ":")):
            return line
    return ""


def kind_of(type_guid: str | None) -> str:
    return _KINDS.get((type_guid or "").strip("{}").lower(), "other")


def parse_cache(path: Path) -> tuple[str, list[Element]]:
    """(library display name, top-level elements) of one browsercache file."""
    root = ET.parse(str(path)).getroot()

    def build(node: ET.Element, prefix: str, folder: bool) -> list[Element]:
        out: list[Element] = []
        for child in node:
            if child.tag != "Node":
                continue
            name = child.attrib.get("Name", "")
            kind = kind_of(child.attrib.get("TypeGUID"))
            if kind == "folder":
                # A folder only groups: its content counts as top level.
                out.extend(build(child, prefix, True))
                continue
            here = f"{prefix}.{name}" if prefix else name
            el = Element(name=name, kind=kind, path=here,
                         doc=(child.attrib.get("Comment") or "").replace("\r\n", "\n").strip("\n"))
            el.children = build(child, here, False)
            out.append(el)
        return out

    return root.attrib.get("Name", path.parent.name), build(root, "", False)


def flatten(elements: list[Element]) -> Iterator[Element]:
    for el in elements:
        yield el
        yield from flatten(el.children)


def split_display_name(display: str) -> tuple[str, str, str]:
    """"Standard, 3.5.18.0 (System)" -> ("Standard", "3.5.18.0", "System")."""
    m = re.match(r"^(.*?),\s*([^\s(]+)\s*(?:\((.*)\))?\s*$", display)
    if not m:
        return display.strip(), "", ""
    return m.group(1).strip(), m.group(2).strip(), (m.group(3) or "").strip()


def version_key(version: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", version))


def find_caches(roots: list[str]) -> list[Path]:
    """Every browsercache below the repository roots (company/library/version)."""
    found: list[Path] = []
    for root in roots:
        base = Path(root)
        if not base.is_dir():
            continue
        found.extend(sorted(base.glob(f"*/*/*/{CACHE_NAME}")))
    return found


def cache_display_name(path: Path) -> str:
    """The library's display name without parsing the whole file."""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            head = fh.read(600)
    except OSError:
        return ""
    m = re.search(r'<Library\s+Name="([^"]*)"', head)
    if m:
        return (m.group(1).replace("&amp;", "&").replace("&quot;", '"')
                .replace("&lt;", "<").replace("&gt;", ">"))
    # Fall back to the folder layout: company/library/version.
    return f"{path.parent.parent.name}, {path.parent.name} ({path.parent.parent.parent.name})"


def choose_library(caches: list[Path], name: str, version: str | None = None) -> tuple[Path | None, list[str]]:
    """The cache of the library `name` means, newest version unless one is
    given. Returns (path, candidates): path is None when nothing or more
    than one library fits, and candidates then lists what did."""
    wanted = name.strip().lower()
    titled = [(split_display_name(cache_display_name(p)), p) for p in caches]
    company = ""
    if "," in wanted:                       # a full display name
        full = [(t, p) for t, p in titled
                if cache_display_name(p).strip().lower() == wanted]
        if full:
            return full[0][1], []
        parts = split_display_name(name)
        wanted = parts[0].lower()
        version = version or parts[1] or None
        company = parts[2].lower()
    exact = [(t, p) for t, p in titled if t[0].lower() == wanted]
    pool = exact or [(t, p) for t, p in titled if wanted in t[0].lower()]
    if version:
        pool = [(t, p) for t, p in pool if t[1] == version]
    if company:
        # A vendor that was asked for has to be the vendor that is returned.
        pool = [(t, p) for t, p in pool if t[2].lower() == company]
    titles = sorted({t[0] for t, _ in pool})
    if not pool:
        return None, []
    if len(titles) > 1:
        return None, titles
    companies = sorted({t[2] for t, _ in pool})
    if len(companies) > 1:
        # The same library from more than one vendor, with or without a
        # version given: the caller has to say which.
        newest = max(pool, key=lambda tp: version_key(tp[0][1]))
        same = [tp for tp in pool if tp[0][1] == newest[0][1]]
        if len(same) > 1:
            return None, sorted(f"{t[0]}, {t[1]} ({t[2]})" for t, _ in same)
    return max(pool, key=lambda tp: version_key(tp[0][1]))[1], []


def search(caches: list[Path], pattern: str, *, kinds: set[str] | None = None,
           in_docs: bool = False, newest_only: bool = True, limit: int = 100) -> dict:
    """Elements whose name (or documentation) matches a regular expression,
    across every library."""
    rx = re.compile(pattern, re.IGNORECASE)
    raw = rx.pattern.encode("utf-8", "replace")
    simple = re.fullmatch(rb"[A-Za-z0-9_]+", raw) is not None
    by_title: dict[tuple[str, str], Path] = {}
    if newest_only:
        for p in caches:
            title, version, company = split_display_name(cache_display_name(p))
            key = (title.lower(), company.lower())
            old = by_title.get(key)
            if old is None or version_key(version) > version_key(
                    split_display_name(cache_display_name(old))[1]):
                by_title[key] = p
        caches = sorted(by_title.values())
    hits: list[dict] = []
    total = 0
    scanned = 0
    for path in caches:
        try:
            if simple:
                # A plain word: skip files that do not contain it at all.
                if raw.lower() not in path.read_bytes().lower():
                    continue
            library, elements = parse_cache(path)
        except (OSError, ET.ParseError):
            continue
        scanned += 1
        for el in flatten(elements):
            if el.kind in _NOT_CODE or (kinds and el.kind not in kinds):
                continue
            if rx.search(el.name) or (in_docs and el.doc and rx.search(el.doc)):
                total += 1
                if len(hits) < limit:
                    row = el.summary()
                    row["library"] = library
                    hits.append(row)
    return {"count": total, "matches": hits, "truncated": total > len(hits),
            "libraries_searched": len(caches), "libraries_parsed": scanned}
