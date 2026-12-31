"""Development host for the workspace page: a recorded project in place of
CODESYS.

    mcptoolkit-for-codesys-dashboard --fixture tests/fixtures/workspace/plant.json

FixtureIpc answers the commands the page sends (dashboard.PAGE_OPS) from a
project that is read from a JSON file, and keeps what the page writes in
memory. It is what the host tests run the page against, and a way to look
at the page with no CODESYS on the computer. Nothing real is behind it.

The fixture file
----------------
    project          a file name for the project
    objects          the objects with text or a diagram: `path`,
                     `declaration`, `implementation`, or `xml_file` for a
                     body in a graphical language (an export recorded from
                     CODESYS, named from the folder of the fixture)
    other_objects    paths of objects without text, for the tree
    build            what build.messages answers
    assistant        changes to play as if the assistant had made them,
                     each with the `tool` and what it was `about` for the
                     journal, and one of `set` (new text or a new diagram
                     for a path), `add` (a new object) or `remove` (a path)
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import review
from .schemas import Result

_DATES = re.compile(r"\b(creationDateTime|modificationDateTime)\s*=\s*\"[^\"]*\"")
_KINDS = ("FUNCTION_BLOCK", "FUNCTION", "PROGRAM", "METHOD", "PROPERTY", "INTERFACE", "TYPE",
          "VAR_GLOBAL")


def _kind(declaration: str | None) -> str:
    for line in (declaration or "").splitlines():
        word = line.strip().split(" ")[0].split("(")[0].upper()
        if word in _KINDS:
            return word
        if word and not word.startswith(("{", "//", "(*")):
            break
    return ""


def _digest(row: dict[str, Any]) -> str:
    """The mark the watcher gives an object (scripts/handlers/review_h.py)."""
    m = hashlib.md5()
    for key in ("declaration", "implementation", "xml"):
        value = row.get(key)
        if value is None:
            m.update(b"-")
            continue
        if key == "xml":
            value = _DATES.sub("", value)
        m.update(b"+")
        m.update(value.encode("utf-8"))
        m.update(b"\x00")
    return m.hexdigest()


class FixtureIpc:
    """A recorded project that answers like the watcher."""

    plc_policy = None
    busy = False

    def __init__(self, fixture: Path | str, workdir: Path | str):
        self.file = Path(fixture).resolve()
        try:
            self.data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SystemExit("The fixture %s could not be read: %s" % (self.file, exc))
        self.workdir = Path(workdir).resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.project = str(self.workdir / (self.data.get("project") or "Fixture.project"))
        self.objects: list[dict[str, Any]] = [self._object(o) for o in self.data.get("objects") or []]
        self.others: list[str] = list(self.data.get("other_objects") or [])
        self.build: dict[str, Any] = dict(self.data.get("build") or
                                          {"errors": 0, "warnings": 0, "messages": []})
        self.steps: list[dict[str, Any]] = list(self.data.get("assistant") or [])
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.held: dict[str, Any] = {}
        # Set by a test: the name of a program a server holds for comparison.
        self.held_by_another: str | None = None
        # Set by a test: what CODESYS makes of a diagram it is sent.
        self.kept_as = lambda xml: xml
        self._lock = threading.Lock()
        self.beat()

    # -- the project --
    def _object(self, given: dict[str, Any]) -> dict[str, Any]:
        path = given["path"].strip("/")
        row = {"path": path, "name": path.rsplit("/", 1)[-1],
               "parent": path.rsplit("/", 1)[0] if "/" in path else "",
               "declaration": given.get("declaration"),
               "implementation": given.get("implementation"), "xml": None,
               "guid": given.get("guid") or str(uuid.uuid5(uuid.NAMESPACE_URL, "fixture:" + path))}
        if given.get("xml_file"):
            row["xml"] = (self.file.parent / given["xml_file"]).read_text(encoding="utf-8")
            row["implementation"] = None
        elif given.get("xml") is not None:
            row["xml"], row["implementation"] = given["xml"], None
        row["kind"] = given.get("kind") or _kind(row["declaration"])
        return row

    def find(self, path: str) -> dict[str, Any] | None:
        path = path.strip("/").lower()
        return next((o for o in self.objects if o["path"].lower() == path), None)

    def beat(self) -> None:
        """Look alive: the files the status reads."""
        now = time.time()
        for name, record in (("watcher.ready", {"pid": os.getpid(), "ts": getattr(self, "_since", now),
                                                "ops": sorted(self._ops())}),
                             ("watcher.heartbeat", {"pid": os.getpid(), "ts": now, "state": "idle"})):
            path = self.workdir / name
            tmp = path.with_name(name + ".tmp")
            with contextlib.suppress(OSError):
                tmp.write_text(json.dumps(record), encoding="utf-8")
                os.replace(tmp, path)
        self._since = getattr(self, "_since", now)

    def alive(self) -> bool:
        return True

    @contextlib.asynccontextmanager
    async def together(self):
        yield self

    # -- the assistant, played --
    def step(self) -> dict[str, Any] | None:
        """Apply the next recorded change of the assistant and write it
        into the journal, as the server does after a tool call."""
        with self._lock:
            if not self.steps:
                return None
            step = self.steps.pop(0)
            if step.get("set"):
                change = step["set"]
                obj = self.find(change["path"])
                if obj is None:
                    raise SystemExit("The fixture changes %s, which it does not have." % change["path"])
                new = self._object(dict({"path": obj["path"], "declaration": obj["declaration"],
                                         "implementation": obj["implementation"], "xml": obj["xml"],
                                         "guid": obj["guid"]}, **change))
                if new["xml"] is not None and new["xml"] != obj["xml"]:
                    # A graphical write replaces the object: a new guid.
                    new["guid"] = str(uuid.uuid4())
                self.objects[self.objects.index(obj)] = new
            elif step.get("add"):
                self.objects.append(self._object(step["add"]))
            elif step.get("remove"):
                gone = step["remove"].strip("/").lower()
                self.objects = [o for o in self.objects if o["path"].lower() != gone
                                and not o["path"].lower().startswith(gone + "/")]
            if step.get("build"):
                self.build = dict(step["build"])
        review.note_tool(self.workdir, step.get("tool") or "codesys.pou.write",
                         step.get("about") or {}, "ok")
        return step

    def play(self, pace: float = 0.0) -> None:
        """Play every recorded change, `pace` seconds apart."""
        if pace <= 0:
            while self.step() is not None:
                pass
            return

        def run() -> None:
            while True:
                time.sleep(pace)
                if self.step() is None:
                    return
        threading.Thread(target=run, name="fixture-assistant", daemon=True).start()

    # -- the commands --
    def _ops(self) -> dict[str, Any]:
        return {"review.snapshot": self._snapshot, "review.put_text": self._put_text,
                "pou.write_diagram": self._write_diagram, "pou.finish_diagram": self._finish,
                "pou.interface": lambda args: {"types": {}, "unknown": list(args.get("types") or [])},
                "project.tree": self._tree, "build.messages": lambda args: dict(self.build)}

    async def call(self, op: str, args: dict | None = None, timeout_s: float = 120.0) -> Result:
        args = dict(args or {})
        self.calls.append((op, dict(args)))
        fn = self._ops().get(op)
        if fn is None:
            return Result(id="fixture", status="error", error="Unknown op: %r" % op,
                          error_kind="UnknownOp")
        if args.pop("_yield", False) and self.held_by_another:
            return Result(id="fixture", status="error", error_kind="WriteHeld", error=(
                "A write of %s is held in CODESYS while it is compared with what was sent, so "
                "this command was not run. Nothing was changed. Try again in a few seconds."
                % self.held_by_another))
        try:
            with self._lock:
                data = fn(args)
        except Exception as exc:  # noqa: BLE001 -- the watcher answers a failure the same way
            return Result(id="fixture", status="error", error="RuntimeError: %s" % exc,
                          error_kind="HandlerException")
        return Result(id="fixture", status="ok", data=data)

    def _row(self, obj: dict[str, Any]) -> dict[str, Any]:
        row = {k: obj[k] for k in ("guid", "path", "name", "parent", "kind", "declaration",
                                   "implementation", "xml")}
        row["digest"] = _digest(row)
        return row

    def _snapshot(self, args: dict[str, Any]) -> dict[str, Any]:
        known = args.get("known") or {}
        only = args.get("only")
        wanted = None if only is None else [str(x).lower() for x in only]
        rows = []
        for obj in self.objects:
            if wanted is not None and obj["guid"] not in wanted and obj["path"].lower() not in wanted:
                continue
            row = self._row(obj)
            if known.get(obj["guid"]) == row["digest"]:
                row = {k: row[k] for k in ("guid", "path", "name", "parent", "kind", "digest")}
                row["same"] = True
            rows.append(row)
        return {"project": self.project, "objects": rows}

    def _put_text(self, args: dict[str, Any]) -> dict[str, Any]:
        obj = next((o for o in self.objects if o["guid"] == str(args.get("guid") or "").lower()), None) \
            or (self.find(args["path"]) if args.get("path") else None)
        if obj is None:
            return {"applied": False, "reason": "missing", "object": args.get("path")}
        expect, to = args.get("expect") or {}, args.get("to") or {}
        for key in ("declaration", "implementation"):
            if key in expect and (obj[key] or "").replace("\r\n", "\n") != \
                    expect[key].replace("\r\n", "\n"):
                return {"applied": False, "reason": "changed", "part": key, "object": obj["path"]}
            if to.get(key) is not None and obj[key] is None:
                return {"applied": False, "reason": "no_text", "part": key, "object": obj["path"]}
        written = []
        for key in ("declaration", "implementation"):
            if to.get(key) is not None and to[key] != obj[key]:
                obj[key] = to[key].replace("\r\n", "\n")
                written.append(key)
        return {"applied": True, "object": obj["path"], "written": written, "guid": obj["guid"]}

    def _write_diagram(self, args: dict[str, Any]) -> dict[str, Any]:
        parent = str(args.get("parent") or "").strip("/")
        at = next((o for o in self.objects if o["name"].lower() == str(args["name"]).lower()
                   and (o["parent"].lower() == parent.lower()
                        or o["parent"].lower().endswith("/" + parent.lower()))), None)
        if at is None:
            raise RuntimeError("%s is not under %s in the fixture." % (args["name"], parent))
        if not args.get("overwrite"):
            raise RuntimeError("%s exists already." % args["name"])
        if args.get("expect_digest") and self._row(at)["digest"] != args["expect_digest"]:
            # As scripts/handlers/graph_h.py answers it.
            raise RuntimeError("%s was changed after it was read, so it is not what was "
                               "looked at. Nothing was written." % args["name"])
        old = dict(at)
        at.update(xml=self.kept_as(args["xml"]), implementation=None, guid=str(uuid.uuid4()))
        if args.get("declaration") is not None:
            at["declaration"] = args["declaration"]
        out = {"imported": at["name"], "xml": at["xml"], "warnings": []}
        if args.get("hold"):
            self.held[args["hold"]] = (at, old)
            out["held"] = args["hold"]
        return out

    def _finish(self, args: dict[str, Any]) -> dict[str, Any]:
        pair = self.held.pop(args.get("token"), None)
        if pair is None:
            raise RuntimeError("No write is held under this token.")
        at, old = pair
        if args.get("commit"):
            return {"imported": at["name"], "kept": True, "warnings": []}
        at.clear()
        at.update(old)
        return {"clean": True, "state": "The program that was there before is in place again."}

    def _tree(self, args: dict[str, Any]) -> dict[str, Any]:
        root: dict[str, Any] = {}
        guids = {o["path"].lower(): o["guid"] for o in self.objects}
        for path in self.others + [o["path"] for o in self.objects]:
            at = root
            for name in path.strip("/").split("/"):
                at = at.setdefault(name, {})

        def grow(level: dict[str, Any], above: str) -> list[dict[str, Any]]:
            out = []
            for name, below in level.items():
                path = "%s/%s" % (above, name) if above else name
                node = {"name": name, "type": "", "is_folder": False,
                        "guid": guids.get(path.lower())
                        or str(uuid.uuid5(uuid.NAMESPACE_URL, "fixture:" + path))}
                if below:
                    node["children"] = grow(below, path)
                out.append(node)
            return out
        return {"tree": grow(root, ""), "max_depth": int(args.get("max_depth") or 3)}
