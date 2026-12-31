"""What was not reviewed stays to be reviewed, and what a person decides
on is what the person was shown.

  - Only opening a project, or the assistant's first change, takes a review
    baseline. A read never does, and a project saved under another path
    keeps its review state.
  - Accept all is tied to every row that was shown, not to their number.
  - A revert that got no answer can still be undone, and a diagram is put
    back only over the diagram that was looked at.
  - The note of a held write that was taken back reaches the assistant.
  - A pause is asked once more just before a command goes to CODESYS.
  - The tools that write files are kept out of the pause state and the
    review store under every spelling of the path.

Like tests/test_pause_and_review.py this runs the real watcher handlers on
stand-in objects, and the page against the development host.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import dashboard, devhost, diagram_svg, pause, plcopen, review, server
from mcptoolkit_for_codesys.dashboard import Workspace, WorkspaceServer
from mcptoolkit_for_codesys.file_access import FileAccess
from mcptoolkit_for_codesys.ipc import IpcClient, IpcTimeout, last_gate
from mcptoolkit_for_codesys.review import Review, ReviewError
from mcptoolkit_for_codesys.schemas import Result
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

from .test_pause_and_review import NEW, OLD, edit, run, site  # noqa: F401 -- `site` is a fixture
from .test_safe_diagram_import import Text, world  # noqa: F401 -- the fixture `site` builds on
from .test_workspace_page import APP, FIXTURE, Page, dev, opened, shown  # noqa: F401

from handlers import graph_h  # noqa: E402 -- scripts/ is on the path through the imports above
import _codesys_helpers as h  # noqa: E402

PACKAGE = Path(review.__file__).resolve().parent
SAVE_AS = "codesys.project.save_as"
OK = json.dumps({"status": "ok", "data": {}})


def baselines(workdir):
    return sorted((Path(workdir) / "review").glob("*/baseline.json"))


def link_to(folder, link):
    """Another name for a folder: a link, or on Windows a junction, which
    needs no special right."""
    try:
        os.symlink(folder, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("links cannot be made here")
        import _winapi
        _winapi.CreateJunction(str(folder), str(link))


def items(site):
    return [{"id": r["id"], "hash": r["hash"]} for r in site.rows().values()]


# ===========================================================================
# The baseline
# ===========================================================================
class TestOnlyOpeningTakesABaseline:
    def test_a_read_takes_none_and_nothing_can_be_decided(self, site):
        edit(site)                                   # before anything of the review ran
        for listing in (run(site.review.changes()), run(site.review.look())):
            assert listing["count"] == 0 and listing["no_baseline"] is True
            assert "No review baseline is stored for this project" in listing["note"]
            assert site.proj.path in listing["note"] and "workspace page" in listing["note"]
        assert baselines(site.workdir) == []
        for attempt in (site.review.accept([{"id": "x", "hash": "y"}], by="page"),
                        site.review.accept_all([], by="page"),
                        site.review.revert("x", "y", by="page")):
            with pytest.raises(ReviewError) as err:
                run(attempt)
            assert err.value.kind == "ReviewNotPossible"
            assert "No review baseline is stored" in str(err.value)
        assert baselines(site.workdir) == [] and site.text("Application/FB")[1] == "n := n + 2;\n// more"

    def test_a_look_shows_the_project_all_the_same(self, site):
        look = run(site.review.look())
        assert [o["path"] for o in look["objects"]] == [
            "Application/FB", "Application/P", "Application/P/Twice"]
        fb = look["objects"][0]
        assert look["contents"][fb["id"]]["implementation"] == "n := n + 1;"
        assert fb["hash"] == review.content_hash(look["contents"][fb["id"]]) and fb["change"] is None

    def test_a_project_that_shows_up_under_another_path_is_not_accepted_by_a_look(self, site):
        run(site.review.opened())
        edit(site)
        assert list(site.rows()) == ["FB"]
        first = site.proj.path
        # What "Save as" in CODESYS does, without the server knowing of it.
        site.proj.path = str(Path(first).with_name("Plant_v2.project"))
        for _ in range(2):
            listing = run(site.review.changes())
            assert listing["count"] == 0 and listing["no_baseline"] is True
            assert "Plant_v2.project" in listing["note"]
        assert len(baselines(site.workdir)) == 1
        site.proj.path = first
        assert list(site.rows()) == ["FB"]             # still to be reviewed

    def test_the_first_change_is_compared_with_how_the_project_stood(self, site):
        # A project the user opened in CODESYS: no tool opened it.
        before = run(server.before_change(site.review, "codesys.pou.set_text", {"target": "FB"}))
        assert before["review"]["baseline"] == "taken now"
        assert "before this change" in before["review"]["note"]
        edit(site)                                   # the tool runs
        out = json.loads(run(server.after_change(
            site.workdir, site.review, "codesys.pou.set_text", {"target": "FB"}, OK,
            before=before)))
        assert out["review"]["baseline"] == "taken now" and out["status"] == "ok"
        row = site.rows(full=True)["FB"]
        assert row["before"]["implementation"] == "n := n + 1;"
        assert row["when"] == "since it was opened"
        assert site.journal()[0]["note"].startswith("no baseline was stored for this project before")
        # The next one finds it there and says nothing.
        assert run(server.before_change(site.review, "codesys.pou.set_text", {})) == {}
        assert run(server.after_change(site.workdir, site.review, "codesys.pou.set_text", {}, OK,
                                       before={})) == OK
        assert len(baselines(site.workdir)) == 1

    def test_it_is_said_even_when_the_tool_then_failed(self, site):
        before = run(server.before_change(site.review, "codesys.pou.set_text", {}))
        bad = json.dumps({"status": "error", "error": "no"})
        out = json.loads(run(server.after_change(site.workdir, site.review, "codesys.pou.set_text",
                                                 {}, bad, before=before)))
        assert out["status"] == "error" and out["review"]["baseline"] == "taken now"

    def test_not_before_a_tool_that_opens_a_project_and_not_when_switched_off(self, site):
        for tool in sorted(server.OPENS_A_PROJECT):
            assert run(server.before_change(site.review, tool, {})) == {}
        assert run(server.before_change(site.review, "codesys.pou.set_text", {},
                                        auto_baseline=False)) == {}
        assert baselines(site.workdir) == [] and site.ipc.ops == []

    def test_no_project_open_is_no_problem(self, site, monkeypatch):
        def none_open(args):
            raise RuntimeError("No project is open.")
        monkeypatch.setattr(h, "resolve_project", none_open)
        assert run(server.before_change(site.review, "codesys.system.something", {})) == {}
        with pytest.raises(ReviewError) as err:
            run(site.review.changes())
        assert "No project is open in CODESYS" in str(err.value)

    def test_a_baseline_that_cannot_be_taken_does_not_stop_the_tool(self, site):
        site.find("Application/FB").textual_implementation.broken = True
        before = run(server.before_change(site.review, "codesys.pou.set_text", {}))
        assert "could not be read" in before["problem"] and "review" not in before
        out = json.loads(run(server.after_change(site.workdir, site.review, "codesys.pou.set_text",
                                                 {}, OK, before=before)))
        assert out["status"] == "ok" and out["review"]["baseline"] == "not taken"

    def test_the_server_asks_before_every_changing_tool(self):
        text = (PACKAGE / "server.py").read_text(encoding="utf-8")
        call_one = text[text.index("async def call_one("):text.index("# Background guard")]
        assert call_one.index("await before_change(review, spec.name") \
            < call_one.index("payload = await spec.handler(ctx, arguments or {})\n                if gate")
        assert "payload, auto_baseline, before)" in call_one

    def test_the_page_shows_such_a_project_and_the_person_starts_the_baseline(self, tmp_path):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        page = Page(Workspace(tmp_path / "wd", fixture))
        try:
            assert page.ws.refresh_now() is True
            listing = page.get("/api/review")[2]
            assert listing["no_baseline"] is True and listing["count"] == 0
            assert "No review baseline is stored" in listing["note"]
            assert baselines(tmp_path / "wd") == []
            # The project can be read.
            pump = next(o for o in page.ws._mirror["look"]["objects"] if o["name"] == "FB_Pump")
            obj = page.get("/api/object?id=" + pump["id"])[2]
            assert obj["change"] is None and obj["texts"]
            # Nothing can be accepted, and Accept all is no way to a baseline.
            status, _head, body = page.post("/api/review/accept-all", {"items": []})
            assert status == 422 and "No review baseline is stored" in body["message"]
            status, _head, body = page.post("/api/review/baseline", {})
            assert status == 200 and "A baseline was started" in body["message"]
            listing = page.get("/api/review")[2]
            assert listing["no_baseline"] is False and listing["count"] == 0
            last = review.journal_read(tmp_path / "wd", None)[-1]
            assert (last["action"], last["who"], last["via"]) == ("baseline", "person", "page")
            # Where one is stored it is not a way to accept what was not shown.
            fixture.play()
            assert page.ws.refresh_now() and page.get("/api/review")[2]["count"] == 5
            status, _head, body = page.post("/api/review/baseline", {})
            assert status == 409 and "none was started" in body["message"]
            assert page.get("/api/review")[2]["count"] == 5
        finally:
            page.close()

    def test_start_baseline_is_refused_where_one_is(self, site):
        run(site.review.opened())
        edit(site)
        with pytest.raises(ReviewError) as err:
            run(site.review.start_baseline(by="page"))
        assert err.value.kind == "ReviewChanged" and list(site.rows()) == ["FB"]


class TestSavedUnderAnotherPath:
    def save_as(self, site, new, before=None):
        """What codesys.project.save_as does, as the server runs it."""
        if before is None:
            before = run(server.before_change(site.review, SAVE_AS, {"new_path": new}))
        site.proj.path = new
        payload = json.dumps({"status": "ok", "data": {"saved_as": new, "project": {"path": new}}})
        return json.loads(run(server.after_change(site.workdir, site.review, SAVE_AS,
                                                  {"new_path": new}, payload, before=before)))

    def test_the_review_state_goes_with_the_project(self, site):
        run(site.review.opened())
        edit(site)
        was = site.rows(full=True)["FB"]
        old = site.proj.path
        new = str(Path(old).with_name("Plant_v2.project"))
        out = self.save_as(site, new)
        assert out["review"]["baseline"] == "carried over" and out["review"]["objects"] == 3
        assert out["review"]["from_project"] == old
        listing = run(site.review.changes(full=True))
        assert "no_baseline" not in listing and listing["project"] == new
        row = listing["changes"][0]
        assert (row["name"], row["hash"], row["baseline_hash"]) == ("FB", was["hash"], was["baseline_hash"])
        assert row["before"]["implementation"] == "n := n + 1;" and row["when"] == "since it was opened"
        # The state of the old path is where it was.
        assert len(baselines(site.workdir)) == 2
        moved = [e for e in site.journal() if e["action"] == "baseline carried over"]
        assert len(moved) == 1 and moved[0]["project"] == new and moved[0]["from_project"] == old
        # And it can be decided on there.
        back = run(site.review.revert(row["id"], row["hash"], by="page"))
        assert back["verified"] is True and site.text("Application/FB")[1] == "n := n + 1;"

    def test_a_revert_from_before_the_save_can_be_undone_after_it(self, site):
        run(site.review.opened())
        edit(site)
        row = site.rows()["FB"]
        back = run(site.review.revert(row["id"], row["hash"], by="page"))
        new = str(Path(site.proj.path).with_name("Plant_v2.project"))
        assert self.save_as(site, new)["review"]["baseline"] == "carried over"
        look = run(site.review.look())
        assert len(look["folders"]) == 2 and look["folders"][0] == look["folder"]
        out = run(site.review.undo(back["journal_id"], by="page"))
        assert out["verified"] is True and site.text("Application/FB")[1] == "n := n + 2;\n// more"

    def test_a_baseline_that_was_at_the_new_path_is_kept_beside_it(self, site):
        first = site.proj.path
        new = str(Path(first).with_name("Plant_v2.project"))
        site.proj.path = new
        run(site.review.opened())                    # another project was there once
        site.proj.path = first
        run(site.review.opened())
        edit(site)
        out = self.save_as(site, new)
        assert out["review"]["baseline"] == "carried over"
        assert Path(out["review"]["earlier_baseline_kept_as"]).is_file()
        assert list(site.rows()) == ["FB"]

    def test_a_state_that_cannot_be_carried_is_said_and_no_new_one_is_made(self, site):
        run(site.review.opened())
        edit(site)
        baselines(site.workdir)[0].write_text("{ half a file", encoding="utf-8")
        new = str(Path(site.proj.path).with_name("Plant_v2.project"))
        out = self.save_as(site, new)
        assert out["status"] == "ok" and out["review"]["baseline"] == "not carried over"
        assert "cannot be read" in out["review"]["problem"]
        assert run(site.review.changes())["no_baseline"] is True

    def test_without_the_old_path_it_is_said(self, site):
        run(site.review.opened())
        new = str(Path(site.proj.path).with_name("Plant_v2.project"))
        out = self.save_as(site, new, before={"problem": "CODESYS did not answer"})
        assert out["review"]["baseline"] == "not carried over"
        assert "stayed with the old path" in out["review"]["problem"]

    def test_a_save_that_failed_carries_nothing(self, site):
        run(site.review.opened())
        before = run(server.before_change(site.review, SAVE_AS, {"new_path": "x"}))
        assert before == {"project_was": site.proj.path}
        bad = json.dumps({"status": "error", "error": "disk full"})
        assert run(server.after_change(site.workdir, site.review, SAVE_AS, {"new_path": "x"}, bad,
                                       before=before)) == bad
        assert len(baselines(site.workdir)) == 1

    def test_one_file_has_one_key_under_every_spelling_the_system_resolves(self, tmp_path, monkeypatch):
        real = str(tmp_path / "Plant.project")
        spelled = str(tmp_path / "PLANT~1.PRO")
        plain = os.path.realpath
        monkeypatch.setattr(os.path, "realpath",
                            lambda p, *a, **k: real if str(p) == spelled else plain(p, *a, **k))
        assert review.project_key(spelled) == review.project_key(real)
        assert review.project_key(real).startswith("Plant-")
        assert review.project_key(str(tmp_path / "Other.project")) != review.project_key(real)

    @pytest.mark.skipif(os.name != "nt", reason="short 8.3 names are a Windows thing")
    def test_the_short_name_of_a_file_is_the_same_project(self, tmp_path):
        import ctypes
        file = tmp_path / "A long project name.project"
        file.write_text("x", encoding="utf-8")
        buf = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetShortPathNameW(str(file), buf, 1024) \
                or buf.value.lower() == str(file).lower():
            pytest.skip("this volume makes no short names")
        assert review.project_key(buf.value) == review.project_key(str(file))


# ===========================================================================
# Accept all
# ===========================================================================
class TestAcceptAllIsWhatWasShown:
    def test_content_that_changed_after_the_list_was_shown_is_not_accepted(self, site):
        run(site.review.opened())
        edit(site)
        seen = items(site)
        before = site.baseline_bytes()
        edit(site, "n := 9999;  // never shown to the person")
        with pytest.raises(ReviewError) as err:
            run(site.review.accept_all(seen, by="page"))
        assert err.value.kind == "ReviewChanged"
        assert "Application/FB was changed after the list was shown" in str(err.value)
        assert site.baseline_bytes() == before and list(site.rows()) == ["FB"]
        assert not [e for e in site.journal() if e["action"] == "accept"]

    def test_a_row_that_is_gone_or_named_twice_is_refused(self, site):
        run(site.review.opened())
        edit(site)
        seen = items(site)
        before = site.baseline_bytes()
        with pytest.raises(ReviewError) as err:
            run(site.review.accept_all(seen + seen, by="page"))
        assert err.value.kind == "ValidationError"
        edit(site, "n := n + 1;")                    # back to the baseline: no row left
        with pytest.raises(ReviewError) as err:
            run(site.review.accept_all(seen, by="page"))
        assert err.value.kind == "ReviewChanged" and "not in the list of changes any more" in str(err.value)
        with pytest.raises(ReviewError) as err:
            run(site.review.accept_all("5", by="page"))
        assert err.value.kind == "ValidationError" and site.baseline_bytes() == before

    def test_the_page_sends_what_it_showed_and_is_held_to_it(self, dev):
        rows = shown(dev)
        pump = dev.fixture.find(APP + "FB_Pump")
        kept = dev.ws.review.kept(dev.fixture.project, pump["guid"])
        pump["implementation"] += "\nxOpenValve := TRUE;  // unseen"
        status, _head, body = dev.post("/api/review/accept-all", {"items": rows})
        assert status == 409 and body["error_kind"] == "ReviewChanged"
        assert "FB_Pump was changed after the list was shown" in body["message"]
        assert dev.ws.review.kept(dev.fixture.project, pump["guid"]) == kept
        assert dev.get("/api/review")[2]["count"] == 5
        # A number is not taken any more.
        assert dev.post("/api/review/accept-all", {"count": 5})[0] == 400
        assert '{ items: shown }' in dashboard.workspace_page.JS
        assert "count: r.changes.length" not in dashboard.workspace_page.JS


# ===========================================================================
# Revert and undo
# ===========================================================================
def states(site, action="revert"):
    return [e.get("state") for e in site.journal() if e["action"] == action]


class TestARevertThatGotNoAnswer:
    def start(self, site):
        run(site.review.opened())
        edit(site)
        site.review.reread_wait_s = 0
        return site.rows()["FB"]

    def test_written_and_the_answer_never_came(self, site):
        row = self.start(site)
        site.ipc.unanswered.add("review.put_text")
        with pytest.raises(IpcTimeout):
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert site.text("Application/FB")[1] == "n := n + 1;"       # it was written
        assert states(site) == ["started", "unknown"]
        end = site.journal()[-1]
        assert "IpcTimeout" in end["message"] and end["of"] == site.journal()[-2]["id"]
        # It can be undone: the object holds what the revert was putting back.
        site.ipc.unanswered.clear()
        out = run(site.review.undo(end["of"], by="page"))
        assert out["verified"] is True and site.text("Application/FB")[1] == "n := n + 2;\n// more"
        assert site.rows()["FB"]["hash"] == row["hash"]

    def test_never_written_so_there_is_nothing_to_write_back(self, site):
        row = self.start(site)
        site.ipc.lost.add("review.put_text")
        with pytest.raises(IpcTimeout):
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert states(site) == ["started", "unknown"]
        site.ipc.lost.clear()
        site.ipc.calls.clear()
        out = run(site.review.undo(site.journal()[-1]["of"], by="page"))
        assert out["nothing_to_write"] is True and "already holds" in out["warnings"][0]
        assert "review.put_text" not in site.ipc.ops
        assert site.text("Application/FB")[1] == "n := n + 2;\n// more"
        assert states(site, "undo") == ["done"]
        with pytest.raises(ReviewError) as err:
            run(site.review.undo(site.journal()[-2]["of"], by="page"))
        assert "undone already" in str(err.value)

    def test_changed_since_so_the_undo_is_refused_and_the_text_is_kept(self, site):
        row = self.start(site)
        site.ipc.unanswered.add("review.put_text")
        with pytest.raises(IpcTimeout):
            run(site.review.revert(row["id"], row["hash"], by="page"))
        site.ipc.unanswered.clear()
        edit(site, "n := 5;  // work after the revert")
        journal_id = site.journal()[-1]["of"]
        with pytest.raises(ReviewError) as err:
            run(site.review.undo(journal_id, by="page"))
        assert err.value.kind == "ReviewChanged" and "got no answer from CODESYS" in str(err.value)
        assert "replaced_text()" in str(err.value)
        assert site.text("Application/FB")[1] == "n := 5;  // work after the revert"
        assert site.review.replaced_text(journal_id)["implementation"] == "n := n + 2;\n// more"

    def busy_after_the_write(self, site, times):
        """The read after the write is refused: another server holds a write."""
        plain, left = site.ipc.call, {"n": 0}

        async def call(op, args=None, timeout_s=None):
            if op == "review.snapshot" and left["n"] > 0:
                left["n"] -= 1
                site.ipc.calls.append((op, dict(args or {})))
                return Result(id="1", status="error", error_kind="WriteHeld",
                              error="A write of Q is held in CODESYS while it is compared.")
            out = await plain(op, args, timeout_s)
            if op == "review.put_text":
                left["n"] = times
            return out
        site.ipc.call = call

    def test_the_read_after_the_write_is_tried_again(self, site):
        row = self.start(site)
        self.busy_after_the_write(site, 2)
        out = run(site.review.revert(row["id"], row["hash"], by="page"))
        assert out["verified"] is True and "warnings" not in out
        end = site.journal()[-1]
        assert end["state"] == "done" and end["to_hash"] and "to_hash_assumed" not in end

    def test_a_revert_that_could_not_be_read_again_can_still_be_undone(self, site):
        row = self.start(site)
        self.busy_after_the_write(site, 99)
        out = run(site.review.revert(row["id"], row["hash"], by="page"))
        assert out["verified"] is False
        assert "could not be read again after the write (A write of Q is held" in out["warnings"][0]
        end = site.journal()[-1]
        assert (end["state"], end["verified"], end["to_hash_assumed"]) == ("done", False, True)
        assert end["to_hash"] == row["baseline_hash"]
        site.ipc.call = type(site.ipc).call.__get__(site.ipc)        # the other server is done
        undone = run(site.review.undo(out["journal_id"], by="page"))
        assert undone["verified"] is True and site.text("Application/FB")[1] == "n := n + 2;\n// more"

    def test_an_undo_that_got_no_answer_is_not_written_twice(self, site):
        row = self.start(site)
        back = run(site.review.revert(row["id"], row["hash"], by="page"))
        site.ipc.unanswered.add("review.put_text")
        with pytest.raises(IpcTimeout):
            run(site.review.undo(back["journal_id"], by="page"))
        assert states(site, "undo") == ["started", "unknown"]
        site.ipc.unanswered.clear()
        site.ipc.calls.clear()
        out = run(site.review.undo(back["journal_id"], by="page"))
        assert out["nothing_to_write"] is True and "review.put_text" not in site.ipc.ops
        assert site.text("Application/FB")[1] == "n := n + 2;\n// more"

    def test_a_revert_that_was_refused_still_has_nothing_to_undo(self, site):
        row = self.start(site)
        site.before_op["review.put_text"] = lambda: edit(site, "n := 8;")
        with pytest.raises(ReviewError):
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert states(site) == ["started", "failed"]
        with pytest.raises(ReviewError) as err:
            run(site.review.undo(site.journal()[-1]["of"], by="page"))
        assert "did not finish" in str(err.value) and site.text("Application/FB")[1] == "n := 8;"

    def test_the_page_lists_it_and_undoes_it(self, dev):
        row = dev.row("FB_Pump")
        new = dev.fixture.find(APP + "FB_Pump")["implementation"]
        plain = dev.fixture.call

        async def call(op, args=None, timeout_s=120.0):
            out = await plain(op, args, timeout_s)
            if op == "review.put_text":
                raise IpcTimeout("No result for op after 120.0s. It may still complete.")
            return out
        dev.fixture.call = call
        status, _head, body = dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 502 and body["error_kind"] == "IpcTimeout"
        assert dev.fixture.find(APP + "FB_Pump")["implementation"] != new      # it was written
        dev.fixture.call = plain
        # The page read the project again by itself and offers the undo.
        listing = dev.get("/api/review")[2]
        assert "FB_Pump" not in [r["name"] for r in listing["changes"]]
        assert [(v["path"], v.get("unsure")) for v in listing["reverted"]] == [(APP + "FB_Pump", True)]
        status, _head, body = dev.post("/api/review/undo",
                                       {"journal_id": listing["reverted"][0]["journal_id"]})
        assert status == 200 and body["result"]["verified"] is True
        assert dev.fixture.find(APP + "FB_Pump")["implementation"] == new
        assert dev.get("/api/review")[2]["reverted"] == []
        assert "CODESYS gave no answer" in dashboard.workspace_page.JS

    def test_the_page_waits_as_long_as_the_server_was_told_to(self, tmp_path, monkeypatch, capsys):
        ws = Workspace(tmp_path / "a", timeout_scale=2.5)
        try:
            assert ws.ipc._ipc.timeout_scale == 2.5
        finally:
            ws.close()
        seen = []

        def start(self):
            seen.append(self)
            raise KeyboardInterrupt

        monkeypatch.setattr(WorkspaceServer, "start", start)
        monkeypatch.setenv("MCPTOOLKIT_TIMEOUT_SCALE", "3")
        dashboard.main(["--workdir", str(tmp_path / "b"), "--port", "0"])
        dashboard.main(["--workdir", str(tmp_path / "c"), "--port", "0", "--timeout-scale", "1.5"])
        capsys.readouterr()
        assert [s.workspace.ipc._ipc.timeout_scale for s in seen] == [3.0, 1.5]


THIRD = [{"logic": "xDone", "coils": ["xOut"]}]


class TestADiagramIsPutBackOnlyOverWhatWasLookedAt:
    def test_a_write_between_the_look_and_the_write_is_caught_in_codesys(self, site):
        run(site.review.opened())
        site.ladder(NEW)
        row = site.rows()["P"]

        def assistant_writes():                      # a queued write_ladder gets there first
            site.find("Application/P").xml = plcopen.ladder("P", THIRD)
        site.before_op["pou.write_diagram"] = assistant_writes
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewChanged"
        assert "was changed after it was read, so nothing was written" in str(err.value)
        assert site.rungs() == THIRD and graph_h.HELD == {}
        assert [n.get_name() for n in site.app.get_children()] == ["FB", "P"]
        assert states(site) == ["started", "failed"]

    def test_the_mark_goes_with_the_write_and_an_unchanged_diagram_is_put_back(self, site):
        run(site.review.opened())
        site.ladder(NEW)
        row = site.rows()["P"]
        site.ipc.calls.clear()
        out = run(site.review.revert(row["id"], row["hash"], by="page"))
        assert out["verified"] is True and site.rungs() == OLD
        sent = next(a for op, a in site.ipc.calls if op == "pou.write_diagram")
        assert len(sent["expect_digest"]) == 32
        # Undo carries the mark of what the revert left.
        site.ipc.calls.clear()
        run(site.review.undo(out["journal_id"], by="page"))
        assert next(a for op, a in site.ipc.calls if op == "pou.write_diagram")["expect_digest"]
        assert site.rungs() == NEW

    def test_the_watcher_refuses_a_mark_that_is_not_the_objects(self, site):
        xml = plcopen.ladder("P", NEW)
        for name in ("P", "Gone"):
            with pytest.raises(RuntimeError) as err:
                graph_h.op_write_diagram({"name": name, "xml": xml.replace('"P"', '"%s"' % name),
                                          "parent": "Application", "overwrite": True,
                                          "expect_digest": "0" * 32})
            assert "changed after it was read" in str(err.value)
            assert "Nothing was written." in str(err.value)
        assert site.rungs() == OLD and graph_h.HELD == {}

    def test_the_assistants_write_tools_do_not_take_the_mark(self):
        for name in ("write_ladder", "write_fbd", "write_sfc", "write_cfc"):
            schema = REGISTRY.get("codesys.pou." + name).input_schema
            assert "expect_digest" not in schema["properties"]
            assert schema["additionalProperties"] is False

    def test_the_page_over_the_development_host(self, dev):
        row = dev.row("Conveyor")
        plain = dev.fixture.call

        async def call(op, args=None, timeout_s=120.0):
            if op == "pou.write_diagram":
                obj = dev.fixture.find(APP + "Conveyor")
                obj["xml"] = obj["xml"].replace("xStop", "xHalt")
            return await plain(op, args, timeout_s)
        dev.fixture.call = call
        status, _head, body = dev.post("/api/review/revert", {"id": row["id"], "hash": row["hash"]})
        assert status == 409 and body["error_kind"] == "ReviewChanged", body
        assert "xHalt" in dev.fixture.find(APP + "Conveyor")["xml"] and dev.fixture.held == {}

    def test_a_diagram_over_text_is_not_offered_because_it_could_not_be_undone(self, site):
        run(site.review.opened())
        p = site.find("Application/P")
        p.xml = ""
        p.textual_implementation = Text("xOut := xIn;")
        row = site.rows()["P"]
        assert "The body was a diagram at the baseline and is text now." in row["diagram_differences"]
        assert row["can_revert"] is False
        assert "could not be undone by this version" in row["cannot_revert_because"]
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewNotPossible" and "Nothing was changed" in str(err.value)
        assert p.textual_implementation.text == "xOut := xIn;" and "pou.write_diagram" not in site.ipc.ops


# ===========================================================================
# The note of a held write that was taken back
# ===========================================================================
class TestTheNoteOfAHeldWriteReachesTheAssistant:
    def hold_and_let_it_expire(self, site):
        held = run(site.ipc.call("pou.write_diagram", {
            "name": "P", "xml": plcopen.ladder("P", NEW), "overwrite": True, "hold": "tok",
            "parent": "Application"}))
        assert held.status == "ok" and list(graph_h.HELD) == ["tok"]
        graph_h.HELD["tok"]["until"] = time.time() - 1
        graph_h.when_idle()
        assert graph_h.HELD == {} and len(graph_h.NOTES) == 1

    def test_a_command_that_gives_way_does_not_take_it(self, site):
        self.hold_and_let_it_expire(site)
        look = run(site.review.look())               # the page, or codesys.review.changes
        assert "unfinished_writes" not in look and len(graph_h.NOTES) == 1
        polled = run(site.ipc.call("review.snapshot", {"only": [], "_yield": True}))
        assert "unfinished_writes" not in polled.data and len(graph_h.NOTES) == 1
        # The assistant's next tool is told, once.
        told = run(site.ipc.call("review.snapshot", {"only": []}))
        assert len(told.data["unfinished_writes"]) == 1
        assert "A write of P was held" in told.data["unfinished_writes"][0]
        assert "It was taken back." in told.data["unfinished_writes"][0]
        assert graph_h.NOTES == []
        assert "unfinished_writes" not in run(site.ipc.call("review.snapshot", {"only": []})).data

    def test_a_command_that_gives_way_still_takes_an_expired_write_back(self, site):
        run(site.ipc.call("pou.write_diagram", {
            "name": "P", "xml": plcopen.ladder("P", NEW), "overwrite": True, "hold": "tok",
            "parent": "Application"}))
        graph_h.HELD["tok"]["until"] = time.time() - 1
        polled = run(site.ipc.call("review.snapshot", {"only": [], "_yield": True}))
        assert polled.status == "ok" and "unfinished_writes" not in polled.data
        assert graph_h.HELD == {} and site.rungs() == OLD and len(graph_h.NOTES) == 1

    def test_the_hook_is_told_whether_the_command_gave_way(self):
        scripts = Path(graph_h.__file__).resolve().parent.parent
        text = (scripts / "watcher.py").read_text(encoding="utf-8")
        assert 'gave_way = bool(args.get("_yield"))' in text
        assert "_registry.run_hooks(_registry.BEFORE, (op, args, gave_way), log_error)" in text
        assert graph_h.before_command("review.snapshot", {}, True) is None


# ===========================================================================
# Pause, at the last moment
# ===========================================================================
PAUSED = json.dumps({"status": "error", "error_kind": "PausedByUser", "error": "paused by the user"})


class Sent(IpcClient):
    """A client whose commands are answered at once, and counted."""

    def __init__(self, workdir):
        super().__init__(workdir)
        self.sent = []

    def _write_command(self, cmd):
        self.sent.append(cmd.op)

    async def _await_result(self, cmd_id, timeout_s):
        return Result(id=cmd_id, status="ok", data={})


class TestThePauseIsAskedAgainBeforeTheCommandGoes:
    def test_a_call_that_waited_is_not_sent_once_the_person_has_paused(self, tmp_path):
        ipc = Sent(tmp_path)

        async def go():
            async def first():                       # a write and its finish, together
                async with ipc.together():
                    await ipc.call("pou.write_diagram", {})
                    await asyncio.sleep(0.05)
                    pause.set_pause(tmp_path, True, note="stop", by="page")
                    await ipc.call("pou.finish_diagram", {})

            async def second():                      # passed the gate at entry, then waits
                assert pause.check(tmp_path, "codesys.pou.set_text", {}) is None
                await asyncio.sleep(0.01)
                with last_gate(lambda: pause.check(tmp_path, "codesys.pou.set_text",
                                                   {"target": "FB"})) as gate:
                    out = await ipc.call("pou.set_text", {})
                return out, gate
            return (await asyncio.gather(first(), second()))[1]
        out, gate = run(go())
        assert out.status == "error" and out.error_kind == "PausedByUser"
        assert "The user has paused this server" in out.error
        assert ipc.sent == ["pou.write_diagram", "pou.finish_diagram"]       # never written
        assert json.loads(gate.refusal)["note"] == "stop"
        last = review.journal_read(tmp_path, None)[-1]
        assert (last["tool"], last["result"]) == ("codesys.pou.set_text", "refused: paused")

    def test_it_is_asked_once_and_a_held_write_is_always_finished(self, tmp_path):
        ipc = Sent(tmp_path)
        asked = []

        async def go():
            with last_gate(lambda: asked.append(1)) as gate:
                await ipc.call("pou.write_diagram", {})
                await ipc.call("pou.finish_diagram", {})
                await ipc.call("project.save", {})
            with last_gate(lambda: PAUSED):
                finish = await ipc.call("pou.finish_diagram", {})
                refused = await ipc.call("project.save", {})
                later = await ipc.call("project.save", {})
            return gate, finish, refused, later
        gate, finish, refused, later = run(go())
        assert asked == [1] and gate.refusal is None
        assert finish.status == "ok" and refused.error_kind == "PausedByUser" and later.status == "ok"
        assert run(ipc.call("project.save", {})).status == "ok"       # no gate outside the block

    def test_the_refusal_is_the_result_and_is_written_down_once(self, site):
        pause.set_pause(site.workdir, True, by="page")
        refusal = pause.check(site.workdir, "codesys.pou.set_text", {"target": "FB"})
        assert run(server.after_change(site.workdir, site.review, "codesys.pou.set_text",
                                       {"target": "FB"}, refusal)) == refusal
        assert [e.get("result") for e in site.journal() if e["action"] == "tool"] == ["refused: paused"]

    def test_the_server_sets_the_gate_for_changing_tools_and_the_page_says_the_limit(self):
        text = (PACKAGE / "server.py").read_text(encoding="utf-8")
        assert "with last_gate(lambda: _pause.check(workdir, spec.name, arguments)) as gate:" in text
        assert "if gate.refusal is not None:\n                    payload = gate.refusal" in text
        said = (PACKAGE / "dashboard.py").read_text(encoding="utf-8")
        assert "one that was already sent to CODESYS may" in said


# ===========================================================================
# The tools that write files
# ===========================================================================
class TestProtectedPathsUnderEverySpelling:
    TOOL = "codesys.project.export_xml"

    @pytest.fixture
    def guarded(self, tmp_path):
        workdir = tmp_path / "a workdir with a long name"
        (workdir / "review" / "k").mkdir(parents=True)
        (workdir / "review" / "k" / "baseline.json").write_text("{}", encoding="utf-8")
        pause.set_pause(workdir, True, by="page")
        return workdir, FileAccess(protected=server.protected_paths(workdir))

    def refused(self, access, path):
        return access.check(self.TOOL, {"path": str(path)})

    def test_plain_spellings_and_what_is_beside_them(self, guarded):
        workdir, access = guarded
        for path in (workdir / "pause.json", workdir / "review" / "k" / "baseline.json",
                     workdir / "review" / "new" / "deeper" / "x.xml", workdir / "review"):
            assert "where these tools do not write" in self.refused(access, path), path
        assert self.refused(access, workdir / "export.xml") is None
        assert self.refused(access, workdir.parent / "export.xml") is None
        assert self.refused(access, workdir / "exports" / "review" / "x.xml") is None

    def test_a_link_to_the_folder_leads_to_the_same_files(self, guarded, tmp_path):
        workdir, access = guarded
        link = tmp_path / "other-name"
        link_to(workdir, link)
        for path in (link / "pause.json", link / "review" / "k" / "baseline.json",
                     link / "review" / "new" / "x.xml"):
            assert "where these tools do not write" in self.refused(access, path), path
        assert self.refused(access, link / "export.xml") is None

    @pytest.mark.skipif(os.name != "nt", reason="these spellings are Windows ones")
    def test_the_windows_spellings(self, guarded):
        import ctypes
        workdir, access = guarded
        target = workdir / "review" / "k" / "baseline.json"
        forms = {"prefix": "\\\\?\\" + str(target), "case": str(target).upper(),
                 "new file": "\\\\?\\" + str(workdir / "review" / "more" / "x.xml")}
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(str(target), buf, 1024) \
                and buf.value.lower() != str(target).lower():
            forms["short name"] = buf.value
        drive, rest = os.path.splitdrive(str(target))
        for host in ("localhost", "127.0.0.1"):
            share = "\\\\%s\\%s$%s" % (host, drive[0], rest)
            if len(drive) == 2 and os.path.exists(share):
                forms["share " + host] = share
        assert len(forms) >= 3
        for name, path in forms.items():
            assert name == "new file" or os.path.samefile(path, target)
            assert "where these tools do not write" in self.refused(access, path), (name, path)
        # Another stream of a file is not a file of its own.
        for path in (str(workdir / "pause.json") + "::$DATA", str(workdir / "export.xml") + ":s"):
            assert "names a stream inside a file" in self.refused(access, path), path
        assert pause.read(workdir).held is True

    def test_it_holds_for_every_tool_that_writes_a_file_and_only_for_those(self, guarded, tmp_path):
        from mcptoolkit_for_codesys.file_access import FILE_ARGS, WRITES
        workdir, access = guarded
        link = tmp_path / "other-name"
        link_to(workdir, link)
        for tool in sorted(WRITES):
            arg = FILE_ARGS[tool][0]
            assert access.check(tool, {arg: str(link / "review" / "x")}), tool
        assert access.check("codesys.project.open", {"path": str(link / "review" / "x")}) is None


# ===========================================================================
# The page: smaller things
# ===========================================================================
class TestThePage:
    def test_lines_of_a_part_that_is_on_one_side_only(self, dev):
        text = "PROGRAM a\nVAR\n\nEND_VAR"              # no line end at the end, one empty line
        mirror = {"build": None, "look": {"objects": [], "changes": [
            {"before": None, "after": {"declaration": text, "implementation": None}},
            {"before": {"declaration": text, "implementation": "a;\nb;"}, "after": None},
            {"before": {"declaration": "a\nb"}, "after": {"declaration": "a\nc"}}]}}
        dev.ws._index(mirror)
        assert [r["lines"] for r in mirror["look"]["changes"]] == [
            {"added": 4, "removed": 0}, {"added": 0, "removed": 6}, {"added": 1, "removed": 1}]
        # The recorded project still counts as it did.
        assert dev.row("FB_Valve")["lines"] == {"added": 8, "removed": 0}
        assert dev.row("Old_Helper")["lines"] == {"added": 0, "removed": 5}

    def test_a_drawing_is_only_given_out_for_the_xml_it_was_made_from(self, dev, monkeypatch):
        ws = dev.ws
        old = ws._svg
        made = []

        def render(xml):
            # The refresh loop reads the project again while this one draws.
            ws._svg = {}
            made.append(xml)
            return {"svg": "<svg>%d</svg>" % len(made), "name": xml}
        monkeypatch.setattr(diagram_svg, "render", render)
        first = ws._picture("id-1", "now", "<old/>")
        assert first["name"] == "<old/>" and ws._svg == {}       # not in the new cache
        assert old != {} or first                                # it went to the one it came from
        second = ws._picture("id-1", "now", "<new/>")
        assert second["name"] == "<new/>"
        ws._svg = {}
        a = ws._picture("id-1", "now", "<a/>")
        b = ws._picture("id-1", "now", "<b/>")                   # same object, other content
        assert a["name"] == "<a/>" and b["name"] == "<b/>"

    def test_the_cache_serves_the_same_content_once(self, dev, monkeypatch):
        calls = []
        monkeypatch.setattr(diagram_svg, "render", lambda xml: calls.append(xml) or {"svg": xml})
        dev.ws._svg = {}
        assert dev.ws._picture("i", "now", "<a/>") is dev.ws._picture("i", "now", "<a/>")
        assert calls == ["<a/>"]

    def test_the_status_says_whether_there_is_a_token_and_never_the_token(self, tmp_path):
        fixture = devhost.FixtureIpc(FIXTURE, tmp_path / "wd")
        for with_token in (True, False):
            ws = Workspace(tmp_path / "wd", fixture, with_token=with_token)
            try:
                status = ws.status()
                assert status["token"] is with_token
                assert ws.token is None or ws.token not in json.dumps(status)
            finally:
                ws.close()

    def test_the_development_host_stays_out_of_a_real_workdir(self, tmp_path, capsys):
        real = tmp_path / "real"
        real.mkdir()
        (real / "watcher.ready").write_text(json.dumps({"pid": 4, "ts": 1.0}), encoding="utf-8")
        pause.set_pause(real, True, by="command line")
        before = {p.name: p.read_bytes() for p in real.rglob("*") if p.is_file()}
        with pytest.raises(SystemExit) as stop:
            dashboard.main(["--fixture", str(FIXTURE), "--workdir", str(real), "--port", "0"])
        assert "takes no --workdir" in str(stop.value) and "Nothing was started" in str(stop.value)
        assert {p.name: p.read_bytes() for p in real.rglob("*") if p.is_file()} == before
        assert pause.read(real).held is True and pause.read(real).by == "command line"
        text = (PACKAGE / "dashboard.py").read_text(encoding="utf-8")
        assert "shown = on_a_console()\n" in text and "or fixture is not None" not in text

    def test_journal_0_is_none(self, site):
        run(site.review.opened())
        edit(site)
        spec = REGISTRY.get("codesys.review.status")
        ctx = ToolContext(ipc=site.ipc, install=None, manager=None)

        def journal(args):
            return json.loads(run(spec.handler(ctx, args)))["data"]["journal"]
        assert journal({"journal": 0}) == []
        assert len(journal({})) == 1 and len(journal({"journal": 1})) == 1

    def test_no_text_names_a_tool_that_does_not_exist(self):
        import re
        names = {s.name for s in REGISTRY.specs()}
        for path in sorted(PACKAGE.rglob("*.py")):
            for word in re.findall(r"codesys\.shutdown\b", path.read_text(encoding="utf-8")):
                pytest.fail("%s names %s, which is no tool" % (path.name, word))
        assert "codesys.build.force_recompile" in names
        with pytest.raises(ReviewError) as err:
            class Old:
                workdir = "."

                async def call(self, op, args=None, timeout_s=None):
                    return Result(id="1", status="error", error="Unknown op: 'review.snapshot'")
            run(Review(Old()).changes())
        assert "codesys.build.force_recompile" in str(err.value)
