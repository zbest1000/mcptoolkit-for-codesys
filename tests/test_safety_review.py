"""Host-side fixes from the safety review: command queue, process adoption,
the dialog guard and which tools need CODESYS at all."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import watcher_manager as wm
from mcptoolkit_for_codesys.ipc import IpcClient, WatcherDied, purge_dead_commands
from mcptoolkit_for_codesys.tools import REGISTRY, annotations_for
from mcptoolkit_for_codesys.watcher_manager import CodesysInstall, WatcherProcess


def _install() -> CodesysInstall:
    return CodesysInstall(
        key="test", version="Patch 1",
        install_dir=Path("CODESYS"),
        exe=Path("CODESYS") / "Common" / "CODESYS.exe",
        profile=Path("CODESYS") / "Profiles" / "x.profile.xml",
        sp=22, patch=1,
    )


def _manager(workdir: Path) -> wm.WatcherManager:
    return wm.WatcherManager(
        workdir=workdir, watcher_script=workdir / "watcher.py", install=_install(),
    )


def _queued(ipc: IpcClient) -> list[str]:
    return sorted(p.name for p in ipc.commands_dir.glob("*.json"))


class TestCommandOrder:
    def test_ids_sort_in_the_order_the_calls_were_made(self, tmp_path: Path):
        # The watcher runs queued commands in file-name order. Random ids
        # made that order random: a write and a start queued behind a long
        # op could run the wrong way round.
        ipc = IpcClient(tmp_path)
        ids = [ipc.new_id() for _ in range(200)]
        assert ids == sorted(ids)
        assert len(set(ids)) == len(ids)

    def test_ids_are_safe_file_names(self, tmp_path: Path):
        allowed = set("abcdefghijklmnopqrstuvwxyz0123456789-")
        cmd_id = IpcClient(tmp_path).new_id()
        assert set(cmd_id) <= allowed and len(cmd_id) <= 128


class TestCancellation:
    async def test_a_call_the_client_cancels_is_withdrawn(self, tmp_path: Path):
        # Left in the queue it ran later, after the user was told it had
        # been cancelled.
        ipc = IpcClient(tmp_path, poll_interval_s=0.01)
        task = asyncio.ensure_future(ipc.call("pou.delete", {"target": "X"}, 30.0))
        await asyncio.sleep(0.05)
        assert len(_queued(ipc)) == 1 and ipc.busy
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert _queued(ipc) == []
        assert not ipc.busy

    async def test_a_cancelled_call_already_running_has_its_result_swept(self, tmp_path: Path):
        ipc = IpcClient(tmp_path, poll_interval_s=0.01)
        task = asyncio.ensure_future(ipc.call("build.build", {}, 30.0))
        await asyncio.sleep(0.05)
        name = _queued(ipc)[0]
        (ipc.commands_dir / name).unlink()          # the watcher took it
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        (ipc.results_dir / name).write_text(
            json.dumps({"id": name[:-5], "status": "ok"}), encoding="utf-8")
        ipc._sweep_abandoned()
        assert list(ipc.results_dir.glob("*.json")) == []


class TestCommandsOfADeadServer:
    def _write(self, folder: Path, name: str, payload) -> None:
        folder.mkdir(exist_ok=True)
        (folder / name).write_text(
            payload if isinstance(payload, str) else json.dumps(payload),
            encoding="utf-8")

    def test_only_commands_whose_sender_is_gone_are_dropped(self, tmp_path: Path):
        cmds = tmp_path / "commands"
        self._write(cmds, "a.json", {"op": "online.write", "host_pid": 111})
        self._write(cmds, "b.json", {"op": "ping", "host_pid": 222})
        self._write(cmds, "c.json", {"op": "ping", "host_pid": os.getpid()})
        self._write(cmds, "d.json", {"op": "ping"})          # no sender recorded
        self._write(cmds, "e.json", "{ not json")
        dropped = purge_dead_commands(cmds, lambda pid: pid == 222)
        assert sorted(dropped) == ["a.json", "d.json", "e.json"]
        assert sorted(p.name for p in cmds.glob("*.json")) == ["b.json", "c.json"]

    def test_a_command_records_who_sent_it_and_when(self, tmp_path: Path):
        ipc = IpcClient(tmp_path)
        from mcptoolkit_for_codesys.schemas import Command
        cmd = Command(id=ipc.new_id(), op="ping", host_pid=os.getpid(),
                      created_ts=time.time())
        ipc._write_command(cmd)
        stored = json.loads((ipc.commands_dir / _queued(ipc)[0]).read_text("utf-8"))
        assert stored["host_pid"] == os.getpid() and stored["created_ts"] > 0

    def test_starting_codesys_drops_them(self, tmp_path: Path, monkeypatch):
        mgr = _manager(tmp_path)
        monkeypatch.setattr(mgr, "_stage_scripts", lambda: None)
        self._write(tmp_path / "commands", "old.json",
                    {"op": "online.start", "host_pid": 2_000_000_000})
        mgr._prepare_workdir()
        assert list((tmp_path / "commands").glob("*.json")) == []


class TestCodesysGoneWhileWaiting:
    async def test_the_call_ends_at_once_instead_of_waiting_out_its_timeout(
            self, tmp_path: Path, monkeypatch):
        import mcptoolkit_for_codesys.ipc as ipc_mod
        monkeypatch.setattr(ipc_mod, "_LIVENESS_CHECK_S", 0.02)
        ipc = IpcClient(tmp_path, poll_interval_s=0.01)
        ipc.watcher_alive = lambda: False
        started = time.monotonic()
        with pytest.raises(WatcherDied) as err:
            await ipc.call("build.rebuild", {}, timeout_s=900.0)
        assert time.monotonic() - started < 5
        assert "withdrawn" in str(err.value)       # it was still queued
        assert _queued(ipc) == []

    async def test_a_result_written_just_before_the_exit_is_still_returned(
            self, tmp_path: Path, monkeypatch):
        import mcptoolkit_for_codesys.ipc as ipc_mod
        monkeypatch.setattr(ipc_mod, "_LIVENESS_CHECK_S", 0.02)
        ipc = IpcClient(tmp_path, poll_interval_s=0.01)
        ipc.watcher_alive = lambda: False
        task = asyncio.ensure_future(ipc.call("project.save", {}, 60.0))
        await asyncio.sleep(0.005)
        name = _queued(ipc)[0]
        (ipc.results_dir / name).write_text(
            json.dumps({"id": name[:-5], "status": "ok", "data": {"saved": True}}),
            encoding="utf-8")
        result = await task
        assert result.data == {"saved": True}


class TestStaleReadyMarker:
    def _marker(self, workdir: Path, pid: int) -> Path:
        ready = workdir / "watcher.ready"
        ready.write_text(json.dumps({"pid": pid, "ts": time.time()}))
        return ready

    def test_a_pid_that_is_another_program_is_not_the_watcher(self, tmp_path, monkeypatch):
        # After a reboot or a crash the marker stays, and Windows gives the
        # old PID to something else. That program used to be adopted, and
        # then killed for not sending a heartbeat.
        ready = self._marker(tmp_path, os.getpid())
        monkeypatch.setattr(wm, "_pid_image", lambda pid: "notepad.exe")
        monkeypatch.setattr(wm, "_pid_started_at", lambda pid: None)
        assert wm._could_be_watcher(os.getpid(), ready, "CODESYS.exe") is False
        assert _manager(tmp_path)._find_existing_watcher() is None

    def test_a_process_younger_than_the_marker_is_not_the_watcher(self, tmp_path, monkeypatch):
        ready = self._marker(tmp_path, os.getpid())
        monkeypatch.setattr(wm, "_pid_image", lambda pid: "codesys.exe")
        monkeypatch.setattr(wm, "_pid_started_at", lambda pid: time.time() + 3600)
        assert wm._could_be_watcher(os.getpid(), ready, "CODESYS.exe") is False

    def test_the_real_one_is_recognised(self, tmp_path, monkeypatch):
        ready = self._marker(tmp_path, os.getpid())
        monkeypatch.setattr(wm, "_pid_image", lambda pid: "codesys.exe")
        monkeypatch.setattr(wm, "_pid_started_at", lambda pid: time.time() - 3600)
        assert wm._could_be_watcher(os.getpid(), ready, "CODESYS.exe") is True

    def test_a_process_that_cannot_be_inspected_gets_the_benefit_of_the_doubt(
            self, tmp_path, monkeypatch):
        ready = self._marker(tmp_path, os.getpid())
        monkeypatch.setattr(wm, "_pid_image", lambda pid: None)
        monkeypatch.setattr(wm, "_pid_started_at", lambda pid: None)
        assert wm._could_be_watcher(os.getpid(), ready, "CODESYS.exe") is True

    def test_this_process_can_be_inspected(self):
        # The real lookups, on whatever platform the tests run on.
        image = wm._pid_image(os.getpid())
        assert image is None or "python" in image or "pytest" in image
        started = wm._pid_started_at(os.getpid())
        assert started is None or started <= time.time() + 1


class _Killed(Exception):
    pass


class TestACodesysSomeoneElseStarted:
    """An adopted CODESYS that stops answering is reported, never killed,
    unless a server launched it."""

    def _hung(self, workdir: Path, by_server: bool, monkeypatch) -> WatcherProcess:
        old = time.time() - (wm.HEARTBEAT_IDLE_STALE_S + 10)
        (workdir / "watcher.heartbeat").write_text(
            json.dumps({"pid": os.getpid(), "ts": old, "state": "idle"}))
        wp = WatcherProcess(install=_install(), workdir=workdir, pid=os.getpid(),
                            adopted=True, spawned_by_server=by_server)
        assert wp.liveness() == "hung"

        def kill(self):
            raise _Killed()
        monkeypatch.setattr(WatcherProcess, "kill", kill)
        return wp

    async def test_it_is_reported_and_left_running(self, tmp_path, monkeypatch):
        mgr = _manager(tmp_path)
        mgr._process = self._hung(tmp_path, by_server=False, monkeypatch=monkeypatch)
        with pytest.raises(wm.WatcherUnresponsive) as err:
            await mgr.ensure_started()
        assert "left running" in str(err.value)
        assert mgr._process is not None            # still attached

    async def test_one_a_server_launched_may_be_restarted(self, tmp_path, monkeypatch):
        mgr = _manager(tmp_path)
        mgr._process = self._hung(tmp_path, by_server=True, monkeypatch=monkeypatch)
        with pytest.raises(_Killed):
            await mgr.ensure_started()

    def test_the_owner_record_tells_them_apart(self, tmp_path, monkeypatch):
        monkeypatch.setattr(wm, "_pid_image", lambda pid: "codesys.exe")
        monkeypatch.setattr(wm, "_pid_started_at", lambda pid: None)
        (tmp_path / "watcher.ready").write_text(json.dumps({"pid": os.getpid()}))
        mgr = _manager(tmp_path)
        assert mgr._find_existing_watcher().may_be_killed is False
        (tmp_path / "watcher.owner").write_text(
            json.dumps({"host_pid": 1, "codesys_pid": os.getpid()}))
        assert mgr._find_existing_watcher().may_be_killed is True
        (tmp_path / "watcher.owner").write_text(
            json.dumps({"host_pid": 1, "codesys_pid": os.getpid() + 1}))
        assert mgr._find_existing_watcher().may_be_killed is False

    def test_one_this_server_spawned_is_its_own(self, tmp_path):
        assert WatcherProcess(install=_install(), workdir=tmp_path).may_be_killed

    async def test_detaching_leaves_it_running_unless_told_and_allowed(self, tmp_path):
        mgr = _manager(tmp_path)
        wp = WatcherProcess(install=_install(), workdir=tmp_path, pid=os.getpid(),
                            adopted=True, spawned_by_server=False)
        mgr._process = wp
        await mgr.stop(even_if_adopted=True)        # not ours: still only detach
        assert mgr._process is None
        assert not (tmp_path / "STOP").exists()


class TestStartingOncePerWorkdir:
    async def test_the_claim_is_taken_and_released(self, tmp_path):
        mgr = _manager(tmp_path)
        await mgr._claim_start()
        record = json.loads(mgr._start_marker.read_text("utf-8"))
        assert record["host_pid"] == os.getpid()
        mgr._release_start()
        assert not mgr._start_marker.exists()

    async def test_a_claim_left_by_a_dead_server_is_taken_over(self, tmp_path):
        mgr = _manager(tmp_path)
        mgr._start_marker.write_text(
            json.dumps({"host_pid": 2_000_000_000, "ts": time.time()}))
        await asyncio.wait_for(mgr._claim_start(), timeout=5)
        assert json.loads(mgr._start_marker.read_text("utf-8"))["host_pid"] == os.getpid()

    async def test_a_second_server_waits_for_the_first(self, tmp_path):
        # Two servers on the default workdir each used to start a CODESYS on
        # it during the long startup.
        mgr = _manager(tmp_path)
        mgr.startup_timeout_s = 0.3
        mgr.start_claim_grace_s = 0.0
        mgr._start_marker.write_text(
            json.dumps({"host_pid": os.getppid(), "ts": time.time()}))
        claim = asyncio.ensure_future(mgr._claim_start())
        await asyncio.sleep(0.1)
        assert not claim.done()                      # waiting, not spawning
        mgr._start_marker.unlink()                   # the first one finished
        await asyncio.wait_for(claim, timeout=5)

    async def test_another_servers_claim_is_not_released(self, tmp_path):
        mgr = _manager(tmp_path)
        mgr._start_marker.write_text(
            json.dumps({"host_pid": os.getppid(), "ts": time.time()}))
        mgr._release_start()
        assert mgr._start_marker.exists()


class TestStopClearsTheMarkers:
    async def test_no_marker_is_left_naming_a_pid(self, tmp_path):
        class Proc:
            pid = 4242
            returncode = None
            def __init__(self):
                self.polls = 0
            def poll(self):
                self.polls += 1
                return None if self.polls < 3 else 0
            def kill(self):
                pass

        mgr = _manager(tmp_path)
        for name in ("watcher.ready", "watcher.heartbeat", "watcher.owner"):
            (tmp_path / name).write_text("{}")
        mgr._process = WatcherProcess(install=_install(), workdir=tmp_path, proc=Proc())
        await mgr.stop(hard_kill_after_s=5)
        assert not any((tmp_path / n).exists()
                       for n in ("watcher.ready", "watcher.heartbeat", "watcher.owner"))


class TestDialogGuard:
    def test_it_only_acts_while_a_call_is_waiting(self, tmp_path):
        # With no call in flight, a message box in a visible CODESYS belongs
        # to the person using it. It used to be answered within two seconds.
        mgr = _manager(tmp_path)
        (tmp_path / "watcher.ready").write_text("{}")
        mgr._process = WatcherProcess(install=_install(), workdir=tmp_path,
                                      pid=os.getpid(), adopted=True)
        busy = {"now": False}
        mgr.command_in_flight = lambda: busy["now"]
        assert mgr._guard_should_act() is False
        busy["now"] = True
        assert mgr._guard_should_act() is True

    def test_it_acts_while_its_own_codesys_is_still_starting(self, tmp_path):
        mgr = _manager(tmp_path)
        mgr._process = WatcherProcess(install=_install(), workdir=tmp_path)
        mgr.command_in_flight = lambda: False
        assert mgr._guard_should_act() is True        # no ready marker yet

    def test_a_broken_probe_means_do_not_click(self, tmp_path):
        mgr = _manager(tmp_path)
        (tmp_path / "watcher.ready").write_text("{}")
        mgr._process = WatcherProcess(install=_install(), workdir=tmp_path, pid=1, adopted=True)
        mgr.command_in_flight = lambda: 1 / 0
        assert mgr._guard_should_act() is False

    @pytest.mark.parametrize("text", [
        "Do you want to download the application to the PLC?",
        "The application is running. Do you want to perform an online change?",
        "Login with download?",
        "Force values on the controller?",
        "Create boot application now?",
    ])
    def test_prompts_that_act_on_a_controller_are_never_confirmed(self, text):
        assert wm._looks_destructive(text) is True

    def test_the_prompts_it_exists_for_are_still_confirmed(self):
        assert wm._looks_destructive(
            "The project uses an older storage format. Update it?") is False
        assert wm._looks_destructive("Download missing libraries?") is False

    def test_a_dialog_it_cannot_read_is_left_alone(self, monkeypatch):
        clicked = []
        monkeypatch.setattr(wm.sys, "platform", "win32")
        monkeypatch.setattr(wm, "_dialog_details", lambda pid: [
            {"title": "CODESYS", "text": "", "buttons": [{"label": "Yes", "hwnd": 1}]},
            {"title": "Download", "text": "Proceed?",
             "buttons": [{"label": "Yes", "hwnd": 2}]},
        ])

        class _User32:
            def SendMessageW(self, hwnd, *rest):
                clicked.append(hwnd)

        class _Windll:
            user32 = _User32()

        import ctypes
        monkeypatch.setattr(ctypes, "windll", _Windll(), raising=False)
        acted = wm.dismiss_dialogs(1)
        assert clicked == []
        assert "could not be read" in acted[0]["reason"]
        assert "destructive" in acted[1]["reason"]     # the title counts too


class TestToolsThatDoNotNeedCodesys:
    @pytest.mark.parametrize("name", [
        "codesys.diagnose", "codesys.info", "codesys.project.diff",
        "codesys.library.find_on_disk", "codesys.system.list_installations",
        "codesys.system.install_package",
    ])
    def test_host_only_tools_do_not_start_it(self, name):
        # diagnose in particular: starting CODESYS first also restarted a
        # hung one, removing the dialog it was asked to report.
        assert REGISTRY.get(name).needs_watcher is False

    def test_everything_else_does(self):
        for name in ("codesys.ping", "codesys.health", "codesys.build.build"):
            assert REGISTRY.get(name).needs_watcher is True

    def test_listing_installs_works_without_a_resolved_install(self):
        assert REGISTRY.get("codesys.system.list_installations").needs_install is False
        assert REGISTRY.get("codesys.diagnose").needs_install is True


class TestRiskAnnotations:
    @pytest.mark.parametrize("name", [
        "codesys.online.login", "codesys.online.stop", "codesys.online.unforce_all",
        "codesys.project.mirror_export", "codesys.project.create_standard",
        "codesys.project.close", "codesys.library.remove",
        "codesys.library.install_missing", "codesys.build.force_recompile",
    ])
    def test_tools_that_can_destroy_something_say_so(self, name):
        assert REGISTRY.get(name) is not None
        assert annotations_for(name).destructiveHint is True

    def test_login_no_longer_removes_other_applications_by_default(self):
        props = REGISTRY.get("codesys.online.login").input_schema["properties"]
        assert props["delete_foreign_apps"]["default"] is False
