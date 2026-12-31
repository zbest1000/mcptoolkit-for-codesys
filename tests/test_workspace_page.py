"""The workspace page: every route, every refusal, and what keeps it safe.

The page (mcptoolkit_for_codesys/dashboard.py) runs here against the
development host, a recorded project in place of CODESYS
(mcptoolkit_for_codesys/devhost.py, tests/fixtures/workspace/plant.json),
and against the real watcher handlers on stand-in objects. No browser is
used: the tests speak HTTP to a server on a free port of 127.0.0.1.
"""
from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import dashboard, devhost, diagram_svg, pause, review, workspace_page
from mcptoolkit_for_codesys.dashboard import (
    PAGE_OPS, ROUTES, TOKEN_HEADER, PageIpc, Workspace, WorkspaceServer, diff_ops, st_lines,
)
from mcptoolkit_for_codesys.schemas import Result
from mcptoolkit_for_codesys.tools import REGISTRY

from .test_pause_and_review import FB_DECL, NEW, OLD, edit, site  # noqa: F401 -- `site` is a fixture
from .test_safe_diagram_import import world  # noqa: F401 -- the fixture `site` builds on

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "workspace" / "plant.json"
DIAGRAMS = HERE / "fixtures" / "diagrams"
PACKAGE = Path(dashboard.__file__).resolve().parent
APP = "Device/Plc Logic/Application/"

GET_OPEN = ["/", "/index.html", "/app.js", "/app.css", "/favicon.ico", "/api/status"]
GET_TOKEN = ["/api/state", "/api/tree", "/api/object", "/api/diagram.svg", "/api/review",
             "/api/problems", "/api/journal"]
POST_TOKEN = ["/api/pause", "/api/review/accept", "/api/review/accept-all",
              "/api/review/revert", "/api/review/undo", "/api/review/baseline", "/api/refresh"]


def opened(ws):
    """The baseline, as the server takes it when a project is opened. The
    page never takes one by reading."""
    return ws._wait(ws.review.opened(), 60.0)


def shown(page):
    """What Accept all sends: the id and hash of every row the list shows."""
    return [{"id": r["id"], "hash": r["hash"]} for r in page.get("/api/review")[2]["changes"]]


