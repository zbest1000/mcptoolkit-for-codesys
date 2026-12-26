"""Four things that came out of testing against real CODESYS.

- a timed-out command is withdrawn from the queue instead of running later;
- what CODESYS prints to stderr reaches the error a tool call returns;
- the host asks the watcher to close CODESYS, not merely to stop looping;
- the server reports its own version, not the MCP SDK's.
"""
from __future__ import annotations

import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import __version__
from mcptoolkit_for_codesys import watcher_manager as wm
from mcptoolkit_for_codesys.ipc import IpcClient, IpcTimeout
from mcptoolkit_for_codesys.watcher_manager import CodesysInstall, WatcherProcess

REPO = Path(__file__).resolve().parent.parent


def _install(root: Path) -> CodesysInstall:
    return CodesysInstall(
        key="test", version="Patch 1", install_dir=root,
        exe=root / "Common" / "CODESYS.exe",
        profile=root / "Profiles" / "CODESYS V3.5 SP22 Patch 1.profile.xml",
        sp=22, patch=1,
    )


class _FakeProc:
    def __init__(self, returncode=None):
        self.returncode = returncode
        self.pid = os.getpid()

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9


def _manager(tmp_path: Path, startup_timeout_s: float = 0.3) -> wm.WatcherManager:
    workdir = tmp_path / "wd"
    workdir.mkdir(parents=True, exist_ok=True)
    return wm.WatcherManager(
        workdir=workdir, watcher_script=workdir / "watcher.py",
        install=_install(tmp_path / "cds"), startup_timeout_s=startup_timeout_s,
    )


