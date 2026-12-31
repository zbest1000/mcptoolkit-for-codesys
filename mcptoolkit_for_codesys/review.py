"""Review: what changed since the person last accepted the project.

A baseline of the project is taken when it is opened and none is stored for
it, and it moves when the person accepts. This module answers four
questions for the review page, and for the read-only tools in
tools/review.py:

    changes()      which objects differ from the baseline, with their text
                   or diagram before and after
    accept()       these changes are fine: move the baseline (one or all)
    revert()       put the baseline text or diagram of one object back
    undo()         take a revert back
    journal()      who did what, and when

Accept, revert and undo belong to the person. No tool calls them. The
assistant may list the changes and read the journal.

Every decision is tied to what the person was shown: accept and revert
take the `hash` of the row and are refused when the object has changed
since. A revert keeps what it replaces, so it can be undone.

Text goes back through review.put_text, which writes only if the object
still holds the text the row showed. A body in a graphical language is
kept as PLCopenXML and goes back through the checked import of
tools/graph.py: held, compared with what was sent element for element, and
taken back when CODESYS kept anything else.

Where the baseline lives, and why
---------------------------------
Under the workdir, in `review/`, beside `pause.json`:

    <workdir>/review/journal.jsonl
    <workdir>/review/<project name>-<key>/baseline.json
    <workdir>/review/<project name>-<key>/session.json
    <workdir>/review/<project name>-<key>/blobs/<sha256>

Three places were proposed: the temp folder (where the assistant's own
checkpoint is), the per-user application data folder, and the workdir. The
workdir, because:

  - It is the one folder the person who starts the server names
    (--workdir), and it is already the trust boundary: the commands, the
    PLC audit log and the pause state are there. One folder to protect,
    to move and to look into.
  - The baseline holds copies of the project's source. They stay in a
    folder the person chose and do not go into a roaming profile.
  - The server keeps the tools that write files out of `review/` and
    `pause.json`, and no tool writes there, so the assistant cannot move
    the baseline. The assistant's checkpoint (project.checkpoint) stays a
    separate file that the assistant owns.
  - A page or a second server on the same workdir sees the same state.

The price: the default workdir is under the temp folder, so a clean-up of
temp removes the baseline with it. That is never silent: a baseline that
had to be taken anew says so, with its time, in every list. Name a workdir
outside temp to keep review state for good.

A store file that is there and cannot be read is never taken for empty.
The functions refuse and say which file; `new_baseline()` is the person's
way out, and it keeps the unreadable file beside the new one.

The idea of a review baseline that is apart from the assistant's
checkpoints, with accept and revert per object, comes from
johannesPettersson80/codesys-mcp-toolkit (MIT licence). No code is shared.
"""
from __future__ import annotations

import asyncio
import contextlib
import difflib
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from . import plcopen

STORE = "review"
JOURNAL = "journal.jsonl"
PARTS = ("declaration", "implementation", "xml")
_CODE_KINDS = ("PROGRAM", "FUNCTION_BLOCK", "FUNCTION")
# CODESYS writes the time of the export into the file.
_DATES = re.compile(r"\b(creationDateTime|modificationDateTime)\s*=\s*\"[^\"]*\"")
_DIFF_LINES = 400


class ReviewError(Exception):
    """A review step that was refused or failed. `kind` is the error_kind
    of the envelope; the message says why and what to do."""

    def __init__(self, kind: str, message: str, **extra: Any):
        super().__init__(message)
        self.kind = kind
        self.extra = extra

    def envelope(self) -> str:
        from .tools import error_envelope
        return error_envelope(self.kind, str(self), **self.extra)


# --- small things ------------------------------------------------------------

def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _norm(text: str | None) -> str | None:
    return None if text is None else text.replace("\r\n", "\n")


def plain_xml(xml: str) -> str:
    """An export without the time it was made."""
    return _DATES.sub("", xml)


def content_hash(content: dict[str, Any]) -> str:
    """One mark for the declaration, implementation and diagram of an
    object. A part that is absent and a part that is empty differ."""
    m = hashlib.sha256()
    for key in PARTS:
        value = content.get(key)
        if value is None:
            m.update(key[:1].encode() + b"-")
            continue
        value = plain_xml(value) if key == "xml" else _norm(value)
        raw = value.encode("utf-8", "surrogatepass")
        m.update(("%s%d:" % (key[:1], len(raw))).encode())
        m.update(raw)
    return m.hexdigest()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("%s.%d.%s.tmp" % (path.name, os.getpid(), uuid.uuid4().hex[:6]))
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def language_of(xml: str) -> str | None:
    """LD, FBD, SFC, CFC or another body language of an export, or None
    when it cannot be told."""
    try:
        return plcopen.parse(xml).get("language")
    except Exception:  # noqa: BLE001 -- an export this cannot read has no known language
        return None


def _same_function(language: str | None):
    """The exact comparison of task 1 for a language, or None."""
    if language in ("LD", "FBD"):
        return plcopen.diagram_same
    if language == "CFC":
        return plcopen.cfc_same
    if language == "SFC":
        from .tools import graph
        return graph.sfc_same
    return None


# Language -> (write tool, where plcopen.parse puts the write form, the
# argument of the tool that takes it).
_WRITE_FORM = {
    "LD": ("codesys.pou.write_ladder", "rungs", "rungs"),
    "FBD": ("codesys.pou.write_fbd", "fbd_networks", "networks"),
    "SFC": ("codesys.pou.write_sfc", "sequence", "sequence"),
    "CFC": ("codesys.pou.write_cfc", "chart", "chart"),
}


def body_differences(before: str, after: str) -> list[str]:
    """What differs between two exports of a graphical body, as sentences.
    Empty when they hold the same diagram. Two exports that cannot be
    compared element for element and are not the same text count as
    different: unknown is not unchanged."""
    if plain_xml(before) == plain_xml(after):
        return []
    language = language_of(before)
    same = _same_function(language)
    if same is None:
        return ["The exports differ. A body in %s cannot be compared element for element."
                % (language or "this language")]
    try:
        return list(same(before, after))
    except Exception as exc:  # noqa: BLE001 -- a comparison that failed did not show them equal
        return ["The exports differ, and comparing them failed (%s: %s)."
                % (type(exc).__name__, exc)]


# The comparisons of tools/graph.py speak of what was sent and what CODESYS
# kept. In a review the two sides are the baseline and the project now.
_REWORD = (
    ("What was sent is", "The baseline is"),
    ("what CODESYS has is", "the project now has"),
    ("What was sent", "The baseline"), ("what was sent", "the baseline"),
    ("What CODESYS kept", "The project now"), ("what CODESYS kept", "the project now"),
    ("what was kept", "the project now"), ("What was kept", "The project now"),
    ("was not sent and is in", "is not in the baseline and is in"),
    ("was sent and is not in", "is in the baseline and is not in"),
    ("items as sent and", "items at the baseline and"), ("as kept.", "now."),
    ("was sent as", "was"), ("and kept as", "and is now"),
    ("Only in the baseline:", "Only at the baseline:"),
)


def _reword(sentence: str) -> str:
    for old, new in _REWORD:
        sentence = sentence.replace(old, new)
    return sentence


_METHOD_DATA = re.compile(
    r"<data\s+name=\"http://www\.3s-software\.com/plcopenxml/(?:method|property)\"[^>]*>")
