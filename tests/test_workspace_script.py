"""The script of the workspace page, run.

The other tests of the page speak HTTP to it and read the script as text.
Here the script itself runs in Node, against a small stand-in for the
browser (tests/fixtures/workspace/page_harness.js). No browser and no
package is used. Without Node on the computer these tests are skipped.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import workspace_page

NODE = shutil.which("node")
HARNESS = Path(__file__).resolve().parent / "fixtures" / "workspace" / "page_harness.js"
TOKEN = "Tok_en-123"

pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("page")
    (folder / "app.js").write_text(workspace_page.JS, encoding="utf-8")
    ids = re.findall(r'\bid="([^"]+)"', workspace_page.HTML)
    (folder / "ids.json").write_text(json.dumps(ids), encoding="utf-8")
    return folder


def play(files, scenario):
    done = subprocess.run([NODE, str(HARNESS), str(files / "app.js"), str(files / "ids.json"),
                           scenario], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_script_is_javascript(files):
    done = subprocess.run([NODE, "--check", str(files / "app.js")], capture_output=True, text=True,
                          timeout=120)
    assert done.returncode == 0, done.stderr


class TestTheToken:
    def test_it_is_taken_out_of_the_address_and_kept_in_no_storage(self, files):
        out = play(files, "token")
        assert out["hash"] == "" and out["replaced"] == ["/"]
        assert out["tokens"] == [TOKEN]                  # every request for the project carries it
        assert out["gate_hidden"] is True and out["main_hidden"] is False
        assert TOKEN not in json.dumps(out["storage"])
        assert all(name == "localStorage" and key == "ws-follow" for name, _op, key, *_ in out["storage"])

    def test_no_storage_of_the_browser_is_named_for_it(self):
        js = workspace_page.JS
        assert "ws-token" not in js and "sessionStorage" not in js.replace(
            "not in localStorage and not in\n  // sessionStorage", "")
        assert re.findall(r"store\.(?:set|get)\('([^']+)'", js) == ["ws-follow", "ws-follow"]

    def test_after_a_reload_the_page_asks_again(self, files):
        out = play(files, "reload")
        assert out["gate_hidden"] is False and out["main_hidden"] is True
        assert out["with_token"] == 0 and out["asked"] == ["/api/status"]
        assert "after a reload it asks again" in " ".join(workspace_page.HTML.split())

    def test_started_without_a_console_the_gate_says_so_and_asks_for_nothing(self, files):
        out = play(files, "no_token")
        assert out["gate_hidden"] is False and out["form_hidden"] is True
        assert "started without a console window" in out["text"]
        assert "Start it in a terminal window" in out["text"]

    def test_a_token_that_is_refused_is_said(self, files):
        out = play(files, "refused")
        assert out["gate_hidden"] is False and out["form_hidden"] is False
        assert out["said_hidden"] is False and "not the one this workspace printed" in out["said"]


class TestFollowAndTheOpenObject:
    def test_follow_opens_it_and_goes_with_it_when_a_write_replaces_it(self, files):
        out = play(files, "follow")
        assert out["first"] == ["/api/object?id=obj-2"]
        # The same journal line, a new id: the object at that place, and
        # no question for the id that is gone.
        assert out["second"] == ["/api/object?id=obj-2b"]
        assert "/api/object?id=obj-2" not in out["third"]
        assert "App/Conveyor" in out["head"] and "No object with this id" not in out["body"]

    def test_the_open_object_is_found_again_by_its_place(self, files):
        out = play(files, "replaced_without_follow")
        assert out["follow"] is False
        assert out["after"] == ["/api/object?id=obj-2b"]
        assert out["gone"] == [] and "Choose an object" in out["body"]


class TestDecisionsTakeASecondClick:
    def test_accept_revert_and_accept_all(self, files):
        out = play(files, "decisions")
        assert out["accept_first"] == 0 and out["accept_word"] == "Click again to accept FB_Pump"
        # A button the page has put there since is not armed.
        assert out["new_button"] is True and out["accept_on_new_button"] == 0
        assert out["accept_second"] == [["/api/review/accept", {"id": "obj-1", "hash": "h1"}]]
        assert out["revert_first"] == 0
        assert out["revert_second"] == [["/api/review/revert", {"id": "obj-2", "hash": "h2"}]]
        assert out["all_first"] == 0 and out["all_word"] == "Click again to accept all 2"
        assert out["all_second"] == [["/api/review/accept-all", {"items": [
            {"id": "obj-1", "hash": "h1"}, {"id": "obj-2", "hash": "h2"}]}]]

    def test_a_baseline_is_started_by_the_person_with_two_clicks(self, files):
        out = play(files, "no_baseline")
        assert "No review baseline is stored" in out["text"] and out["first"] == 0
        assert out["second"] == [["/api/review/baseline", {}]]

    def test_a_page_that_only_looks_can_read_again_and_decides_nothing(self, files):
        out = play(files, "look_only")
        assert out["refresh_hidden"] is False and out["buttons"] == 0
        assert out["posts"] == [["/api/refresh", {}]] and out["notice"] == "Done: /api/refresh"


class TestPartsOfThePage:
    def test_on_a_narrow_screen_what_is_asked_for_comes_in_front(self, files):
        out = play(files, "panes")
        assert out["start"] == "side" and out["names"] == 3
        # Following opened the object and left the person at the list.
        assert out["followed"] == ["/api/object?id=obj-2"]
        assert out["view_name"] == "Conveyor" and out["side_name"] == "Review (2)"
        assert out["after_show"] == "view" and out["selected"] == "true"
        assert out["after_tab"] == "tree" and out["after_tree"] == "view"

    def test_the_arrow_keys_move_along_the_tabs_and_the_tree(self, files):
        out = play(files, "keys")
        assert out["right"] == "tab:problems" and out["right_selected"] == "true"
        assert out["wraps"] == "tab:log" and out["other_key"] == "tab:log"
        assert out["tree"] == "tree:obj-1" and out["tree_opened"] == []
        assert out["twist"] == "true" and out["twist_shut"] == "false"

    def test_trouble_has_a_line_of_its_own_and_a_refusal_names_the_object(self, files):
        out = play(files, "trouble")
        assert out["hidden"] is False and out["text"].startswith("CODESYS is not running behind this workdir.")
        assert "as it was last read" in out["text"]
        assert out["project"].startswith("Plant.project") and "not running" not in out["project"]
        assert out["cleared"] is True
        assert out["notice"] == "FB_Pump is not in the list of changes any more. Nothing was done."
        assert out["bad"] == "notice bad"

    def test_every_empty_list_says_so(self, files):
        out = play(files, "empty")
        assert "Nothing to review" in out["review"]
        assert "0 errors, 0 warnings" in out["problems"] and "left no messages" in out["problems"]
        assert "Nothing is written in the journal yet" in out["journal"]
        assert 'No object has "zzz" in its name.' in out["tree"]

    def test_every_part_the_script_asks_for_is_in_the_document(self):
        ids = set(re.findall(r'\bid="([^"]+)"', workspace_page.HTML))
        asked = set(re.findall(r"\$\('([^']+)'\)", workspace_page.JS))
        assert asked and asked <= ids, asked - ids


class TestRedrawing:
    def test_focus_and_scroll_stay_where_the_person_had_them(self, files):
        out = play(files, "focus")
        assert out["key"] == "show:obj-2" and out["new_button"] is True and out["scroll"] == 120
        assert out["tree"] == "tree:obj-1" and out["tab"] == "tab:problems"

    def test_what_did_not_change_is_not_drawn_again(self, files):
        out = play(files, "quiet")
        assert out == {"object_kept": True, "object_drawn_when_changed": True, "log_kept": True,
                       "log_drawn_when_new": True, "log_scroll": 55}

    def test_text_that_looks_like_markup_is_put_as_text(self, files):
        out = play(files, "markup")
        assert out == {"markup": [], "tree": True, "head": True, "body": True, "log": True}
