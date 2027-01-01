"""
File-based JSON IPC client (host side).

Why file IPC and not sockets:
- IronPython 2.7's networking story is fragile under the CODESYS UI thread.
- File IPC survives IDE freezes / dialogs that would block a socket reader.

Writes go through a *.tmp + rename so the watcher never reads a half-written
command. Reads tolerate the same on the way back.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import itertools
import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Awaitable, Callable

from .schemas import Command, Result

log = logging.getLogger(__name__)

# Set inside `IpcClient.together()`: the client whose commands this task
# may send while the others wait.
_TOGETHER: contextvars.ContextVar = contextvars.ContextVar("ipc_together", default=None)


# Set by the server around a tool that changes something (see last_gate).
_LAST_GATE: contextvars.ContextVar = contextvars.ContextVar("ipc_last_gate", default=None)


# Commands that change nothing. A tool may send some of them before the one
# that writes, so they do not use the gate up (see LastGate). An op that is
# not here counts as one that changes something.
READ_OPS: frozenset[str] = frozenset({
    "alarm.read", "bridge.mode", "build.messages", "hmi.pages_there", "imagepool.read",
    "library.diagnose", "library.list_project", "online.preview", "pou.get_text",
    "pou.interface", "pou.list_variables", "pou.read_diagram", "project.changes",
    "project.info", "project.list_open", "project.tree", "task.list", "trend.read",
    "visu.elements", "visu.info", "visu.page", "visu.settings",
})


class LastGate:
    """Asked just before the first command of a tool call that changes
    something is written, and before each command that only reads ahead of it.

    The server asks whether a pause is on when a tool call comes in. The
    call may then wait: for CODESYS to start, for commands of another call
    that belong together. A pause the person sets in that time is seen
    here, at the last moment the host has, and the command is not sent.
    Later commands of the same call are let through: a write that is held
    for comparison has to be finished or taken back.
    """

    def __init__(self, ask: Callable[[], str | None]):
        self.ask = ask
        self.asked = False
        # The refusal, as the JSON text of an error envelope, when there was one.
        self.refusal: str | None = None


@contextlib.contextmanager
def last_gate(ask: Callable[[], str | None]):
    """Commands sent inside this block pass `ask` first: it returns None,
    or the error envelope the tool call gets in place of being run."""
    gate = LastGate(ask)
    mark = _LAST_GATE.set(gate)
    try:
        yield gate
    finally:
        _LAST_GATE.reset(mark)


class IpcError(RuntimeError):
    pass


class IpcTimeout(IpcError):
    pass


class WatcherDied(IpcError):
    """CODESYS went away while a command was waiting for its answer."""


# How often a waiting call asks whether CODESYS is still there.
_LIVENESS_CHECK_S = 1.0


def purge_dead_commands(commands_dir: Path, is_alive: Callable[[int], bool]) -> list[str]:
    """Delete queued commands whose sender is gone. Returns their file names.

    A command is taken by the watcher whenever it gets to it. One left behind
    by a server that was killed has nobody waiting for the answer, so running
    it in a later CODESYS session would write to a PLC or delete an object
    that no one asked for any more. Commands of a server that is still
    running are left alone: two servers can share one workdir.
    """
    removed: list[str] = []
    try:
        entries = sorted(commands_dir.glob("*.json"))
    except OSError:
        return removed
    for path in entries:
        try:
            cmd = json.loads(path.read_text(encoding="utf-8"))
            sender = int(cmd.get("host_pid") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            sender = 0   # unreadable or from before senders were recorded
        if sender == os.getpid() or (sender and is_alive(sender)):
            continue
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            pass
    return removed


class IpcClient:
    """One client per workdir. Workdir layout:

        <workdir>/
            commands/   host writes here, watcher consumes
            results/    watcher writes here, host consumes
            inbox.lock  optional advisory marker for the watcher (unused for now)
    """

    def __init__(
        self,
        workdir: Path,
        poll_interval_s: float = 0.05,
        timeout_scale: float = 1.0,
    ):
        self.workdir = Path(workdir).resolve()
        # Who may reach a real controller. None: nobody (simulation only).
        self.plc_policy = None
        self.commands_dir = self.workdir / "commands"
        self.results_dir = self.workdir / "results"
        self.poll_interval_s = poll_interval_s
        # Multiplies EVERY per-op timeout. Each op carries a default tuned on
        # a developer workstation; CODESYS inside a VM, or driving a Keba
        # runtime, is routinely 2-3x slower, and `project.open` timing out at
        # its 120 s default is the first thing such a user hits (issue #4).
        # One knob beats re-tuning 82 call sites.
        self.timeout_scale = timeout_scale if timeout_scale > 0 else 1.0
        # Ids of calls this client gave up on while the watcher was already
        # running them. Their results arrive late with nobody waiting, so
        # they are swept up at the next call instead of piling up on disk.
        self._abandoned: set[str] = set()
        # Ids of calls still waiting for their answer.
        self._waiting: set[str] = set()
        self._sequence = itertools.count()
        # Held by `together()`. Made on first use: a lock belongs to the
        # event loop it is first awaited in.
        self._together_lock: asyncio.Lock | None = None
        # What a cancelled call left to do (see finish_later).
        self._left_over: Callable[[], Awaitable[None]] | None = None
        self._cleaning: set = set()
        # Set by the server: False once the CODESYS behind this workdir is
        # gone, so a waiting call can stop instead of sitting out its timeout.
        self.watcher_alive: Callable[[], bool] | None = None
        self.commands_dir.mkdir(parents=True, exist_ok=True)
        self.results_dir.mkdir(parents=True, exist_ok=True)

    def new_id(self) -> str:
        """A unique id that also sorts in the order the calls were made.

        The watcher runs queued commands in file-name order. A random id made
        that order random, so two calls queued behind a long op (a write and
        then a start, an edit and then a save) could run the wrong way round.
        """
        return "%020d-%06d-%s" % (
            time.time_ns(), next(self._sequence) % 1000000, uuid.uuid4().hex[:12],
        )

    @contextlib.asynccontextmanager
    async def together(self):
        """Commands sent inside this block reach the watcher with no other
        command of this client between them.

        The watcher runs commands in the order they were written. A write
        that is held for comparison and its finish are two commands; a
        save, a build or another write between them would meet a project
        that holds both the new program and the old one. Calls from other
        tasks wait until the block ends, and are sent then.
        """
        if _TOGETHER.get() is self:
            # Already inside such a block: its commands stay together.
            yield self
            return
        if self._together_lock is None:
            self._together_lock = asyncio.Lock()
        lock = self._together_lock
        await lock.acquire()
        mark = _TOGETHER.set(self)
        try:
            yield self
        finally:
            work, self._left_over = self._left_over, None
            if work is None:
                lock.release()
            else:
                # Made while this task still counts as inside the block, so
                # its commands pass, and the others wait until it is done.
                task = asyncio.ensure_future(self._clean_up(work, lock))
                self._cleaning.add(task)
                task.add_done_callback(self._cleaning.discard)
            _TOGETHER.reset(mark)

    async def _clean_up(self, work: Callable[[], Awaitable[None]], lock: asyncio.Lock) -> None:
        try:
            await work()
        except Exception:  # noqa: BLE001 -- nobody waits for this answer
            log.exception("cleaning up after a cancelled call failed")
        finally:
            lock.release()

    def finish_later(self, work: Callable[[], Awaitable[None]]) -> None:
        """For a call that is cancelled inside `together()`: run `work` in
        a task of its own when the block ends, before any command of
        another call."""
        self._left_over = work

    @property
    def busy(self) -> bool:
        """True while any call is waiting for CODESYS to answer."""
        return bool(self._waiting)

    async def call(
        self,
        op: str,
        args: dict | None = None,
        timeout_s: float = 120.0,
    ) -> Result:
        """Send one command and wait for its result.

        The access level for real controllers goes along with every command
        (see plc_access). A caller cannot set it: whatever `_plc` the
        arguments carry is dropped. Without a policy nothing is sent and the
        watcher stays at simulation only.
        """
        args = dict(args or {})
        args.pop("_plc", None)
        policy = self.plc_policy
        if policy is None:
            return await self._call_once(op, args, timeout_s)
        result = await self._call_once(op, dict(args, _plc=policy.stamp()), timeout_s)
        if policy.wants_operator(result):
            why_not = await policy.ask_operator(op, result)
            if why_not is None:
                return await self._call_once(op, dict(args, _plc=policy.stamp()), timeout_s)
            result.error = (result.error or "") + " " + why_not
        return result

    async def _call_once(self, op: str, args: dict, timeout_s: float) -> Result:
        lock = self._together_lock
        if lock is not None and lock.locked() and _TOGETHER.get() is not self:
            # Another task sends commands that belong together. Wait for it,
            # then go on without giving way again before the command is
            # written: nothing awaits between here and _write_command.
            async with lock:
                pass
        gate = _LAST_GATE.get()
        if gate is not None and not gate.asked and op != "pou.finish_diagram":
            gate.asked = op not in READ_OPS
            if gate.refusal is None:
                # A call that was refused once stays refused.
                gate.refusal = gate.ask()
            if gate.refusal is not None:
                try:
                    said = json.loads(gate.refusal)
                except ValueError:
                    said = {}
                return Result(id="not-sent", status="error",
                              error=str(said.get("error") or "The command was not sent."),
                              error_kind=str(said.get("error_kind") or "Refused"))
        timeout_s = timeout_s * self.timeout_scale
        cmd = Command(
            id=self.new_id(),
            op=op,
            args=args,
            deadline_s=timeout_s,
            host_pid=os.getpid(),
            created_ts=time.time(),
        )
        self._sweep_abandoned()
        self._write_command(cmd)
        self._waiting.add(cmd.id)
        try:
            return await self._await_result(cmd.id, timeout_s)
        except asyncio.CancelledError:
            # The client gave up on this call (notifications/cancelled, or it
            # disconnected). Left in the queue the command would still run
            # later, after the user had been told it was cancelled.
            self._cancel(cmd.id)
            raise
        finally:
            self._waiting.discard(cmd.id)

    def _cancel(self, cmd_id: str) -> bool:
        """Withdraw a command the watcher has not picked up yet.

        The watcher takes a command by deleting its file, so whoever deletes
        it first owns it. True means it was still queued and will never run.
        False means the watcher already has it: an op cannot be interrupted
        from here, so it runs to its end and its late result is discarded.
        """
        try:
            (self.commands_dir / f"{cmd_id}.json").unlink()
            return True
        except OSError:
            self._abandoned.add(cmd_id)
            return False

    def _sweep_abandoned(self) -> None:
        """Delete the results of calls that timed out while running."""
        for cmd_id in list(self._abandoned):
            try:
                (self.results_dir / f"{cmd_id}.json").unlink()
                self._abandoned.discard(cmd_id)
            except OSError:
                pass  # not written yet: try again at the next call

    def _write_command(self, cmd: Command) -> None:
        target = self.commands_dir / f"{cmd.id}.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(cmd.model_dump_json(), encoding="utf-8")
        os.replace(tmp, target)

    async def _await_result(self, cmd_id: str, timeout_s: float) -> Result:
        path = self.results_dir / f"{cmd_id}.json"
        deadline = time.monotonic() + timeout_s
        next_liveness_check = time.monotonic() + _LIVENESS_CHECK_S
        gone_since: float | None = None
        while True:
            if path.exists():
                try:
                    raw = path.read_text(encoding="utf-8")
                    result = Result.model_validate_json(raw)
                    path.unlink(missing_ok=True)
                    return result
                except (OSError, ValueError):
                    # Mid-write race; retry next tick.
                    pass
            if time.monotonic() >= deadline:
                # A command left in the queue would run whenever the watcher
                # got to it, after the caller had already been told it failed,
                # and a retry would then run the op twice.
                if self._cancel(cmd_id):
                    fate = (
                        "The command was still queued and has been withdrawn, "
                        "so it will not run: a retry is safe. "
                    )
                else:
                    fate = (
                        "CODESYS had already started on it and it cannot be "
                        "interrupted, so it may still complete: check the "
                        "state before retrying. "
                    )
                raise IpcTimeout(
                    f"No result for op after {timeout_s:.1f}s (id={cmd_id}). "
                    f"{fate}"
                    f"A slow machine (a VM, or a soft PLC) may just need "
                    f"longer: scale every timeout with --timeout-scale "
                    f"<factor> or MCPTOOLKIT_TIMEOUT_SCALE."
                )
            now = time.monotonic()
            if self.watcher_alive is not None and now >= next_liveness_check:
                next_liveness_check = now + _LIVENESS_CHECK_S
                if self.watcher_alive():
                    gone_since = None
                elif gone_since is None:
                    # One more round: a result written just before the exit
                    # must still be picked up.
                    gone_since = now
                else:
                    queued = self._cancel(cmd_id)
                    raise WatcherDied(
                        f"CODESYS exited while this call was waiting "
                        f"(id={cmd_id}). "
                        + (
                            "The command was still queued and has been "
                            "withdrawn, so it did not run. "
                            if queued else
                            "It had already started, so it may be partly "
                            "applied: check the state before retrying. "
                        )
                        + "Changes that were not saved are lost. The next "
                        "call starts CODESYS again."
                    )
            await asyncio.sleep(self.poll_interval_s)