_DATA_TAG = re.compile(r"<data\b[^>]*?(/?)>|</data\s*>")


def _cut(xml: str, start: re.Pattern, tag: re.Pattern) -> str:
    """`xml` without the elements `start` opens. `tag` matches every open
    and close tag of that element name; group 1 is "/" for an empty one."""
    out, at = [], 0
    while True:
        m = start.search(xml, at)
        if m is None:
            out.append(xml[at:])
            return "".join(out)
        depth, end = 1, None
        for t in tag.finditer(xml, m.end()):
            if t.group(0).startswith("</"):
                depth -= 1
                if depth == 0:
                    end = t.end()
                    break
            elif not t.group(1):
                depth += 1
        if end is None:
            raise ValueError("an element that opens at %d does not close" % m.start())
        out.append(xml[at:m.start()])
        at = end


def diagram_only(xml: str) -> str:
    """An exported program without the objects under it that are not part
    of its diagram: methods and properties, and, outside a sequential
    chart, actions and transitions. They are objects of their own in the
    review and stay as they are when the diagram is put back; the checked
    import carries them over to the program it writes. The step actions
    and transitions of a sequential chart are its content and stay in.

    Raises ValueError when the file cannot be taken apart safely."""
    language = language_of(xml)
    out = _cut(xml, _METHOD_DATA, _DATA_TAG)
    if language != "SFC":
        for name in ("actions", "transitions"):
            out = _cut(out, re.compile(r"<%s>" % name),
                       re.compile(r"<%s\b[^>]*?(/?)>|</%s\s*>" % (name, name)))
    try:
        root = plcopen.ET.fromstring(out.encode("utf-8"))
    except plcopen.ET.ParseError as exc:
        raise ValueError("what is left is not XML (%s)" % exc)
    left = [el.tag.rsplit("}", 1)[-1] for el in root.iter()
            if el.tag.rsplit("}", 1)[-1] in ("Method", "Property")]
    if left:
        raise ValueError("%s could not be taken out" % ", ".join(sorted(set(left))))
    if body_differences(xml, out):
        raise ValueError("taking them out changed the diagram")
    return out


def unified(before: str | None, after: str | None, name: str) -> str:
    a = (_norm(before) or "").split("\n")
    b = (_norm(after) or "").split("\n")
    lines = list(difflib.unified_diff(a, b, name + " (baseline)", name + " (now)", lineterm=""))
    if len(lines) > _DIFF_LINES:
        lines = lines[:_DIFF_LINES] + ["... %d more lines" % (len(lines) - _DIFF_LINES)]
    return "\n".join(lines)


# --- the journal -------------------------------------------------------------

def journal_file(workdir: Path | str) -> Path:
    return Path(workdir) / STORE / JOURNAL


def journal_append(workdir: Path | str, entry: dict[str, Any], must: bool = False) -> str | None:
    """Add one line to the journal. Returns its id, or None when it could
    not be written. With `must` a failure is an error instead, for a step
    that is not taken without its record."""
    record = {"id": uuid.uuid4().hex[:12], "ts": _now()}
    record.update(entry)
    path = journal_file(workdir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        if must:
            raise ReviewError(
                "ReviewStoreUnwritable",
                "The journal %s could not be written (%s), so the step was not taken. "
                "Nothing was changed. Free the file or the disk and try again." % (path, exc))
        return None
    return record["id"]


def journal_read(workdir: Path | str, n: int | None = 50) -> list[dict[str, Any]]:
    """The last `n` journal lines, oldest first. A line that cannot be read
    is returned as {"unreadable": text}: it is shown, not dropped."""
    path = journal_file(workdir)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise ReviewError("ReviewStoreUnreadable",
                          "The journal %s could not be read (%s)." % (path, exc))
    out: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            out.append(row if isinstance(row, dict) else {"unreadable": line})
        except ValueError:
            out.append({"unreadable": line})
    return out if n is None else out[-n:]


# Arguments that say which object a tool call was about. Nothing else of a
# call is written down: arguments can hold passwords.
_TARGET_ARGS = ("target", "name", "path", "parent", "application", "new_name", "project_path")


def note_tool(workdir: Path | str, tool: str, arguments: dict[str, Any] | None,
              outcome: str) -> None:
    """Write down that the assistant ran, or was refused, a changing tool."""
    about = {}
    for key in _TARGET_ARGS:
        value = (arguments or {}).get(key)
        if isinstance(value, str) and value:
            about[key] = value[:200]
    journal_append(workdir, {"who": "assistant", "via": "tool", "action": "tool",
                             "tool": tool, "about": about, "result": outcome})


# --- the store ---------------------------------------------------------------

def project_key(project: str) -> str:
    """The folder name of a project's review state.

    From the real path of the file, so that one file has one key under
    every spelling the system resolves: a short 8.3 name, a drive made
    with subst, a link. A share reached once by drive letter and once by
    its \\\\server name can still give two keys; the review then says that
    no baseline is stored, it does not take a new one by itself."""
    try:
        real = os.path.realpath(project)
    except (OSError, ValueError):
        real = os.path.abspath(project)
    full = os.path.normcase(real)
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(real).stem)[:40] or "project"
    return "%s-%s" % (stem, hashlib.sha256(full.encode("utf-8")).hexdigest()[:16])


NO_BASELINE = (
    "No review baseline is stored for this project (%s), so nothing is listed as changed "
    "and nothing can be accepted or reverted. A baseline is taken when the project is "
    "opened through the server and before the assistant's first change. The user can "
    "also start one from the workspace page: it accepts the project as it is now.")


