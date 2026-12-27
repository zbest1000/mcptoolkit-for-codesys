"""Tests for watcher liveness detection, PID adoption, and hung recovery.

These are the reliability primitives that let the host tell a healthy watcher
from a dead or wedged one, and adopt a watcher left running by a previous host
process instead of spawning a duplicate CODESYS. Pure host-side — no CODESYS.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import watcher_manager as wm
from mcptoolkit_for_codesys.watcher_manager import (
    CodesysInstall,
    WatcherProcess,
    _pid_alive,
)


def _install() -> CodesysInstall:
    return CodesysInstall(
        key="test",
        version="Patch 1",
        install_dir=Path(r"C:\CODESYS"),
        exe=Path(r"C:\CODESYS\Common\CODESYS.exe"),
        profile=Path(r"C:\CODESYS\Profiles\x.profile.xml"),
        sp=22,
        patch=1,
    )


class TestPidAlive:
    def test_current_process_is_alive(self):
        assert _pid_alive(os.getpid()) is True

    def test_zero_and_negative_are_dead(self):
        assert _pid_alive(0) is False
        assert _pid_alive(-1) is False

    def test_almost_certainly_unused_pid_is_dead(self):
        # Very high PID that's overwhelmingly unlikely to be assigned.
        assert _pid_alive(2_000_000_000) is False


class TestLiveness:
    def _wp(self, workdir: Path, pid: int) -> WatcherProcess:
        return WatcherProcess(install=_install(), workdir=workdir, pid=pid, adopted=True)

    def test_dead_when_pid_gone(self, tmp_path: Path):
        wp = self._wp(tmp_path, 2_000_000_000)
        assert wp.liveness() == "dead"

    def test_healthy_when_alive_and_no_heartbeat(self, tmp_path: Path):
        # Startup window: process alive, heartbeat not written yet.
        wp = self._wp(tmp_path, os.getpid())
        assert wp.liveness() == "healthy"

    def test_healthy_when_idle_heartbeat_fresh(self, tmp_path: Path):
        wp = self._wp(tmp_path, os.getpid())
        wp.heartbeat_file.write_text(
            json.dumps({"pid": os.getpid(), "ts": time.time(), "state": "idle"})
        )
        assert wp.liveness() == "healthy"

    def test_hung_when_idle_heartbeat_stale(self, tmp_path: Path):
        wp = self._wp(tmp_path, os.getpid())
        old = time.time() - (wm.HEARTBEAT_IDLE_STALE_S + 10)
        wp.heartbeat_file.write_text(
            json.dumps({"pid": os.getpid(), "ts": old, "state": "idle"})
        )
        assert wp.liveness() == "hung"

    def test_healthy_when_busy_within_deadline(self, tmp_path: Path):
        wp = self._wp(tmp_path, os.getpid())
        # Busy on a 120s op that started 5s ago — well within deadline+grace.
        wp.heartbeat_file.write_text(json.dumps({
            "pid": os.getpid(),
            "ts": time.time(),
            "state": "busy",
            "op": "build.build",
            "deadline_s": 120.0,
            "op_started_ts": time.time() - 5,
        }))
        assert wp.liveness() == "healthy"

    def test_hung_when_busy_past_deadline_plus_grace(self, tmp_path: Path):
        wp = self._wp(tmp_path, os.getpid())
        started = time.time() - (10 + wm.HEARTBEAT_BUSY_GRACE_S + 5)
        wp.heartbeat_file.write_text(json.dumps({
            "pid": os.getpid(),
            "ts": started,
            "state": "busy",
            "op": "online.login",
            "deadline_s": 10.0,
            "op_started_ts": started,
        }))
        assert wp.liveness() == "hung"


class TestAdoption:
    @pytest.fixture(autouse=True)
    def _this_process_stands_in_for_codesys(self, monkeypatch):
        # The marker's PID is checked to really be CODESYS before it is
        # adopted (see test_safety_review.py). These tests use the test
        # process as the live watcher, so let it pass for one.
        monkeypatch.setattr(wm, "_pid_image", lambda pid: _install().exe.name.lower())
        monkeypatch.setattr(wm, "_pid_started_at", lambda pid: None)

    def _manager(self, workdir: Path) -> wm.WatcherManager:
        # watcher_script path doesn't need to exist for _try_adopt.
        return wm.WatcherManager(
            workdir=workdir,
            watcher_script=workdir / "watcher.py",
            install=_install(),
        )

    def test_none_without_ready_marker(self, tmp_path: Path):
        mgr = self._manager(tmp_path)
        assert mgr._find_existing_watcher() is None

    def test_none_when_pid_dead(self, tmp_path: Path):
        (tmp_path / "watcher.ready").write_text(
            json.dumps({"pid": 2_000_000_000, "ts": time.time(), "ops": ["ping"]})
        )
        mgr = self._manager(tmp_path)
        assert mgr._find_existing_watcher() is None

    def test_finds_live_healthy_watcher(self, tmp_path: Path):
        pid = os.getpid()
        (tmp_path / "watcher.ready").write_text(
            json.dumps({"pid": pid, "ts": time.time(), "ops": ["ping"]})
        )
        (tmp_path / "watcher.heartbeat").write_text(
            json.dumps({"pid": pid, "ts": time.time(), "state": "idle"})
        )
        mgr = self._manager(tmp_path)
        wp = mgr._find_existing_watcher()
        assert wp is not None
        assert wp.adopted is True
        assert wp.pid == pid
        assert wp.liveness() == "healthy"

    def test_finds_hung_watcher_so_start_can_kill_it(self, tmp_path: Path):
        # New semantics: _find_existing_watcher returns the live watcher even
        # when hung, so start() can KILL it rather than spawn a duplicate
        # alongside it (the two-watchers-on-one-workdir race).
        pid = os.getpid()
        old = time.time() - (wm.HEARTBEAT_IDLE_STALE_S + 10)
        (tmp_path / "watcher.ready").write_text(
            json.dumps({"pid": pid, "ts": old, "ops": ["ping"]})
        )
        (tmp_path / "watcher.heartbeat").write_text(
            json.dumps({"pid": pid, "ts": old, "state": "idle"})
        )
        mgr = self._manager(tmp_path)
        wp = mgr._find_existing_watcher()
        assert wp is not None
        assert wp.liveness() == "hung"


SCRIPT_ENGINE_GUID = "dc937c18-e9f0-434d-85b7-1b8f499e378a"


class _FakeProc:
    """Stands in for the Popen of a CODESYS this host spawned."""

    def __init__(self, returncode: int | None = None):
        self.returncode = returncode
        self.pid = os.getpid()

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        pass


def _install_at(root: Path, engine: bool) -> CodesysInstall:
    """An install on disk whose plugin directory has, or lacks, the engine."""
    plugins = root / "PlugIns"
    if engine:
        (plugins / SCRIPT_ENGINE_GUID / "4.2.0.0").mkdir(parents=True)
    else:
        (plugins / "some-other-plugin" / "1.0.0.0").mkdir(parents=True)
    return CodesysInstall(
        key="test",
        version="Patch 6",
        install_dir=root,
        exe=root / "Common" / "CODESYS.exe",
        profile=root / "Profiles" / "CODESYS V3.5 SP22 Patch 6.profile.xml",
        sp=22,
        patch=6,
    )


def _spawned(
    mgr: wm.WatcherManager, age_s: float = 0.0, returncode: int | None = None
) -> WatcherProcess:
    """Make `mgr` track a CODESYS it spawned `age_s` seconds ago."""
    wp = WatcherProcess(
        install=mgr.install,
        workdir=mgr.workdir,
        proc=_FakeProc(returncode),
        spawned_at=time.monotonic() - age_s,
    )
    mgr._process = wp
    return wp


class TestAwaitReady:
    """What the first tool call is told when the watcher does not come up."""

    def _manager(
        self, workdir: Path, install: CodesysInstall, startup_timeout_s: float = 0.3
    ) -> wm.WatcherManager:
        return wm.WatcherManager(
            workdir=workdir,
            watcher_script=workdir / "watcher.py",
            install=install,
            startup_timeout_s=startup_timeout_s,
        )

    async def test_returns_once_the_ready_marker_exists(self, tmp_path: Path):
        mgr = self._manager(tmp_path, _install())
        wp = _spawned(mgr)
        wp.ready_marker.write_text("{}")
        await mgr._await_ready(wp)

    async def test_early_exit_names_the_missing_script_engine(self, tmp_path: Path):
        """Headless without the engine: CODESYS exits 0 and runs nothing."""
        mgr = self._manager(tmp_path / "wd", _install_at(tmp_path / "cds", engine=False))
        wp = _spawned(mgr, returncode=0)
        with pytest.raises(RuntimeError) as failure:
            await mgr._await_ready(wp)
        assert "code=0" in str(failure.value)
        assert "CODESYS Scripting" in str(failure.value)

    async def test_early_exit_with_the_engine_present_keeps_the_generic_hint(
        self, tmp_path: Path
    ):
        mgr = self._manager(tmp_path / "wd", _install_at(tmp_path / "cds", engine=True))
        wp = _spawned(mgr, returncode=1)
        with pytest.raises(RuntimeError) as failure:
            await mgr._await_ready(wp)
        assert "code=1" in str(failure.value)
        assert "CODESYS Scripting" not in str(failure.value)
        assert "--profile" in str(failure.value)

    async def test_timeout_names_the_missing_script_engine(self, tmp_path: Path):
        """With the UI and no engine, CODESYS stays open: only the timeout fires."""
        mgr = self._manager(tmp_path / "wd", _install_at(tmp_path / "cds", engine=False))
        wp = _spawned(mgr)
        with pytest.raises(TimeoutError, match="CODESYS Scripting"):
            await mgr._await_ready(wp)

    async def test_timeout_with_the_engine_present_points_at_the_timeout(
        self, tmp_path: Path
    ):
        mgr = self._manager(tmp_path / "wd", _install_at(tmp_path / "cds", engine=True))
        wp = _spawned(mgr)
        with pytest.raises(TimeoutError) as failure:
            await mgr._await_ready(wp)
        assert "CODESYS Scripting" not in str(failure.value)
        assert "--startup-timeout" in str(failure.value)


class TestStartupProblem:
    """A CODESYS that is up, with no watcher, must not pass for a slow one.

    With the UI and no Script Engine, CODESYS does not exit. The process is
    alive, so later calls are let through, time out, and used to come back as
    "no result, a slow machine may need longer timeouts". The first call had
    named the real cause; every call after it pointed somewhere else.
    """

    def _manager(
        self, workdir: Path, install: CodesysInstall | None = None,
        startup_timeout_s: float = 90.0,
    ) -> wm.WatcherManager:
        workdir.mkdir(parents=True, exist_ok=True)
        return wm.WatcherManager(
            workdir=workdir,
            watcher_script=workdir / "watcher.py",
            install=install or _install(),
            startup_timeout_s=startup_timeout_s,
        )

    def test_none_before_anything_was_spawned(self, tmp_path: Path):
        assert self._manager(tmp_path).startup_problem() is None

    def test_none_once_the_watcher_signaled_ready(self, tmp_path: Path):
        mgr = self._manager(tmp_path)
        wp = _spawned(mgr, age_s=1000)
        wp.ready_marker.write_text("{}")
        assert mgr.startup_problem() is None

    def test_none_when_the_process_is_gone(self, tmp_path: Path):
        """A dead CODESYS is respawned by the next call, which reports for itself."""
        mgr = self._manager(tmp_path)
        _spawned(mgr, age_s=1000, returncode=0)
        assert mgr.startup_problem() is None

    def test_none_for_an_adopted_watcher(self, tmp_path: Path):
        mgr = self._manager(tmp_path)
        mgr._process = WatcherProcess(
            install=mgr.install, workdir=mgr.workdir, pid=os.getpid(), adopted=True
        )
        assert mgr.startup_problem() is None

    def test_still_starting_inside_the_startup_window(self, tmp_path: Path):
        """Not ready yet is not a failure while the timeout has not run out."""
        mgr = self._manager(
            tmp_path / "wd", _install_at(tmp_path / "cds", engine=False)
        )
        _spawned(mgr, age_s=5)
        problem = mgr.startup_problem()
        assert problem is not None
        assert "still starting" in problem
        assert "CODESYS Scripting" not in problem

    def test_names_the_missing_script_engine_after_the_window(self, tmp_path: Path):
        mgr = self._manager(
            tmp_path / "wd", _install_at(tmp_path / "cds", engine=False)
        )
        _spawned(mgr, age_s=1000)
        problem = mgr.startup_problem()
        assert problem is not None
        assert "CODESYS Scripting" in problem
        assert "CODESYS V3.5 SP22 Patch 6" in problem

    def test_points_at_the_startup_timeout_when_the_engine_is_there(
        self, tmp_path: Path
    ):
        mgr = self._manager(
            tmp_path / "wd", _install_at(tmp_path / "cds", engine=True)
        )
        _spawned(mgr, age_s=1000)
        problem = mgr.startup_problem()
        assert problem is not None
        assert "--startup-timeout" in problem
        assert "CODESYS Scripting" not in problem

    def test_hang_diagnosis_carries_it(self, tmp_path: Path):
        """`liveness` alone reads "healthy" here, which is the trap."""
        mgr = self._manager(
            tmp_path / "wd", _install_at(tmp_path / "cds", engine=False)
        )
        _spawned(mgr, age_s=1000)
        diag = mgr.diagnose_hang()
        assert diag["liveness"] == "healthy"
        assert "CODESYS Scripting" in diag["startup_problem"]

    def test_hang_diagnosis_omits_it_for_a_ready_watcher(self, tmp_path: Path):
        mgr = self._manager(tmp_path)
        wp = _spawned(mgr, age_s=1000)
        wp.ready_marker.write_text("{}")
        assert "startup_problem" not in mgr.diagnose_hang()


class TestDialogGuardJudgement:
    """Which dialogs the guard may confirm with nobody watching."""

    # Verbatim from CODESYS V3.5 SP19 Patch 7, raised while creating a project
    # from the Standard template with the IDE visible.
    STORAGE_FORMAT_PROMPT = (
        "Do you want to upgrade the storage format for this project?\r\n\r\n"
        "- If you click \"OK\", all changes in your project can be saved "
        "without any loss of data. However, you will not be able to open this "
        "project with 'CoDeSys V3.1 SP 3' any more.\r\n"
        "- If you click \"Cancel\", the operation which caused the storage "
        "format upgrade will be undone.\r\n\r\n"
        "In either case, the project file stored on disk will not be affected "
        "until you save the project the next time."
    )

    def test_the_storage_format_upgrade_is_confirmed(self):
        """The prompt the guard exists for.

        Its text contains "format", which is on the destructive list, so the
        guard skipped it and the op behind it blocked until it timed out.
        """
        assert wm._looks_destructive(self.STORAGE_FORMAT_PROMPT) is False

    def test_formatting_something_is_still_left_alone(self):
        assert wm._looks_destructive("Format the SD card now?") is True

    def test_a_storage_format_prompt_that_also_deletes_is_left_alone(self):
        """Only the one phrase is excused, not the dialog it appears in."""
        text = "Upgrade the storage format and delete the old project?"
        assert wm._looks_destructive(text) is True

    @pytest.mark.parametrize("text", [
        "Do you want to delete the selected objects?",
        "This will overwrite the existing file.",
        "Reset to factory defaults?",
        "All unsaved changes will be discarded.",
    ])
    def test_destructive_wording_is_left_alone(self, text: str):
        assert wm._looks_destructive(text) is True

    @pytest.mark.parametrize("text", [
        "Do you want to save the changes?",
        "Download missing libraries?",
        "",
    ])
    def test_ordinary_prompts_are_not_flagged(self, text: str):
        assert wm._looks_destructive(text) is False
