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
import json
import os
import time
import uuid
from pathlib import Path

from .schemas import Command, Result


class IpcError(RuntimeError):
    pass


class IpcTimeout(IpcError):
    pass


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
        self.commands_dir.mkdir(parents=True, exist_ok=True)
        self.results_dir.mkdir(parents=True, exist_ok=True)

    def new_id(self) -> str:
        return uuid.uuid4().hex

    async def call(
        self,
        op: str,
        args: dict | None = None,
        timeout_s: float = 120.0,
    ) -> Result:
        timeout_s = timeout_s * self.timeout_scale
        cmd = Command(
            id=self.new_id(),
            op=op,
            args=args or {},
            deadline_s=timeout_s,
        )
        self._sweep_abandoned()
        self._write_command(cmd)
        return await self._await_result(cmd.id, timeout_s)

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
            await asyncio.sleep(self.poll_interval_s)