class Store:
    """The files of one project's review state."""

    def __init__(self, workdir: Path | str, project: str):
        self.workdir = Path(workdir)
        self.project = project
        self.folder = self.workdir / STORE / project_key(project)
        self.baseline_file = self.folder / "baseline.json"
        self.session_file = self.folder / "session.json"

    # blobs: text kept under the sha256 of its bytes, written once
    def put(self, text: str | None) -> str | None:
        if text is None:
            return None
        raw = text.encode("utf-8", "surrogatepass")
        name = hashlib.sha256(raw).hexdigest()
        path = self.folder / "blobs" / name
        try:
            if path.read_bytes() == raw:
                return name
        except OSError:
            pass
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("%s.%d.%s.tmp" % (name, os.getpid(), uuid.uuid4().hex[:6]))
        try:
            tmp.write_bytes(raw)
            os.replace(tmp, path)
        except OSError:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise
        return name

    def get(self, name: str | None) -> str | None:
        if name is None:
            return None
        path = self.folder / "blobs" / name
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ReviewError(
                "ReviewStoreUnreadable",
                "A text the review keeps (%s) could not be read: %s. It is not taken for "
                "empty. Nothing was changed. If the file is gone for good, the user can "
                "start a new baseline." % (path, exc), file=str(path))
        if hashlib.sha256(raw).hexdigest() != name:
            raise ReviewError(
                "ReviewStoreUnreadable",
                "A text the review keeps (%s) is not what was stored: the file was changed. "
                "Nothing was changed in the project. The user can start a new baseline."
                % path, file=str(path))
        return raw.decode("utf-8", "surrogatepass")

    def put_content(self, content: dict[str, Any]) -> dict[str, Any]:
        return {key: self.put(_norm(content.get(key)) if key != "xml" else content.get(key))
                for key in PARTS}

    def get_content(self, refs: dict[str, Any]) -> dict[str, Any]:
        return {key: self.get(refs.get(key)) for key in PARTS}

    def load(self) -> dict[str, Any] | None:
        """The baseline, or None when none is stored. A file that is there
        and cannot be read is an error, never an empty baseline."""
        path = self.baseline_file
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise self._unreadable(str(exc))
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise self._unreadable("it is not JSON: %s" % exc)
        if not isinstance(data, dict) or not isinstance(data.get("objects"), dict):
            raise self._unreadable("it does not hold a baseline")
        return data

    def _unreadable(self, why: str) -> ReviewError:
        return ReviewError(
            "ReviewStoreUnreadable",
            "The review baseline of this project is there and cannot be read (%s: %s). It "
            "is not taken for empty, so nothing is listed, accepted or reverted. The user "
            "can start a new baseline, which accepts the project as it is now; the "
            "unreadable file is kept beside it." % (self.baseline_file, why),
            file=str(self.baseline_file))

    def save(self, data: dict[str, Any]) -> None:
        _atomic_write(self.baseline_file, json.dumps(data, ensure_ascii=False))

    def session(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.session_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and isinstance(data.get("objects"), dict) else None

    def save_session(self, digests: dict[str, str]) -> None:
        with contextlib.suppress(OSError):
            _atomic_write(self.session_file, json.dumps({"opened": _now(), "objects": digests}))


def _entry(store: Store, obj: dict[str, Any], by: str) -> dict[str, Any]:
    """A baseline entry for an object the watcher read in full."""
    content = {key: obj.get(key) for key in PARTS}
    entry = {"guid": obj["guid"], "path": obj["path"], "name": obj.get("name") or "",
             "parent": obj.get("parent") or "", "kind": obj.get("kind") or "",
             "digest": obj.get("digest") or "", "hash": content_hash(content),
             "accepted": _now(), "accepted_by": by}
    entry.update(store.put_content(content))
    if obj.get("body_not_read"):
        entry["body_not_read"] = obj["body_not_read"]
    return entry


# --- the review core ---------------------------------------------------------

class Review:
    """The functions the review page calls. One per server.

    `ipc` is the server's IpcClient; the store is in its workdir. Accept,
    revert, undo and new_baseline take `by`: who did it and through what,
    for the journal ("page", "command line").
    """

    def __init__(self, ipc: Any, workdir: Path | str | None = None):
        self.ipc = ipc
        self.workdir = Path(workdir if workdir is not None else ipc.workdir)
        self._lock: asyncio.Lock | None = None
        # After a write the object is read again. While another server
        # holds a write for comparison that read is refused: it is tried
        # again this often, this far apart.
        self.reread_tries = 5
        self.reread_wait_s = 1.5

    # -- talking to CODESYS --
    @contextlib.asynccontextmanager
    async def _one_at_a_time(self):
        """One review action at a time, and no other command of this server
        between its steps."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            together = getattr(self.ipc, "together", None)
            async with (together() if together is not None else contextlib.nullcontext()):
                yield

    async def _call(self, op: str, args: dict[str, Any], timeout: float = 300.0) -> dict[str, Any]:
        # `_yield`: a review step gives way to a write another server holds
        # in CODESYS for comparison. Run in between, it would take that
        # write back and read a project that holds two copies of a program.
        result = await self.ipc.call(op, dict(args, _yield=True), timeout_s=timeout)
        if result.status != "ok" and getattr(result, "error_kind", None) == "WriteHeld":
            raise ReviewError(
                "ReviewBusy",
                (result.error or "").strip() or
                "A write is held in CODESYS while it is compared. Nothing was changed. "
                "Try again in a few seconds.", op=op)
        if result.status != "ok":
            lines = [ln.strip() for ln in (result.error or "").splitlines() if ln.strip()]
            why = lines[-1] if lines else "CODESYS gave no reason."
            for prefix in ("RuntimeError: ", "Exception: "):
                if why.startswith(prefix):
                    why = why[len(prefix):]
            if "Unknown op" in why:
                why = ("The CODESYS side runs an older version of the scripts that has no "
                       "review. Restart CODESYS: codesys.build.force_recompile restarts a "
                       "CODESYS this server started. Otherwise ask the user to close CODESYS "
                       "and start it again through this server.")
            raise ReviewError("ReviewReadFailed" if op == "review.snapshot" else "ReviewWriteFailed",
                              why, op=op)
        return dict(result.data or {})

    async def _snapshot(self, project_path: str | None, known: dict[str, str] | None = None,
                        only: list[str] | None = None, timeout: float = 300.0) -> dict[str, Any]:
        args: dict[str, Any] = {}
        if project_path:
            args["project_path"] = project_path
        if known:
            args["known"] = known
        if only is not None:
            args["only"] = only
        snap = await self._call("review.snapshot", args, timeout=timeout)
        if snap.get("no_project"):
            raise ReviewError("ReviewReadFailed",
                              "No project is open in CODESYS. Nothing was changed.",
                              no_project=True)
        if not snap.get("project") or not isinstance(snap.get("objects"), list):
            raise ReviewError("ReviewReadFailed",
                              "CODESYS did not say which project it read. Nothing was changed.")
        return snap

    # -- the baseline --
    def _new_baseline(self, store: Store, snap: dict[str, Any], by: str, why: str) -> dict[str, Any]:
        objects = {}
        for obj in snap["objects"]:
            objects[obj["guid"]] = _entry(store, obj, by)
        data = {"version": 1, "project": snap["project"], "created": _now(),
                "created_because": why, "objects": objects}
        store.save(data)
        journal_append(self.workdir, {"who": "server" if by == "server" else "person", "via": by,
                                      "action": "baseline", "project": snap["project"],
                                      "objects": len(objects), "note": why})
        return data

    async def _state(self, project_path: str | None, by: str = "server", take: bool = False,
                     why: str = "no baseline was stored for this project"):
        """(store, baseline, snapshot, taken_now).

        With no baseline stored: `take` takes one, and nothing counts as
        changed then. Without `take` the baseline comes back as None and
        nothing is stored. Only opened(), ensure_baseline() and
        new_baseline() take one. A read never does: a project that shows
        up under another path (Save as, another spelling) would otherwise
        get a new baseline from the first look at it, and everything not
        yet reviewed would count as accepted without anyone accepting it.
        """
        first = await self._snapshot(project_path, only=[], timeout=60.0)
        store = Store(self.workdir, first["project"])
        base = store.load()
        if base is None:
            snap = await self._snapshot(project_path)
            if not take:
                return store, None, snap, False
            base = self._new_baseline(store, snap, by, why)
            snap = dict(snap, objects=[dict(o, same=True) for o in snap["objects"]])
            return store, base, snap, True
        known = {g: e.get("digest") or "" for g, e in base["objects"].items()}
        return store, base, await self._snapshot(project_path, known=known), False

    @staticmethod
    def _no_baseline(store: Store, done: str = "Nothing was done.") -> ReviewError:
        return ReviewError("ReviewNotPossible", "%s %s" % (NO_BASELINE % store.project, done),
                           no_baseline=True, project=store.project)

    async def project_now(self, project_path: str | None = None) -> str:
        """The path of the project CODESYS has open, as CODESYS says it."""
        async with self._one_at_a_time():
            return (await self._snapshot(project_path, only=[], timeout=30.0))["project"]

    async def ensure_baseline(self, project_path: str | None = None) -> dict[str, Any] | None:
        """Call before a tool changes the project. Takes the baseline when
        none is stored for the project that is open, so that the change is
        compared with how the project stood before it. Returns what
        opened() returns when one was taken, None when one was there.

        A project the user opened in CODESYS, or one that was open when
        the server found CODESYS running, has no baseline until this is
        called."""
        async with self._one_at_a_time():
            first = await self._snapshot(project_path, only=[], timeout=30.0)
            store = Store(self.workdir, first["project"])
            if store.load() is not None:
                return None
            snap = await self._snapshot(project_path)
            base = self._new_baseline(store, snap, "server",
                                      "no baseline was stored for this project before the "
                                      "assistant's change")
            store.save_session({o["guid"]: o.get("digest") or "" for o in snap["objects"]})
        return {"baseline": "taken now", "baseline_from": base["created"],
                "objects": len(base["objects"]), "to_review": 0,
                "note": ("No review baseline was stored for this project, so one was taken "
                         "before this change. Changes from here on are listed by "
                         "codesys.review.changes.")}

    def moved(self, old_project: str, new_project: str, by: str = "server") -> dict[str, Any] | None:
        """Call when the project was saved under another path. The review
        state goes with it: the baseline, how the project stood when it
        was opened, and the kept texts are copied to the new path's
        folder, so what was not reviewed is still listed. The state of the
        old path stays where it is. Returns None when there is nothing to
        carry, else what was done. Reads and writes the store only."""
        if not old_project or not new_project:
            return None
        src, dst = Store(self.workdir, old_project), Store(self.workdir, new_project)
        if src.folder == dst.folder:
            return None
        base = src.load()           # unreadable: ReviewStoreUnreadable, nothing is copied
        if base is None:
            return None
        import shutil
        kept = None
        try:
            if (src.folder / "blobs").is_dir():
                shutil.copytree(src.folder / "blobs", dst.folder / "blobs", dirs_exist_ok=True)
            dst.folder.mkdir(parents=True, exist_ok=True)
            if src.session_file.is_file():
                shutil.copyfile(src.session_file, dst.session_file)
            if dst.baseline_file.exists():
                # A project that was at this path before had a baseline. The
                # file now holds the project that was saved over it.
                kept = dst.baseline_file.with_name(
                    "baseline.replaced-%s.json" % time.strftime("%Y%m%d-%H%M%S"))
                os.replace(dst.baseline_file, kept)
            # The baseline last: without it the new path has no baseline,
            # and a read says so instead of showing half of one.
            dst.save(dict(base, project=new_project,
                          carried_from=list(base.get("carried_from") or []) + [src.folder.name]))
        except OSError as exc:
            raise ReviewError(
                "ReviewStoreUnwritable",
                "The review baseline of %s could not be carried over to %s (%s). The new "
                "path has no baseline now, so nothing is listed as changed there. The "
                "baseline of the old path is untouched: %s."
                % (old_project, new_project, exc, src.folder), file=str(dst.folder))
        journal_append(self.workdir, {"who": "server" if by == "server" else "person", "via": by,
                                      "action": "baseline carried over", "project": new_project,
                                      "from_project": old_project, "from_folder": src.folder.name,
                                      "folder": dst.folder.name})
        out = {"baseline": "carried over", "baseline_from": base["created"],
               "objects": len(base["objects"]), "from_project": old_project,
               "note": ("The project was saved under another path. Its review baseline went "
                        "with it, so what the user has not accepted is still listed.")}
        if kept is not None:
            out["earlier_baseline_kept_as"] = str(kept)
        return out

    async def opened(self, project_path: str | None = None) -> dict[str, Any]:
        """Call when a project has been opened or created. Takes the
        baseline when none is stored, keeps one that is, and remembers how
        the project stood at this moment."""
        async with self._one_at_a_time():
            store, base, snap, taken = await self._state(project_path, take=True)
            store.save_session({o["guid"]: o.get("digest") or "" for o in snap["objects"]})
            rows = [] if taken else self._rows(store, base, snap, None)
        out = {"baseline": "taken now" if taken else "kept", "baseline_from": base["created"],
               "objects": len(base["objects"]), "to_review": len(rows)}
        if taken:
            out["note"] = ("No review baseline was stored for this project, so one was taken "
                           "now. Changes from here on are listed by codesys.review.changes.")
        elif rows:
            out["note"] = ("%d object%s differ from what the user last accepted. "
                           "codesys.review.changes lists them."
                           % (len(rows), "" if len(rows) == 1 else "s"))
        return out

    async def start_baseline(self, by: str, project_path: str | None = None) -> dict[str, Any]:
        """The person starts a baseline for a project that has none: the
        project as it is now. Refused, with nothing changed, when one is
        stored: what differs from it is accepted row by row."""
        async with self._one_at_a_time():
            store, base, _snap, taken = await self._state(
                project_path, by=by, take=True, why="the user started a baseline")
            if not taken:
                raise ReviewError("ReviewChanged",
                                  "A baseline is stored for this project, so none was "
                                  "started. Nothing was changed. Load the list again.")
        return {"baseline": "taken now", "baseline_from": base["created"],
                "objects": len(base["objects"])}

    async def new_baseline(self, by: str, project_path: str | None = None) -> dict[str, Any]:
        """Accept the project as it is now, whatever is stored. The way out
        when the stored baseline cannot be read: that file is kept, renamed."""
        async with self._one_at_a_time():
            snap = await self._snapshot(project_path)
            store = Store(self.workdir, snap["project"])
            kept = None
            if store.baseline_file.exists():
                kept = store.baseline_file.with_name(
                    "baseline.replaced-%s.json" % time.strftime("%Y%m%d-%H%M%S"))
                os.replace(store.baseline_file, kept)
            base = self._new_baseline(store, snap, by, "the user started a new baseline")
        out = {"baseline_from": base["created"], "objects": len(base["objects"])}
        if kept is not None:
            out["earlier_baseline_kept_as"] = str(kept)
        return out

    # -- what changed --
    def _rows(self, store: Store, base: dict[str, Any], snap: dict[str, Any],
              session: dict[str, Any] | None) -> list[dict[str, Any]]:
        old = base["objects"]
        now = {o["guid"]: o for o in snap["objects"]}
        gone = [g for g in old if g not in now]
        new = [g for g in now if g not in old]
        pairs = [(g, g) for g in old if g in now]
        # A graphical write replaces the object: the same place, a new guid.
        at = {old[g]["path"].lower(): g for g in gone}
        for g in list(new):
            was = at.get(now[g]["path"].lower())
            if was is not None and was in gone:
                pairs.append((was, g))
                gone.remove(was)
                new.remove(g)
        opened = (session or {}).get("objects")
        rows = []
        for was, g in pairs:
            row = self._changed(store, old[was], now[g])
            if row is not None:
                rows.append(row)
        for g in gone:
            o = old[g]
            rows.append({"id": g, "path": o["path"], "name": o["name"], "kind": o["kind"],
                         "change": "removed", "parts": [], "hash": None,
                         "baseline_hash": o["hash"], "_old": o, "_now": None,
                         "_before": None, "_after": None})
        for g in new:
            n = now[g]
            content = {key: n.get(key) for key in PARTS}
            rows.append({"id": g, "path": n["path"], "name": n["name"], "kind": n["kind"],
                         "change": "added", "parts": [], "hash": content_hash(content),
                         "baseline_hash": None, "_old": None, "_now": n,
                         "_before": None, "_after": content})
        for row in rows:
            if opened is not None:
                n = row["_now"]
                same_as_open = (n is None and row["id"] not in opened) or (
                    n is not None and opened.get(n["guid"]) == n.get("digest"))
                row["when"] = "before this project was opened" if same_as_open else "since it was opened"
            ok, why = self._revertable(row)
            row["can_revert"] = ok
            if not ok:
                row["cannot_revert_because"] = why
        return sorted(rows, key=lambda r: r["path"].lower())

    def _changed(self, store: Store, o: dict[str, Any], n: dict[str, Any]) -> dict[str, Any] | None:
        moved = o["path"] != n["path"]
        row = {"id": n["guid"], "path": n["path"], "name": n["name"], "kind": n.get("kind") or "",
               "baseline_hash": o["hash"], "_old": o, "_now": n, "parts": []}
        if n["guid"] != o["guid"]:
            row["replaced_object"] = True
        if moved:
            row["was"] = o["path"]
        if n.get("same"):
            if not moved:
                return None
            row.update(change="renamed", hash=o["hash"], _before=None, _after=None)
            return row
        before = store.get_content(o)
        after = {key: n.get(key) for key in PARTS}
        parts = [key for key in ("declaration", "implementation")
                 if _norm(before[key]) != _norm(after[key])]
        differences: list[str] = []
        if before["xml"] is None and after["xml"] is None:
            pass
        elif before["xml"] is None or after["xml"] is None:
            differences = ["The body was %s at the baseline and is %s now."
                           % (("text", "a diagram") if before["xml"] is None
                              else ("a diagram", "text"))]
        else:
            differences = body_differences(before["xml"], after["xml"])
        if differences:
            parts.append("diagram")
            row["diagram_differences"] = [_reword(d) for d in differences]
        if n.get("body_not_read"):
            row["body_not_read"] = n["body_not_read"]
        if not parts and not moved:
            return None
        row.update(change="changed" if parts else "renamed", parts=parts,
                   hash=content_hash(after), _before=before, _after=after)
        return row

    @staticmethod
    def _revertable(row: dict[str, Any]) -> tuple[bool, str]:
        change = row["change"]
        if change == "added":
            return False, ("It did not exist at the baseline. To take it out, delete it in "
                           "CODESYS, or let the assistant delete it with codesys.pou.delete.")
        if change == "removed":
            return False, ("It was removed since the baseline, and this version does not make "
                           "objects again. Its baseline text is in this row: create the object "
                           "again from it.")
        if change == "renamed":
            return False, ("Only its name or place changed. Rename or move it back in CODESYS.")
        before, after, o, n = row["_before"], row["_after"], row["_old"], row["_now"]
        if before["xml"] is None:
            if after["xml"] is not None:
                return False, ("Its body was text at the baseline and is a diagram now. This "
                               "version cannot put text back over a diagram. Its baseline text "
                               "is in this row: delete the object and create it again from it.")
            return True, ""
        if (o.get("kind") or "") not in _CODE_KINDS:
            return False, ("Its diagram belongs to a method, action or transition. This version "
                           "puts back the diagram of a program, function block or function only.")
        if o["name"].lower() != n["name"].lower():
            return False, ("It was called %s at the baseline. Rename it back first, then revert."
                           % o["name"])
        if not n.get("parent"):
            return False, ("It is at the top of the project tree, where a diagram cannot be "
                           "imported by this version.")
        if _same_function(language_of(before["xml"])) is None:
            return False, ("Its baseline body is in a language that cannot be compared element "
                           "for element, so it is not written back unchecked.")
        if after["xml"] is None:
            return False, ("Its body was a diagram at the baseline and is text now. Putting "
                           "the diagram back could not be undone by this version, because it "
                           "cannot put text back over a diagram, so it is not offered. Its "
                           "baseline diagram is in this row.")
        return True, ""

    @staticmethod
    def public(row: dict[str, Any], full: bool = False) -> dict[str, Any]:
        """A row without the working fields. `full` adds the text and the
        PLCopenXML before and after."""
        out = {k: v for k, v in row.items() if not k.startswith("_")}
        before, after = row["_before"], row["_after"]
        diff = {}
        if before is not None and after is not None:
            for key in ("declaration", "implementation"):
                if key in row["parts"]:
                    diff[key] = unified(before[key], after[key], "%s %s" % (row["path"], key))
        if diff:
            out["diff"] = diff
        for content in (before, after):
            if content is not None and content.get("xml") is not None:
                out.setdefault("language", language_of(content["xml"]))
        if full:
            if before is not None:
                out["before"] = dict(before)
            if after is not None:
                out["after"] = dict(after)
        return out

    async def _fresh(self, project_path: str | None):
        store, base, snap, taken = await self._state(project_path)
        if base is None:
            return store, None, snap, [], False
        return store, base, snap, self._rows(store, base, snap, store.session()), taken

    def _listing(self, store: Store, base: dict[str, Any] | None, rows: list[dict[str, Any]],
                 taken: bool, full: bool) -> dict[str, Any]:
        if base is None:
            return {"project": store.project, "baseline_from": None,
                    "baseline_started_because": "", "count": 0, "changes": [],
                    "no_baseline": True, "note": NO_BASELINE % store.project}
        out = {"project": base.get("project") or store.project,
               "baseline_from": base["created"],
               "baseline_started_because": base.get("created_because") or "",
               "count": len(rows),
               "changes": [self._with_removed(store, self.public(r, full), r, full) for r in rows]}
        if taken:
            out["note"] = ("No review baseline was stored for this project, so one was taken "
                           "now. Nothing counts as changed yet.")
        return out

    @staticmethod
    def _with_removed(store: Store, out: dict[str, Any], row: dict[str, Any],
                      full: bool) -> dict[str, Any]:
        # What a removed object held is only in the store.
        if full and row["change"] == "removed":
            out["before"] = store.get_content(row["_old"])
        return out

    async def changes(self, project_path: str | None = None, full: bool = False) -> dict[str, Any]:
        """The objects that differ from the baseline. Reads CODESYS afresh;
        changes nothing in the project. Each row has `id` and `hash`, which
        accept() and revert() take back."""
        async with self._one_at_a_time():
            store, base, _snap, rows, taken = await self._fresh(project_path)
        return self._listing(store, base, rows, taken, full)

    async def look(self, project_path: str | None = None) -> dict[str, Any]:
        """What the review page shows, from one fresh read: the list of
        changes with the full content before and after, and under
        `objects` every object that carries text or a diagram, changed or
        not, with the `hash` of what it holds. Changes nothing in the
        project."""
        async with self._one_at_a_time():
            store, base, snap, rows, taken = await self._fresh(project_path)
        out = self._listing(store, base, rows, taken, True)
        changed = {r["id"]: r for r in rows}
        objects = []
        contents = {}
        for o in snap["objects"]:
            row = changed.get(o["guid"])
            kept = (base or {"objects": {}})["objects"].get(o["guid"]) or {}
            mark = row["hash"] if row else kept.get("hash")
            if base is None:
                # Nothing is kept to show it from: what was read goes along.
                contents[o["guid"]] = {key: o.get(key) for key in PARTS}
                mark = content_hash(contents[o["guid"]])
            objects.append({"id": o["guid"], "path": o["path"], "name": o.get("name") or "",
                            "parent": o.get("parent") or "", "kind": o.get("kind") or "",
                            "change": row["change"] if row else None, "hash": mark})
        out["objects"] = objects
        if base is None:
            out["contents"] = contents
        out["folder"] = store.folder.name
        # The folders reverts of this project were written down under: this
        # one, and those the baseline was carried over from.
        out["folders"] = [store.folder.name] + list((base or {}).get("carried_from") or [])
        return out

    def kept(self, project: str, ident: str) -> dict[str, Any] | None:
        """What the baseline holds for one object: {declaration,
        implementation, xml}. None when the baseline has no such object.
        Reads the store only, not CODESYS."""
        store = Store(self.workdir, project)
        base = store.load()
        entry = (base or {"objects": {}})["objects"].get(str(ident).lower())
        return None if entry is None else store.get_content(entry)

    # -- accept --
    @staticmethod
    def _pick(rows: list[dict[str, Any]], ident: str, shown: str | None) -> dict[str, Any]:
        row = next((r for r in rows if r["id"] == str(ident).lower()), None)
        if row is None:
            raise ReviewError(
                "ReviewChanged",
                "%s is not in the list of changes any more: it is as the baseline has it, or "
                "it was replaced by another object. Nothing was done. Load the list again."
                % ident, id=ident)
        if row["hash"] != shown:
            raise ReviewError(
                "ReviewChanged",
                "%s was changed after the list was shown, so this is not what was looked at. "
                "Nothing was done. Load the list again and decide on what it shows now."
                % row["path"], id=ident, path=row["path"], hash_now=row["hash"])
        return row

    def _accept_rows(self, store: Store, base: dict[str, Any], rows: list[dict[str, Any]],
                     by: str) -> list[dict[str, Any]]:
        objects = dict(base["objects"])
        done = []
        for row in rows:
            o, n = row["_old"], row["_now"]
            if o is not None:
                objects.pop(o["guid"], None)
            if n is not None:
                if n.get("same"):
                    entry = dict(o, guid=n["guid"], path=n["path"], name=n["name"],
                                 parent=n.get("parent") or "", accepted=_now(), accepted_by=by)
                else:
                    entry = _entry(store, n, by)
                objects[n["guid"]] = entry
            done.append({"id": row["id"], "path": row["path"], "change": row["change"],
                         "from_hash": row["baseline_hash"], "to_hash": row["hash"]})
        store.save(dict(base, objects=objects))
        for item in done:
            line = {k: v for k, v in item.items() if k != "id"}
            journal_append(self.workdir, dict(line, object_id=item["id"], who="person", via=by,
                                              action="accept", project=base.get("project")))
        return done

    async def accept(self, items: list[dict[str, Any]], by: str,
                     project_path: str | None = None) -> dict[str, Any]:
        """Move the baseline to what these objects hold now. `items` is a
        list of {id, hash} from changes(). All or none: if one of them is
        not as its row showed it, nothing is accepted."""
        if not items:
            raise ReviewError("ValidationError", "accept: 'items' is a list of {id, hash}.")
        async with self._one_at_a_time():
            store, base, _snap, rows, _taken = await self._fresh(project_path)
            if base is None:
                raise self._no_baseline(store, "Nothing was accepted.")
            picked = [self._pick(rows, item.get("id"), item.get("hash")) for item in items]
            done = self._accept_rows(store, base, picked, by)
        return {"accepted": done, "left_to_review": len(rows) - len(done)}

    async def accept_all(self, items: list[dict[str, Any]], by: str,
                         project_path: str | None = None) -> dict[str, Any]:
        """Accept every change. `items` is the whole list the person was
        shown, as {id, hash} of each row. Nothing is accepted unless the
        list now is that list: no row more, none less, and every object
        still holding what its row showed."""
        if not isinstance(items, list) or any(not isinstance(i, dict) for i in items):
            raise ReviewError("ValidationError",
                              "accept_all: 'items' is the list of {id, hash} that was shown.")
        async with self._one_at_a_time():
            store, base, _snap, rows, _taken = await self._fresh(project_path)
            if base is None:
                raise self._no_baseline(store, "Nothing was accepted.")
            shown = {str(i.get("id")).lower() for i in items}
            if len(shown) != len(items):
                raise ReviewError("ValidationError",
                                  "accept_all: an id is in 'items' twice. Nothing was accepted.")
            unseen = [r["path"] for r in rows if r["id"] not in shown]
            if unseen:
                raise ReviewError(
                    "ReviewChanged",
                    "There are %d changes now and %d were shown. Not shown: %s. Nothing was "
                    "accepted. Load the list again."
                    % (len(rows), len(items), ", ".join(unseen[:5])), count_now=len(rows))
            picked = [self._pick(rows, item.get("id"), item.get("hash")) for item in items]
            done = self._accept_rows(store, base, picked, by) if picked else []
        return {"accepted": done, "left_to_review": 0}

    # -- revert and undo --
    async def _put_text(self, project_path: str | None, obj: dict[str, Any],
                        expect: dict[str, Any], to: dict[str, Any]) -> dict[str, Any]:
        args: dict[str, Any] = {
            "guid": obj["guid"], "path": obj["path"],
            "expect": {k: expect[k] for k in ("declaration", "implementation")
                       if expect.get(k) is not None},
            "to": {k: to[k] for k in ("declaration", "implementation") if to.get(k) is not None},
        }
        if project_path:
            args["project_path"] = project_path
        out = await self._call("review.put_text", args, timeout=120.0)
        if not out.get("applied"):
            reason = out.get("reason")
            if reason == "changed":
                raise ReviewError(
                    "ReviewChanged",
                    "The %s of %s was changed after it was read, so nothing was written. "
                    "Load the list again." % (out.get("part"), obj["path"]), path=obj["path"])
            raise ReviewError(
                "ReviewNotPossible",
                "%s %s. Nothing was written. Load the list again."
                % (obj["path"], "is not in the project any more" if reason == "missing"
                   else "has no %s to write to" % out.get("part")), path=obj["path"])
        return out

    async def _put_diagram(self, project_path: str | None, obj: dict[str, Any],
                           content: dict[str, Any], digest: str | None = None) -> dict[str, Any]:
        """A diagram through the checked import: held, compared with what
        was sent, taken back when CODESYS kept anything else.

        The kept export is read into the form the write tools take and
        written by the write tool of its language, the same way the
        assistant writes a diagram. CODESYS does not import every file it
        exports (SP19 and SP20 refuse their own ladder export), and it
        imports what these tools write. plcopen.parse only calls a diagram
        `editable` when writing its form gives the same diagram, element
        for element. A diagram the form cannot hold is sent as the export
        itself, without the objects under it. Where CODESYS refuses that
        file the revert fails and the program stays as it is. Seen live:
        SP22 imports its ladder export, SP19 and SP20 do not.

        `digest` is the mark the object had when it was read. The write is
        refused in CODESYS, with nothing changed, when the object there no
        longer has that mark: a write of the assistant that came in
        between is not written over. Text has the same guard in
        review.put_text.
        """
        from .tools import REGISTRY, graph
        xml = content["xml"]
        language = language_of(xml)
        same = _same_function(language)
        if same is None:
            raise ReviewError("ReviewNotPossible",
                              "The diagram of %s is in a language that cannot be compared "
                              "element for element, so it is not written. Nothing was changed."
                              % obj["path"], path=obj["path"])
        args: dict[str, Any] = {"name": obj["name"], "parent": obj["parent"], "overwrite": True}
        if digest:
            args["expect_digest"] = digest
        if content.get("declaration") is not None:
            args["declaration"] = content["declaration"]
        if project_path:
            args["project_path"] = project_path
        ctx = SimpleNamespace(ipc=self.ipc)
        try:
            form = plcopen.parse(xml)
        except plcopen.DiagramError:
            form = {}
        # The write tools make programs and function blocks. A function
        # goes as its export.
        written = _WRITE_FORM.get(language) if form.get("editable") and form.get("type") in (
            "program", "function_block") else None
        if written is not None and form.get(written[1]) is not None:
            tool, key, argument = written
            args[argument] = form[key]
            args["type"] = form["type"]
            if language == "SFC" and form.get("flags"):
                args["flags"] = form["flags"]
            out = json.loads(await REGISTRY.get(tool).handler(ctx, args))
        else:
            try:
                sent = diagram_only(xml)
            except ValueError as exc:
                raise ReviewError(
                    "ReviewNotPossible",
                    "The diagram of %s could not be separated from the methods and "
                    "properties that were under it (%s), so it is not written. Nothing was "
                    "changed." % (obj["path"], exc), path=obj["path"])
            out = json.loads(await graph._send(ctx, args, sent, same, [], "diagram"))
        if out.get("status") != "ok":
            lines = [ln.strip() for ln in str(out.get("error") or "").splitlines() if ln.strip()]
            extra = {k: out[k] for k in ("differences", "taken_back") if k in out}
            why = lines[-1] if lines else "CODESYS gave no reason."
            for prefix in ("RuntimeError: ", "Exception: "):
                if why.startswith(prefix):
                    why = why[len(prefix):]
            if "was changed after it was read" in why:
                raise ReviewError(
                    "ReviewChanged",
                    "%s was changed after it was read, so nothing was written. Load the "
                    "list again." % obj["path"], path=obj["path"])
            if "does not use as Structured Text step code" in why:
                why += (" Here the chart is the one that is put back: it comes with an action "
                        "that none of its steps uses, and such an action is also an object "
                        "under the program. This version cannot put that chart back.")
            raise ReviewError(
                "ReviewWriteFailed",
                "The diagram of %s was not put back. %s" % (obj["path"], why),
                path=obj["path"], **extra)
        return dict(out.get("data") or {})

    async def _put(self, project_path: str | None, obj: dict[str, Any],
                   now: dict[str, Any], to: dict[str, Any]) -> dict[str, Any]:
        """Write `to` over an object that holds `now`. Returns what the
        write answered."""
        if to.get("xml") is not None:
            return await self._put_diagram(project_path, obj, to, obj.get("digest"))
        if now.get("xml") is not None:
            raise ReviewError(
                "ReviewNotPossible",
                "%s has a diagram now and what would be put back is text. This version "
                "cannot put text back over a diagram. Nothing was changed." % obj["path"],
                path=obj["path"])
        return await self._put_text(project_path, obj, now, to)

    async def _read_one(self, project_path: str | None, guid: str | None,
                        path: str) -> dict[str, Any] | None:
        """One object as it is now: by guid, or the object at that path."""
        snap = await self._snapshot(project_path, only=[x for x in (guid, path) if x])
        found = [o for o in snap["objects"] if guid and o["guid"] == guid] or \
                [o for o in snap["objects"] if o["path"].lower() == path.lower()]
        return found[0] if found else None

    async def revert(self, ident: str, shown_hash: str, by: str,
                     project_path: str | None = None) -> dict[str, Any]:
        """Put the baseline text or diagram of one changed object back.

        `ident` and `shown_hash` are `id` and `hash` of the row. Refused,
        with nothing changed, when the object is no longer as the row
        showed it. What is replaced is kept: the result has `journal_id`,
        which undo() takes.
        """
        async with self._one_at_a_time():
            store, base, _snap, rows, _taken = await self._fresh(project_path)
            if base is None:
                raise self._no_baseline(store, "Nothing was changed.")
            row = self._pick(rows, ident, shown_hash)
            if not row["can_revert"]:
                raise ReviewError("ReviewNotPossible",
                                  "%s cannot be reverted. %s Nothing was changed."
                                  % (row["path"], row["cannot_revert_because"]),
                                  path=row["path"])
            before, after, n = row["_before"], row["_after"], row["_now"]
            # What is replaced is stored, and the step written down, before
            # anything is written: a revert without its record is not taken.
            kept = store.put_content(after)
            start = journal_append(self.workdir, {
                "who": "person", "via": by, "action": "revert", "state": "started",
                "project": base.get("project"), "object_id": n["guid"],
                "path": row["path"], "name": n["name"], "parent": n.get("parent") or "",
                "folder": store.folder.name, "from_hash": row["hash"],
                "baseline_hash": row["baseline_hash"], "replaced": kept}, must=True)
            try:
                answer = await self._put(project_path, n, after, before)
            except ReviewError as exc:
                journal_append(self.workdir, {"who": "person", "via": by, "action": "revert",
                                              "state": "failed", "of": start, "path": row["path"],
                                              "message": str(exc)})
                raise
            except BaseException as exc:
                # No answer: a timeout, CODESYS gone, the request given up.
                # The write may have been made. That is written down, so
                # the step does not look as if it never started.
                journal_append(self.workdir, {
                    "who": "person", "via": by, "action": "revert", "state": "unknown",
                    "of": start, "path": row["path"],
                    "message": "%s: %s" % (type(exc).__name__, str(exc)[:500])})
                raise
            done = await self._after_write(project_path, n, before, start, by, "revert")
        out = {"reverted": row["path"], "journal_id": start, "parts": row["parts"]}
        out.update(done)
        for key in ("warnings", "kept", "removed_with_old_chart"):
            if answer.get(key):
                out[key] = list(out.get(key) or []) + list(answer[key]) \
                    if key == "warnings" else answer[key]
        return out

    async def _after_write(self, project_path: str | None, obj: dict[str, Any],
                           wanted: dict[str, Any], start: str | None, by: str,
                           action: str) -> dict[str, Any]:
        """Read the object again, check that it holds what was put back,
        and write the end of the step into the journal."""
        out: dict[str, Any] = {}
        entry: dict[str, Any] = {"who": "person", "via": by, "action": action, "state": "done",
                                 "of": start, "path": obj["path"]}
        now, problem = None, "it is not in the project"
        for attempt in range(max(1, int(self.reread_tries))):
            try:
                now = await self._read_one(project_path, None, obj["path"])
                problem = "it is not in the project"
                break
            except ReviewError as exc:
                problem = str(exc)
                if exc.kind != "ReviewBusy" or attempt + 1 >= self.reread_tries:
                    break
                await asyncio.sleep(self.reread_wait_s)
            except BaseException as exc:
                # The write was made. Its end is still written down.
                entry.update(state="unknown", verified=False,
                             message="%s: %s" % (type(exc).__name__, str(exc)[:500]))
                if wanted.get("xml") is None:
                    entry.update(to_hash=content_hash(wanted), to_id=obj["guid"],
                                 to_hash_assumed=True)
                journal_append(self.workdir, entry)
                raise
        if now is None:
            out["warnings"] = ["The object could not be read again after the write (%s)."
                               % problem]
            if wanted.get("xml") is None:
                # CODESYS answered that the text was written. The mark of
                # what was written stands in for the read, and is noted as
                # such. Undo reads the object and compares before it
                # writes, so a wrong mark refuses the undo and loses nothing.
                entry.update(to_hash=content_hash(wanted), to_id=obj["guid"],
                             to_hash_assumed=True)
        if now is not None:
            content = {key: now.get(key) for key in PARTS}
            entry.update(to_hash=content_hash(content), to_id=now["guid"])
            out.update(id=now["guid"], hash=entry["to_hash"])
            wrong = [key for key in ("declaration", "implementation")
                     if wanted.get(key) is not None and _norm(wanted[key]) != _norm(content[key])]
            if wanted.get("xml") is not None and (
                    content["xml"] is None or body_differences(wanted["xml"], content["xml"])):
                wrong.append("diagram")
            out["verified"] = not wrong
            if wrong:
                out.setdefault("warnings", []).append(
                    "After the write the %s of %s is not what was put back. Look at the object."
                    % (" and ".join(wrong), obj["path"]))
        else:
            out["verified"] = False
        entry["verified"] = out["verified"]
        if journal_append(self.workdir, entry) is None:
            out.setdefault("warnings", []).append(
                "The %s was done, and its end could not be written to the journal, so it "
                "cannot be undone from here." % action)
        return out

    async def undo(self, journal_id: str, by: str,
                   project_path: str | None = None) -> dict[str, Any]:
        """Take a revert back: what the revert replaced is written again.
        Refused, with nothing changed, when the object is no longer as the
        revert left it."""
        entries = journal_read(self.workdir, None)
        start = next((e for e in entries if e.get("id") == journal_id
                      and e.get("action") == "revert" and e.get("state") == "started"), None)
        if start is None:
            raise ReviewError("ReviewNotPossible",
                              "No revert has the journal id %s. Nothing was changed. The "
                              "journal lists the reverts." % journal_id)
        ends = [e for e in entries if e.get("of") == journal_id and e.get("action") == "revert"]
        end = ends[-1] if ends else None
        if end is not None and end.get("state") == "failed":
            raise ReviewError("ReviewNotPossible",
                              "The revert %s of %s did not finish%s, so there is nothing to "
                              "undo. Nothing was changed."
                              % (journal_id, start.get("path"),
                                 ": %s" % end.get("message") if end.get("message") else ""))
        if any(e.get("action") == "undo" and e.get("of") == journal_id
               and e.get("state") == "done" for e in entries):
            raise ReviewError("ReviewNotPossible",
                              "The revert %s of %s was undone already. Nothing was changed."
                              % (journal_id, start.get("path")))
        # A revert whose end was not written down, or was written down
        # without the mark of what it left: the write got no answer, or the
        # object could not be read again. Whether it was made is read from
        # the object itself, below.
        sure = end is not None and end.get("state") == "done" and bool(end.get("to_hash"))
        async with self._one_at_a_time():
            first = await self._snapshot(project_path, only=[])
            store = Store(self.workdir, first["project"])
            if store.folder.name != start.get("folder"):
                base = store.load()
                if start.get("folder") not in ((base or {}).get("carried_from") or []):
                    raise ReviewError(
                        "ReviewNotPossible",
                        "The revert %s was made in another project (%s). Open that project "
                        "to undo it. Nothing was changed." % (journal_id, start.get("project")))
            now = await self._read_one(project_path, (end or {}).get("to_id"), start["path"])
            if now is None:
                raise ReviewError("ReviewChanged",
                                  "%s is not in the project any more. Nothing was changed."
                                  % start["path"], path=start["path"])
            content = {key: now.get(key) for key in PARTS}
            holds = content_hash(content)
            if holds == start.get("from_hash"):
                # The object holds what an undo would write: the revert
                # was not made, or an undo that got no answer was.
                journal_append(self.workdir, {
                    "who": "person", "via": by, "action": "undo", "state": "done",
                    "of": journal_id, "path": now["path"], "to_hash": holds,
                    "to_id": now["guid"], "verified": True,
                    "note": "the object already held what the revert was to replace"})
                return {"undone": now["path"], "journal_id": None, "verified": True,
                        "id": now["guid"], "hash": holds, "nothing_to_write": True,
                        "warnings": ["%s already holds what the revert was to replace, so "
                                     "nothing was written." % now["path"]]}
            left = end["to_hash"] if sure else start.get("baseline_hash")
            if holds != left:
                if sure:
                    why = "%s was changed after the revert, and undoing the revert would " \
                          "lose that." % now["path"]
                else:
                    why = ("The revert %s of %s got no answer from CODESYS%s, and the object "
                           "now holds neither what the revert was to put back nor what it "
                           "was to replace. Undoing would write over that."
                           % (journal_id, now["path"],
                              " (%s)" % end.get("message") if end and end.get("message") else ""))
                raise ReviewError(
                    "ReviewChanged",
                    "%s Nothing was changed. What the revert replaced is still kept: "
                    "replaced_text() returns it." % why, path=now["path"])
            replaced = store.get_content(start["replaced"])
            begun = journal_append(self.workdir, {
                "who": "person", "via": by, "action": "undo", "state": "started",
                "of": journal_id, "path": now["path"], "from_hash": left}, must=True)
            try:
                answer = await self._put(project_path, now, content, replaced)
            except ReviewError as exc:
                journal_append(self.workdir, {"who": "person", "via": by, "action": "undo",
                                              "state": "failed", "of": journal_id,
                                              "path": now["path"], "message": str(exc)})
                raise
            except BaseException as exc:
                journal_append(self.workdir, {
                    "who": "person", "via": by, "action": "undo", "state": "unknown",
                    "of": journal_id, "path": now["path"],
                    "message": "%s: %s" % (type(exc).__name__, str(exc)[:500])})
                raise
            done = await self._after_write(project_path, now, replaced, journal_id, by, "undo")
        out = {"undone": now["path"], "journal_id": begun}
        out.update(done)
        for key in ("warnings", "kept", "removed_with_old_chart"):
            if answer.get(key):
                out[key] = list(out.get(key) or []) + list(answer[key]) \
                    if key == "warnings" else answer[key]
        return out

    def replaced_text(self, journal_id: str) -> dict[str, Any]:
        """What a revert replaced: {declaration, implementation, xml}."""
        start = next((e for e in journal_read(self.workdir, None)
                      if e.get("id") == journal_id and e.get("action") == "revert"
                      and e.get("state") == "started"), None)
        if start is None:
            raise ReviewError("ReviewNotPossible", "No revert has the journal id %s." % journal_id)
        folder = self.workdir / STORE / str(start.get("folder"))
        store = Store.__new__(Store)
        store.workdir, store.project, store.folder = self.workdir, start.get("project") or "", folder
        return store.get_content(start["replaced"])

    def journal(self, n: int = 50) -> list[dict[str, Any]]:
        """The last `n` journal lines, oldest first."""
        return journal_read(self.workdir, n)
