"""Library browsing from the repository's browsercache files."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import libdocs
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

POU = "{6f9dac99-8de1-4efc-8465-68ac443b7d08}"
DUT = "{2db5746d-d284-4425-9f7f-2663a34b0ebc}"
ITF = "{6654496c-404d-479a-aad2-8551054e5f1e}"
METHOD = "{f8a58466-d7f6-439f-bbb8-d4600e41d099}"
FOLDER = "{738bea1e-99bb-4f04-90bb-a7a567e74e3a}"
INFO = "{085afe48-c5d8-4ea5-ab0d-b35701fa6009}"


def _cache(root: Path, company: str, title: str, version: str, body: str) -> Path:
    folder = root / company / title / version
    folder.mkdir(parents=True)
    path = folder / "browsercache"
    path.write_text(
        '\ufeff<?xml version="1.0" encoding="utf-8"?>\r\n'
        f'<Library Name="{title}, {version} ({company})">\r\n{body}\r\n</Library>',
        encoding="utf-8")
    return path


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    _cache(tmp_path, "System", "Standard", "3.5.17.0",
           f'<Node Name="TON" TypeGUID="{POU}" Comment=" Old timer" />')
    _cache(tmp_path, "System", "Standard", "3.5.22.0", f'''
  <Node Name="Timer" TypeGUID="{FOLDER}">
    <Node Name="TON" TypeGUID="{POU}" Comment=" Implements a timer with a turn-on delay&#xD;&#xA;&#xD;&#xA; .. cds:ranges::&#xD;&#xA;     :IN: [TRUE,FALSE]" />
    <Node Name="TOF" TypeGUID="{POU}" />
  </Node>
  <Node Name="Project Information" TypeGUID="{INFO}" />''')
    _cache(tmp_path, "System", "Util", "3.5.22.0", f'''
  <Node Name="DateTime" TypeGUID="{DUT}" Comment=" Two formats" />
  <Node Name="IDateTimeProvider" TypeGUID="{ITF}">
    <Node Name="GetDateTime" TypeGUID="{METHOD}" Comment=" :return: time" />
  </Node>
  <Node Name="BLINK" TypeGUID="{POU}" Comment=" Pulses with a TON inside" />''')
    _cache(tmp_path, "3S", "CAA Types", "3.5.17.0", f'<Node Name="HANDLE" TypeGUID="{DUT}" />')
    _cache(tmp_path, "3S", "CAA File", "3.5.19.0", f'<Node Name="Open" TypeGUID="{POU}" />')
    return tmp_path


class TestParsing:
    def test_elements_kinds_and_documentation(self, repo):
        name, elements = libdocs.parse_cache(repo / "System" / "Util" / "3.5.22.0" / "browsercache")
        assert name == "Util, 3.5.22.0 (System)"
        assert [(e.name, e.kind) for e in elements] == [
            ("DateTime", "type"), ("IDateTimeProvider", "interface"), ("BLINK", "pou")]
        assert elements[1].children[0].path == "IDateTimeProvider.GetDateTime"
        assert elements[1].children[0].kind == "method"

    def test_a_folder_only_groups(self, repo):
        _, elements = libdocs.parse_cache(repo / "System" / "Standard" / "3.5.22.0" / "browsercache")
        assert [e.path for e in elements][:2] == ["TON", "TOF"]

    def test_the_summary_is_the_first_line_of_prose(self):
        assert libdocs.first_line("\n .. image:: x\n :IN: y\n Real text\n more") == "Real text"
        assert libdocs.first_line("") == ""

    def test_display_names(self):
        assert libdocs.split_display_name("Standard, 3.5.18.0 (System)") == ("Standard", "3.5.18.0", "System")
        assert libdocs.split_display_name("Odd") == ("Odd", "", "")


class TestChoosing:
    def test_the_newest_version_unless_one_is_named(self, repo):
        caches = libdocs.find_caches([str(repo)])
        path, _ = libdocs.choose_library(caches, "standard")
        assert path.parent.name == "3.5.22.0"
        path, _ = libdocs.choose_library(caches, "Standard", "3.5.17.0")
        assert path.parent.name == "3.5.17.0"
        path, _ = libdocs.choose_library(caches, "Standard, 3.5.17.0 (System)")
        assert path.parent.name == "3.5.17.0"

    def test_a_name_that_fits_several_libraries_lists_them(self, repo):
        caches = libdocs.find_caches([str(repo)])
        path, candidates = libdocs.choose_library(caches, "CAA")
        assert path is None and candidates == ["CAA File", "CAA Types"]

    def test_unknown(self, repo):
        assert libdocs.choose_library(libdocs.find_caches([str(repo)]), "Nope") == (None, [])

    def test_a_missing_repository_is_empty(self, tmp_path):
        assert libdocs.find_caches([str(tmp_path / "none")]) == []


class TestSearch:
    def test_by_name_across_libraries_newest_version_only(self, repo):
        out = libdocs.search(libdocs.find_caches([str(repo)]), "^TON$")
        assert [(m["library"], m["name"]) for m in out["matches"]] == [
            ("Standard, 3.5.22.0 (System)", "TON")]
        assert out["libraries_searched"] == 4

    def test_all_versions(self, repo):
        out = libdocs.search(libdocs.find_caches([str(repo)]), "^TON$", newest_only=False)
        assert out["count"] == 2

    def test_in_documentation_and_by_kind(self, repo):
        caches = libdocs.find_caches([str(repo)])
        assert libdocs.search(caches, "TON")["count"] == 1
        assert {m["name"] for m in libdocs.search(caches, "TON", in_docs=True)["matches"]} == {"TON", "BLINK"}
        assert [m["name"] for m in libdocs.search(caches, "date", kinds={"method"})["matches"]] == [
            "IDateTimeProvider.GetDateTime"]

    def test_the_limit_is_reported(self, repo):
        out = libdocs.search(libdocs.find_caches([str(repo)]), ".", limit=2)
        assert len(out["matches"]) == 2 and out["truncated"] and out["count"] > 2


async def _tool(name, args):
    ctx = ToolContext(ipc=None, install=None, manager=None)
    return json.loads(await REGISTRY.get(name).handler(ctx, args))


class TestTools:
    async def test_contents(self, repo):
        out = await _tool("codesys.library.contents", {"library": "Util", "search_paths": [str(repo)]})
        assert out["library"] == "Util, 3.5.22.0 (System)"
        assert out["by_kind"] == {"type": 1, "interface": 1, "pou": 1}
        assert out["elements"][1]["members"] == ["GetDateTime"]

    async def test_one_element_with_full_documentation(self, repo):
        out = await _tool("codesys.library.contents", {
            "library": "Standard", "element": "ton", "search_paths": [str(repo)]})
        assert ":IN: [TRUE,FALSE]" in out["elements"][0]["documentation"]
        missing = await _tool("codesys.library.contents", {
            "library": "Standard", "element": "CTU", "search_paths": [str(repo)]})
        assert missing["error_kind"] == "NotFound"

    async def test_ambiguous_and_unknown(self, repo):
        out = await _tool("codesys.library.contents", {"library": "CAA", "search_paths": [str(repo)]})
        assert out["error_kind"] == "Ambiguous" and out["candidates"] == ["CAA File", "CAA Types"]
        out = await _tool("codesys.library.contents", {"library": "Nope", "search_paths": [str(repo)]})
        assert out["error_kind"] == "NotFound"

    async def test_search(self, repo):
        out = await _tool("codesys.library.search", {"pattern": "open|handle", "search_paths": [str(repo)]})
        assert {m["name"] for m in out["matches"]} == {"Open", "HANDLE"}
        bad = await _tool("codesys.library.search", {"pattern": "(", "search_paths": [str(repo)]})
        assert bad["error_kind"] == "ValidationError"

    def test_they_need_neither_codesys_nor_an_install(self):
        for name in ("codesys.library.contents", "codesys.library.search"):
            spec = REGISTRY.get(name)
            assert spec.needs_watcher is False and spec.needs_install is False
