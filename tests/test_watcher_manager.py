"""Tests for install discovery from APInstaller JSON. Pure-data tests — no
CODESYS install required.

The APInstaller JSON shape is the single most brittle external contract on
the host side. Keep these tests in sync with whatever APInstaller v1 outputs
on currently-supported SP versions.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from mcptoolkit_for_codesys.watcher_manager import (
    CodesysInstall,
    WatcherManager,
    _parse_installations,
    pick_install,
    script_engine_versions,
    scripting_advice,
)


def _make_entry(
    sp: int = 22,
    patch: int = 1,
    install_root: str = r"C:\Program Files\CODESYS 3.5.22.10",
    bitness: int = 64,
):
    """One APInstaller JSON entry as it appears in --getInstallations output."""
    return {
        "ProductId": {
            "ProductType": "CODESYS",
            "Bit": bitness,
            "Generation": "3.5.{}.0".format(sp),
            "KeyString": "CODESYS 3.5 SP{} ({} bit)".format(sp, bitness),
            "VersionString": "Patch {}".format(patch),
        },
        # Build paths OS-natively so the tmp_path dirs the tests create line up
        # on both Windows and Linux CI. Hardcoded "\\" separators only match on
        # Windows, which silently made these tests depend on a real CODESYS
        # install (and fail on Linux).
        "InstallationPath": os.path.join(install_root, "CODESYS"),
        "ProfileFiles": [
            os.path.join(
                install_root, "CODESYS", "Profiles",
                "CODESYS V3.5 SP{} Patch {}.profile.xml".format(sp, patch),
            ),
        ],
        "Setup": {
            "Version": {"Patch": patch, "Hotfix": 0, "Build": 0},
        },
    }


class TestParseInstallations:
    def test_empty(self):
        assert _parse_installations("[]") == []

    def test_skips_entries_without_install_dir(self, tmp_path: Path):
        # Setting the exe doesn't matter since we patch existence check.
        bad = _make_entry()
        bad["InstallationPath"] = None
        bad["ProfileFiles"] = []
        out = _parse_installations('[{}]'.format(__import__("json").dumps(bad)))
        assert out == []

    def test_skips_entries_with_missing_exe(self, tmp_path: Path):
        """We check exe.exists() and skip if not found; ensure that's wired."""
        import json as _json

        entry = _make_entry(install_root=str(tmp_path / "nonexistent"))
        out = _parse_installations(_json.dumps([entry]))
        # exe at <root>/CODESYS/Common/CODESYS.exe doesn't exist
        assert out == []

    def test_parses_patch_from_setup_version_not_generation(self, tmp_path: Path):
        """The bug we fixed in Phase 2: previously patch was parsed from
        Generation's 4th segment (always 0). Now reads Setup.Version.Patch.
        """
        import json as _json

        install_root = tmp_path / "fake-codesys-3.5.22.10"
        exe = install_root / "CODESYS" / "Common" / "CODESYS.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("fake")

        entry = _make_entry(sp=22, patch=7, install_root=str(install_root))
        out = _parse_installations(_json.dumps([entry]))
        assert len(out) == 1
        install = out[0]
        assert install.sp == 22
        assert install.patch == 7  # would be 0 under the old bug
        assert install.version == "Patch 7"
        assert install.key == "CODESYS 3.5 SP22 (64 bit)"

    def test_extracts_profile_name(self, tmp_path: Path):
        import json as _json

        install_root = tmp_path / "fake"
        (install_root / "CODESYS" / "Common").mkdir(parents=True)
        (install_root / "CODESYS" / "Common" / "CODESYS.exe").write_text("x")

        entry = _make_entry(install_root=str(install_root))
        installs = _parse_installations(_json.dumps([entry]))
        assert len(installs) == 1
        assert installs[0].profile_name() == "CODESYS V3.5 SP22 Patch 1"

    def test_handles_malformed_setup_version(self, tmp_path: Path):
        import json as _json

        install_root = tmp_path / "fake"
        (install_root / "CODESYS" / "Common").mkdir(parents=True)
        (install_root / "CODESYS" / "Common" / "CODESYS.exe").write_text("x")

        entry = _make_entry(install_root=str(install_root))
        entry["Setup"]["Version"]["Patch"] = "garbage"  # not an int
        installs = _parse_installations(_json.dumps([entry]))
        assert installs[0].patch == 0  # falls back gracefully

    def test_multiple_installs(self, tmp_path: Path):
        import json as _json

        roots = []
        for sp, patch in [(20, 1), (22, 1), (22, 3)]:
            r = tmp_path / "sp{}p{}".format(sp, patch)
            (r / "CODESYS" / "Common").mkdir(parents=True)
            (r / "CODESYS" / "Common" / "CODESYS.exe").write_text("x")
            roots.append((sp, patch, r))

        entries = [_make_entry(sp=sp, patch=patch, install_root=str(r))
                   for sp, patch, r in roots]
        installs = _parse_installations(_json.dumps(entries))
        assert len(installs) == 3
        # They come back in input order; discover_installs sorts.
        sps_patches = [(i.sp, i.patch) for i in installs]
        assert (22, 1) in sps_patches
        assert (22, 3) in sps_patches
        assert (20, 1) in sps_patches