class Page:
    """A workspace on a free port, and a way to ask it."""

    def __init__(self, workspace: Workspace, **kw):
        self.ws = workspace
        self.server = WorkspaceServer(workspace, **kw).start()
        self.port = self.server.port
        self.host = "127.0.0.1:%d" % self.port
        self.origin = "http://" + self.host

    def ask(self, method, path, body=None, token=True, headers=None, raw=None, host=None):
        """(status, headers, parsed body). `token` True sends the right one."""
        send = {"Host": self.host if host is None else host}
        if token is True:
            send[TOKEN_HEADER] = self.ws.token or ""
        elif token:
            send[TOKEN_HEADER] = token
        data = raw
        if method == "POST":
            send["Origin"] = self.origin
            send["Content-Type"] = "application/json"
            if data is None:
                data = json.dumps({} if body is None else body).encode("utf-8")
        for key, value in (headers or {}).items():
            if value is None:
                send.pop(key, None)
            else:
                send[key] = value
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            if data is not None and "Content-Length" not in send and not (headers or {}).get("no-length"):
                send["Content-Length"] = str(len(data))
            send.pop("no-length", None)
            for key, value in send.items():
                conn.putheader(key, value)
            conn.endheaders(data)
            res = conn.getresponse()
            payload = res.read()
            head = {k.lower(): v for k, v in res.getheaders()}
        finally:
            conn.close()
        if payload and "json" in head.get("content-type", ""):
            return res.status, head, json.loads(payload.decode("utf-8"))
        return res.status, head, payload

    def get(self, path, **kw):
        return self.ask("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.ask("POST", path, body, **kw)

    def row(self, name):
        rows = self.get("/api/review")[2]["changes"]
        return next(r for r in rows if r["name"] == name)

    def close(self):
        self.server.stop()


@pytest.fixture
def dev(tmp_path):
    """The development host with the assistant's recorded changes played."""
    fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
    ws = Workspace(tmp_path / "wd", fixture)
    opened(ws)
    assert ws.refresh_now() is True
    fixture.play()
    assert ws.refresh_now() is True
    page = Page(ws)
    page.fixture = fixture
    yield page
    page.close()


def texts(obj, part, side="now"):
    lines = next(t for t in obj["texts"] if t["part"] == part)[side]
    return "\n".join("".join(piece[1] for piece in line) for line in lines)


# --- every route --------------------------------------------------------------

class TestRoutes:
    def test_the_routes_are_this_list_and_no_other(self):
        assert sorted(ROUTES) == sorted(GET_OPEN + GET_TOKEN + POST_TOKEN)
        for path in GET_OPEN:
            assert (ROUTES[path].method, ROUTES[path].token) == ("GET", False), path
        for path in GET_TOKEN:
            assert (ROUTES[path].method, ROUTES[path].token) == ("GET", True), path
        for path in POST_TOKEN:
            assert (ROUTES[path].method, ROUTES[path].token) == ("POST", True), path

    def test_the_page_and_its_two_files(self, dev):
        for path, kind, part in (("/", "text/html", b"<title>CODESYS workspace</title>"),
                                 ("/index.html", "text/html", b'<script src="/app.js">'),
                                 ("/app.js", "text/javascript", b"X-Workspace-Token"),
                                 ("/app.css", "text/css", b".pill")):
            status, head, body = dev.get(path, token=False)
            assert status == 200 and head["content-type"].startswith(kind) and part in body, path
        assert dev.get("/favicon.ico", token=False)[0] == 200

    def test_status_is_what_the_watch_page_has_always_shown(self, dev):
        status, _head, body = dev.get("/api/status", token=False)
        assert status == 200
        for key in ("liveness", "pid", "heartbeat", "heartbeat_age_s", "ready_age_s", "ops_count",
                    "command_queue_depth", "pending_results", "dialogs", "log_tail"):
            assert key in body, key
        assert body["liveness"] == "healthy" and body["pid"] == os.getpid()
        # And the page still draws each of them.
        for word in ("'pid'", "'state'", "'busy op'", "'heartbeat age'", "'ready age'", "'ops'",
                     "'cmd queue'", "'pending results'", "log_tail", "dialog_count"):
            assert word in workspace_page.JS, word

    def test_state(self, dev):
        status, _head, body = dev.get("/api/state")
        assert status == 200
        assert body["project"]["name"] == "Plant.project"
        assert body["pause"] == {"paused": False}
        assert body["review_count"] == 5 and body["actions"] is True
        assert body["problems"] == {"errors": 1, "warnings": 1}
        assert body["mirror"]["problem"] == ""

    def test_follow_names_the_object_the_assistant_changed_last(self, dev):
        # The last call was a build, which is about no object: the object
        # is the one of the last call that names one.
        on = dev.get("/api/state")[2]["working_on"]
        assert on["tool"] == "codesys.build.build"
        assert on["path"] == APP + "Batch" and on["object_tool"] == "codesys.pou.write_sfc"
        assert on["id"] == dev.row("Batch")["id"]

    def test_tree_has_every_object_with_badges(self, dev):
        body = dev.get("/api/tree")[2]
        flat = {}

        def walk(nodes):
            for node in nodes:
                flat[node["path"]] = node
                walk(node["children"])
        walk(body["nodes"])
        assert flat[APP + "Task Configuration/MainTask"]["has_text"] is False
        assert flat[APP + "PLC_PRG"]["has_text"] is True and flat[APP + "PLC_PRG"]["change"] is None
        assert flat[APP + "FB_Pump"]["change"] == "changed"
        assert (flat[APP + "FB_Pump"]["errors"], flat[APP + "PLC_PRG"]["warnings"]) == (1, 1)
        assert flat[APP + "FB_Valve"]["change"] == "added"
        assert flat[APP + "FB_Pump/Reset"]["kind"] == "METHOD"
        assert [r["path"] for r in body["removed"]] == [APP + "Old_Helper"]
        assert body["problem"] == ""

    def test_object_with_text_before_and_after_and_the_diff(self, dev):
        row = dev.row("FB_Pump")
        status, _head, obj = dev.get("/api/object?id=" + row["id"])
        assert status == 200 and obj["change"] == "changed" and obj["hash"] == row["hash"]
        assert obj["can_revert"] is True and obj["parts"] == ["implementation"]
        assert "xFault := xFault OR rLevel < 8.0;" in texts(obj, "implementation")
        assert "xFault := rLevel < 5.0;" in texts(obj, "implementation", "before")
        impl = next(t for t in obj["texts"] if t["part"] == "implementation")
        ops = [op[0] for op in impl["diff"]]
        assert ops.count("-") == 1 and ops.count("+") == 3 and "~" in ops
        assert impl["added"] == [4, 5, 7]
        assert next(t for t in obj["texts"] if t["part"] == "declaration")["diff"] == []
        assert [(p["line"], p["part"]) for p in obj["problems"]] == [(8, "implementation")]
        assert row["lines"] == {"added": 3, "removed": 1}

    def test_object_that_is_as_accepted(self, dev):
        ident = next(n for n in _flat(dev.get("/api/tree")[2]["nodes"]) if n["name"] == "PLC_PRG")["id"]
        obj = dev.get("/api/object?id=" + ident)[2]
        assert obj["change"] is None and obj["diagram"] is None
        decl = next(t for t in obj["texts"] if t["part"] == "declaration")
        assert decl["before"] is None and decl["diff"] is None
        assert decl["now"][0] == [["k", "PROGRAM"], ["", " PLC_PRG"]]
        assert ["c", "// percent"] in decl["now"][4] and ["n", "T#2S"] in decl["now"][5]
        impl = next(t for t in obj["texts"] if t["part"] == "implementation")
        assert impl["now"][0] == [["c", "(* Main program: one pump,"]]
        assert impl["now"][1] == [["c", "   started by hand. *)"]]

    def test_added_and_removed_objects(self, dev):
        added = dev.get("/api/object?id=" + dev.row("FB_Valve")["id"])[2]
        assert added["change"] == "added" and added["can_revert"] is False
        assert "delete it in CODESYS" in added["cannot_revert_because"]
        assert texts(added, "implementation") == "xIsOpen := xOpen;\n"
        gone = dev.get("/api/object?id=" + dev.row("Old_Helper")["id"])[2]
        assert gone["change"] == "removed"
        assert texts(gone, "implementation", "before") == "Old_Helper := n * 2;\n"
        assert next(t for t in gone["texts"] if t["part"] == "implementation")["now"] is None

    @pytest.mark.parametrize("name, language, before, now", [
        ("Conveyor", "LD", "Start latches, stop releases", "Start with A or B latches"),
        ("Batch", "SFC", "Fill", "L2b"),
    ])
    def test_a_changed_diagram_is_drawn_before_and_after(self, dev, name, language, before, now):
        row = dev.row(name)
        obj = dev.get("/api/object?id=" + row["id"])[2]
        assert obj["diagram"]["now"]["language"] == language == row["language"]
        assert obj["diagram"]["before"]["language"] == language and obj["diagram_differences"]
        for side, word in (("now", now), ("before", before)):
            status, head, svg = dev.get("/api/diagram.svg?id=%s&side=%s" % (row["id"], side))
            assert status == 200 and head["content-type"].startswith("image/svg+xml")
            assert word in "".join(ET.fromstring(svg).itertext()), (side, word)

    @pytest.mark.parametrize("name, language, word", [("Mixer", "FBD", "TON"), ("Line", "CFC", "rsRun")])
    def test_an_unchanged_diagram_is_drawn(self, dev, name, language, word):
        ident = next(n for n in _flat(dev.get("/api/tree")[2]["nodes"]) if n["name"] == name)["id"]
        obj = dev.get("/api/object?id=" + ident)[2]
        assert obj["diagram"]["now"]["language"] == language and obj["diagram"]["before"] is None
        svg = dev.get("/api/diagram.svg?id=" + ident)[2]
        assert word in "".join(ET.fromstring(svg).itertext())
        assert dev.get("/api/diagram.svg?id=%s&side=before" % ident)[0] == 404

    def test_review_list(self, dev):
        body = dev.get("/api/review")[2]
        assert body["count"] == 5 and body["reverted"] == []
        assert {r["name"]: r["change"] for r in body["changes"]} == {
            "Batch": "changed", "Conveyor": "changed", "FB_Pump": "changed",
            "FB_Valve": "added", "Old_Helper": "removed"}
        # The list has no texts: they come with the object.
        assert all("before" not in r and "after" not in r for r in body["changes"])

    def test_problems_with_the_object_to_jump_to(self, dev):
        body = dev.get("/api/problems")[2]
        assert (body["errors"], body["warnings"]) == (1, 1)
        assert (body["problem"], body["note"]) == ("", "")
        error = body["messages"][0]
        assert error["object_id"] == dev.row("FB_Pump")["id"]
        assert (error["line"], error["part"]) == (8, "implementation")
        assert body["messages"][2]["object_id"] is None

    def test_journal(self, dev):
        entries = dev.get("/api/journal")[2]["entries"]
        assert [e["tool"] for e in entries if e["action"] == "tool"][-1] == "codesys.build.build"
        assert any(e["action"] == "baseline" for e in entries)

    def test_pause_and_resume(self, dev):
        status, _head, body = dev.post("/api/pause", {"on": True, "note": "wait for me"})
        assert status == 200 and body["paused"] is True
        state = pause.read(dev.ws.workdir)
        assert (state.held, state.note, state.by) == (True, "wait for me", "page")
        assert dev.get("/api/state")[2]["pause"]["note"] == "wait for me"
        assert pause.check(dev.ws.workdir, "codesys.pou.write") is not None
        status, _head, body = dev.post("/api/pause", {"on": False})
        assert status == 200 and body["paused"] is False
        assert pause.check(dev.ws.workdir, "codesys.pou.write") is None
        said = [(e["action"], e.get("via")) for e in review.journal_read(dev.ws.workdir, None)]
        assert ("pause", "page") in said and ("resume", "page") in said

    def test_accept_one(self, dev):
        row = dev.row("FB_Valve")
        status, _head, body = dev.post("/api/review/accept", {"id": row["id"], "hash": row["hash"]})
        assert status == 200 and body["ok"] is True and "4 left to review" in body["message"]
        assert "FB_Valve" not in [r["name"] for r in dev.get("/api/review")[2]["changes"]]
        assert dev.get("/api/object?id=" + row["id"])[2]["change"] is None

    def test_accept_a_removed_object_with_no_hash(self, dev):
        row = dev.row("Old_Helper")
        assert row["hash"] is None
        assert dev.post("/api/review/accept", {"id": row["id"], "hash": None})[0] == 200
        assert dev.get("/api/review")[2]["count"] == 4

    def test_accept_all_needs_the_rows_that_were_shown(self, dev):
        rows = shown(dev)
        status, _head, body = dev.post("/api/review/accept-all", {"items": rows[:4]})
        assert status == 409 and body["error_kind"] == "ReviewChanged"
        assert "5 changes now and 4 were shown" in body["message"]
        assert dev.get("/api/review")[2]["count"] == 5
        status, _head, body = dev.post("/api/review/accept-all", {"items": rows})
        assert status == 200 and "Accepted 5 changes" in body["message"]
        assert dev.get("/api/review")[2]["count"] == 0

    def test_revert_text_and_undo(self, dev):
        row = dev.row("FB_Pump")
        new = dev.fixture.find(APP + "FB_Pump")["implementation"]
        status, _head, body = dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 200 and body["result"]["verified"] is True
        assert "xFault := rLevel < 5.0;" in dev.fixture.find(APP + "FB_Pump")["implementation"]
        listing = dev.get("/api/review")[2]
        assert "FB_Pump" not in [r["name"] for r in listing["changes"]]
        assert [r["path"] for r in listing["reverted"]] == [APP + "FB_Pump"]
        undo = listing["reverted"][0]["journal_id"]
        assert undo == body["result"]["journal_id"]
        status, _head, body = dev.post("/api/review/undo", {"journal_id": undo})
        assert status == 200 and "was undone" in body["message"]
        assert dev.fixture.find(APP + "FB_Pump")["implementation"] == new
        listing = dev.get("/api/review")[2]
        assert dev.row("FB_Pump")["hash"] == row["hash"] and listing["reverted"] == []
        # Once.
        status, _head, body = dev.post("/api/review/undo", {"journal_id": undo})
        assert status == 422 and "undone already" in body["message"]

    def test_revert_a_diagram_and_undo(self, dev):
        row = dev.row("Conveyor")
        status, _head, body = dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 200, body
        now = diagram_svg.plcopen.parse(dev.fixture.find(APP + "Conveyor")["xml"])
        assert len(now["rungs"]) == 4
        assert "Conveyor" not in [r["name"] for r in dev.get("/api/review")[2]["changes"]]
        undo = dev.get("/api/review")[2]["reverted"][0]["journal_id"]
        assert dev.post("/api/review/undo", {"journal_id": undo})[0] == 200
        assert len(diagram_svg.plcopen.parse(dev.fixture.find(APP + "Conveyor")["xml"])["rungs"]) == 13
        assert dev.row("Conveyor")["parts"] == ["diagram"]

    def test_refresh_sees_what_changed_outside(self, dev):
        dev.fixture.find(APP + "GVL")["declaration"] += "// by hand\n"
        before = dev.get("/api/state")[2]["rev"]
        status, _head, body = dev.post("/api/refresh")
        assert status == 200 and body["rev"] == before + 1
        assert dev.row("GVL")["parts"] == ["declaration"]

    def test_the_page_reads_again_by_itself_when_the_journal_grows(self, dev):
        dev.fixture.find(APP + "GVL")["declaration"] += "// later\n"
        review.note_tool(dev.ws.workdir, "codesys.pou.write", {"target": "GVL"}, "ok")
        deadline = time.time() + 15
        while time.time() < deadline:
            dev.get("/api/state")       # a page is looking
            if any(r["name"] == "GVL" for r in dev.get("/api/review")[2]["changes"]):
                break
            time.sleep(0.3)
        assert dev.row("GVL")["change"] == "changed"
        assert dev.get("/api/state")[2]["working_on"]["path"] == APP + "GVL"

    def test_nobody_looking_means_nothing_is_read(self, dev):
        time.sleep(0.2)
        dev.ws._page_seen = 0.0
        dev.fixture.calls.clear()
        review.note_tool(dev.ws.workdir, "codesys.pou.write", {"target": "GVL"}, "ok")
        time.sleep(2.5)
        assert dev.fixture.calls == []


def _flat(nodes):
    out = []
    for node in nodes:
        out.append(node)
        out.extend(_flat(node["children"]))
    return out


# --- every refusal ------------------------------------------------------------

class TestRefusals:
    def test_nothing_else_is_there(self, dev):
        for path in ("/api", "/api/", "/api/call", "/api/tool", "/api/review/delete", "/app.js.map",
                     "/../pause.json", "/api/status/", "/API/STATE"):
            status, _head, body = dev.get(path)
            assert status == 404 and body["error_kind"] == "NotFound", path

    @pytest.mark.parametrize("path", GET_OPEN + GET_TOKEN)
    def test_a_reading_address_takes_get_only(self, dev, path):
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            status, head, body = dev.ask(method, path, body={} if method == "POST" else None)
            assert status == 405 and head["allow"] == "GET", (method, path)
            assert body["error_kind"] == "WrongMethod"
        status, head, body = dev.ask("HEAD", path)
        assert status == 405 and body == b""

    @pytest.mark.parametrize("path", POST_TOKEN)
    def test_an_action_takes_post_only(self, dev, path):
        before = _fingerprint(dev)
        for method in ("GET", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
            status, head, _body = dev.ask(method, path)
            assert status == 405 and head["allow"] == "POST", (method, path)
        assert _fingerprint(dev) == before

    @pytest.mark.parametrize("path", GET_TOKEN + POST_TOKEN)
    def test_no_token_no_answer(self, dev, path):
        method = "POST" if path in POST_TOKEN else "GET"
        before = _fingerprint(dev)
        for token in (False, "x", dev.ws.token[:-1], dev.ws.token + "x", dev.ws.token.lower()):
            status, _head, body = dev.ask(method, path, body={}, token=token)
            assert status == 401 and body["error_kind"] == "NoToken", (path, token)
            assert "console" in body["message"]
        assert _fingerprint(dev) == before

    def test_the_token_counts_in_its_header_only(self, dev):
        token = dev.ws.token
        assert dev.get("/api/state?t=" + token, token=False)[0] == 401
        assert dev.get("/api/state?token=" + token, token=False)[0] == 401
        assert dev.get("/api/state", token=False, headers={"Cookie": "t=" + token})[0] == 401
        assert dev.get("/api/state", token=False, headers={"Authorization": "Bearer " + token})[0] == 401
        assert dev.post("/api/pause", {"on": True, "token": token}, token=False)[0] == 401
        assert pause.read(dev.ws.workdir).held is False

    @pytest.mark.parametrize("host", ["evil.example", "evil.example:%(port)d", "127.0.0.1",
                                      "127.0.0.1:1", "127.0.0.1.evil.example:%(port)d",
                                      "localhost.evil.example:%(port)d", "0.0.0.0:%(port)d", ""])
    def test_another_host_name_is_refused(self, dev, host):
        # A page of another site whose name was pointed at 127.0.0.1.
        host = host % {"port": dev.port}
        for method, path in (("GET", "/"), ("GET", "/api/status"), ("GET", "/api/state"),
                             ("POST", "/api/pause")):
            status, _head, body = dev.ask(method, path, body={"on": True}, host=host,
                                          headers={"Origin": "http://" + host} if method == "POST" else None)
            assert status == 421 and body["error_kind"] == "WrongHost", (method, path, host)
        assert pause.read(dev.ws.workdir).held is False

    def test_the_loopback_names_are_this_page(self, dev):
        for host in ("localhost:%d" % dev.port, "LOCALHOST:%d" % dev.port, "[::1]:%d" % dev.port):
            assert dev.get("/api/status", token=False, host=host)[0] == 200, host

    @pytest.mark.parametrize("origin", ["http://evil.example", "https://127.0.0.1:%(port)d",
                                        "http://127.0.0.1:1", "http://localhost:%(port)d", "null"])
    def test_another_site_cannot_read_or_act(self, dev, origin):
        origin = origin % {"port": dev.port}
        for path in ("/api/status", "/api/state", "/api/review"):
            status, _head, body = dev.get(path, headers={"Origin": origin})
            assert status == 403 and body["error_kind"] == "WrongOrigin", path
        for path in POST_TOKEN:
            status, _head, body = dev.post(path, {"on": True}, headers={"Origin": origin})
            assert status == 403 and body["error_kind"] == "WrongOrigin", path
        assert pause.read(dev.ws.workdir).held is False

    def test_an_action_must_say_where_it_comes_from(self, dev):
        status, _head, body = dev.post("/api/pause", {"on": True}, headers={"Origin": None})
        assert status == 403 and body["error_kind"] == "NoOrigin"
        for site in ("cross-site", "same-site"):
            status, _head, body = dev.post("/api/pause", {"on": True}, headers={"Sec-Fetch-Site": site})
            assert status == 403 and body["error_kind"] == "WrongOrigin"
            assert dev.get("/api/state", headers={"Sec-Fetch-Site": site})[0] == 403
        assert dev.get("/api/state", headers={"Sec-Fetch-Site": "same-origin"})[0] == 200
        assert pause.read(dev.ws.workdir).held is False

    def test_the_page_itself_opens_from_a_link_on_another_site(self, dev):
        # It holds no data. What it then asks for is checked.
        assert dev.get("/", token=False, headers={"Sec-Fetch-Site": "cross-site"})[0] == 200

    def test_no_answer_allows_another_site(self, dev):
        for method, path in [("GET", p) for p in GET_OPEN + GET_TOKEN] + [("POST", "/api/refresh"),
                                                                          ("OPTIONS", "/api/pause")]:
            head = dev.ask(method, path, headers={"Origin": "http://evil.example"}
                           if method == "OPTIONS" else None)[1]
            assert not [k for k in head if k.startswith("access-control-")], path

    def test_an_action_is_json_of_a_known_size(self, dev):
        for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data", ""):
            status, _head, body = dev.post("/api/pause", raw=b'{"on": true}',
                                           headers={"Content-Type": kind or None})
            assert status == 415 and body["error_kind"] == "WrongContentType", kind
        status, _head, body = dev.post("/api/pause", raw=b"", headers={"no-length": "1"})
        assert status == 411 and body["error_kind"] == "NoLength"
        big = json.dumps({"on": True, "note": "x" * dashboard.MAX_BODY}).encode()
        status, _head, body = dev.post("/api/pause", raw=big)
        assert status == 413 and body["error_kind"] == "TooLarge"
        for raw in (b"{", b"\xff\xfe", b"[1]", b'"on"', b"null"):
            status, _head, body = dev.post("/api/pause", raw=raw)
            assert status == 400 and body["error_kind"] == "ValidationError", raw
        assert pause.read(dev.ws.workdir).held is False

    @pytest.mark.parametrize("path, body", [
        ("/api/pause", {}), ("/api/pause", {"on": "yes"}), ("/api/pause", {"on": 1}),
        ("/api/pause", {"on": True, "note": 5}), ("/api/pause", {"on": True, "level": "control"}),
        ("/api/pause", {"on": True, "note": "x" * 2001}),
        ("/api/review/accept", {"id": "a"}), ("/api/review/accept", {"hash": "a"}),
        ("/api/review/accept", {"id": 5, "hash": "a"}), ("/api/review/accept", {"id": "a", "hash": 5}),
        ("/api/review/accept", {"id": "a", "hash": "b", "tool": "codesys.online.write"}),
        ("/api/review/revert", {"id": "a", "hash": None}), ("/api/review/revert", {"id": "a"}),
        ("/api/review/accept-all", {}), ("/api/review/accept-all", {"count": 5}),
        ("/api/review/accept-all", {"items": 5}), ("/api/review/accept-all", {"items": ["a"]}),
        ("/api/review/accept-all", {"items": [{"id": "a"}]}),
        ("/api/review/accept-all", {"items": [{"id": "a", "hash": 5}]}),
        ("/api/review/accept-all", {"items": [{"id": "a", "hash": "b", "op": "x"}]}),
        ("/api/review/baseline", {"project": "x"}),
        ("/api/review/undo", {}), ("/api/review/undo", {"journal_id": 7}),
        ("/api/refresh", {"op": "online.login"}),
    ])
    def test_a_body_that_is_not_what_the_action_takes(self, dev, path, body):
        before = _fingerprint(dev)
        status, _head, answer = dev.post(path, body)
        assert status == 400 and answer["error_kind"] == "ValidationError", answer
        assert answer["ok"] is False and answer["message"]
        assert _fingerprint(dev) == before

    def test_an_object_that_is_not_there(self, dev):
        for path in ("/api/object", "/api/object?id=", "/api/object?id=a&id=b",
                     "/api/object?id=" + "x" * 201, "/api/diagram.svg"):
            assert dev.get(path)[0] == 400, path
        status, _head, body = dev.get("/api/object?id=no-such-object")
        assert status == 404 and "Read again" in body["message"]
        assert dev.get("/api/diagram.svg?id=no-such-object")[0] == 404
        ident = dev.row("FB_Pump")["id"]
        status, _head, body = dev.get("/api/diagram.svg?id=" + ident)
        assert status == 404 and body["error_kind"] == "NoDiagram"
        assert dev.get("/api/diagram.svg?id=%s&side=elsewhere" % dev.row("Conveyor")["id"])[0] == 400

    def test_what_changed_after_it_was_shown_is_not_decided(self, dev):
        row = dev.row("FB_Pump")
        dev.fixture.find(APP + "FB_Pump")["implementation"] += "// the assistant wrote again\n"
        written = dev.fixture.find(APP + "FB_Pump")["implementation"]
        base = _baseline(dev)
        for path in ("/api/review/accept", "/api/review/revert"):
            status, _head, body = dev.post(path, {"id": row["id"], "hash": row["hash"]})
            assert status == 409 and body["error_kind"] == "ReviewChanged", body
            assert "Nothing was done" in body["message"]
        assert dev.fixture.find(APP + "FB_Pump")["implementation"] == written
        assert _baseline(dev) == base
        # The refusal made the page read again: the row now has the new hash.
        assert dev.post("/api/refresh")[0] == 200 and dev.row("FB_Pump")["hash"] != row["hash"]

    def test_an_id_that_is_not_in_the_list(self, dev):
        for path in ("/api/review/accept", "/api/review/revert"):
            status, _head, body = dev.post(path, {"id": "nothing", "hash": "x"})
            assert status == 409 and "not in the list" in body["message"]
        status, _head, body = dev.post("/api/review/undo", {"journal_id": "nothing"})
        assert status == 422 and "No revert has the journal id" in body["message"]

    def test_what_cannot_be_reverted_says_why(self, dev):
        row = dev.row("FB_Valve")
        status, _head, body = dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 422 and body["error_kind"] == "ReviewNotPossible"
        assert "did not exist at the baseline" in body["message"] and "Nothing was changed" in body["message"]
        assert dev.fixture.find(APP + "FB_Valve") is not None

    def test_a_diagram_codesys_keeps_differently_is_not_put_back(self, dev):
        row = dev.row("Conveyor")
        was = dev.fixture.find(APP + "Conveyor")["xml"]
        dev.fixture.kept_as = lambda xml: xml.replace("xStop", "xOther")
        status, _head, body = dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 502 and body["error_kind"] == "ReviewWriteFailed"
        assert "was not put back" in body["message"]
        assert dev.fixture.find(APP + "Conveyor")["xml"] == was and dev.fixture.held == {}

    def test_look_only_does_nothing(self, tmp_path):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        page = Page(Workspace(tmp_path / "wd", fixture, actions=False))
        try:
            assert page.ws.refresh_now() is True
            assert page.get("/api/state")[2]["actions"] is False
            for path in POST_TOKEN:
                if path == "/api/refresh":
                    continue
                status, _head, body = page.post(path, {"on": True})
                assert status == 403 and body["error_kind"] == "LookOnly", path
            assert pause.read(page.ws.workdir).held is False
            # Reading again changes nothing, and the page says "use Read
            # again" in its messages: a page that only looks may do it.
            status, _head, body = page.post("/api/refresh", {})
            assert status == 200 and body["message"] == "Read again."
            assert page.post("/api/refresh", {"op": "online.login"})[0] == 400
        finally:
            page.close()

    def test_without_a_token_it_is_the_watch_page(self, tmp_path):
        # Started with its output in a pipe: no token is made.
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        page = Page(Workspace(tmp_path / "wd", fixture, with_token=False))
        try:
            assert page.ws.token is None and page.ws.actions is False
            assert page.get("/api/status", token=False)[0] == 200
            for path in GET_TOKEN + POST_TOKEN:
                method = "POST" if path in POST_TOKEN else "GET"
                for token in (False, "", "None", "null"):
                    status, _head, body = page.ask(method, path, body={}, token=token)
                    assert status == 401 and "terminal window" in body["message"], path
        finally:
            page.close()

    def test_codesys_not_running(self, tmp_path):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        page = Page(Workspace(tmp_path / "wd", fixture, alive=lambda: False))
        try:
            fixture.calls.clear()
            status, _head, body = page.post("/api/refresh")
            assert status == 503 and "CODESYS is not running" in body["message"]
            for path in ("/api/tree", "/api/review", "/api/problems", "/api/object?id=x"):
                status, _head, body = page.get(path)
                assert status == 503 and "CODESYS is not running" in body["message"], path
            status, _head, body = page.post("/api/review/accept", {"id": "a", "hash": "b"})
            assert status == 503 and body["error_kind"] == "NotRunning"
            assert fixture.calls == []          # nothing was queued for a later CODESYS
            # The state, the journal and the pause need no CODESYS.
            assert page.get("/api/state")[2]["project"] is None
            assert page.get("/api/journal")[0] == 200
            assert page.post("/api/pause", {"on": True})[0] == 200
        finally:
            page.close()

    def test_it_gives_way_to_a_write_that_is_being_compared(self, dev):
        row = dev.row("FB_Pump")
        was = dev.fixture.find(APP + "FB_Pump")["implementation"]
        dev.fixture.held_by_another = "Conveyor"
        status, _head, body = dev.post("/api/refresh")
        assert status == 503 and body["error_kind"] == "NotRead"
        assert "is held in CODESYS while it is compared" in body["message"]
        status, _head, body = dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 503 and body["error_kind"] == "ReviewBusy" and "Try again" in body["message"]
        assert dev.fixture.find(APP + "FB_Pump")["implementation"] == was
        # The last picture stays on the page, and says why it is not newer.
        assert dev.get("/api/review")[2]["count"] == 5
        assert "held in CODESYS" in dev.get("/api/state")[2]["mirror"]["problem"]
        dev.fixture.held_by_another = None
        assert dev.post("/api/refresh")[0] == 200

    def test_a_failure_inside_is_an_answer_not_a_crash(self, dev, monkeypatch):
        monkeypatch.setattr(Workspace, "tree", lambda self: 1 / 0)
        status, _head, body = dev.get("/api/tree")
        assert status == 500 and body["ok"] is False and "ZeroDivisionError" in body["message"]
        assert dev.get("/api/review")[0] == 200


def _baseline(dev):
    return next((dev.ws.workdir / "review").glob("*/baseline.json")).read_bytes()


def _fingerprint(dev):
    """What an action could change: the project, the baseline, the pause."""
    return (json.dumps(dev.fixture.objects, sort_keys=True), _baseline(dev),
            pause.read(dev.ws.workdir).held, len(dev.fixture.held))


# --- what keeps it safe -------------------------------------------------------

class TestWhereItListens:
    def test_127_0_0_1_unless_the_person_says_otherwise(self, tmp_path, capsys):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        ws = Workspace(tmp_path / "wd", fixture)
        server = WorkspaceServer(ws)
        try:
            assert server.server_address[0] == "127.0.0.1"
            assert server.hosts == {"%s:%d" % (n, server.port) for n in ("127.0.0.1", "localhost", "[::1]")}
        finally:
            server.stop()
        text = (PACKAGE / "dashboard.py").read_text(encoding="utf-8")
        assert 'p.add_argument("--host", default="127.0.0.1"' in text
        assert not re.search(r"""["']0\.0\.0\.0["']\s*,\s*(args\.)?port""", text)

    def test_the_switch_and_what_it_says(self, tmp_path, monkeypatch, capsys):
        # In this process, with the serving left out: no port is open to
        # other computers while the test runs, and the names the page
        # answers to can be looked at.
        seen = []

        def start(self):
            seen.append(self)
            raise KeyboardInterrupt

        monkeypatch.setattr(WorkspaceServer, "start", start)
        monkeypatch.setenv("MCPTOOLKIT_WORKDIR", str(tmp_path / "main-wd"))
        dashboard.main(["--host", "0.0.0.0", "--port", "0", "--host-name", "plc-desk"])
        out = capsys.readouterr().out
        assert "WARNING: binding to 0.0.0.0 lets other computers reach this page" in out
        assert "plain HTTP" in out
        server = seen[0]
        assert "plc-desk:%d" % server.port in server.hosts
        assert "other-desk:%d" % server.port not in server.hosts

    def test_another_name_only_when_it_was_given(self, tmp_path):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        page = Page(Workspace(tmp_path / "wd", fixture), host="127.0.0.1", host_names=["plc-desk"])
        try:
            assert page.get("/api/status", token=False, host="plc-desk:%d" % page.port)[0] == 200
            assert page.get("/api/status", token=False, host="other-desk:%d" % page.port)[0] == 421
        finally:
            page.close()

    def test_a_port_that_is_taken_is_said(self, tmp_path):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen(1)
            port = taken.getsockname()[1]
            with pytest.raises(SystemExit) as stop:
                dashboard.main(["--workdir", str(tmp_path / "wd"), "--port", str(port)])
        assert "could not listen" in str(stop.value) and "--port" in str(stop.value)


def _run_main(tmp_path, *flags, seconds=20.0):
    """Start the command line with its output in a pipe, read what it says
    at the start, and stop it."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", MCPTOOLKIT_WORKDIR=str(tmp_path / "main-wd"))
    proc = subprocess.Popen([sys.executable, "-m", "mcptoolkit_for_codesys.dashboard", *flags],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                            cwd=str(HERE.parent), text=True)
    lines: list[str] = []
    reader = threading.Thread(target=lambda: lines.extend(iter(proc.stdout.readline, "")), daemon=True)
    reader.start()
    deadline = time.time() + seconds
    try:
        while time.time() < deadline and proc.poll() is None:
            said = "".join(lines)
            if "terminal window" in said or "No CODESYS is used" in said:
                time.sleep(0.5)
                break
            time.sleep(0.1)
    finally:
        proc.kill()
        proc.wait(10)
        reader.join(5)
    return "".join(lines)


class TestTheToken:
    def test_it_is_long_new_each_time_and_only_in_memory(self, dev, tmp_path):
        other = Workspace(tmp_path / "other", devhost.FixtureIpc(FIXTURE, tmp_path / "other"))
        try:
            assert len(dev.ws.token) >= 43 and other.token != dev.ws.token
        finally:
            other.close()

    def test_no_answer_holds_it(self, dev):
        token = dev.ws.token
        row = dev.row("FB_Valve")
        asked = [("GET", p, None) for p in GET_OPEN + GET_TOKEN]
        asked += [("GET", "/api/object?id=" + dev.row("FB_Pump")["id"], None),
                  ("GET", "/api/diagram.svg?id=" + dev.row("Batch")["id"], None),
                  ("POST", "/api/pause", {"on": True, "note": "n"}), ("POST", "/api/pause", {"on": False}),
                  ("POST", "/api/review/accept", {"id": row["id"], "hash": row["hash"]}),
                  ("POST", "/api/review/accept", {"id": "x", "hash": "y"}),
                  ("POST", "/api/refresh", {}), ("POST", "/api/review/accept-all", {"items": []}),
                  ("POST", "/api/review/baseline", {})]
        for good in (True, token[:-2] + "zz"):
            for method, path, body in asked:
                status, head, payload = dev.ask(method, path, body=body, token=good)
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                assert token.encode() not in raw, (method, path)
                assert token not in json.dumps(head), (method, path)

    def test_it_is_in_no_file(self, dev):
        row = dev.row("FB_Pump")
        dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        dev.post("/api/pause", {"on": True, "note": "n"})
        token = dev.ws.token.encode()
        files = [p for p in dev.ws.workdir.rglob("*") if p.is_file()]
        assert len(files) > 5
        for path in files:
            assert token not in path.read_bytes(), path

    def test_no_tool_and_no_server_code_knows_the_page(self):
        # The page is a program of its own, started by the person. The MCP
        # server and its tools have nothing of it, so nothing of it can
        # come back in a tool result.
        for path in [PACKAGE / "server.py", PACKAGE / "review.py", PACKAGE / "pause.py"] + sorted(
                (PACKAGE / "tools").glob("*.py")) + sorted((PACKAGE / "resources").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for word in ("dashboard", "workspace_page", "devhost", "X-Workspace-Token",
                         "link_with_token"):
                assert word not in text, (path.name, word)
        for spec in REGISTRY.specs():
            assert not re.search(r"workspace|dashboard|token", spec.name), spec.name

    def test_started_by_a_program_it_shows_no_token(self, tmp_path):
        # An assistant with a shell reads what a program prints.
        out = _run_main(tmp_path, "--port", "0")
        assert "CODESYS workspace on http://127.0.0.1:" in out
        assert "no token is shown" in out and "status only" in out
        assert "#t=" not in out and "token that lets" not in out

    def test_a_person_at_a_console_gets_the_link(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(dashboard, "on_a_console", lambda stream=None: True)
        made = {}
        real = WorkspaceServer.start

        def start(self):
            made["server"] = self
            real(self)
            raise KeyboardInterrupt        # the person pressed Ctrl+C
        monkeypatch.setattr(WorkspaceServer, "start", start)
        monkeypatch.setattr(dashboard.signal, "signal", lambda *a: None)
        dashboard.main(["--workdir", str(tmp_path / "wd"), "--port", "0"])
        out = capsys.readouterr().out
        server = made["server"]
        assert "%s#t=%s" % (server.url, server.workspace.token) in out
        assert "Do not paste it into a chat" in out and "Workspace stopped." in out

    def test_a_pipe_and_no_output_are_not_a_console(self):
        read, write = os.pipe()
        with os.fdopen(read), os.fdopen(write, "w") as pipe:
            assert dashboard.on_a_console(pipe) is False
        with open(os.devnull, "w") as nowhere:
            assert dashboard.on_a_console(nowhere) is False
        assert dashboard.on_a_console(object()) is False

    def test_the_page_takes_it_from_the_link_and_out_of_the_address(self):
        js = workspace_page.JS
        assert "window.location.hash" in js and "replaceState" in js
        # It is sent in the header and nowhere else: not in an address.
        assert "'X-Workspace-Token'" in js
        assert not re.search(r"""['"][^'"]*[?&](t|token)=['"]\s*\+""", js)


class TestTextInThePage:
    def test_the_script_never_builds_markup_from_data(self):
        for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
                     "new Function", "srcdoc", "DOMParser", "createContextualFragment",
                     "setAttribute('on", "javascript:"):
            assert word not in workspace_page.JS, word
        assert "textContent" in workspace_page.JS

    def test_the_document_has_no_script_or_style_of_its_own(self):
        html = workspace_page.HTML
        assert re.findall(r"<script[^>]*>", html) == ['<script src="/app.js">']
        assert "<style" not in html and " style=" not in html
        assert not re.search(r"\son[a-z]+\s*=", html)
        assert not re.search(r"""(src|href)\s*=\s*["'](?!/app\.)""", html)
        for text in (workspace_page.HTML, workspace_page.JS, workspace_page.CSS):
            assert not re.search(r"https?://(?!www\.w3\.org)", text)       # nothing from outside

    def test_every_answer_forbids_inline_script_and_framing(self, dev):
        for method, path in [("GET", p) for p in GET_OPEN + GET_TOKEN] + [
                ("POST", "/api/refresh"), ("GET", "/nothing"), ("PUT", "/")]:
            head = dev.ask(method, path)[1]
            csp = head["content-security-policy"]
            assert "default-src 'none'" in csp and "script-src 'self'" in csp, path
            assert "frame-ancestors 'none'" in csp and "unsafe" not in csp
            assert head["x-content-type-options"] == "nosniff"
            assert head["x-frame-options"] == "DENY"
            assert head["cache-control"] == "no-store"
            assert head["referrer-policy"] == "no-referrer"
            assert head["cross-origin-resource-policy"] == "same-origin"

    def test_text_that_looks_like_markup_stays_text(self, dev):
        bad = "<img src=x onerror=alert(1)><script>alert(2)</script>"
        log = dev.ws.workdir / "log"
        log.mkdir()
        (log / "watcher.log").write_text(json.dumps({"ts": 1, "level": "error", "msg": bad}) + "\n"
                                         + bad + "\n", encoding="utf-8")
        dev.fixture.find(APP + "GVL")["declaration"] = "VAR_GLOBAL\n\ts : STRING := '%s';\nEND_VAR\n" % bad
        assert dev.post("/api/refresh")[0] == 200
        status, head, body = dev.get("/api/status", token=False)
        assert head["content-type"].startswith("application/json")
        assert [r["msg"] for r in body["log_tail"]] == [bad, bad]
        obj = dev.get("/api/object?id=" + dev.row("GVL")["id"])
        assert obj[1]["content-type"].startswith("application/json")
        assert bad in texts(obj[2], "declaration")

    def test_a_picture_escapes_its_texts_and_has_nothing_that_runs(self):
        bad = '<script>alert(1)</script>"&'
        made = [diagram_svg.ladder([{"title": bad, "comment": bad, "label": bad,
                                     "logic": {"and": [bad, {"block": bad, "instance": bad,
                                                             "inputs": {bad: bad}, "outputs": {bad: bad}}]},
                                     "coils": [bad, {"coil": bad, "kind": "set"}], "jump": bad}]),
                diagram_svg.fbd([{"title": bad, "expr": {"block": bad, "instance": bad,
                                                         "inputs": {bad: {"not": bad}}, "outputs": {bad: bad}},
                                  "assign": [bad], "jump": bad}]),
                diagram_svg.sfc([{"step": bad, "entry": bad, "actions": [
                    {"qualifier": bad, "name": bad, "code": bad, "time": bad}]},
                    {"transition": bad}, {"jump": bad}]),
                diagram_svg.cfc({"pages": [{"name": bad, "width": 40, "height": 20, "margin": 4}],
                                 "blocks": [{"id": "b", "type": bad, "instance": bad, "inputs": [bad],
                                             "x": 10, "y": 2, "page": 1}],
                                 "inputs": [{"id": "i", "expression": bad, "x": 1, "y": 3, "page": 1}],
                                 "comments": [{"id": "c", "text": bad, "x": 1, "y": 8, "page": 1}],
                                 "wires": [{"from": "i", "to": "b." + bad}]}),
                diagram_svg.elements([{"title": bad, "elements": [
                    {"id": 1, "kind": bad, "variable": bad}, {"id": 2, "kind": "coil", "variable": bad,
                                                               "from": [{"id": 1}]}]}])]
        for svg in made:
            root = ET.fromstring(svg)
            tags = {el.tag.rsplit("}", 1)[-1] for el in root.iter()}
            assert tags <= {"svg", "rect", "line", "path", "circle", "text"}, tags
            assert bad[:25] in "".join(root.itertext())
            for el in root.iter():
                assert not [k for k in el.attrib if k.lower().startswith("on") or "href" in k.lower()
                            or k == "style"]


class TestNothingHereReachesAController:
    SOURCES = ("dashboard.py", "workspace_page.py", "devhost.py", "diagram_svg.py")

    def test_the_page_code_has_nothing_of_the_access_level_or_the_operator(self):
        for name in self.SOURCES:
            text = (PACKAGE / name).read_text(encoding="utf-8").lower()
            for word in ("plc_access", "passphrase", "plcpolicy", "allow_plc", "allow-plc",
                         "plc-access", "unlock", "operator"):
                assert word not in text, (name, word)

    def test_no_route_and_no_field_names_them(self):
        for path in ROUTES:
            assert not re.search(r"plc|level|access|unlock|operator|pass|online|download|login", path), path
        js = workspace_page.JS
        sent = set(re.findall(r"act\('(/api/[a-z/-]+)'", js))
        assert sent == set(POST_TOKEN)

    def test_the_commands_the_page_may_send(self):
        assert PAGE_OPS == {"review.snapshot", "review.put_text", "pou.write_diagram",
                            "pou.finish_diagram", "pou.interface", "project.tree", "build.messages"}
        for op in PAGE_OPS:
            assert not op.startswith(("online.", "device.", "plc.", "system.", "library."))

    def test_any_other_command_is_refused_before_it_is_sent(self, dev):
        import asyncio
        dev.fixture.calls.clear()
        for op in ("online.login", "online.write", "online.download", "project.save", "pou.delete",
                   "ping", "shutdown", "device.set_gateway", "build.build"):
            with pytest.raises(PermissionError):
                asyncio.run(dev.ws.ipc.call(op, {}))
        assert dev.fixture.calls == []

    def test_a_client_that_can_reach_controllers_is_not_taken(self, tmp_path):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        fixture.plc_policy = object()
        with pytest.raises(ValueError):
            PageIpc(fixture, lambda: True)
        import asyncio
        fixture.plc_policy = None
        ipc = PageIpc(fixture, lambda: True)
        assert ipc.plc_policy is None
        fixture.plc_policy = object()        # set behind its back
        with pytest.raises(PermissionError):
            asyncio.run(ipc.call("project.tree", {}))

    def test_no_command_carries_a_level_and_the_real_client_stamps_none(self, dev, tmp_path):
        import asyncio
        asyncio.run(dev.ws.ipc.call("build.messages", {"_plc": {"level": "control"}}))
        row = dev.row("FB_Pump")
        dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        row = dev.row("Conveyor")
        dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert dev.fixture.calls
        for op, args in dev.fixture.calls:
            assert op in PAGE_OPS and "_plc" not in args, (op, args)
            assert bool(args.get("_yield")) is (op != "pou.finish_diagram"), op
        # The client the command line makes: no policy, so nothing is stamped.
        ws = Workspace(tmp_path / "real")
        try:
            assert ws.ipc._ipc.plc_policy is None
        finally:
            ws.close()

    def test_a_whole_session_sends_only_those_commands(self, dev):
        for name in ("FB_Valve", "FB_Pump", "Batch"):
            row = dev.row(name)
            dev.post("/api/review/accept" if name == "FB_Valve" else "/api/review/revert",
                     {"id": row["id"], "hash": row["hash"]})
        dev.post("/api/review/accept-all", {"items": shown(dev)})
        dev.post("/api/pause", {"on": True})
        dev.post("/api/pause", {"on": False})
        assert {op for op, _args in dev.fixture.calls} <= PAGE_OPS


class TestConnectionsAndStopping:
    def test_more_than_the_limit_is_turned_away_at_once(self, tmp_path):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        page = Page(Workspace(tmp_path / "wd", fixture), max_connections=3)
        idle = []
        try:
            for _ in range(3):      # three connections that send nothing
                idle.append(socket.create_connection(("127.0.0.1", page.port), timeout=5))
            deadline = time.time() + 5
            while page.server._slots._value and time.time() < deadline:
                time.sleep(0.02)
            started = time.time()
            status, head, body = page.get("/api/status", token=False)
            assert status == 503 and body["error_kind"] == "TooManyConnections"
            assert "3 requests" in body["message"] and head["retry-after"] == "1"
            assert time.time() - started < 3
            for sock in idle:
                sock.close()
            deadline = time.time() + 10
            while time.time() < deadline and page.get("/api/status", token=False)[0] != 200:
                time.sleep(0.1)
            assert page.get("/api/status", token=False)[0] == 200
        finally:
            for sock in idle:
                sock.close()
            page.close()

    def test_a_connection_that_says_nothing_is_closed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dashboard._Handler, "timeout", 0.5)
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        page = Page(Workspace(tmp_path / "wd", fixture), max_connections=1)
        try:
            with socket.create_connection(("127.0.0.1", page.port), timeout=5) as sock:
                sock.sendall(b"GET /api/status HTTP/1.1\r\n")       # and no more
                assert sock.recv(100) == b""                         # closed by the page
            deadline = time.time() + 5
            while time.time() < deadline and page.get("/api/status", token=False)[0] != 200:
                time.sleep(0.05)
            assert page.get("/api/status", token=False)[0] == 200
        finally:
            page.close()

    def test_stopping_lets_a_running_action_finish(self, dev):
        row = dev.row("FB_Pump")
        slow = dev.fixture._put_text
        entered = threading.Event()

        def put_text(args):
            entered.set()
            time.sleep(1.0)
            return slow(args)
        dev.fixture._put_text = put_text
        answer = {}
        worker = threading.Thread(target=lambda: answer.update(out=dev.post(
            "/api/review/revert", {"id": row["id"], "hash": row["hash"]})))
        worker.start()
        assert entered.wait(10)
        dev.server.stop()
        worker.join(10)
        status, _head, body = answer["out"]
        assert status == 200 and body["result"]["verified"] is True
        assert "xFault := rLevel < 5.0;" in dev.fixture.find(APP + "FB_Pump")["implementation"]
        ended = [e for e in review.journal_read(dev.ws.workdir, None)
                 if e.get("action") == "revert" and e.get("state") == "done"]
        assert len(ended) == 1
        # Closed: the port takes nothing, the threads are gone.
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", dev.port), timeout=2).close()
        assert not dev.ws._thread.is_alive()
        assert not [t for t in threading.enumerate() if t.name == "workspace-http"]
        dev.server.stop()       # a second stop is harmless

    def test_nothing_new_is_taken_while_stopping(self, dev):
        dev.ws.close()
        with pytest.raises(dashboard.Refusal) as refused:
            dev.ws.act("refresh", {})
        assert refused.value.status == 503 and "stopping" in str(refused.value)


# --- against the real watcher handlers ----------------------------------------

@pytest.fixture
def real(site):  # noqa: F811
    """The page over scripts/handlers/review_h.py and graph_h.py."""
    (site.workdir).mkdir(parents=True, exist_ok=True)
    ws = Workspace(site.workdir, site.ipc, alive=lambda: True)
    opened(ws)
    assert ws.refresh_now() is True
    page = Page(ws)
    page.site = site
    yield page
    page.close()


class TestOverTheRealHandlers:
    def test_text_accept_revert_undo(self, real):
        edit(real.site)
        assert real.post("/api/refresh")[0] == 200
        row = real.row("FB")
        obj = real.get("/api/object?id=" + row["id"])[2]
        assert texts(obj, "implementation") == "n := n + 2;\n// more"
        assert texts(obj, "implementation", "before") == "n := n + 1;"
        status, _head, body = real.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 200 and body["result"]["verified"] is True
        assert real.site.text("Application/FB") == (FB_DECL, "n := n + 1;")
        undo = real.get("/api/review")[2]["reverted"][0]["journal_id"]
        assert real.post("/api/review/undo", {"journal_id": undo})[0] == 200
        assert real.site.text("Application/FB")[1] == "n := n + 2;\n// more"
        row = real.row("FB")
        assert real.post("/api/review/accept", {"id": row["id"], "hash": row["hash"]})[0] == 200
        assert real.get("/api/review")[2]["count"] == 0

    def test_a_ladder_program_reverts_through_the_checked_import(self, real):
        real.site.ladder(NEW)
        assert real.post("/api/refresh")[0] == 200
        row = real.row("P")
        assert row["language"] == "LD" and row["can_revert"] is True
        for side in ("now", "before"):
            svg = real.get("/api/diagram.svg?id=%s&side=%s" % (row["id"], side))[2]
            assert "Rung 1" in "".join(ET.fromstring(svg).itertext())
        status, _head, body = real.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 200, body
        assert real.site.rungs() == OLD
        assert "pou.finish_diagram" in real.site.ipc.ops
        undo = real.get("/api/review")[2]["reverted"][0]["journal_id"]
        assert real.post("/api/review/undo", {"journal_id": undo})[0] == 200
        assert real.site.rungs() == NEW

    def test_the_tree_and_the_messages_that_cannot_be_read_are_said(self, real):
        inner = real.site.ipc.call

        async def call(op, args=None, **kw):
            if op in ("project.tree", "build.messages"):
                return Result(id="1", status="error", error="no such list", error_kind="HandlerException")
            return await inner(op, args, **kw)
        real.site.ipc.call = call
        assert real.post("/api/refresh")[0] == 200
        tree = real.get("/api/tree")[2]
        assert "could not be read" in tree["problem"]
        assert [n["name"] for n in _flat(tree["nodes"]) if n["has_text"]] == ["FB", "P", "Twice"]
        problems = real.get("/api/problems")[2]
        assert "could not be read" in problems["problem"] and problems["messages"] == []

    def test_looking_does_not_take_back_a_write_that_is_held(self, real):
        from handlers import graph_h
        from mcptoolkit_for_codesys import plcopen
        import asyncio
        xml = plcopen.ladder("P", NEW)
        held = asyncio.run(real.site.ipc.call("pou.write_diagram", {
            "name": "P", "xml": xml, "overwrite": True, "hold": "tok"}))
        assert held.status == "ok" and list(graph_h.HELD) == ["tok"]
        status, _head, body = real.post("/api/refresh")
        assert status == 503 and "A write of P is held in CODESYS" in body["message"]
        row_id = real.get("/api/review")[2]     # the old picture stays
        assert row_id["count"] == 0
        assert list(graph_h.HELD) == ["tok"]                 # not taken back
        done = asyncio.run(real.site.ipc.call("pou.finish_diagram", {"token": "tok", "commit": True}))
        assert done.status == "ok" and real.site.rungs() == NEW
        assert real.post("/api/refresh")[0] == 200 and real.row("P")["parts"] == ["diagram"]

    def test_a_write_that_waited_too_long_is_not_waited_for(self, real):
        from handlers import graph_h
        from mcptoolkit_for_codesys import plcopen
        import asyncio
        asyncio.run(real.site.ipc.call("pou.write_diagram", {
            "name": "P", "xml": plcopen.ladder("P", NEW), "overwrite": True, "hold": "tok"}))
        graph_h.HELD["tok"]["until"] = time.time() - 1
        assert graph_h.holding() is None
        assert real.post("/api/refresh")[0] == 200           # taken back, then read
        assert graph_h.HELD == {} and real.site.rungs() == OLD

    def test_the_watcher_gives_way_before_it_settles_held_writes(self):
        scripts = HERE.parent / "scripts"
        text = (scripts / "watcher.py").read_text(encoding="utf-8")
        dispatch = text[text.index("def _dispatch(cmd):"):text.index("# Main loop")]
        assert dispatch.index('args.get("_yield")') < dispatch.index("_registry.HOLDING") \
            < dispatch.index('"WriteHeld"') < dispatch.index("_registry.run_hooks(_registry.BEFORE")
        assert 'del args["_yield"]' in dispatch
        assert "_registry.holding(holding)" in (scripts / "handlers" / "graph_h.py").read_text(encoding="utf-8")

    def test_the_review_of_the_server_gives_way_too(self, real):
        import asyncio
        real.site.ipc.calls.clear()
        asyncio.run(review.Review(real.site.ipc).changes())
        assert real.site.ipc.calls and all(args.get("_yield") is True for _op, args in real.site.ipc.calls)


# --- the pictures, the colours, the diff --------------------------------------

ALLOWED_TAGS = {"svg", "rect", "line", "path", "circle", "text"}


class TestDiagrams:
    @pytest.mark.parametrize("file", sorted(p.name for p in DIAGRAMS.glob("*.xml")))
    def test_every_recorded_export_is_drawn(self, file):
        xml = (DIAGRAMS / file).read_text(encoding="utf-8")
        form = diagram_svg.plcopen.parse(xml)
        made = diagram_svg.render(xml)
        root = ET.fromstring(made["svg"])
        assert {el.tag.rsplit("}", 1)[-1] for el in root.iter()} <= ALLOWED_TAGS
        assert int(root.get("width")) > 100 and int(root.get("height")) > 40
        assert made["language"] == form["language"] in ("LD", "FBD", "SFC", "CFC")
        shown = "".join(root.itertext())
        if form.get("editable"):
            assert not [n for n in made["notes"] if "element list" in n or "failed" in n]
            for name in _names_in(form):
                assert name in shown, name
        else:
            # Not left out and not passed off as the real layout.
            assert form["not_represented"][0] in made["notes"]
            assert any("list of elements" in n for n in made["notes"])
            assert len(root.findall(".//{http://www.w3.org/2000/svg}rect")) > 1

    def test_ladder_parts(self):
        svg = diagram_svg.ladder([{"title": "T", "comment": "C", "label": "L",
                                   "logic": {"and": [{"or": ["a", "NOT b"]}, {"contact": "c", "edge": "rising"},
                                                     {"block": "TON", "instance": "t", "inputs": {"PT": "T#1S"},
                                                      "outputs": {"ET": "e"}}]},
                                   "coils": ["x", {"coil": "y", "kind": "set"}], "jump": "End"},
                                  {"logic": "q", "return": True}, {"coils": ["always"]}])
        shown = [t.text for t in ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")]
        for word in ("Rung 1", "T", "C", "L:", "a", "b", "c", "P", "TON", "t", "PT", "T#1S", "ET", "e",
                     "x", "y", "S", "End", "Rung 2", "q", "RETURN", "Rung 3", "always"):
            assert word in shown, word
        assert "NOT b" not in shown         # drawn as a negated contact

    def test_a_form_this_does_not_know_is_shown_as_it_is(self):
        svg = diagram_svg.ladder([{"logic": {"and": ["a", {"future": "thing"}]}, "coils": [7]}])
        shown = "".join(ET.fromstring(svg).itertext())
        assert '{"future": "thing"}' in shown and "7" in shown
        made = diagram_svg.render_form({"language": "LD", "rungs": "broken", "networks": [
            {"elements": [{"id": 1, "kind": "contact", "variable": "a"}]}]})
        assert "contact" in "".join(ET.fromstring(made["svg"]).itertext())
        assert any("list of elements" in n for n in made["notes"])

    def test_an_export_that_is_no_diagram_is_an_error_with_words(self, dev):
        dev.fixture.find(APP + "Mixer")["xml"] = "<project>not closed"
        assert dev.post("/api/refresh")[0] == 200
        row = dev.row("Mixer")
        obj = dev.get("/api/object?id=" + row["id"])[2]
        assert "could not be read for drawing" in obj["diagram"]["now"]["error"]
        status, _head, body = dev.get("/api/diagram.svg?id=" + row["id"])
        assert status == 422 and body["error_kind"] == "NotDrawn"
        assert dev.get("/api/diagram.svg?id=%s&side=before" % row["id"])[0] == 200


SVG = "{http://www.w3.org/2000/svg}"


def _wires_and_boxes(svg):
    """Of a chart: the wires that were led (lists of points), the wires
    drawn straight because no way was found, the boxes, and the dots."""
    root = ET.fromstring(svg)
    led, straight = [], []
    for path in root.iter(SVG + "path"):
        if path.get("stroke-width") != "1.2":
            continue
        points = [tuple(float(n) for n in p.split()) for p in path.get("d")[1:].split(" L")]
        (straight if path.get("stroke-dasharray") else led).append(points)
    boxes = [(float(r.get("x")), float(r.get("y")), float(r.get("width")), float(r.get("height")))
             for r in root.iter(SVG + "rect")
             if r.get("stroke-width") == "1.2" or r.get("fill") == "#fff8c5"]
    dots = [(float(c.get("cx")), float(c.get("cy"))) for c in root.iter(SVG + "circle")
            if c.get("fill") == diagram_svg.INK]
    return led, straight, boxes, dots


def _pieces(points):
    return [(min(a, b), max(a, b)) for a, b in zip(points, points[1:])]


def _runs_through(piece, box):
    (x1, y1), (x2, y2) = piece
    x, y, w, h = box
    return x1 < x + w - 1 and x2 > x + 1 and y1 < y + h - 1 and y2 > y + 1


def _run_along(one, other):
    """The length two level or two upright pieces share."""
    (ax1, ay1), (ax2, ay2) = one
    (bx1, by1), (bx2, by2) = other
    if ay1 == ay2 == by1 == by2:
        return max(0.0, min(ax2, bx2) - max(ax1, bx1))
    if ax1 == ax2 == bx1 == bx2:
        return max(0.0, min(ay2, by2) - max(ay1, by1))
    return 0.0


START_PAGE = {
    "pages": [{"name": "Start", "width": 72, "height": 96, "margin": 12}],
    "blocks": [{"id": "or1", "type": "OR", "page": 1, "x": 15, "y": 2},
               {"id": "rs", "type": "RS", "instance": "rsRun", "page": 1, "x": 23, "y": 2}],
    "inputs": [{"id": "stop", "expression": "xStop", "page": 1, "x": 2, "y": 3},
               {"id": "start", "expression": "xStart", "page": 1, "x": 2, "y": 4},
               {"id": "fault", "expression": "xFault", "page": 1, "x": 2, "y": 5}],
    "outputs": [{"id": "run", "expression": "xRun", "page": 1, "x": 62, "y": 4}],
    "comments": [{"id": "note", "text": "A note\nof two lines", "page": 1, "x": 13, "y": 7}],
    "wires": [{"from": "stop", "to": "or1.In1"}, {"from": "fault", "to": "or1.In2"},
              {"from": "start", "to": "rs.SET"}, {"from": "or1", "to": "rs.RESET1"},
              {"from": "rs.Q1", "to": "run"}],
}


class TestChartWires:
    """A continuous chart is read by its wires. One that runs under a box,
    or along the wire of another output, says something the program does
    not."""

    @pytest.mark.parametrize("file", sorted(p.name for p in DIAGRAMS.glob("*cfc*.xml")))
    def test_no_wire_of_a_recorded_chart_runs_through_a_box(self, file):
        made = diagram_svg.render((DIAGRAMS / file).read_text(encoding="utf-8"))
        led, straight, boxes, _dots = _wires_and_boxes(made["svg"])
        for points in led:
            for piece in _pieces(points):
                assert piece[0][0] == piece[1][0] or piece[0][1] == piece[1][1], (file, piece)
                assert not [b for b in boxes if _runs_through(piece, b)], (file, piece)
        # A wire that was not led is said, never passed off.
        assert bool(straight) == any("straight dashed line" in n for n in made["notes"])

    def test_wires_of_different_outputs_never_run_along_each_other(self):
        # xStart goes past the OR block to SET. Drawn with one bend in the
        # middle it ran under that block and along the wire into In2.
        notes = []
        led, straight, boxes, dots = _wires_and_boxes(diagram_svg.cfc(START_PAGE, notes))
        assert len(led) == 5 and straight == [] and notes == [] and dots == []
        assert len(boxes) == 7
        pieces = [_pieces(points) for points in led]
        for i, one in enumerate(pieces):
            for other in pieces[i + 1:]:
                assert not [(a, b) for a in one for b in other if _run_along(a, b) > 0]
            assert not [(p, b) for p in one for b in boxes if _runs_through(p, b)]

    def test_wires_of_one_output_part_at_a_dot_and_a_crossing_has_none(self):
        chart = {"blocks": [{"id": "a", "type": "AND", "x": 14, "y": 2, "page": 1},
                            {"id": "b", "type": "AND", "x": 14, "y": 8, "page": 1}],
                 "inputs": [{"id": "i", "expression": "x", "x": 2, "y": 3, "page": 1},
                            {"id": "j", "expression": "y", "x": 2, "y": 9, "page": 1}],
                 "wires": [{"from": "i", "to": "a.In1"}, {"from": "i", "to": "b.In2"},
                           {"from": "j", "to": "a.In2"}, {"from": "j", "to": "b.In1"}]}
        led, straight, _boxes, dots = _wires_and_boxes(diagram_svg.cfc(chart, []))
        assert len(led) == 4 and straight == []
        assert len(dots) == 2                       # one for each output, none where they cross
        on_wire = lambda dot, points: any(
            a[0] <= dot[0] <= b[0] and a[1] <= dot[1] <= b[1] for a, b in _pieces(points))
        for dot in dots:
            assert sum(1 for points in led if on_wire(dot, points)) >= 2

    def test_a_wire_with_no_free_way_is_drawn_straight_and_said(self):
        # The block stands against the input: there is no room for a wire.
        chart = {"blocks": [{"id": "a", "type": "AND", "x": 8, "y": 2, "page": 1}],
                 "inputs": [{"id": "i", "expression": "x", "x": 2, "y": 3, "page": 1}],
                 "wires": [{"from": "i", "to": "a.In1"}]}
        chart["blocks"][0]["x"] = 2 + diagram_svg.plcopen._units(diagram_svg.plcopen._px("x") + 37)
        notes = []
        led, straight, _boxes, _dots = _wires_and_boxes(diagram_svg.cfc(chart, notes))
        assert led == [] and len(straight) == 1
        assert notes == ["1 of the 1 wires is drawn as a straight dashed line, because no free way "
                         "around the boxes was found for it. It may run over a box."]
        made = diagram_svg.render_form({"language": "CFC", "chart": chart})
        assert made["notes"] == notes

    def test_the_search_stops_at_its_limit(self, monkeypatch):
        monkeypatch.setattr(diagram_svg, "ROUTE_BUDGET", 3)
        notes = []
        led, straight, _boxes, _dots = _wires_and_boxes(diagram_svg.cfc(START_PAGE, notes))
        assert len(led) + len(straight) == 5 and straight
        assert "straight dashed line" in notes[0]

    def test_a_result_that_goes_nowhere_has_no_wire(self):
        block = {"block": "CTU", "instance": "c1", "inputs": {"CU": "c", "PV": "3"},
                 "outputs": {"Q": "q", "CV": "cv"}}
        lines = lambda svg: len(ET.fromstring(svg).findall(SVG + "line"))
        alone = diagram_svg.fbd([{"expr": block}])
        assert lines(alone) == 2                    # the two named outputs, each to its variable
        assert lines(diagram_svg.fbd([{"expr": block, "assign": "z"}])) == 3


def _luminance(colour):
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(one, other):
    hi, lo = sorted((_luminance(one), _luminance(other)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class TestThePageCanBeRead:
    """Text against what is behind it: 4.5 to 1 at least, light and dark."""

    def schemes(self):
        css = workspace_page.CSS
        light = dict(re.findall(r"--([a-z]+):(#[0-9a-f]{6})", css.split("@media")[0]))
        dark = dict(light)
        dark.update(re.findall(r"--([a-z]+):(#[0-9a-f]{6})", css.split("@media")[1].split("}}")[0]))
        assert dark != light
        return {"light": light, "dark": dark}

    def test_every_text_colour_on_every_ground_it_stands_on(self):
        grounds = {"ink": ("bg", "panel", "add", "del", "mark"), "dim": ("bg", "panel", "add", "del"),
                   "blue": ("bg", "panel"), "warn": ("bg", "panel", "mark"),
                   "err": ("bg", "panel", "del", "mark"), "ok": ("bg", "panel", "add"),
                   "on": ("blue",)}
        for name, scheme in self.schemes().items():
            for text, under in grounds.items():
                for ground in under:
                    ratio = _contrast(scheme[text], scheme[ground])
                    assert ratio >= 4.5, (name, text, ground, round(ratio, 2))

    def test_the_colours_of_structured_text_and_of_the_white_on_colour_labels(self):
        css = workspace_page.CSS
        light_rule, dark_rule = re.findall(r"\.t[tsn][^{]*\{color:#[0-9a-f]{6}[^@]*", css)[0], \
            css.split("@media (prefers-color-scheme: dark){.tt")[1]
        schemes = self.schemes()
        for name, rule in (("light", light_rule + css.split(".tk{")[1].split("@media")[0]),
                           ("dark", dark_rule.split("}}")[0])):
            colours = set(re.findall(r"color:(#[0-9a-f]{6})", rule))
            assert len(colours) >= 3, name
            for colour in colours:
                for ground in ("bg", "add", "del", "mark"):
                    assert _contrast(colour, schemes[name][ground]) >= 4.5, (name, colour, ground)
        for label in ("healthy", "hung", "dead", "none"):
            colour = re.search(r"\.%s\{background:(#[0-9a-f]{6})\}" % label, css).group(1)
            assert _contrast(colour, "#ffffff") >= 4.5, label
        for scheme in schemes.values():
            assert _contrast(scheme["hold"], "#ffffff") >= 4.5

    def test_the_layout_has_its_narrow_form_and_its_keyboard_marks(self):
        css, html = workspace_page.CSS, workspace_page.HTML
        assert "@media (max-width:1000px)" in css
        for pane in ("tree] #left", "view] #view", "side] #side"):
            assert "main[data-pane=" + pane in css
        assert ":focus-visible{outline:2px solid var(--blue)" in css
        assert "tab-size:4" in css
        # Every row of tabs says what it is a row of, and a picture in the
        # dark scheme is turned, not left a white sheet.
        assert len(re.findall(r'role="tablist" aria-label="[^"]+"', html)) == 3
        assert "prefers-color-scheme: dark){.diagram img{filter:invert" in css
        assert 'name="viewport" content="width=device-width' in html


def _names_in(form):
    """Some names a picture of this diagram must show."""
    out = []

    def walk(value):
        if isinstance(value, dict):
            for key in ("step", "block", "coil", "contact", "jump", "expression", "instance", "type"):
                if isinstance(value.get(key), str) and len(value[key]) > 1:
                    out.append(value[key][4:] if value[key].startswith("NOT ") else value[key])
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(form.get("rungs") or form.get("fbd_networks") or form.get("sequence") or form.get("chart"))
    return out[:40]


class TestColoursAndDiff:
    def test_structured_text_pieces(self):
        lines = st_lines("IF x >= 16#FF THEN (* a\nb *) s := 'it''s $' ok'; // c\n{attribute 'x'} y : LREAL := 1.5e3;")
        assert lines[0] == [["k", "IF"], ["", " x >= "], ["n", "16#FF"], ["", " "], ["k", "THEN"],
                            ["", " "], ["c", "(* a"]]
        assert lines[1][0] == ["c", "b *)"] and ["c", "// c"] in lines[1]
        # Two strings side by side, the second with an escaped quote.
        assert ["s", "'it''s $' ok'"] in lines[1]
        assert lines[2][0] == ["p", "{attribute 'x'}"]
        assert ["t", "LREAL"] in lines[2] and ["n", "1.5e3"] in lines[2]

    def test_the_text_comes_back_whole(self):
        text = "a\r\n\tb := '<&>'; (* open\n\n still *) c\n"
        lines = st_lines(text)
        assert "\n".join("".join(p[1] for p in line) for line in lines) == text.replace("\r\n", "\n")
        assert st_lines(None) is None and st_lines("") == [[]]

    def test_diff(self):
        before = "\n".join("line %d" % i for i in range(20))
        after = before.replace("line 10", "line ten").replace("line 3\n", "")
        ops, added = diff_ops(before, after)
        assert ["-", 3, None] in ops and ["-", 10, None] in ops and ["+", None, 9] in ops
        assert added == [9] and ops[-1] == ["~", 6]
        assert diff_ops("a\r\nb", "a\nb") == ([], [])
        assert diff_ops("", "a") == ([["-", 0, None], ["+", None, 0]], [0])


# --- the development host ------------------------------------------------------

class TestDevelopmentHost:
    def test_it_runs_from_the_command_line_with_no_codesys(self, tmp_path):
        import shutil
        out = _run_main(tmp_path, "--fixture", str(FIXTURE), "--port", "0")
        assert "Development host: a recorded project" in out and "No CODESYS is used." in out
        # Its output is in a pipe here: a program reads it, so no token is
        # shown. The development host is no way around that rule.
        assert "#t=" not in out and "no token is shown" in out
        # It runs in a new folder of its own, never in a workdir it is given.
        made = Path(re.search(r"\(workdir: (.+)\)", out).group(1).strip())
        try:
            assert made.name.startswith("mcptoolkit-devhost-")
            assert made.resolve() != (tmp_path / "main-wd").resolve()
            # It took the baseline and played the assistant.
            entries = review.journal_read(made, None)
            assert entries[0]["action"] == "baseline"
            said = [e.get("tool") for e in entries if e.get("action") == "tool"]
            assert said[0] == "codesys.pou.write" and said[-1] == "codesys.build.build"
        finally:
            shutil.rmtree(made, ignore_errors=True)

    def test_the_assistant_can_be_played_step_by_step(self, tmp_path):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        ws = Workspace(tmp_path / "wd", fixture)
        try:
            opened(ws)
            assert ws.refresh_now() and ws.review_list()["count"] == 0
            assert fixture.step()["tool"] == "codesys.pou.write"
            assert ws.refresh_now() and [r["name"] for r in ws.review_list()["changes"]] == ["FB_Pump"]
            assert ws.state()["working_on"]["path"] == APP + "FB_Pump"
            while fixture.step() is not None:
                pass
            assert ws.refresh_now() and ws.review_list()["count"] == 5
        finally:
            ws.close()

    def test_it_answers_like_the_watcher(self, tmp_path):
        import asyncio
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        snap = asyncio.run(fixture.call("review.snapshot", {})).data
        assert len(snap["objects"]) == 10 and snap["project"].endswith("Plant.project")
        known = {o["guid"]: o["digest"] for o in snap["objects"]}
        again = asyncio.run(fixture.call("review.snapshot", {"known": known})).data
        assert all(o.get("same") is True and "declaration" not in o for o in again["objects"])
        assert asyncio.run(fixture.call("review.snapshot", {"only": []})).data["objects"] == []
        unknown = asyncio.run(fixture.call("online.login", {}))
        assert isinstance(unknown, Result) and unknown.error_kind == "UnknownOp"
        assert set(fixture._ops()) == PAGE_OPS

    def test_a_fixture_that_cannot_be_read_is_said(self, tmp_path):
        with pytest.raises(SystemExit) as stop:
            devhost.FixtureIpc(tmp_path / "none.json", tmp_path / "wd")
        assert "could not be read" in str(stop.value)
