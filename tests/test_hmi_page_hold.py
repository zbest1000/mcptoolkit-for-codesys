"""The watcher side of a build: pages are made beside the old ones and
held until the host has compared them (scripts/handlers/hmi_page_h.py).

The handler runs here against a project made of plain objects, so that
keeping, taking back, a failure half way, a hold that runs out and a
watcher that stops are proven without CODESYS.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from handlers import hmi_page_h, visu_h  # noqa: E402


class Node:
    """An object of the project tree: the project, an application, a
    folder or a visualization."""
    count = 0

    def __init__(self, name, parent=None, visu=False, app=False):
        Node.count += 1
        self.name, self.parent = name, parent
        self.is_visualobject, self.is_application = visu, app
        self.guid = "g%d" % Node.count
        self.children = []
        self.elements = []
        self.fixed = False                # CODESYS refuses to rename it
        if parent is not None:
            parent.children.append(self)

    def get_name(self):
        return self.name

    def get_children(self, recursive=False):
        out = []
        for child in self.children:
            out.append(child)
            if recursive:
                out.extend(child.get_children(True))
        return out

    def rename(self, name):
        if self.fixed:
            raise RuntimeError("the object is in use")
        self.name = name

    def remove(self):
        self.parent.children.remove(self)

    def create_visualobject(self, name):
        if any(c.name.lower() == name.lower() for c in self.children):
            raise RuntimeError("an object named %s is there" % name)
        return Node(name, self, visu=True)


def path_of(node):
    parts = []
    while node is not None and node.parent is not None:
        parts.insert(0, node.name)
        node = node.parent
    return "/".join(parts)


@pytest.fixture
def world(monkeypatch):
    proj = Node("project")
    proj.active_application = None
    device = Node("Device", proj)
    app = Node("Application", device, app=True)
    other = Node("Panel2", device, app=True)
    w = {"proj": proj, "app": app, "other": other, "now": [1000.0]}
    monkeypatch.setattr(hmi_page_h, "HELD", {})
    monkeypatch.setattr(hmi_page_h, "NOTES", [])
    monkeypatch.setattr(hmi_page_h.time, "time", lambda: w["now"][0])
    h = hmi_page_h.h
    monkeypatch.setattr(h, "resolve_project", lambda args: proj)
    monkeypatch.setattr(h, "resolve_application",
                        lambda p, name=None: other if name == "Panel2" else app)
    monkeypatch.setattr(h, "tree_path", path_of)
    monkeypatch.setattr(h, "visu_page_problems", lambda page: [])
    monkeypatch.setattr(visu_h, "_driver", lambda: None)
    monkeypatch.setattr(visu_h, "_check_specs", lambda specs, strict=True: None)
    monkeypatch.setattr(visu_h, "_write_page", lambda visu, page: None)

    def add(_proj, visu, specs):
        for spec in specs:
            if spec.get("name") == "boom":
                raise RuntimeError("CODESYS refused the element boom")
            visu.elements.append(dict(spec))
    monkeypatch.setattr(visu_h, "_add", add)
    monkeypatch.setattr(hmi_page_h, "_read_back", lambda visu: {
        "name": visu.name, "page": {}, "elements": [dict(e) for e in visu.elements]})
    return w


def page(name, *elements):
    return {"name": name, "width": 800, "height": 480,
            "elements": [{"name": e, "type": "Rectangle"} for e in elements]}


def pages_of(node):
    return sorted((v.name, [e["name"] for e in v.elements])
                  for v in node.get_children(True) if v.is_visualobject)


def old_page(world, name, *elements, **where):
    visu = Node(name, where.get("under", world["app"]), visu=True)
    visu.elements = [{"name": e} for e in elements]
    return visu


class TestKeepAndTakeBack:
    def test_new_pages_are_held_and_kept(self, world):
        out = hmi_page_h.op_put_pages({"pages": [page("Main", "a"), page("Dlg", "b")]})
        assert out["created"] == ["Main", "Dlg"] and out["replaced"] == []
        assert [p["name"] for p in out["pages"]] == ["Main", "Dlg"]
        assert list(hmi_page_h.HELD) == [out["token"]]
        done = hmi_page_h.op_finish_pages({"token": out["token"], "action": "keep"})
        assert done["state"] == "The new pages stay." and hmi_page_h.HELD == {}
        assert pages_of(world["app"]) == [("Dlg", ["b"]), ("Main", ["a"])]

    def test_a_replaced_page_waits_under_another_name_until_kept(self, world):
        old_page(world, "Main", "old")
        out = hmi_page_h.op_put_pages({"pages": [page("Main", "new")], "replace": ["Main"]})
        assert out["replaced"] == ["Main"]
        assert pages_of(world["app"]) == [("Main", ["new"]), ("Main_hmi_before", ["old"])]
        done = hmi_page_h.op_finish_pages({"token": out["token"], "action": "keep"})
        assert done["replaced"] == ["Main"]
        assert pages_of(world["app"]) == [("Main", ["new"])]

    def test_take_back_gives_the_old_pages_their_names_again(self, world):
        old_page(world, "Main", "old")
        before = pages_of(world["app"])
        out = hmi_page_h.op_put_pages({"pages": [page("Main", "new"), page("Dlg", "d")],
                                       "replace": ["Main"]})
        done = hmi_page_h.op_finish_pages({"token": out["token"], "action": "take_back"})
        assert "Main stand again" in done["state"]
        assert pages_of(world["app"]) == before and hmi_page_h.HELD == {}

    def test_a_finished_build_cannot_be_finished_twice(self, world):
        out = hmi_page_h.op_put_pages({"pages": [page("Main", "a")]})
        hmi_page_h.op_finish_pages({"token": out["token"], "action": "keep"})
        with pytest.raises(RuntimeError, match="there is no held build"):
            hmi_page_h.op_finish_pages({"token": out["token"], "action": "take_back"})
        with pytest.raises(RuntimeError, match="'action' is keep or take_back"):
            hmi_page_h.op_finish_pages({"token": out["token"], "action": "drop"})

    def test_an_old_page_that_cannot_be_deleted_at_keep_is_named(self, world):
        old = old_page(world, "Main", "old")
        out = hmi_page_h.op_put_pages({"pages": [page("Main", "new")], "replace": ["Main"]})
        old.remove = lambda: (_ for _ in ()).throw(RuntimeError("in use"))
        done = hmi_page_h.op_finish_pages({"token": out["token"], "action": "keep"})
        assert done["left_in_place"] == ["Main_hmi_before (in use)"]
        assert "could not be deleted" in done["state"]


class TestRefusals:
    def test_a_failure_on_the_second_of_three_pages_leaves_everything_as_it_was(self, world):
        old_page(world, "One", "old1")
        old_page(world, "Two", "old2")
        before = pages_of(world["app"])
        with pytest.raises(RuntimeError) as err:
            hmi_page_h.op_put_pages({"pages": [page("One", "a"), page("Two", "boom"),
                                               page("Three", "c")],
                                     "replace": ["One", "Two"]})
        assert "the page Two could not be made" in str(err.value)
        assert "CODESYS refused the element boom" in str(err.value)
        assert "The pages are as they were before" in str(err.value)
        assert pages_of(world["app"]) == before and hmi_page_h.HELD == {}

    def test_a_page_that_is_there_and_not_named_in_replace_is_not_touched(self, world):
        old_page(world, "Main", "mine")
        with pytest.raises(RuntimeError, match="nothing was changed.*did not make"):
            hmi_page_h.op_put_pages({"pages": [page("Fresh", "x"), page("Main", "new")]})
        assert pages_of(world["app"]) == [("Main", ["mine"])]

    def test_capitals_do_not_make_another_page(self, world):
        # CODESYS tells no capitals from small letters in a name.
        old_page(world, "main", "mine")
        with pytest.raises(RuntimeError, match="did not make"):
            hmi_page_h.op_put_pages({"pages": [page("Main", "new")]})

    def test_a_page_set_aside_by_an_unfinished_build_stops_the_next(self, world):
        old_page(world, "Main_hmi_before", "old")
        with pytest.raises(RuntimeError, match="set aside by a build that did not finish"):
            hmi_page_h.op_put_pages({"pages": [page("Main", "new")]})
        assert pages_of(world["app"]) == [("Main_hmi_before", ["old"])]

    def test_a_second_build_waits_for_the_first(self, world):
        first = hmi_page_h.op_put_pages({"pages": [page("Main", "a")]})
        with pytest.raises(RuntimeError, match="An earlier build is still held"):
            hmi_page_h.op_put_pages({"pages": [page("Other", "b")]})
        assert list(hmi_page_h.HELD) == [first["token"]]
        assert pages_of(world["app"]) == [("Main", ["a"])]

    def test_a_page_to_update_must_be_there(self, world):
        with pytest.raises(RuntimeError, match="is to be updated and is not in the project"):
            hmi_page_h.op_put_pages({"pages": [{"name": "Main", "update": {"remove": [],
                                                                           "add": []}}]})

    def test_an_old_page_that_cannot_get_its_name_back_is_named(self, world):
        old = old_page(world, "Main", "old")
        out = hmi_page_h.op_put_pages({"pages": [page("Main", "new")], "replace": ["Main"]})
        old.fixed = True
        with pytest.raises(RuntimeError) as err:
            hmi_page_h.op_finish_pages({"token": out["token"], "action": "take_back"})
        assert "Not everything could be put back" in str(err.value)
        assert "Main_hmi_before" in str(err.value)


class TestTwoApplications:
    """A page is looked for in the application that is built, not in the
    whole project."""

    def test_a_page_of_the_same_name_in_another_application_is_not_in_the_way(self, world):
        theirs = old_page(world, "Main", "theirs", under=world["other"])
        out = hmi_page_h.op_put_pages({"pages": [page("Main", "ours")]})
        assert out["created"] == ["Main"]
        hmi_page_h.op_finish_pages({"token": out["token"], "action": "take_back"})
        # Taking back removes the page that was made, never the other one.
        assert pages_of(world["app"]) == []
        assert pages_of(world["other"]) == [("Main", ["theirs"])]
        assert theirs in world["other"].children

    def test_the_pages_of_the_application_and_those_elsewhere(self, world):
        folder = Node("Screens", world["app"])
        old_page(world, "Main", under=folder)
        old_page(world, "Main", under=world["other"])
        got = hmi_page_h.op_pages_there({})
        assert got["home"] == "Device/Application" and got["home_guid"] == world["app"].guid
        assert got["pages"] == [{"name": "Main", "path": "Device/Application/Screens/Main"}]
        assert got["elsewhere"] == [{"name": "Main", "path": "Device/Panel2/Main"}]
        again = hmi_page_h.op_pages_there({"application": "Panel2"})
        assert again["home"] == "Device/Panel2"
        assert [p["path"] for p in again["pages"]] == ["Device/Panel2/Main"]


class TestAHoldThatIsNotFinished:
    def held(self, world, hold=None):
        old_page(world, "Main", "old")
        args = {"pages": [page("Main", "new")], "replace": ["Main"]}
        if hold is not None:
            args["hold_s"] = hold
        return hmi_page_h.op_put_pages(args)

    def test_the_hold_has_a_length_between_ten_seconds_and_an_hour(self, world):
        assert self.held(world, 1)["held_s"] == 10.0
        hmi_page_h.HELD.clear()
        world["app"].children[:] = []
        assert self.held(world, 99999)["held_s"] == hmi_page_h.MAX_HOLD_S
        hmi_page_h.HELD.clear()
        world["app"].children[:] = []
        assert self.held(world)["held_s"] == hmi_page_h.HOLD_S

    def test_while_it_is_held_a_command_that_gives_way_is_told(self, world):
        assert hmi_page_h.holding() is None
        self.held(world, 60)
        assert "are held in CODESYS" in hmi_page_h.holding()[0]
        # A command in between changes nothing while the hold is young.
        assert hmi_page_h.before_command("pou.list", {}) is None
        assert pages_of(world["app"]) == [("Main", ["new"]), ("Main_hmi_before", ["old"])]

    def test_a_hold_that_ran_out_is_taken_back_before_the_next_command(self, world):
        self.held(world, 60)
        world["now"][0] += 61
        assert hmi_page_h.holding() is None
        notes = hmi_page_h.before_command("pou.list", {})
        assert len(notes) == 1 and "was not finished in time" in notes[0]
        assert "It was taken back" in notes[0] and "Main stand again" in notes[0]
        assert pages_of(world["app"]) == [("Main", ["old"])] and hmi_page_h.HELD == {}
        # Said once.
        assert hmi_page_h.before_command("pou.list", {}) is None

    def test_finishing_is_never_what_takes_a_hold_back(self, world):
        out = self.held(world, 60)
        world["now"][0] += 61
        assert hmi_page_h.before_command("hmi.finish_pages", {}) is None
        assert hmi_page_h.before_command("ping", {}) is None
        assert list(hmi_page_h.HELD) == [out["token"]]

    def test_an_idle_watcher_takes_a_hold_back_when_it_ran_out(self, world):
        self.held(world, 60)
        hmi_page_h.when_idle()
        assert len(hmi_page_h.HELD) == 1
        world["now"][0] += 61
        hmi_page_h.when_idle()
        assert pages_of(world["app"]) == [("Main", ["old"])] and hmi_page_h.HELD == {}
        # The command after it is told.
        assert "was not finished in time" in hmi_page_h.before_command("pou.list", {})[0]

    def test_a_watcher_that_stops_takes_every_hold_back(self, world):
        self.held(world, 3000)
        notes = hmi_page_h.when_stopping()
        assert "before the watcher stopped" in notes[0]
        assert pages_of(world["app"]) == [("Main", ["old"])] and hmi_page_h.HELD == {}

    def test_a_command_that_gave_way_keeps_the_note_for_the_next(self, world):
        self.held(world, 60)
        world["now"][0] += 61
        assert hmi_page_h.before_command("review.status", {}, gave_way=True) is None
        assert pages_of(world["app"]) == [("Main", ["old"])]
        assert "was not finished in time" in hmi_page_h.before_command("pou.list", {})[0]


class TestThePersonChangesAHeldPage:
    """Shared mode: the window can be used while the pages are held."""

    @pytest.fixture
    def held(self, world, monkeypatch):
        import _shared
        marks, front = {}, [None]
        person = _shared.Person(mark=lambda key: marks.get(key, 0), front=lambda: front[0])
        monkeypatch.setattr(hmi_page_h.h, "person", person)
        old = old_page(world, "Main", "was")
        token = hmi_page_h.op_put_pages({"pages": [page("Main", "a"), page("Next", "b")],
                                         "replace": ["Main"]})["token"]

        def change(name):
            obj = [v for v in world["app"].get_children(True) if v.name == name][0]
            front[0] = (0, obj.guid)
            person.saw_input(True)
            marks[front[0]] = marks.get(front[0], 0) + 1
            obj.elements.append({"name": "mine"})
        return token, change, old

    def test_the_old_page_is_not_given_up(self, world, held):
        token, change, _old = held
        change("Main" + hmi_page_h.PARKED)
        with pytest.raises(hmi_page_h._registry.Refused) as refused:
            hmi_page_h.op_finish_pages({"token": token, "action": "keep"})
        assert refused.value.kind == "ChangedByPerson"
        assert pages_of(world["app"]) == [("Main", ["was", "mine"])]
        ended = hmi_page_h.op_finish_pages({"token": token, "action": "take_back",
                                            "if_held": True})
        assert ended["action"] == "take_back"

    def test_a_change_of_a_new_page_stays(self, world, held):
        token, change, _old = held
        change("Main")
        out = hmi_page_h.op_finish_pages({"token": token, "action": "keep"})
        assert out["changed_by_person"] == ["Main"]
        assert pages_of(world["app"]) == [("Main", ["a", "mine"]), ("Next", ["b"])]

    def test_it_stays_when_the_pages_are_taken_back(self, world, held):
        token, change, _old = held
        change("Main")
        change("Next")
        out = hmi_page_h.op_finish_pages({"token": token, "action": "take_back"})
        assert "Main_by_hand" in out["state"] and "Next_by_hand" in out["state"]
        assert pages_of(world["app"]) == [
            ("Main", ["was"]), ("Main_by_hand", ["a", "mine"]), ("Next_by_hand", ["b", "mine"])]