class TestPickInstall:
    def _fake_install(self, sp, patch, root: Path) -> CodesysInstall:
        return CodesysInstall(
            key="CODESYS 3.5 SP{} (64 bit)".format(sp),
            version="Patch {}".format(patch),
            install_dir=root,
            exe=root / "Common" / "CODESYS.exe",
            profile=root / "Profiles" / "fake.profile.xml",
            sp=sp,
            patch=patch,
        )

    def test_explicit_exe_and_profile(self, tmp_path: Path):
        exe = tmp_path / "Common" / "CODESYS.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("x")
        prof = tmp_path / "p.profile.xml"
        prof.write_text("p")

        install = pick_install(
            prefer_sp=22,
            explicit_exe=exe,
            explicit_profile=prof,
        )
        assert install.exe == exe
        assert install.profile == prof
        assert install.sp == 22  # from prefer_sp

    def test_explicit_exe_missing_raises(self, tmp_path: Path):
        with pytest.raises(FileNotFoundError):
            pick_install(
                explicit_exe=tmp_path / "nope.exe",
                explicit_profile=tmp_path / "p.profile.xml",
            )


class TestBuildCommand:
    """The spawn command line is built by hand, not via subprocess' argv
    quoting. CODESYS parses the RAW command line (GetCommandLine), so the
    quoting style is part of the contract with the IDE.

    Regression: `subprocess.list2cmdline` wraps the whole `--profile=NAME`
    token in quotes when NAME contains a space. CODESYS then fails to resolve
    the profile and, in `--noUI` mode, aborts with "it must specify a profile"
    (exit code 1). Only the VALUE may be quoted: `--profile="NAME"`.
    """

    def _manager(self, tmp_path: Path, show_ide: bool = True, root: Path | None = None) -> "WatcherManager":
        root = root or tmp_path
        install = CodesysInstall(
            key="CODESYS 3.5 SP22 (64 bit)",
            version="Patch 4",
            install_dir=root,
            exe=root / "Common" / "CODESYS.exe",
            profile=root / "Profiles" / "CODESYS V3.5 SP22 Patch 4.profile.xml",
            sp=22,
            patch=4,
        )
        mgr = WatcherManager(
            workdir=tmp_path,
            watcher_script=tmp_path / "watcher.py",
            install=install,
            show_ide=show_ide,
        )
        mgr._staged_watcher_script = tmp_path / "_scripts" / "watcher.py"
        return mgr

    def test_profile_quotes_only_the_value(self, tmp_path: Path):
        cmd = self._manager(tmp_path)._build_command()
        assert '--profile="CODESYS V3.5 SP22 Patch 4"' in cmd
        # The whole token must NOT be wrapped — that is what breaks --noUI.
        assert '"--profile=' not in cmd

    def test_exe_path_with_spaces_is_quoted(self, tmp_path: Path):
        root = tmp_path / "Program Files" / "CODESYS 3.5.22.40"
        cmd = self._manager(tmp_path, root=root)._build_command()
        assert cmd.startswith('"')

    def test_paths_without_spaces_are_not_quoted(self, tmp_path: Path):
        cmd = self._manager(tmp_path)._build_command()
        assert "--runscript=" in cmd
        assert '--runscript="' not in cmd

    def test_headless_adds_noUI_flag(self, tmp_path: Path):
        cmd = self._manager(tmp_path, show_ide=False)._build_command()
        assert cmd.rstrip().endswith("--noUI")

    def test_ui_mode_has_no_noUI_flag(self, tmp_path: Path):
        cmd = self._manager(tmp_path, show_ide=True)._build_command()
        assert "--noUI" not in cmd

    def test_command_is_a_single_string(self, tmp_path: Path):
        cmd = self._manager(tmp_path)._build_command()
        assert isinstance(cmd, str)


