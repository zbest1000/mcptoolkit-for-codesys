"""The page of a visualization, its picture, and the user groups: the parts
that decide what is refused, what is written and what is taken back, run on
CPython against stand-ins for the CODESYS objects."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _codesys_helpers as h  # noqa: E402
from handlers import hmi_h, visu_h  # noqa: E402

from mcptoolkit_for_codesys import tools  # noqa: E402


# ---- what is refused before CODESYS sees it ---------------------------------

@pytest.mark.parametrize("args, needle", [
    ({}, "nothing to change"),
    ({"width": 800}, "'width' and 'height' go together"),
    ({"width": 0, "height": 480}, "from 1 to 8192"),
    ({"width": 800, "height": 9000}, "from 1 to 8192"),
    ({"width": 800.5, "height": 480}, "whole number"),
    ({"width": True, "height": 480}, "whole number"),
    ({"size": "fixed"}, "'size' is 'auto'"),
    ({"size": "auto", "width": 800, "height": 480}, "not both"),
    ({"usage": "popup"}, "'usage' is one of dialog, login, numpad, visualization"),
    ({"background": "nocolour"}, "background:"),
    ({"background": "transparent"}, "no transparent colour"),
    ({"interface": 5}, "'interface' is the declaration text"),
])
def test_a_page_request_that_cannot_work_is_named(args, needle):
    assert needle in "; ".join(h.visu_page_problems(args))


@pytest.mark.parametrize("args", [
    {"width": 800, "height": 480}, {"size": "auto"}, {"usage": "Dialog"},
    {"background": "#D9D9D9"}, {"background": [217, 217, 217]}, {"background": "none"},
    {"interface": "VAR_IN_OUT\n\tinst : FB_Motor;\nEND_VAR"},
    {"width": 8192, "height": 1, "usage": "numpad", "background": "white"},
])
def test_a_page_request_that_can_work_passes(args):
    assert h.visu_page_problems(args) == []


def test_the_picture_has_the_size_of_the_page_times_the_scale():
    assert h.visu_render_size(1201, 601, 1) == (1201, 601)
    assert h.visu_render_size(1201, 601, 0.5) == (601, 301)
    assert h.visu_render_size(800, 480, 2) == (1600, 960)
    assert h.visu_render_size(3, 3, 0.1) == (1, 1)


@pytest.mark.parametrize("width, height, scale, needle", [
    (0, 0, 1, "nothing to draw"),
    (800, 480, 9, "'scale' is a number from 0.1 to 4"),
    (800, 480, 0, "'scale' is a number from 0.1 to 4"),
    (800, 480, "big", "'scale' is a number from 0.1 to 4"),
    (800, 480, True, "'scale' is a number from 0.1 to 4"),
    (5000, 5000, 2, "8192"),
])
def test_a_picture_that_cannot_be_drawn_says_why(width, height, scale, needle):
    with pytest.raises(ValueError) as err:
        h.visu_render_size(width, height, scale)
    assert needle in str(err.value)


def _problems(spec, adding=True, types=None):
    types = types or ["Rectangle", "RoundedRectangle", "Button", "Frame", "Polygon",
                      "Polyline", "BezierCurve", "Line", "Image", "AlarmTable"]
    return "; ".join(h.visu_spec_problems(spec, types, adding))


@pytest.mark.parametrize("spec, needle", [
    ({"type": "Rectangle", "radius": 5}, "applies to a RoundedRectangle"),
    ({"type": "RoundedRectangle", "radius": -1}, "radius"),
    ({"type": "RoundedRectangle", "radius": "big"}, "radius"),
    ({"type": "Rectangle", "wrap": "sometimes"}, "wrap"),
    ({"type": "Button", "access": {"Operator": "sometimes"}}, "invisible, operable, visible"),
    ({"type": "Button", "access": ["Operator"]}, "access"),
    ({"type": "Button", "access": {}}, "access"),
    ({"type": "Button", "parameters": {"Dlg": {"inst": "x"}}}, "applies to a Frame"),
    ({"type": "Frame", "parameters": {"Dlg": "PLC_PRG.fb"}}, "parameters"),
    ({"type": "Polyline", "points": [[0, 0]]}, "at least 2 points"),
    ({"type": "Button", "actions": [{"kind": "user_management", "dialog": "all"}]},
     "'dialog' is one of"),
    ({"type": "Button", "actions": [{"kind": "open_dialog", "dialog": "D",
                                     "parameters": ["inst"]}]}, "parameters"),
])
def test_an_element_that_cannot_work_is_named(spec, needle):
    assert needle in _problems(spec)


@pytest.mark.parametrize("spec", [
    {"type": "RoundedRectangle", "radius": 0},
    {"type": "Rectangle", "wrap": True}, {"type": "Rectangle", "wrap": False},
    {"type": "Rectangle", "wrap": "ellipsis"},
    {"type": "Button", "access": {"None": "visible", "Operator": "operable"}},
    {"type": "Frame", "visualizations": ["Dlg"], "parameters": {"Dlg": {"inst": "PLC_PRG.fb"}}},
    {"type": "Polygon", "points": [[0, 0], [5, 0], [5, 5], [0, 5], [0, 3], [1, 2], [2, 1], [3, 0]]},
    {"type": "BezierCurve", "points": [[0, 0]] * 7},
    {"type": "Button", "actions": [{"kind": "user_management"}]},
    {"type": "Button", "actions": [{"kind": "user_management", "dialog": "logout"}]},
    {"type": "Button", "actions": [{"kind": "open_dialog", "dialog": "D",
                                    "parameters": {"inst": "PLC_PRG.fbM1"}}]},
    {"type": "AlarmTable", "x": 1, "y": 2, "width": 300, "height": 100},
])
def test_an_element_that_can_work_passes(spec):
    assert _problems(spec) == ""


def test_the_editors_own_elements_have_one_name_each():
    names = [name for name, iec in h.VISU_EXTRA_TYPES]
    iec = [iec for name, iec in h.VISU_EXTRA_TYPES]
    assert len(set(iec)) == len(iec) and len(set(names)) == len(names)
    assert {"AlarmTable", "AlarmBanner", "Trend", "Meter", "BarDisplay"} <= set(names)


# ---- the page, against stand-ins --------------------------------------------

class Size:
    def __init__(self, width, height):
        self.Width, self.Height = width, height


class Other:
    Name = "Other"

    def GetType(self):
        return type(self)


class VisualProperty:
    def GetType(self):
        class T:
            Name = "VisualProperty"
        return T

    def __init__(self):
        self.VisuSizeMode = "AutoDetect"
        self.UsageType = "Visualization"


class Background:
    UseBackgroundColor = False
    BackgroundColor = 0


class Interface:
    Text = "VAR_IN_OUT\n\t\nEND_VAR"


class Elems:
    def __init__(self):
        self.Background = Background()


class Page:
    def __init__(self):
        self.Size = Size(381, 201)
        self.VisualElemList = Elems()
        self.Interface = Interface()


class Meta:
    def __init__(self, with_property=True):
        self.Object = Page()
        self.Properties = [Other()] + ([VisualProperty()] if with_property else [])


class Manager:
    def __init__(self, meta):
        self.meta = meta
        self.kept = []

    def GetObjectToRead(self, project, guid):
        return self.meta

    def GetObjectToModify(self, project, guid):
        return self.meta

    def SetObject(self, meta, keep, extra):
        self.kept.append(keep)


class Visu:
    guid = "guid-visu"


def test_the_page_is_read_from_the_object_behind_the_editor():
    meta = Meta()
    assert visu_h._page_state(meta) == {
        "width": 381, "height": 201, "size": "auto", "usage": "visualization",
        "background": None, "interface": "VAR_IN_OUT\n\t\nEND_VAR"}
    meta.Properties[1].VisuSizeMode = "Specified"
    meta.Properties[1].UsageType = "Dialog"
    meta.Object.VisualElemList.Background.UseBackgroundColor = True
    meta.Object.VisualElemList.Background.BackgroundColor = -2500135      # 0xFFD9D9D9
    state = visu_h._page_state(meta)
    assert (state["size"], state["usage"], state["background"]) == ("fixed", "dialog", "#D9D9D9")


def test_a_codesys_without_page_settings_says_so():
    with pytest.raises(RuntimeError) as err:
        visu_h._page_state(Meta(with_property=False))
    assert "keeps no page settings" in str(err.value)


def test_what_a_request_decides_is_what_is_compared():
    wanted = visu_h._page_wanted({"width": 800, "height": 480, "usage": "Dialog",
                                  "background": [217, 217, 217], "interface": "X"})
    assert wanted == {"width": 800, "height": 480, "size": "fixed", "usage": "dialog",
                      "background": "#D9D9D9", "interface": "X"}
    assert visu_h._page_wanted({"size": "auto", "background": "none"}) == {
        "size": "auto", "background": None}
    assert visu_h._page_differences({"usage": "dialog"}, {"usage": "dialog"}) == []
    assert visu_h._page_differences({"usage": "dialog", "size": "fixed"},
                                    {"usage": "visualization", "size": "fixed"}) == [
        "usage is 'visualization', not 'dialog'"]


def _with_manager(monkeypatch, meta):
    manager = Manager(meta)
    monkeypatch.setattr(visu_h, "_object_manager", lambda: (manager, 7))
    return manager


def test_a_page_change_is_kept_only_when_all_of_it_was_taken(monkeypatch):
    meta = Meta()
    manager = _with_manager(monkeypatch, meta)

    def apply(meta, args):
        meta.Properties[1].UsageType = "Dialog"
    monkeypatch.setattr(visu_h, "_page_apply", apply)
    visu_h._write_page(Visu(), {"usage": "dialog"})
    assert manager.kept == [True]


def test_a_page_change_codesys_takes_half_is_given_back(monkeypatch):
    manager = _with_manager(monkeypatch, Meta())
    monkeypatch.setattr(visu_h, "_page_apply", lambda meta, args: None)     # takes nothing
    with pytest.raises(RuntimeError) as err:
        visu_h._write_page(Visu(), {"usage": "dialog"})
    assert "did not take the change" in str(err.value)
    assert manager.kept == [False]


def test_a_page_change_that_fails_midway_is_given_back(monkeypatch):
    manager = _with_manager(monkeypatch, Meta())

    def apply(meta, args):
        meta.Properties[1].UsageType = "Dialog"
        raise ValueError("no such member")
    monkeypatch.setattr(visu_h, "_page_apply", apply)
    with pytest.raises(ValueError):
        visu_h._write_page(Visu(), {"usage": "dialog", "interface": "X"})
    assert manager.kept == [False]


def _op_ready(monkeypatch):
    monkeypatch.setattr(visu_h, "_driver", lambda: {})
    monkeypatch.setattr(visu_h.h, "resolve_project", lambda args: object())
    monkeypatch.setattr(visu_h, "_find_visu", lambda proj, name: Visu())
    monkeypatch.setattr(visu_h.h, "tree_path", lambda obj: "Device/Application/Visu_Main")


def test_set_page_refuses_before_it_touches_the_project(monkeypatch):
    _op_ready(monkeypatch)
    touched = []
    monkeypatch.setattr(visu_h, "_read_page", lambda visu: touched.append("read"))
    monkeypatch.setattr(visu_h, "_write_page", lambda visu, args: touched.append("write"))
    with pytest.raises(RuntimeError) as err:
        visu_h.op_set_page({"visu": "Visu_Main", "width": 800})
    assert "nothing was changed" in str(err.value) and "go together" in str(err.value)
    assert touched == []


def test_set_page_reports_what_changed_and_reads_it_back(monkeypatch):
    _op_ready(monkeypatch)
    meta = Meta()
    _with_manager(monkeypatch, meta)

    def apply(meta, args):
        meta.Properties[1].UsageType = "Dialog"
        meta.Properties[1].VisuSizeMode = "Specified"
        meta.Object.Size = Size(args["width"], args["height"])
    monkeypatch.setattr(visu_h, "_page_apply", apply)
    out = visu_h.op_set_page({"visu": "Visu_Main", "width": 380, "height": 200,
                              "usage": "dialog"})
    assert out["changed"] == ["height", "size", "usage", "width"]
    assert (out["page"]["width"], out["page"]["usage"]) == (380, "dialog")


def test_set_page_fails_when_codesys_did_not_keep_it(monkeypatch):
    _op_ready(monkeypatch)
    states = [{"usage": "visualization"}, {"usage": "visualization"}]
    monkeypatch.setattr(visu_h, "_read_page", lambda visu: dict(states.pop(0)))
    monkeypatch.setattr(visu_h, "_write_page", lambda visu, args: None)
    with pytest.raises(RuntimeError) as err:
        visu_h.op_set_page({"visu": "Visu_Main", "usage": "dialog"})
    assert "did not keep the change: usage is 'visualization', not 'dialog'" in str(err.value)


def test_set_page_on_a_codesys_that_does_not_allow_it_says_nothing_changed(monkeypatch):
    _op_ready(monkeypatch)

    def boom(visu):
        raise KeyError("GetObjectToModify")
    monkeypatch.setattr(visu_h, "_read_page", boom)
    with pytest.raises(RuntimeError) as err:
        visu_h.op_set_page({"visu": "Visu_Main", "usage": "dialog"})
    assert "nothing was changed" in str(err.value)
    assert "does not let a script change the page settings" in str(err.value)


# ---- the picture -------------------------------------------------------------

def test_the_picture_is_painted_by_codesys_when_it_can(monkeypatch, tmp_path):
    _op_ready(monkeypatch)
    seen = {}

    def paint(visu, path, scale):
        seen.update(path=path, scale=scale)
        return {"width": 400, "height": 240, "page_width": 800, "page_height": 480}
    monkeypatch.setattr(visu_h, "_paint", paint)
    monkeypatch.setattr(visu_h, "_editor_shot",
                        lambda *a: pytest.fail("the editor is not needed"))
    target = str(tmp_path / "main.png")
    out = visu_h.op_screenshot({"visu": "Visu_Main", "path": target, "scale": 0.5})
    assert seen == {"path": target, "scale": 0.5}
    assert out["drawn_by"] == "codesys" and out["written"] == target
    assert (out["width"], out["page_width"]) == (400, 800)


def test_a_codesys_that_cannot_paint_falls_back_to_its_editor(monkeypatch, tmp_path):
    _op_ready(monkeypatch)

    def paint(visu, path, scale):
        raise visu_h._NoPaint()
    monkeypatch.setattr(visu_h, "_paint", paint)
    monkeypatch.setattr(visu_h, "_editor_shot",
                        lambda visu, path, wait: {"drawn_by": "editor", "wait": wait})
    out = visu_h.op_screenshot({"visu": "Visu_Main", "path": str(tmp_path / "a.png"),
                                "wait_ms": 300})
    assert out == {"drawn_by": "editor", "wait": 300}


def test_a_page_with_nothing_on_it_is_not_written_as_an_empty_picture(monkeypatch, tmp_path):
    _op_ready(monkeypatch)

    def paint(visu, path, scale):
        h.visu_render_size(0, 0, scale)
    monkeypatch.setattr(visu_h, "_paint", paint)
    target = tmp_path / "empty.png"
    with pytest.raises(RuntimeError) as err:
        visu_h.op_screenshot({"visu": "Visu_Main", "path": str(target)})
    assert "visu.screenshot:" in str(err.value) and "nothing to draw" in str(err.value)
    assert not target.exists()


def test_a_picture_is_a_png(monkeypatch):
    _op_ready(monkeypatch)
    for path in (None, "shot.jpg", "shot"):
        with pytest.raises(RuntimeError) as err:
            visu_h.op_screenshot({"visu": "Visu_Main", "path": path})
        assert "must end in .png" in str(err.value)


# ---- user groups -------------------------------------------------------------

@pytest.mark.parametrize("names, needle", [
    ([], "list of group names"), ("Operator", "list of group names"),
    (["None"], "always there"), (["two words"], "letters, digits and _"),
    (["1st"], "starts with a letter"), ([5], "letters, digits and _"),
    (["A" * 41], "letters, digits and _"), (["Operator", "Operator"], "named twice"),
])
def test_a_user_group_name_that_cannot_work_is_named(names, needle):
    assert needle in "; ".join(hmi_h.user_group_problems(names))


def test_good_user_group_names_pass():
    assert hmi_h.user_group_problems(["Operator", "Maintenance", "_svc2"]) == []


class Group:
    def __init__(self, name, ident):
        self.Name, self.Id = name, ident


class Management:
    def __init__(self, groups):
        self._groups = groups

    def GetGroups(self):
        return self._groups


class ManagerObject:
    def __init__(self, management):
        self.VisuUserMgmt = management


def test_the_groups_are_read_and_none_means_no_groups(monkeypatch):
    monkeypatch.setattr(hmi_h, "_read_obj", lambda manager: ManagerObject(None))
    assert hmi_h.user_groups(object()) == []
    monkeypatch.setattr(hmi_h, "_read_obj", lambda manager: ManagerObject(
        Management([Group("Operator", 1), Group("Maintenance", 2)])))
    assert hmi_h.user_groups(object()) == [{"name": "Operator", "id": 1},
                                           {"name": "Maintenance", "id": 2}]


def test_groups_that_exist_are_not_added_again(monkeypatch):
    monkeypatch.setattr(hmi_h, "user_groups", lambda manager: [{"name": "Operator", "id": 1}])
    monkeypatch.setattr(hmi_h, "_om", lambda: pytest.fail("nothing is to be written"))
    assert hmi_h._add_user_groups(object(), ["Operator"]) == []


# ---- the tools ---------------------------------------------------------------

def test_reading_the_page_is_read_only_and_changing_it_is_not():
    assert "codesys.visu.page" in tools._READ_ONLY
    assert "codesys.visu.set_page" not in tools._READ_ONLY
    assert "codesys.visu.screenshot" not in tools._READ_ONLY       # it writes a file
    names = {spec.name for spec in tools.REGISTRY.specs()}
    assert {"codesys.visu.page", "codesys.visu.set_page"} <= names


def test_the_element_schema_offers_what_the_watcher_takes():
    specs = {spec.name: spec for spec in tools.REGISTRY.specs()}
    props = specs["codesys.visu.add_elements"].input_schema["properties"]["elements"]["items"][
        "properties"]
    for key in ("radius", "wrap", "access", "parameters"):
        assert key in props and key in h.VISU_SPEC_KEYS
    assert "scale" in specs["codesys.visu.screenshot"].input_schema["properties"]
    assert "user_groups" in specs["codesys.visu.set_settings"].input_schema["properties"]
