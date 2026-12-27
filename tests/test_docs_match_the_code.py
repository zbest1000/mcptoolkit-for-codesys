"""The documents quote facts about the code. These fail when one goes stale."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from mcptoolkit_for_codesys.tools import REGISTRY

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "README.md", ROOT / "SETUP.md", ROOT / "REMOTE.md"] + sorted(
    (ROOT / "docs").glob("*.md"))
NAMES = {spec.name for spec in REGISTRY.specs()}


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_the_tool_count_is_the_real_one(path: Path):
    text = path.read_text(encoding="utf-8")
    quoted = set(re.findall(r"\b(\d{2,3})\*{0,2} tools\b", text))
    quoted |= set(re.findall(r"all (\d{2,3}) tools", text))
    quoted |= set(re.findall(r"there are (\d{2,3}) of them", text))
    assert quoted <= {str(len(NAMES))}, "update the tool count in " + path.name


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_every_tool_a_document_names_exists(path: Path):
    text = path.read_text(encoding="utf-8")
    named = set(re.findall(r"`(codesys\.[a-z_]+(?:\.[a-z_]+)?)`", text))
    areas = {n.rsplit(".", 1)[0] for n in NAMES}
    unknown = sorted(n for n in named if n not in NAMES and n not in areas)
    assert unknown == []

