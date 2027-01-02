"""The workspace page: watch the CODESYS behind the MCP server, read the
project, and decide on what the assistant changed.

Run it beside the MCP server, on the same workdir, in a terminal window:

    mcptoolkit-for-codesys-dashboard --workdir <dir> [--port 8765]

It shows what the watch page has always shown (watcher liveness, heartbeat,
queue depth, a dialog that blocks CODESYS, the log tail) and, with the
token it prints, the project: the tree, the object the assistant changed
last, declaration and implementation with ST highlighting, ladder, FBD,
SFC and CFC drawn from the read form, the messages of the last build, the
review list with what each object was and is, Accept, Revert and Undo per
object, Accept all, and Pause and Resume.

What keeps it safe
------------------
  - It binds to 127.0.0.1 unless --host says otherwise.
  - Everything but the status needs a token. The token is made at start,
    kept in memory, printed once on the console for the person, and is in
    no file and in no tool result. The page keeps it in a variable of its
    script and in no storage of the browser, so a reload asks for the
    link again. The assistant has no way to it, so the actions here stay
    the person's. (The other project in this field hands its link, token
    included, to the model. This one must not.)
  - The Host header must name this page and the Origin must be this page,
    so another site that is open in the browser cannot read or act.
  - An action is a POST with the token in a header and a JSON body. There
    are no CORS headers, so a browser refuses to send that header for
    another site.
  - The routes are a fixed table, and the page reaches CODESYS through a
    fixed list of commands (PAGE_OPS). No route takes a tool name or a
    command name. No command of that list goes online, and none is sent
    with a level for real controllers, so the watcher treats them at
    simulation level whatever the server was started with.
  - Every text in the page is set as text, never as markup, and the
    content security policy forbids inline script.
  - At most `max_connections` requests at a time; the rest get 503.
  - Stopping waits for an action that is running, then closes.

The page does not slow the assistant down: it reads CODESYS when the
journal shows that something changed, when the person acts, and otherwise
every --refresh-s seconds, and only while a page is open and CODESYS is
idle. Its commands give way to a write that the server holds for
comparison (see `_yield` in scripts/watcher.py).

Stdlib only: no extra dependency, no build step, nothing from the network.

The ideas of following the assistant and of a review list with accept and
revert per object come from johannesPettersson80/codesys-mcp-toolkit (MIT
licence). No code is shared.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import difflib
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from . import diagram_svg, pause, plcopen, workspace_page
from .review import JOURNAL, STORE, Review, ReviewError, journal_read
from .watcher_manager import (
    HEARTBEAT_BUSY_GRACE_S,
    HEARTBEAT_IDLE_STALE_S,
    _pid_alive,
    describe_dialogs,
)

TOKEN_HEADER = "X-Workspace-Token"
# Accept all sends the id and hash of every row that was shown.
MAX_BODY = 512 * 1024
MAX_ITEMS = 4000
MAX_CONNECTIONS = 32
REQUEST_TIMEOUT_S = 15
LOOPBACK = ("127.0.0.1", "localhost", "::1")

# The commands the page may send to CODESYS. Reading the project and the
# last build messages, and putting reviewed text or a reviewed diagram
# back. Nothing here builds, goes online, downloads or touches a device.
PAGE_OPS = frozenset({
    "review.snapshot", "review.put_text", "pou.write_diagram", "pou.finish_diagram",
    "pou.interface", "project.tree", "build.messages",
})

NOT_RUNNING = ("CODESYS is not running behind this workdir, so the project cannot be read "
               "or changed from here. The MCP server starts it with the assistant's next "
               "tool call. Then use Read again.")


# --- status: what the watch page has always shown ----------------------------

def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _classify_liveness(pid: int | None, hb: dict | None) -> str:
    """Same rules as WatcherProcess.liveness, but from raw files (the dashboard
    has no WatcherProcess handle)."""
    if not pid or not _pid_alive(int(pid)):
        return "dead"
    if hb is None:
        return "healthy"  # startup window
    now = time.time()
    ts = float(hb.get("ts") or 0)
    if (hb.get("state") or "idle") == "busy":
        started = float(hb.get("op_started_ts") or ts)
        deadline = float(hb.get("deadline_s") or 120.0)
        return "hung" if (now - started) > (deadline + HEARTBEAT_BUSY_GRACE_S) else "healthy"
    if hb.get("state") == "stopped":
        return "hung"
    return "hung" if (now - ts) > HEARTBEAT_IDLE_STALE_S else "healthy"


def _tail_log(path: Path, n: int = 40) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines[-n:]:
        rec = None
        try:
            rec = json.loads(ln)
        except ValueError:
            rec = {"msg": ln, "level": "raw"}
        out.append(rec if isinstance(rec, dict) else {"msg": ln, "level": "raw"})
    return out


def build_status(workdir: Path) -> dict:
    """Gather every read-only signal about the watcher into one snapshot."""
    now = time.time()
    ready = _read_json(workdir / "watcher.ready")
    hb = _read_json(workdir / "watcher.heartbeat")
    pid = (ready or {}).get("pid")

    def _age(rec):
        ts = (rec or {}).get("ts")
        return round(now - ts, 1) if ts else None

    try:
        cmd_depth = len(list((workdir / "commands").glob("*.json")))
    except OSError:
        cmd_depth = -1
    try:
        res_depth = len(list((workdir / "results").glob("*.json")))
    except OSError:
        res_depth = -1

    liveness = _classify_liveness(pid, hb)
    dialogs = describe_dialogs(int(pid)) if pid and _pid_alive(int(pid)) else {
        "dialog_count": 0, "dialogs": [], "all_windows": [],
    }

    return {
        "now": now,
        "workdir": str(workdir),
        "liveness": liveness,
        "pid": pid,
        "pid_alive": bool(pid and _pid_alive(int(pid))),
        "ops_count": len((ready or {}).get("ops") or []),
        "ready_age_s": _age(ready),
        "heartbeat": hb,
        "heartbeat_age_s": _age(hb),
        "command_queue_depth": cmd_depth,
        "pending_results": res_depth,
        "dialogs": dialogs,
        "log_tail": _tail_log(workdir / "log" / "watcher.log"),
    }


# --- structured text, coloured -----------------------------------------------

_ST_KEYWORDS = frozenset("""
ABSTRACT ACTION AND AT BY CASE CONSTANT CONTINUE DO ELSE ELSIF END_ACTION END_CASE END_FOR
END_FUNCTION END_FUNCTION_BLOCK END_IF END_IMPLEMENTATION END_INTERFACE END_METHOD
END_NAMESPACE END_PROGRAM END_PROPERTY END_REPEAT END_STRUCT END_TYPE END_UNION END_VAR
END_WHILE EXIT EXTENDS FALSE FINAL FOR FUNCTION FUNCTION_BLOCK IF IMPLEMENTS INTERFACE
INTERNAL JMP METHOD MOD NAMESPACE NOT NULL OF OR OVERRIDE PERSISTENT PRIVATE PROGRAM PROPERTY
PROTECTED PUBLIC REPEAT RETAIN RETURN STRUCT SUPER THEN THIS TO TRUE TYPE UNION UNTIL VAR
VAR_ACCESS VAR_CONFIG VAR_EXTERNAL VAR_GLOBAL VAR_INPUT VAR_INST VAR_IN_OUT VAR_OUTPUT
VAR_STAT VAR_TEMP WHILE XOR AND_THEN OR_ELSE
""".split())
_ST_TYPES = frozenset("""
ANY ARRAY BIT BOOL BYTE DATE DATE_AND_TIME DINT DT DWORD INT LDATE LDATE_AND_TIME LDT LINT
LREAL LTIME LTOD LWORD POINTER REAL REFERENCE SINT STRING TIME TIME_OF_DAY TOD UDINT UINT
ULINT USINT WORD WSTRING XINT UXINT XWORD
""".split())
_ST_TOKEN = re.compile(
    r"(?P<c>//.*)"
    r"|(?P<o>\(\*)"
    r"|(?P<s>'(?:\$.|[^'$])*'?|\"(?:\$.|[^\"$])*\"?)"
    r"|(?P<p>\{[^}]*\}?)"
    r"|(?P<n>\b(?:\d+#[0-9A-Za-z_]+|[A-Za-z_]+#[-+\w.]+|\d[\d_]*(?:\.\d+)?(?:[eE][-+]?\d+)?)\b)"
    r"|(?P<w>[A-Za-z_]\w*)")


def st_lines(text: str | None) -> list[list[list[str]]] | None:
    """A text as lines of [class, text] pieces: k keyword, t type, c
    comment, s string, n number, p pragma, and "" for the rest. A comment
    in (* *) goes on over lines. None for no text."""
    if text is None:
        return None
    out, in_comment = [], False
    for line in text.replace("\r\n", "\n").split("\n"):
        pieces: list[list[str]] = []

        def add(cls: str, part: str) -> None:
            if not part:
                return
            if pieces and pieces[-1][0] == cls:
                pieces[-1][1] += part
            else:
                pieces.append([cls, part])

        i = 0
        while i < len(line):
            if in_comment:
                end = line.find("*)", i)
                if end < 0:
                    add("c", line[i:])
                    break
                add("c", line[i:end + 2])
                i, in_comment = end + 2, False
                continue
            m = _ST_TOKEN.match(line, i)
            if m is None:
                add("", line[i])
                i += 1
                continue
            kind, word = m.lastgroup, m.group(0)
            if kind == "o":
                add("c", "(*")
                i, in_comment = i + 2, True
                continue
            if kind == "w":
                upper = word.upper()
                kind = "k" if upper in _ST_KEYWORDS else "t" if upper in _ST_TYPES else ""
            add(kind or "", word)
            i = m.end()
        out.append(pieces)
    return out


def diff_ops(before: str, after: str, context: int = 3) -> tuple[list[list[Any]], list[int]]:
    """How to get from `before` to `after`, line by line: a list of
    ["=", a, b], ["-", a, None], ["+", None, b] with line indexes from 0,
    and ["~", n] for n lines that did not change and are left out. Also
    the indexes of the lines of `after` that are new. Empty when the two
    are the same."""
    a = before.replace("\r\n", "\n").split("\n")
    b = after.replace("\r\n", "\n").split("\n")
    if a == b:
        return [], []
    ops: list[list[Any]] = []
    added: list[int] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.extend(["=", i1 + k, j1 + k] for k in range(i2 - i1))
            continue
        ops.extend(["-", i, None] for i in range(i1, i2))
        ops.extend(["+", None, j] for j in range(j1, j2))
        added.extend(range(j1, j2))
    near = [False] * len(ops)
    for at, op in enumerate(ops):
        if op[0] != "=":
            for k in range(max(0, at - context), min(len(ops), at + context + 1)):
                near[k] = True
    out: list[list[Any]] = []
    for at, op in enumerate(ops):
        if near[at]:
            out.append(op)
        elif out and out[-1][0] == "~":
            out[-1][1] += 1
        else:
            out.append(["~", 1])
    return out, added


# --- the way to CODESYS ------------------------------------------------------

class NotRunning(Exception):
    """CODESYS is not there to answer."""


class Refusal(Exception):
    """A request that is not done. `status` is the HTTP status, `kind` a
    short word for the reason, and the message says why and what to do."""

    def __init__(self, status: int, kind: str, message: str, **extra: Any):
        super().__init__(message)
        self.status, self.kind, self.extra = status, kind, extra


class PageIpc:
    """The only way from the page to CODESYS: the commands in PAGE_OPS, and
    no others.

    It never carries a level for real controllers. The client under it
    must have no policy for them, so nothing is stamped on a command and
    the watcher keeps these commands at simulation level. Every command
    but the finish of the page's own held write gives way to a write that
    a server holds for comparison.
    """

    def __init__(self, ipc: Any, alive: Callable[[], bool]):
        if getattr(ipc, "plc_policy", None) is not None:
            raise ValueError("The page does not use a client that can reach real controllers.")
        self._ipc = ipc
        self.alive = alive
        self.workdir = Path(ipc.workdir)

    @property
    def plc_policy(self) -> None:
        return None

    @property
    def busy(self) -> bool:
        return bool(getattr(self._ipc, "busy", False))

    def together(self):
        together = getattr(self._ipc, "together", None)
        return together() if together is not None else contextlib.nullcontext()

    async def call(self, op: str, args: dict | None = None, timeout_s: float = 120.0) -> Any:
        if op not in PAGE_OPS:
            raise PermissionError("The page does not send the command %s." % op)
        if getattr(self._ipc, "plc_policy", None) is not None:
            raise PermissionError("The page does not use a client that can reach real controllers.")
        if not self.alive():
            raise NotRunning(NOT_RUNNING)
        args = dict(args or {})
        args.pop("_plc", None)
        if op != "pou.finish_diagram":
            args["_yield"] = True
        return await self._ipc.call(op, args, timeout_s=timeout_s)


# --- the workspace -----------------------------------------------------------

_REFUSED_AS = {"ReviewChanged": 409, "ReviewNotPossible": 422, "ValidationError": 400,
               "ReviewBusy": 503, "ReviewReadFailed": 502, "ReviewWriteFailed": 502,
               "ReviewStoreUnreadable": 500, "ReviewStoreUnwritable": 500}
_ROW_KEYS = ("id", "path", "name", "kind", "change", "parts", "hash", "baseline_hash", "when",
             "was", "can_revert", "cannot_revert_because", "language", "diagram_differences",
             "body_not_read", "replaced_object")


def _refusal_of(exc: Exception) -> Refusal:
    if isinstance(exc, Refusal):
        return exc
    if isinstance(exc, ReviewError):
        return Refusal(_REFUSED_AS.get(exc.kind, 500), exc.kind, str(exc))
    if isinstance(exc, NotRunning):
        return Refusal(503, "NotRunning", str(exc))
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return Refusal(504, "Timeout", "CODESYS did not answer in time. Look at the status "
                                       "above: it may be busy or wait at a window. Nothing "
                                       "more was done from here. Use Read again to see how "
                                       "the project stands.")
    return Refusal(502 if type(exc).__name__.startswith(("Ipc", "Watcher")) else 500,
                   type(exc).__name__, "%s. Use Read again to see how the project stands."
                   % (str(exc).strip().rstrip(".") or type(exc).__name__))


class Workspace:
    """What the page shows and does, apart from HTTP.

    `ipc` is a client for the workdir that has no policy for real
    controllers (an IpcClient made here, or the development host's stand-in
    for CODESYS). `actions=False` makes a page that only looks.
    """

    def __init__(self, workdir: Path | str, ipc: Any = None, *, actions: bool = True,
                 refresh_s: float = 30.0, alive: Callable[[], bool] | None = None,
                 token: str | None = None, with_token: bool = True,
                 timeout_scale: float = 1.0):
        self.workdir = Path(workdir).resolve()
        # In memory only. Not in a file, not in a log, not in an answer.
        self.token: str | None = (token or secrets.token_urlsafe(32)) if with_token else None
        self.actions = bool(actions) and self.token is not None
        self.refresh_s = max(2.0, float(refresh_s))
        if ipc is None:
            from .ipc import IpcClient
            # The same factor the server was given: on a slow machine the
            # page waits as long for CODESYS as the server does.
            ipc = IpcClient(self.workdir, timeout_scale=timeout_scale)
            ipc.watcher_alive = self._watcher_alive
        self._beat = getattr(ipc, "beat", None)
        self.ipc = PageIpc(ipc, alive or getattr(ipc, "alive", None) or self._watcher_alive)
        self.review = Review(self.ipc, self.workdir)
        self.rev = 0
        self._mirror: dict[str, Any] | None = None
        self._problem = ""
        self._signature = ""
        self._journal_seen: tuple | None = None
        self._last_try = 0.0
        self._page_seen = 0.0
        self._svg: dict[tuple, dict[str, Any]] = {}
        self._closing = False
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, name="workspace-loop", daemon=True)
        self._thread.start()
        self._ready.wait(10)

    # -- the loop that talks to CODESYS --
    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._refresh_lock = asyncio.Lock()
        self._action_lock = asyncio.Lock()
        self._ticker = self._loop.create_task(self._tick())
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            with contextlib.suppress(Exception):
                self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            self._loop.close()

    def _wait(self, coro: Any, timeout: float) -> Any:
        if self._closing:
            coro.close()
            raise Refusal(503, "Stopping", "The workspace is stopping. Nothing was done.")
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout)
        except Exception as exc:  # noqa: BLE001 -- every failure becomes a refusal with a reason
            if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
                future.cancel()
            raise _refusal_of(exc) from exc

    def _watcher_alive(self) -> bool:
        ready = _read_json(self.workdir / "watcher.ready") or {}
        pid = ready.get("pid")
        try:
            return bool(pid) and _pid_alive(int(pid))
        except (TypeError, ValueError):
            return False

    def _quiet(self) -> bool:
        """True when CODESYS is there and has nothing to do: a read now
        does not stand in the assistant's way."""
        if not self.ipc.alive():
            return False
        hb = _read_json(self.workdir / "watcher.heartbeat") or {}
        if (hb.get("state") or "idle") == "busy":
            return False
        try:
            return not any((self.workdir / "commands").glob("*.json"))
        except OSError:
            return True

    def _journal_mark(self) -> tuple | None:
        try:
            st = (self.workdir / STORE / JOURNAL).stat()
            return (st.st_size, st.st_mtime_ns)
        except OSError:
            return None

    async def _tick(self) -> None:
        while not self._closing:
            await asyncio.sleep(1.0)
            try:
                now = time.monotonic()
                if now - self._page_seen > 20 or now - self._last_try < 3:
                    continue        # nobody is looking, or it was just tried
                stale = self._mirror is None or self._journal_mark() != self._journal_seen \
                    or now - self._mirror["read"] > self.refresh_s
                if stale and (self._quiet() or not self.ipc.alive()):
                    await self._refresh()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 -- the next round tries again
                pass

    async def _refresh(self) -> bool:
        """Read the project, the tree and the last build messages. On a
        failure the last picture stays and `problem` says why."""
        async with self._refresh_lock:
            self._last_try = time.monotonic()
            mark = self._journal_mark()
            if not self.ipc.alive():
                self._problem = NOT_RUNNING
                return False
            try:
                look = await self.review.look()
            except Exception as exc:  # noqa: BLE001 -- said on the page; the old picture stays
                self._problem = str(_refusal_of(exc))
                return False
            mirror: dict[str, Any] = {"look": look, "read": time.monotonic(), "read_at": time.time(),
                                      "tree": None, "tree_problem": "", "build": None,
                                      "build_problem": ""}
            try:
                tree = await self.ipc.call("project.tree", {"max_depth": 16}, timeout_s=60.0)
                if tree.status == "ok":
                    mirror["tree"] = (tree.data or {}).get("tree") or []
                else:
                    mirror["tree_problem"] = _last_line(tree.error)
            except Exception as exc:  # noqa: BLE001
                mirror["tree_problem"] = str(_refusal_of(exc))
            try:
                build = await self.ipc.call("build.messages", {}, timeout_s=20.0)
                if build.status == "ok":
                    mirror["build"] = dict(build.data or {})
                else:
                    mirror["build_problem"] = _last_line(build.error)
            except Exception as exc:  # noqa: BLE001
                mirror["build_problem"] = str(_refusal_of(exc))
            try:
                mirror["reverted"] = self._open_reverts(
                    look.get("folders") or [look.get("folder")])
            except ReviewError as exc:
                mirror["reverted"], mirror["journal_problem"] = [], str(exc)
            self._index(mirror)
            signature = hashlib.sha256(json.dumps(
                [look, mirror["tree"], mirror["build"], mirror["reverted"], mirror["tree_problem"],
                 mirror["build_problem"]], sort_keys=True, default=str).encode("utf-8")).hexdigest()
            self._mirror, self._problem, self._journal_seen = mirror, "", mark
            if signature != self._signature:
                self._signature = signature
                self._svg = {}
                self.rev += 1
            return True

    def _open_reverts(self, folders: list[str | None]) -> list[dict[str, Any]]:
        """The reverts in this project that were not undone: those that
        finished, and those CODESYS gave no answer to. Such a revert may
        have been made, so its undo is offered; the undo reads the object
        first and writes only over what the revert put there. A revert
        that was refused changed nothing and is not listed."""
        entries = journal_read(self.workdir, None)
        ended = {e.get("of"): e for e in entries
                 if e.get("action") == "revert" and e.get("state") in ("done", "failed", "unknown")}
        undone = {e.get("of") for e in entries
                  if e.get("action") == "undo" and e.get("state") == "done"}
        out = []
        for e in entries:
            if e.get("action") != "revert" or e.get("state") != "started" \
                    or e.get("folder") not in folders or e.get("id") in undone:
                continue
            end = ended.get(e.get("id"))
            if end is not None and end.get("state") == "failed":
                continue
            row = {"journal_id": e.get("id"), "path": e.get("path"), "ts": e.get("ts")}
            if end is None or end.get("state") != "done" or not end.get("to_hash"):
                row["unsure"] = True
            out.append(row)
        return out[-20:][::-1]

    def _index(self, mirror: dict[str, Any]) -> None:
        """Build messages by object, and the number of lines each row adds
        and takes away."""
        objects = mirror["look"]["objects"]
        by_name: dict[str, list[dict[str, Any]]] = {}
        for o in objects:
            by_name.setdefault(o["name"].lower(), []).append(o)
        counts: dict[str, list[int]] = {}
        for message in (mirror["build"] or {}).get("messages") or []:
            if not isinstance(message, dict):
                continue
            named = by_name.get(str(message.get("source") or "").lower()) or []
            message["object_id"] = named[0]["id"] if len(named) == 1 else None
            if message["object_id"] and message.get("severity") in ("error", "warning"):
                pair = counts.setdefault(message["object_id"], [0, 0])
                pair[0 if message["severity"] == "error" else 1] += 1
        mirror["counts"] = counts
        for row in mirror["look"]["changes"]:
            before, after = row.get("before"), row.get("after")
            added = removed = 0
            for part in ("declaration", "implementation"):
                a = (before or {}).get(part)
                b = (after or {}).get(part)
                if a is None and b is None or a == b:
                    continue
                # A part that is on one side only: all its lines, and none
                # of a text that is not there.
                if a is None:
                    added += len(b.splitlines())
                    continue
                if b is None:
                    removed += len(a.splitlines())
                    continue
                ops, _new = diff_ops(a, b, context=0)
                added += sum(1 for op in ops if op[0] == "+")
                removed += sum(1 for op in ops if op[0] == "-")
            if added or removed:
                row["lines"] = {"added": added, "removed": removed}

    # -- what the page reads --
    def status(self) -> dict[str, Any]:
        if self._beat is not None:
            self._beat()
        out = build_status(self.workdir)
        # Whether there is a token at all, never the token: without one the
        # page says why it shows status only, in place of asking for one.
        out["token"] = self.token is not None
        return out

    def _need(self) -> dict[str, Any]:
        self._page_seen = time.monotonic()
        if self._mirror is None:
            raise Refusal(503, "NotReadYet",
                          self._problem or "The project has not been read yet. It is read "
                                           "when CODESYS is idle. Try again in a moment.")
        return self._mirror

    def _working_on(self) -> dict[str, Any] | None:
        """The object the assistant changed last, from the journal."""
        path = self.workdir / STORE / JOURNAL
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 256 * 1024))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return None
        if size > 256 * 1024:
            lines = lines[1:]       # the first one may be cut
        objects = (self._mirror or {}).get("look", {}).get("objects") or []
        last: dict[str, Any] | None = None
        looked = 0
        for line in reversed(lines):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("action") != "tool":
                continue
            about = entry.get("about") if isinstance(entry.get("about"), dict) else {}
            if last is None:
                last = {"key": entry.get("id"), "tool": entry.get("tool"), "ts": entry.get("ts"),
                        "result": entry.get("result"), "about": about, "id": None, "path": None}
            # A build or a save is about no object: the object is the one
            # of the last call that names one.
            found = _object_named(about, objects) if about else None
            if found is not None:
                last.update(id=found["id"], path=found["path"], key=entry.get("id"),
                            object_tool=entry.get("tool"))
                break
            looked += 1
            if looked >= 50:
                break
        return last

    def state(self) -> dict[str, Any]:
        self._page_seen = time.monotonic()
        mirror = self._mirror
        out: dict[str, Any] = {"rev": self.rev, "pause": pause.read(self.workdir).as_dict(),
                               "actions": self.actions, "project": None,
                               "working_on": self._working_on(),
                               "mirror": {"problem": self._problem, "age_s": None}}
        if mirror is not None:
            look, build = mirror["look"], mirror["build"] or {}
            out["project"] = {"path": look["project"], "name": Path(look["project"]).name}
            out["mirror"]["age_s"] = round(time.monotonic() - mirror["read"], 1)
            out["review_count"] = look["count"]
            out["problems"] = {"errors": build.get("errors", 0), "warnings": build.get("warnings", 0)}
        return out

    def tree(self) -> dict[str, Any]:
        mirror = self._need()
        look = mirror["look"]
        by_id = {o["id"]: o for o in look["objects"]}
        counts = mirror["counts"]

        def node(ident: str, name: str, path: str, children: list) -> dict[str, Any]:
            o = by_id.get(ident)
            pair = counts.get(ident, [0, 0])
            return {"id": ident, "name": name, "path": o["path"] if o else path,
                    "kind": o["kind"] if o else "", "has_text": o is not None,
                    "change": o["change"] if o else None, "errors": pair[0], "warnings": pair[1],
                    "children": children}

        def walk(items: list, above: str) -> list[dict[str, Any]]:
            out = []
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "")
                path = "%s/%s" % (above, name) if above else name
                out.append(node(str(item.get("guid") or "").lower() or "at:" + path, name, path,
                                walk(item.get("children") or [], path)))
            return out

        if mirror["tree"] is not None:
            nodes, problem = walk(mirror["tree"], ""), ""
            shown = set()

            def ids(items: list) -> None:
                for item in items:
                    shown.add(item["id"])
                    ids(item["children"])
            ids(nodes)
            missing = [o for o in look["objects"] if o["id"] not in shown]
            if missing:
                # Deeper than the tree was read: listed flat, so nothing is hidden.
                nodes.append({"id": "at:deeper", "name": "Deeper in the tree", "path": "",
                              "kind": "", "has_text": False, "change": None, "errors": 0,
                              "warnings": 0, "children": [node(o["id"], o["path"], o["path"], [])
                                                          for o in missing]})
        else:
            # The tree could not be read: the objects with text, by their paths.
            problem = ("The whole project tree could not be read (%s). These are the objects "
                       "with text or a diagram." % (mirror["tree_problem"] or "no reason given"))
            root: dict[str, Any] = {}
            for o in look["objects"]:
                at = root
                for name in o["path"].split("/"):
                    at = at.setdefault(name, {})
            at_path = {o["path"]: o["id"] for o in look["objects"]}

            def grow(level: dict, above: str) -> list[dict[str, Any]]:
                out = []
                for name, below in level.items():
                    path = "%s/%s" % (above, name) if above else name
                    out.append(node(at_path.get(path, "at:" + path), name, path, grow(below, path)))
                return out
            nodes = grow(root, "")
        removed = [{"id": r["id"], "path": r["path"]} for r in look["changes"]
                   if r["change"] == "removed"]
        return {"rev": self.rev, "nodes": nodes, "removed": removed, "problem": problem}

    def _contents(self, ident: str) -> tuple[dict[str, Any], dict | None, dict | None, dict | None]:
        """(what is known of the object, its row or None, before, now)."""
        mirror = self._need()
        look = mirror["look"]
        ident = str(ident or "").lower()
        row = next((r for r in look["changes"] if r["id"] == ident), None)
        obj = next((o for o in look["objects"] if o["id"] == ident), None)
        if row is None and obj is None:
            raise Refusal(404, "NotFound", "No object with this id is in the project as it was "
                                           "last read. Use Read again and choose it in the tree.")
        before = row.get("before") if row else None
        now = row.get("after") if row else None
        if obj is not None and now is None and look.get("no_baseline"):
            # No baseline to show it from: what was read.
            now = (look.get("contents") or {}).get(ident)
        elif obj is not None and now is None:
            # As accepted, or only renamed: what the baseline holds is what it holds.
            try:
                now = self.review.kept(look["project"], ident)
            except ReviewError as exc:
                raise _refusal_of(exc) from exc
        return (obj or {"id": ident, "path": row["path"], "name": row["name"],
                        "kind": row["kind"]}), row, before, now

    def _picture(self, ident: str, side: str, xml: str) -> dict[str, Any]:
        # The refresh loop puts a new dict in place of self._svg from its
        # own thread. One dict is used for the whole call, and the key
        # holds the content, so a drawing is only ever given out for the
        # XML it was made from.
        cache = self._svg
        key = (ident, side, hashlib.sha256(xml.encode("utf-8", "surrogatepass")).hexdigest())
        made = cache.get(key)
        if made is None:
            try:
                made = diagram_svg.render(xml)
            except plcopen.DiagramError as exc:
                made = {"error": "The diagram could not be read for drawing: %s Its "
                                 "export is kept and can still be put back." % exc}
            except Exception as exc:  # noqa: BLE001 -- a picture that failed is said, not hidden
                made = {"error": "Drawing the diagram failed (%s: %s)."
                                 % (type(exc).__name__, exc)}
            cache[key] = made
        return made

    def object(self, ident: str) -> dict[str, Any]:
        obj, row, before, now = self._contents(ident)
        mirror = self._need()
        out: dict[str, Any] = {"id": obj["id"], "path": obj["path"], "name": obj.get("name") or "",
                               "kind": obj.get("kind") or "", "change": None,
                               "hash": obj.get("hash"), "texts": [], "diagram": None}
        if row is not None:
            out.update({k: row[k] for k in _ROW_KEYS if k in row})
        for part in ("declaration", "implementation"):
            a = (before or {}).get(part)
            b = (now or {}).get(part)
            if a is None and b is None:
                continue
            text: dict[str, Any] = {"part": part, "now": st_lines(b), "before": st_lines(a),
                                    "diff": None, "added": []}
            if row is not None and a is not None and b is not None:
                if len(a) + len(b) > 2_000_000:
                    text["note"] = "Too long to compare line by line here."
                else:
                    text["diff"], text["added"] = diff_ops(a, b)
            out["texts"].append(text)
        pictures = {}
        for side, content in (("now", now), ("before", before)):
            if content is not None and content.get("xml") is not None:
                made = self._picture(obj["id"], side, content["xml"])
                pictures[side] = {k: v for k, v in made.items() if k != "svg"}
        if pictures:
            out["diagram"] = {"now": pictures.get("now"), "before": pictures.get("before")}
        out["problems"] = [m for m in (mirror["build"] or {}).get("messages") or []
                           if isinstance(m, dict) and m.get("object_id") == obj["id"]
                           and m.get("severity") in ("error", "warning")]
        return out

    def diagram(self, ident: str, side: str) -> str:
        if side not in ("now", "before"):
            raise Refusal(400, "ValidationError", "side is 'now' or 'before'.")
        obj, _row, before, now = self._contents(ident)
        content = now if side == "now" else before
        if content is None or content.get("xml") is None:
            raise Refusal(404, "NoDiagram", "This object has no diagram %s."
                          % ("now" if side == "now" else "at the baseline"))
        made = self._picture(obj["id"], side, content["xml"])
        if "svg" not in made:
            raise Refusal(422, "NotDrawn", made["error"])
        return made["svg"]

    def review_list(self) -> dict[str, Any]:
        mirror = self._need()
        look = mirror["look"]
        rows = []
        for row in look["changes"]:
            public = {k: row[k] for k in _ROW_KEYS if k in row}
            if "lines" in row:
                public["lines"] = row["lines"]
            rows.append(public)
        return {"rev": self.rev, "project": look["project"], "baseline_from": look["baseline_from"],
                "no_baseline": bool(look.get("no_baseline")),
                "note": " ".join(x for x in (look.get("note"), mirror.get("journal_problem")) if x),
                "count": look["count"], "changes": rows, "reverted": mirror["reverted"]}

    def problems(self) -> dict[str, Any]:
        mirror = self._need()
        if mirror["build"] is None:
            return {"rev": self.rev, "errors": 0, "warnings": 0, "messages": [], "note": "",
                    "problem": "The messages of the last build could not be read (%s)."
                               % (mirror["build_problem"] or "no reason given")}
        build = mirror["build"]
        note = ""
        if build.get("diagnostics") == "unavailable":
            note = "CODESYS did not hand out its message list, so this says nothing about the build."
        elif build.get("severity_confirmed") is False:
            note = "The messages came as plain text, so the counts may be too low."
        return {"rev": self.rev, "errors": build.get("errors", 0),
                "warnings": build.get("warnings", 0), "note": note, "problem": "",
                "messages": [m for m in build.get("messages") or [] if isinstance(m, dict)]}

    def journal(self) -> dict[str, Any]:
        self._page_seen = time.monotonic()
        try:
            return {"entries": journal_read(self.workdir, 100)}
        except ReviewError as exc:
            return {"entries": [], "problem": str(exc)}

    # -- what the page does --
    def refresh_now(self, timeout: float = 600.0) -> bool:
        return bool(self._wait(self._refresh(), timeout))

    def act(self, name: str, body: dict[str, Any]) -> dict[str, Any]:
        """One action of the person. Returns {ok, message, ...}; raises
        Refusal with the reason when it is not done."""
        if name == "refresh":
            # A read: it changes nothing, and the page does the same read
            # by itself every --refresh-s seconds. A page that only looks
            # may ask for it.
            _fields(body, {})
            return self._wait(self._act(name, body), 900.0)
        if not self.actions:
            raise Refusal(403, "LookOnly", "This workspace was started to look only, so it "
                                           "does nothing. Start it without --look-only, in a "
                                           "terminal window, to act from the page.")
        if name == "pause":
            _fields(body, {"on": bool}, {"note": str})
            note = body.get("note") or ""
            if len(note) > pause.MAX_NOTE:
                raise Refusal(400, "ValidationError", "The note is longer than %d characters."
                              % pause.MAX_NOTE)
            try:
                state = pause.set_pause(self.workdir, body["on"], note, by="page")
            except OSError as exc:
                raise Refusal(500, "PauseNotWritten", "The pause state could not be written "
                                                      "(%s). Nothing was changed." % exc) from exc
            return {"ok": True, "paused": state.held,
                    "message": "Paused. Tools that change anything are refused; reading tools "
                               "work. A command that is running in CODESYS now still "
                               "finishes, and one that was already sent to CODESYS may "
                               "still run."
                    if state.held else "Pause ended. The assistant can change things again."}
        if name == "accept":
            _fields(body, {"id": str, "hash": (str, type(None))})
        elif name == "revert":
            _fields(body, {"id": str, "hash": str})
        elif name == "accept-all":
            # What was shown, row by row. A number alone would accept
            # whatever the rows hold by now.
            _fields(body, {"items": list})
            if len(body["items"]) > MAX_ITEMS:
                raise Refusal(400, "ValidationError", "More than %d rows cannot be accepted "
                                                      "in one step. Nothing was accepted."
                              % MAX_ITEMS)
            for item in body["items"]:
                if not isinstance(item, dict):
                    raise Refusal(400, "ValidationError", "Each of 'items' is {id, hash}.")
                _fields(item, {"id": str, "hash": (str, type(None))})
        elif name == "undo":
            _fields(body, {"journal_id": str})
        elif name == "baseline":
            _fields(body, {})
        else:
            raise Refusal(404, "NotFound", "There is no such action.")
        return self._wait(self._act(name, body), 900.0)

    async def _act(self, name: str, body: dict[str, Any]) -> dict[str, Any]:
        async with self._action_lock:
            if name == "refresh":
                if not await self._refresh():
                    raise Refusal(503, "NotRead", self._problem)
                return {"ok": True, "message": "Read again.", "rev": self.rev}
            if name == "accept":
                done = await self.review.accept([{"id": body["id"], "hash": body["hash"]}], by="page")
                message = "Accepted %s. It is the baseline now. %d left to review." % (
                    ", ".join(d["path"] for d in done["accepted"]), done["left_to_review"])
            elif name == "accept-all":
                done = await self.review.accept_all(body["items"], by="page")
                message = "Accepted %d changes. What was shown is the baseline now." \
                    % len(done["accepted"])
            elif name == "baseline":
                # Only where none is stored. Where one is, changes are
                # accepted row by row or with Accept all, which are tied to
                # what was shown.
                look = (self._mirror or {}).get("look") or {}
                if not look.get("no_baseline"):
                    raise Refusal(409, "ReviewChanged",
                                  "A baseline is stored for this project, so none was "
                                  "started. Nothing was changed. Use Read again.")
                done = await self.review.start_baseline(by="page")
                message = "A baseline was started: the project as it is now, %d objects. " \
                          "Changes from here on are listed." % done["objects"]
            elif name == "revert":
                try:
                    done = await self.review.revert(body["id"], body["hash"], by="page")
                except BaseException:
                    await self._read_after_no_answer()
                    raise
                message = "Reverted %s to the baseline. What it replaced is kept: Undo is in " \
                          "the review list." % done["reverted"]
            else:
                try:
                    done = await self.review.undo(body["journal_id"], by="page")
                except BaseException:
                    await self._read_after_no_answer()
                    raise
                message = "The revert of %s was undone." % done["undone"]
            if done.get("verified") is False:
                message += " Reading it again did not show what was written: look at the object."
            for warning in done.get("warnings") or []:
                message += " " + str(warning)
            out = {"ok": True, "message": message, "result": done}
            if not await self._refresh():
                out["message"] += " The project could not be read again after it (%s)." % self._problem
            out["rev"] = self.rev
            return out

    async def _read_after_no_answer(self) -> None:
        """A revert or an undo failed. It may have written all the same, so
        the project is read again and the page does not show the picture
        from before. The failure itself is what the person is told."""
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._refresh(), 120.0)

    def close(self, wait_s: float = 120.0) -> None:
        """Let a running action finish, then stop. Nothing new is taken."""
        if self._closing:
            return
        self._closing = True

        async def drain() -> None:
            self._ticker.cancel()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._action_lock.acquire(), wait_s)

        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(drain(), self._loop).result(wait_s + 5)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(10)