class TestAdditionalFolder:
    """Installs whose profile lives under `AdditionalFolders/<name>` while the
    binaries live under `RootDirectory` (issue #1: CODESYS SP19 Patch 7).

    CODESYS cannot resolve a profile outside its install root without
    `--additionalfolder`. It exits, the watcher never comes up, and the MCP
    client shows zero tools with no error to explain it.
    """

    def _split_layout(self, tmp_path: Path) -> dict:
        """An APInstaller entry whose InstallationPath is NOT where the exe is."""
        root = tmp_path / "CODESYS 3.5.19.70" / "CODESYS"
        exe = root / "Common" / "CODESYS.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("fake")
        extra = root / "AdditionalFolders" / "Default"
        (extra / "Profiles").mkdir(parents=True)

        entry = _make_entry(sp=19, patch=7)
        entry["InstallationPath"] = str(extra)
        entry["RootDirectory"] = str(root)
        entry["ProfileFiles"] = [
            str(extra / "Profiles" / "CODESYS V3.5 SP19 Patch 7.profile.xml")
        ]
        return entry

    def test_falls_back_to_root_directory_for_the_exe(self, tmp_path: Path):
        import json as _json

        entry = self._split_layout(tmp_path)
        installs = _parse_installations(_json.dumps([entry]))
        # Before the fix this entry was skipped outright: the exe is not under
        # InstallationPath, so discovery reported "No CODESYS installations".
        assert len(installs) == 1
        assert installs[0].exe.exists()
        assert installs[0].sp == 19

    def test_additional_folder_is_the_installation_path(self, tmp_path: Path):
        import json as _json

        entry = self._split_layout(tmp_path)
        installs = _parse_installations(_json.dumps([entry]))
        assert installs[0].additional_folder == Path(entry["InstallationPath"])

    def test_ordinary_install_gets_no_additional_folder(self, tmp_path: Path):
        """The regression guard: a normal install must not grow a new flag.

        When InstallationPath already IS the install root, passing
        `--additionalfolder` would change the command line for every install
        that works today.
        """
        import json as _json

        install_root = tmp_path / "fake"
        (install_root / "CODESYS" / "Common").mkdir(parents=True)
        (install_root / "CODESYS" / "Common" / "CODESYS.exe").write_text("x")

        entry = _make_entry(install_root=str(install_root))
        installs = _parse_installations(_json.dumps([entry]))
        assert len(installs) == 1
        assert installs[0].additional_folder is None


class TestAdditionalFolderOnTheCommandLine:
    def _manager(self, tmp_path: Path, additional: Path | None) -> WatcherManager:
        install = CodesysInstall(
            key="CODESYS 3.5 SP19 (64 bit)",
            version="Patch 7",
            install_dir=tmp_path,
            exe=tmp_path / "Common" / "CODESYS.exe",
            profile=tmp_path / "Profiles" / "CODESYS V3.5 SP19 Patch 7.profile.xml",
            sp=19,
            patch=7,
            additional_folder=additional,
        )
        return WatcherManager(
            workdir=tmp_path,
            watcher_script=tmp_path / "watcher.py",
            install=install,
        )

    def test_flag_is_absent_when_not_needed(self, tmp_path: Path):
        cmd = self._manager(tmp_path, None)._build_command()
        assert "--additionalfolder" not in cmd

    def test_flag_is_present_when_needed(self, tmp_path: Path):
        extra = tmp_path / "AdditionalFolders" / "Default"
        cmd = self._manager(tmp_path, extra)._build_command()
        assert "--additionalfolder=" in cmd

    def test_only_the_value_is_quoted(self, tmp_path: Path):
        """Same contract as --profile: CODESYS parses the raw command line."""
        extra = tmp_path / "Program Files" / "AdditionalFolders" / "Default"
        cmd = self._manager(tmp_path, extra)._build_command()
        assert '--additionalfolder="' in cmd
        assert '"--additionalfolder=' not in cmd


class TestExplicitAdditionalFolder:
    """CODESYS_EXE / CODESYS_PROFILE bypass discovery entirely.

    That is the configuration issue #1 ended up using, so the fix has to reach
    this path too — otherwise setting the env vars still yields zero tools.
    """

    def _pair(self, tmp_path: Path, profile_under_additional: bool):
        root = tmp_path / "CODESYS"
        exe = root / "Common" / "CODESYS.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("fake")
        if profile_under_additional:
            holder = root / "AdditionalFolders" / "Default"
        else:
            holder = root
        profile = holder / "Profiles" / "CODESYS V3.5 SP19 Patch 7.profile.xml"
        profile.parent.mkdir(parents=True)
        profile.write_text("<xml/>")
        return exe, profile, holder

    def test_derives_the_folder_from_the_profile_layout(self, tmp_path: Path):
        exe, profile, holder = self._pair(tmp_path, profile_under_additional=True)
        install = pick_install(explicit_exe=exe, explicit_profile=profile)
        assert install.additional_folder == holder

    def test_no_folder_for_a_profile_in_the_install_root(self, tmp_path: Path):
        exe, profile, _ = self._pair(tmp_path, profile_under_additional=False)
        install = pick_install(explicit_exe=exe, explicit_profile=profile)
        assert install.additional_folder is None


