"""Resolving the library name a caller typed into one CODESYS can add.

`add_library` only takes a full reference name. A bare "Util" is refused on
SP19 and SP20 and adds an unresolved reference on SP22 (issue #10), so the
watcher looks a bare name up among the installed libraries first. The lookup
is plain Python and is tested here without CODESYS.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _load():
    spec = importlib.util.spec_from_file_location(
        "_codesys_helpers_library_names", SCRIPTS / "_codesys_helpers.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helpers = _load()
resolve = helpers.resolve_library_name


def _lib(title, version, company, namespace=None):
    return {
        "title": title,
        "version": version,
        "company": company,
        "default_namespace": namespace or title,
        "displayname": "{}, {} ({})".format(title, version, company),
    }


INSTALLED = [
    _lib("Util", "3.5.19.0", "System"),
    _lib("Util", "3.5.22.0", "System"),
    _lib("Standard", "3.5.18.0", "System"),
    _lib("MemoryUtils", "3.5.18.0", "3S - Smart Software Solutions GmbH", "MEMUtils"),
    _lib("IoDrvUtility", "3.5.17.0", "3S - Smart Software Solutions GmbH"),
]


class TestResolveLibraryName:
    def test_a_short_name_becomes_the_newest_installed(self):
        assert resolve("Util", INSTALLED)[0] == "Util, * (System)"

    def test_the_match_is_on_the_whole_title_not_a_substring(self):
        """"Util" must not land on MemoryUtils or IoDrvUtility."""
        name, candidates = resolve("Util", INSTALLED)
        assert name == "Util, * (System)"
        assert all(c.startswith("Util, ") for c in candidates)

    def test_case_and_padding_do_not_matter(self):
        assert resolve("  util ", INSTALLED)[0] == "Util, * (System)"

    def test_a_full_name_is_passed_through_untouched(self):
        assert resolve("Util, 3.5.19.0 (System)", INSTALLED)[0] == "Util, 3.5.19.0 (System)"
        assert resolve("Nope, * (Nobody)", INSTALLED)[0] == "Nope, * (Nobody)"

    def test_a_version_pin_is_honoured(self):
        assert resolve("Util", INSTALLED, "3.5.19.0")[0] == "Util, 3.5.19.0 (System)"

    def test_a_version_that_is_not_installed_lists_the_ones_that_are(self):
        name, candidates = resolve("Util", INSTALLED, "9.9.9.9")
        assert name is None
        assert candidates == ["Util, 3.5.22.0 (System)", "Util, 3.5.19.0 (System)"]

    def test_a_namespace_is_accepted_when_no_title_matches(self):
        assert resolve("MEMUtils", INSTALLED)[0] == (
            "MemoryUtils, * (3S - Smart Software Solutions GmbH)"
        )

    def test_an_unknown_name_resolves_to_nothing(self):
        assert resolve("NoSuchLibrary", INSTALLED) == (None, [])

    def test_versions_compare_as_numbers(self):
        """3.5.9.0 is older than 3.5.19.0, which a string sort gets wrong."""
        installed = [_lib("X", "3.5.9.0", "Old Co"), _lib("X", "3.5.19.0", "New Co")]
        assert resolve("X", installed)[0] == "X, * (New Co)"


class TestTaskKindMember:
    """Task types as a caller writes them -> KindOfTask member names."""

    @pytest.mark.parametrize("given,member", [
        ("cyclic", "Cyclic"),
        ("Freewheeling", "Freewheeling"),
        ("event", "Event"),
        ("external_event", "ExternalEvent"),
        ("External Event", "ExternalEvent"),
        ("status", "Status"),
        ("parent-synchron", "ParentSynchron"),
    ])
    def test_spellings_map_to_the_enum_member(self, given, member):
        assert helpers.task_kind_member(given) == member

    @pytest.mark.parametrize("given", ["sometimes", "", None])
    def test_an_unknown_type_names_the_choices(self, given):
        with pytest.raises(RuntimeError, match="cyclic, freewheeling"):
            helpers.task_kind_member(given)