class TestCancelOnTimeout:
    async def test_a_queued_command_is_withdrawn(self, tmp_path: Path):
        """Nobody picked it up, so it must not run after the caller gave up."""
        ipc = IpcClient(workdir=tmp_path)
        with pytest.raises(IpcTimeout) as failure:
            await ipc.call("project.open", {}, timeout_s=0.1)
        assert list(ipc.commands_dir.glob("*.json")) == []
        assert "withdrawn" in str(failure.value)
        assert "retry is safe" in str(failure.value)
        assert ipc._abandoned == set()

    async def test_a_command_already_taken_is_reported_as_still_running(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        ipc = IpcClient(workdir=tmp_path)
        real_write = ipc._write_command

        def write_then_take(cmd):
            real_write(cmd)
            (ipc.commands_dir / f"{cmd.id}.json").unlink()   # the watcher took it

        monkeypatch.setattr(ipc, "_write_command", write_then_take)
        with pytest.raises(IpcTimeout) as failure:
            await ipc.call("project.open", {}, timeout_s=0.1)
        assert "cannot be interrupted" in str(failure.value)
        assert "withdrawn" not in str(failure.value)
        assert len(ipc._abandoned) == 1

    async def test_the_late_result_of_an_abandoned_call_is_swept_up(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        ipc = IpcClient(workdir=tmp_path)
        real_write = ipc._write_command
        taken = []

        def write_then_take(cmd):
            real_write(cmd)
            (ipc.commands_dir / f"{cmd.id}.json").unlink()
            taken.append(cmd.id)

        monkeypatch.setattr(ipc, "_write_command", write_then_take)
        with pytest.raises(IpcTimeout):
            await ipc.call("project.open", {}, timeout_s=0.1)
        late = ipc.results_dir / f"{taken[0]}.json"
        late.write_text(json.dumps({"id": taken[0], "status": "ok"}))
        with pytest.raises(IpcTimeout):
            await ipc.call("ping", {}, timeout_s=0.1)
        assert not late.exists()
        assert taken[0] not in ipc._abandoned

    async def test_the_message_still_names_the_scale_knob(self, tmp_path: Path):
        ipc = IpcClient(workdir=tmp_path)
        with pytest.raises(IpcTimeout, match="--timeout-scale"):
            await ipc.call("ping", {}, timeout_s=0.05)


class TestStderrReachesTheError:
    def test_tail_is_flattened_to_one_line(self, tmp_path: Path):
        log = tmp_path / wm.STDERR_LOG_NAME
        log.write_bytes(b"first line\r\n\r\nno script engine implementation available.\r\n")
        assert wm.read_stderr_tail(log) == (
            "first line no script engine implementation available."
        )

    def test_missing_or_empty_log_is_an_empty_string(self, tmp_path: Path):
        assert wm.read_stderr_tail(tmp_path / "nope.log") == ""
        (tmp_path / "empty.log").write_bytes(b"")
        assert wm.read_stderr_tail(tmp_path / "empty.log") == ""

    def test_only_the_end_of_a_long_log_is_kept(self, tmp_path: Path):
        log = tmp_path / "long.log"
        log.write_bytes(b"x" * 5000 + b" THE END")
        tail = wm.read_stderr_tail(log, max_chars=20)
        assert len(tail) == 20 and tail.endswith("THE END")

    async def test_an_early_exit_quotes_what_codesys_said(self, tmp_path: Path):
        mgr = _manager(tmp_path)
        wp = WatcherProcess(install=mgr.install, workdir=mgr.workdir,
                            proc=_FakeProc(returncode=1), spawned_at=time.monotonic())
        wp.stderr_log.write_bytes(b"When running in --noUI mode, you must specify a profile.\r\n")
        with pytest.raises(RuntimeError) as failure:
            await mgr._await_ready(wp)
        assert "CODESYS said: When running in --noUI mode" in str(failure.value)

    async def test_nothing_is_added_when_codesys_said_nothing(self, tmp_path: Path):
        mgr = _manager(tmp_path)
        wp = WatcherProcess(install=mgr.install, workdir=mgr.workdir,
                            proc=_FakeProc(returncode=1), spawned_at=time.monotonic())
        with pytest.raises(RuntimeError) as failure:
            await mgr._await_ready(wp)
        assert "CODESYS said" not in str(failure.value)

    def test_the_hang_diagnosis_carries_it(self, tmp_path: Path):
        mgr = _manager(tmp_path)
        (mgr.workdir / wm.STDERR_LOG_NAME).write_bytes(b"something went wrong")
        assert mgr.diagnose_hang()["codesys_stderr"] == "something went wrong"

    def test_a_new_spawn_starts_with_a_clean_log(self, tmp_path: Path):
        mgr = _manager(tmp_path)
        stale = mgr.workdir / wm.STDERR_LOG_NAME
        stale.write_bytes(b"from the previous run")
        scripts = tmp_path / "src"
        scripts.mkdir()
        (scripts / "watcher.py").write_text("")
        mgr.watcher_script = scripts / "watcher.py"
        mgr._prepare_workdir()
        assert not stale.exists()


class TestQuitSentinel:
    async def test_the_host_asks_the_watcher_to_close_codesys(self, tmp_path: Path):
        mgr = _manager(tmp_path)
        proc = _FakeProc()
        wp = WatcherProcess(install=mgr.install, workdir=mgr.workdir, proc=proc,
                            spawned_at=time.monotonic())
        mgr._process = wp
        await mgr.stop(hard_kill_after_s=0.3)
        assert wp.stop_sentinel.read_text() == "quit"

    def test_the_watcher_tells_quit_from_a_plain_stop(self, tmp_path: Path):
        """Read from the source: watcher.py runs main() on import."""
        source = (REPO / "scripts" / "watcher.py").read_text(encoding="utf-8")
        start = source.index("def _sentinel_asks_to_quit(")
        end = source.index("def _list_pending(")
        scope: dict = {}
        exec(source[start:end], scope)
        asks = scope["_sentinel_asks_to_quit"]
        sentinel = tmp_path / "STOP"
        sentinel.write_text("quit\n")
        assert asks(str(sentinel)) is True
        sentinel.write_text("stop")
        assert asks(str(sentinel)) is False
        assert asks(str(tmp_path / "missing")) is False


class TestServerVersion:
    def test_the_server_is_built_with_the_package_version(self):
        source = (REPO / "mcptoolkit_for_codesys" / "server.py").read_text(encoding="utf-8")
        assert 'Server("mcptoolkit-for-codesys", version=__version__)' in source
        assert __version__ and __version__ != "0.0.0+unknown"