class TestScriptEngineDetection:
    """A profile with no Script Engine accepts `--runscript` and ignores it.

    CODESYS starts, runs nothing and exits 0, so the only symptom is a watcher
    that never signals ready. The old message ("check that watcher.py path and
    --profile are correct") sent the user after two things that were already
    right.

    An earlier attempt at this read the profile XML for a "script" hint. That
    was wrong and these tests exist partly to stop it coming back: a profile
    lists only EXCLUDED and version-PINNED plugins, so absence means "use the
    default", not "absent". It reported missing for an SP19 P7 install whose
    Script Engine works. The check is now what is on disk.
    """

    GUID = "dc937c18-e9f0-434d-85b7-1b8f499e378a"

    def _install(self, root: Path, additional: Path | None = None) -> CodesysInstall:
        return CodesysInstall(
            key="CODESYS 3.5 SP22 (64 bit)",
            version="Patch 6",
            install_dir=root,
            exe=root / "Common" / "CODESYS.exe",
            profile=(additional or root) / "Profiles" / "CODESYS V3.5 SP22 Patch 6.profile.xml",
            sp=22,
            patch=6,
            additional_folder=additional,
        )

    def _plant(self, plugins: Path, version: str) -> None:
        (plugins / self.GUID / version).mkdir(parents=True)

    def test_finds_the_engine_in_a_normal_install(self, tmp_path: Path):
        self._plant(tmp_path / "PlugIns", "4.2.0.0")
        install = self._install(tmp_path)
        assert script_engine_versions(install) == ["4.2.0.0"]
        assert scripting_advice(install) is None

    def test_finds_the_engine_under_the_additional_folder(self, tmp_path: Path):
        """The split layout keeps plugins beside the profile, not at the root."""
        additional = tmp_path / "AdditionalFolders" / "Default"
        self._plant(additional / "PlugIns", "4.1.0.0")
        install = self._install(tmp_path, additional=additional)
        assert script_engine_versions(install) == ["4.1.0.0"]
        assert scripting_advice(install) is None

    def test_plugin_dir_without_the_engine_is_a_definite_no(self, tmp_path: Path):
        (tmp_path / "PlugIns" / "some-other-plugin" / "1.0.0.0").mkdir(parents=True)
        install = self._install(tmp_path)
        assert script_engine_versions(install) == []
        advice = scripting_advice(install)
        assert advice is not None
        assert "CODESYS Scripting" in advice
        assert "CODESYS V3.5 SP22 Patch 6" in advice

    def test_no_plugin_dir_at_all_is_unknown(self, tmp_path: Path):
        """Never diagnose from a check that could not run."""
        install = self._install(tmp_path)
        assert script_engine_versions(install) is None
        assert scripting_advice(install) is None

    def test_engine_in_either_root_is_enough(self, tmp_path: Path):
        additional = tmp_path / "AdditionalFolders" / "Default"
        (additional / "PlugIns").mkdir(parents=True)        # present, empty
        self._plant(tmp_path / "PlugIns", "4.2.0.0")        # engine at the root
        install = self._install(tmp_path, additional=additional)
        assert script_engine_versions(install) == ["4.2.0.0"]
        assert scripting_advice(install) is None

    def test_multiple_versions_are_all_reported(self, tmp_path: Path):
        self._plant(tmp_path / "PlugIns", "4.1.0.0")
        self._plant(tmp_path / "PlugIns", "4.2.0.0")
        assert script_engine_versions(self._install(tmp_path)) == ["4.1.0.0", "4.2.0.0"]

    def test_a_file_named_like_the_engine_is_not_a_plugin(self, tmp_path: Path):
        """Only directories count; iterdir would otherwise pick up stray files."""
        plugins = tmp_path / "PlugIns" / self.GUID
        plugins.mkdir(parents=True)
        (plugins / "readme.txt").write_text("x", encoding="utf-8")
        install = self._install(tmp_path)
        assert script_engine_versions(install) == []
        assert scripting_advice(install) is not None