def _last_line(error: str | None) -> str:
    lines = [ln.strip() for ln in (error or "").splitlines() if ln.strip()]
    return lines[-1] if lines else "CODESYS gave no reason."


def _fields(body: dict[str, Any], needed: dict[str, Any], optional: dict[str, Any] | None = None) -> None:
    """The body has exactly these fields, of these types."""
    optional = optional or {}
    for key in body:
        if key not in needed and key not in optional:
            raise Refusal(400, "ValidationError", "The field %r is not known here." % key)
    for key, kind in list(needed.items()) + [(k, v) for k, v in optional.items() if k in body]:
        value = body.get(key, _fields)
        wrong = value is _fields or not isinstance(value, kind) or (
            isinstance(value, bool) and kind is not bool)
        if not wrong and isinstance(value, str) and len(value) > 4000:
            wrong = True
        if not wrong and kind is int and not 0 <= value <= 100000:
            wrong = True
        if wrong:
            raise Refusal(400, "ValidationError", "The field %r is missing or not what it "
                                                  "should be." % key)


def _object_named(about: dict[str, Any], objects: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The object a journal line is about, when exactly one fits."""
    parent = str(about.get("parent") or "").replace("\\", "/").strip("/").lower()
    for key in ("target", "path", "name", "new_name"):
        value = about.get(key)
        if not isinstance(value, str) or not value:
            continue
        value = value.replace("\\", "/").strip("/").lower()
        exact = [o for o in objects if o["path"].lower() == value]
        if exact:
            return exact[0]
        tail = [o for o in objects if o["path"].lower().endswith("/" + value)]
        if len(tail) == 1:
            return tail[0]
        named = [o for o in objects if o["name"].lower() == value.rsplit("/", 1)[-1]]
        if parent and len(named) > 1:
            named = [o for o in named
                     if o["parent"].lower() == parent or o["parent"].lower().endswith("/" + parent)]
        if len(named) == 1:
            return named[0]
    return None


# --- HTTP --------------------------------------------------------------------

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Route:
    def __init__(self, method: str, token: bool, run: Callable[..., Any]):
        self.method, self.token, self.run = method, token, run


def _static(content: str, ctype: str) -> Callable[..., Any]:
    body = content.encode("utf-8")
    return lambda ws, query, sent: (ctype, body)


def _query_id(query: dict[str, list[str]]) -> str:
    values = query.get("id") or []
    if len(values) != 1 or not values[0] or len(values[0]) > 200:
        raise Refusal(400, "ValidationError", "Give one id, as the tree and the review list have it.")
    return values[0]


# Every address the page answers at. There is no other, and none of them
# takes the name of a tool, of a command or of a file.
ROUTES: dict[str, Route] = {
    "/": Route("GET", False, _static(workspace_page.HTML, "text/html; charset=utf-8")),
    "/index.html": Route("GET", False, _static(workspace_page.HTML, "text/html; charset=utf-8")),
    "/app.js": Route("GET", False, _static(workspace_page.JS, "text/javascript; charset=utf-8")),
    "/favicon.ico": Route("GET", False, lambda ws, query, sent: ("image/x-icon", b"")),
    "/app.css": Route("GET", False, _static(workspace_page.CSS, "text/css; charset=utf-8")),
    "/api/status": Route("GET", False, lambda ws, query, sent: ws.status()),
    "/api/state": Route("GET", True, lambda ws, query, sent: ws.state()),
    "/api/tree": Route("GET", True, lambda ws, query, sent: ws.tree()),
    "/api/object": Route("GET", True, lambda ws, query, sent: ws.object(_query_id(query))),
    "/api/diagram.svg": Route("GET", True, lambda ws, query, sent: (
        "image/svg+xml; charset=utf-8",
        ws.diagram(_query_id(query), (query.get("side") or ["now"])[0]).encode("utf-8"))),
    "/api/review": Route("GET", True, lambda ws, query, sent: ws.review_list()),
    "/api/problems": Route("GET", True, lambda ws, query, sent: ws.problems()),
    "/api/journal": Route("GET", True, lambda ws, query, sent: ws.journal()),
    "/api/pause": Route("POST", True, lambda ws, query, sent: ws.act("pause", sent)),
    "/api/review/accept": Route("POST", True, lambda ws, query, sent: ws.act("accept", sent)),
    "/api/review/accept-all": Route("POST", True, lambda ws, query, sent: ws.act("accept-all", sent)),
    "/api/review/revert": Route("POST", True, lambda ws, query, sent: ws.act("revert", sent)),
    "/api/review/undo": Route("POST", True, lambda ws, query, sent: ws.act("undo", sent)),
    "/api/review/baseline": Route("POST", True, lambda ws, query, sent: ws.act("baseline", sent)),
    "/api/refresh": Route("POST", True, lambda ws, query, sent: ws.act("refresh", sent)),
}


DRAIN_LIMIT = 1024 * 1024


class _Handler(BaseHTTPRequestHandler):
    server_version = "mcptoolkit-workspace"
    sys_version = ""
    timeout = REQUEST_TIMEOUT_S     # a connection that sends nothing is closed

    def log_message(self, *_a):  # silence per-request logging
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Connection", "close")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, data: Any, extra: dict[str, str] | None = None) -> None:
        self._send(code, json.dumps(data, default=str).encode("utf-8"),
                   "application/json; charset=utf-8", extra)

    def _refuse(self, code: int, kind: str, message: str, extra: dict[str, str] | None = None,
                **more: Any) -> None:
        self._json(code, dict(more, ok=False, error_kind=kind, message=message), extra)

    def _route(self) -> None:
        server: WorkspaceServer = self.server  # type: ignore[assignment]
        ws = server.workspace
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in server.hosts:
            # A name that points here by a trick (DNS rebinding) is not this page.
            return self._refuse(421, "WrongHost",
                                "This page answers only at the address it was started on (%s). "
                                "Open it there. For another name, start it with --host-name."
                                % sorted(server.hosts)[0])
        split = urlsplit(self.path)
        route = ROUTES.get(split.path)
        if route is None:
            return self._refuse(404, "NotFound", "There is nothing at this address.")
        if self.command != route.method:
            return self._refuse(405, "WrongMethod",
                                "This address takes %s only. Nothing was done." % route.method,
                                {"Allow": route.method})
        if split.path.startswith("/api/"):
            origin = self.headers.get("Origin")
            site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if (origin is not None and origin.strip().lower() != "http://" + host) \
                    or site in ("cross-site", "same-site"):
                return self._refuse(403, "WrongOrigin",
                                    "This request comes from another site. Only the workspace "
                                    "page itself may ask. Nothing was done.")
            if route.method == "POST" and origin is None:
                return self._refuse(403, "NoOrigin",
                                    "An action must say where it comes from (the Origin header "
                                    "of the workspace page). Nothing was done.")
        if route.token:
            given = self.headers.get(TOKEN_HEADER) or ""
            if ws.token is None:
                return self._refuse(401, "NoToken",
                                    "This workspace was started without a console to show a "
                                    "token on, so it shows status only. Start it in a terminal "
                                    "window to see the project and to act.")
            if not given or not hmac.compare_digest(given.encode("utf-8"), ws.token.encode("utf-8")):
                return self._refuse(401, "NoToken",
                                    "The token is missing or not the one this workspace printed "
                                    "when it started. Open the link from its console window. "
                                    "Nothing was done.")
        sent: dict[str, Any] = {}
        if route.method == "POST":
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self._refuse(415, "WrongContentType",
                                    "An action is sent as application/json. Nothing was done.")
            try:
                length = int(self.headers.get("Content-Length") or "")
            except ValueError:
                return self._refuse(411, "NoLength", "An action needs a Content-Length. "
                                                     "Nothing was done.")
            if length < 0 or length > MAX_BODY:
                return self._refuse(413, "TooLarge", "The request is larger than %d bytes. "
                                                     "Nothing was done." % MAX_BODY)
            try:
                self._body_read = True
                sent = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, OSError):
                return self._refuse(400, "ValidationError", "The request is not JSON. "
                                                            "Nothing was done.")
            if not isinstance(sent, dict):
                return self._refuse(400, "ValidationError", "The request is not a JSON object. "
                                                            "Nothing was done.")
        try:
            answer = route.run(ws, parse_qs(split.query, max_num_fields=8), sent)
        except Refusal as exc:
            return self._refuse(exc.status, exc.kind, str(exc), **exc.extra)
        except Exception as exc:  # noqa: BLE001 -- said to the page, the server goes on
            return self._refuse(500, type(exc).__name__,
                                "The workspace failed on this request (%s: %s)."
                                % (type(exc).__name__, exc))
        if isinstance(answer, tuple):
            return self._send(200, answer[1], answer[0])
        return self._json(200, answer)

    _body_read = False

    def _drain(self) -> None:
        """Read what a refused request still sends, up to a limit, so the
        refusal reaches the sender before the connection closes."""
        if self._body_read:
            return
        try:
            left = min(int(self.headers.get("Content-Length") or 0), DRAIN_LIMIT)
            self.connection.settimeout(1.0)
            while left > 0:
                chunk = self.rfile.read(min(left, 65536))
                if not chunk:
                    break
                left -= len(chunk)
        except (ValueError, OSError):
            pass

    def _handle(self) -> None:
        try:
            self._route()
            self._drain()
        except (ConnectionError, TimeoutError, OSError):
            pass        # the browser went away

    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _handle
    do_TRACE = do_CONNECT = _handle


def allowed_hosts(port: int, names: tuple | list = ()) -> set[str]:
    """The Host values the page answers to: this computer by its loopback
    names, and the names the person gave."""
    out = set()
    for name in list(LOOPBACK) + [n for n in names if n]:
        name = name.strip().lower()
        if ":" in name and not name.startswith("["):
            name = "[%s]" % name
        out.add("%s:%d" % (name, port))
        if port == 80:
            out.add(name)
    return out


class WorkspaceServer(ThreadingHTTPServer):
    """The HTTP side: a limit on connections, and a stop that waits."""

    daemon_threads = False
    block_on_close = True
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, workspace: Workspace, host: str = "127.0.0.1", port: int = 0,
                 host_names: tuple | list = (), max_connections: int = MAX_CONNECTIONS):
        if ":" in host:
            import socket
            self.address_family = socket.AF_INET6
        super().__init__((host, port), _Handler)
        self.workspace = workspace
        self.port = self.server_address[1]
        extra = list(host_names)
        if host not in LOOPBACK and host not in ("0.0.0.0", "::"):
            extra.append(host)
        self.hosts = allowed_hosts(self.port, extra)
        self.max_connections = max(1, int(max_connections))
        self._slots = threading.BoundedSemaphore(self.max_connections)
        self._serving: threading.Thread | None = None
        shown = "[%s]" % host if ":" in host else host
        self.url = "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "::") else shown, self.port)

    def process_request(self, request, client_address):  # noqa: D102
        if not self._slots.acquire(blocking=False):
            body = json.dumps({"ok": False, "error_kind": "TooManyConnections",
                               "message": "The workspace has %d requests open, which is its "
                                          "limit. Try again in a moment." % self.max_connections})
            with contextlib.suppress(OSError):
                request.settimeout(2)
                request.sendall(("HTTP/1.0 503 Service Unavailable\r\nRetry-After: 1\r\n"
                                 "Content-Type: application/json; charset=utf-8\r\n"
                                 "Content-Length: %d\r\nConnection: close\r\n\r\n%s"
                                 % (len(body), body)).encode("utf-8"))
                # Take what the sender has sent so far, for a moment, so the
                # answer is not lost when the connection closes.
                import socket
                request.shutdown(socket.SHUT_WR)
                request.settimeout(0.2)
                request.recv(65536)
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):  # noqa: D102
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):  # noqa: D102 -- a broken connection is not news
        pass

    def start(self) -> "WorkspaceServer":
        """Serve in a thread of its own."""
        self._serving = threading.Thread(target=self.serve_forever, name="workspace-http",
                                         kwargs={"poll_interval": 0.2}, daemon=True)
        self._serving.start()
        return self

    def stop(self) -> None:
        """Take no new request, let the open ones end, let a running
        action finish, and close."""
        if self._serving is not None:
            self.shutdown()
            self._serving.join(10)
            self._serving = None
        self.workspace.close()
        self.server_close()


def link_with_token(server: WorkspaceServer) -> str:
    """The link the person opens. The token is in the part after #, which
    a browser sends to no server and which the page removes at once."""
    return "%s#t=%s" % (server.url, server.workspace.token)


# --- the command line --------------------------------------------------------

def _default_workdir() -> Path:
    env = os.environ.get("MCPTOOLKIT_WORKDIR")
    if env:
        return Path(env)
    tmp = os.environ.get("TEMP") or os.environ.get("TMP") or "."
    return Path(tmp) / "mcptoolkit-for-codesys"


def on_a_console(stream: Any = None) -> bool:
    """True when what this process prints is shown in a console window, to
    a person. A pipe and a file are not: a program reads those."""
    stream = sys.stdout if stream is None else stream
    try:
        if stream is None or not stream.isatty():
            return False
        if os.name == "nt":
            import ctypes
            import msvcrt
            mode = ctypes.c_uint32()
            handle = msvcrt.get_osfhandle(stream.fileno())
            return bool(ctypes.windll.kernel32.GetConsoleMode(
                ctypes.c_void_p(handle), ctypes.byref(mode)))
    except (AttributeError, OSError, ValueError):
        return False
    return True


def _say(text: str = "") -> None:
    with contextlib.suppress(Exception):
        print(text, flush=True)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="mcptoolkit-for-codesys-dashboard",
        description="The workspace page: status of CODESYS, the project, and the review of "
                    "what the assistant changed. Start it in a terminal window.")
    p.add_argument("--workdir", type=Path, default=None,
                   help="The workdir of the MCP server (default: the server's default).")
    p.add_argument("--host", default="127.0.0.1",
                   help="Address to listen on (default 127.0.0.1: this computer only).")
    p.add_argument("--port", type=int, default=8765, help="Port (default 8765; 0 picks a free one).")
    p.add_argument("--host-name", action="append", default=[], metavar="NAME",
                   help="With --host: a name or address the page may be opened under. Repeat "
                        "for more. Requests for any other name are refused.")
    p.add_argument("--look-only", action="store_true",
                   help="No actions: the page shows, and accepts, reverts and pauses nothing.")
    p.add_argument("--refresh-s", type=float, default=30.0,
                   help="Read the project again at least this often while a page is open and "
                        "CODESYS is idle (default 30).")
    p.add_argument("--max-connections", type=int, default=MAX_CONNECTIONS,
                   help="Requests served at one time (default %d)." % MAX_CONNECTIONS)
    p.add_argument("--fixture", type=Path, default=None, metavar="FILE",
                   help="Development host: run the page against a recorded project in this "
                        "file, in a new folder of its own. No CODESYS is used and nothing "
                        "real is changed. Not with --workdir.")
    p.add_argument("--timeout-scale", type=float, default=None, metavar="FACTOR",
                   help="Multiply the time the page waits for CODESYS by this factor, as the "
                        "server's switch of that name does (default: MCPTOOLKIT_TIMEOUT_SCALE, "
                        "else 1.0).")
    p.add_argument("--fixture-pace", type=float, default=0.0, metavar="SECONDS",
                   help="With --fixture: play the recorded changes of the assistant one by "
                        "one, this far apart (default 0: all at once).")
    args = p.parse_args(argv)

    fixture = None
    if args.fixture is not None:
        from . import devhost
        if args.workdir is not None:
            # The development host writes the files of a watcher, a journal
            # and a pause state. In a real workdir that would end a real
            # pause and put made-up lines into a real journal.
            raise SystemExit("--fixture runs in a new folder of its own and takes no "
                             "--workdir. Leave --workdir out. Nothing was started.")
        workdir = Path(tempfile.mkdtemp(prefix="mcptoolkit-devhost-")).resolve()
        fixture = devhost.FixtureIpc(args.fixture, workdir)
    else:
        workdir = Path(args.workdir or _default_workdir()).resolve()
    if args.host not in LOOPBACK:
        _say("WARNING: binding to %s lets other computers reach this page. It is plain HTTP: "
             "the token and the project's source cross the network unprotected. Use 127.0.0.1 "
             "and an SSH port forward unless you have a deliberate, firewalled reason."
             % args.host)
    # The token is shown to a person at a console and to nobody else. With
    # the output in a pipe or a file a program reads it, so none is made
    # and the page shows status only. That holds for the development host
    # too: one rule, with no way around it.
    shown = on_a_console()
    scale = args.timeout_scale
    if scale is None:
        try:
            scale = float(os.environ.get("MCPTOOLKIT_TIMEOUT_SCALE") or 1.0)
        except ValueError:
            scale = 1.0
    workspace = Workspace(workdir, fixture, actions=not args.look_only,
                          refresh_s=args.refresh_s, with_token=shown,
                          timeout_scale=scale if scale and scale > 0 else 1.0)
    try:
        server = WorkspaceServer(workspace, args.host, args.port, args.host_name,
                                 args.max_connections)
    except OSError as exc:
        workspace.close()
        raise SystemExit("The page could not listen on %s port %d (%s). Another program may "
                         "use the port: give another with --port." % (args.host, args.port, exc))
    _say("CODESYS workspace on %s  (workdir: %s)" % (server.url, workdir))
    if shown:
        _say("Open this link in your browser. It carries the token that lets the page show "
             "the project%s:" % ("" if not workspace.actions else " and act"))
        _say("  " + link_with_token(server))
        _say("The token is for you. It is in no file and no tool returns it. Do not paste it "
             "into a chat. It is new at every start.")
    else:
        _say("This was not started in a console window, so no token is shown and the page "
             "shows status only. Start it in a terminal window to see the project and to act.")
    if fixture is not None:
        _say("Development host: a recorded project from %s. No CODESYS is used." % args.fixture)
        # The baseline, as the server takes it when a project is opened.
        with contextlib.suppress(Refusal):
            workspace._wait(workspace.review.opened(), 120.0)
        with contextlib.suppress(Refusal):
            workspace.refresh_now()
        fixture.play(args.fixture_pace)
        if args.fixture_pace <= 0:
            with contextlib.suppress(Refusal):
                workspace.refresh_now()

    def stop(*_a: Any) -> None:
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        with contextlib.suppress(Exception):
            signal.signal(getattr(signal, name), stop)
    try:
        server.start()
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        _say("Stopping. An action that is running is finished first.")
    finally:
        server.stop()
        _say("Workspace stopped.")


if __name__ == "__main__":
    main()
