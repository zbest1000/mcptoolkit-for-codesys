# -*- coding: utf-8 -*-
"""
Shared mode: the person works in the CODESYS window while tools run.

The idea and the timer are by MoonSigh99 (issue 8). In the "online" mode the
watcher script never ends: it loops and waits with system.delay. CODESYS
disables its tree, menus and editors for as long as a script runs, whatever
that script does. MoonSigh99 tried to keep the script alive and pump the
messages itself (Application.DoEvents together with Application.RaiseIdle),
and the window stayed locked: the lock belongs to the running script, not to
a message queue that is not served. So a message pump does not help. What
helps is that the script RETURNS. A System.Windows.Forms.Timer that it leaves
behind keeps firing on the same primary thread, with no thread of our own.

What that costs, and how it is dealt with here:

  - Without a running script, online.create_online_application fails with
    "Stack empty." (found by MoonSigh99), and system.prompt_handling has no
    effect. Both are back inside a script run, and the IDE command "Execute
    Script File..." starts one from here. What such a run returns keeps
    working after it ended. See ScriptRuns and OnlineShim. CODESYS keeps
    about 0.8 MB for every run, so a run is made only where it is needed.
  - Timer ticks also fire inside other work: a build the person started, a
    message box, our own system.delay. A tick therefore only writes the
    heartbeat and notes that work is due. The work is done in
    Application.Idle, which does not fire inside a build or a delay.
  - Idle does fire under a dialog of the person. Nothing is run then: see
    SharedHost.person_in_the_way.
  - The person types while tools write: see Person.

Checked on CODESYS V3.5 SP22, SP20 and SP19.
"""
import os
import time
import traceback

import _registry
import _codesys_helpers as h


EXECUTE_SCRIPT_GUID = "974e36d0-d2ed-4dcc-9505-2e4f2fb9c70d"
BRIDGE_KEY = "mcptoolkit.bridge"
BRIDGE_FILE = "_bridge_run.py"

TICK_MS = 100
# A command that cannot be run because the person is in the way is answered
# after this time, or after half its deadline when that is shorter.
HOLD_ANSWER_S = 20.0
# These finish a write that is held for comparison. They wait as long as
# they can: answered too early, the write would be taken back.
FINISHING_OPS = frozenset(["pou.finish_diagram", "hmi.finish_pages"])

# These run inside a script run. Either they rely on what CODESYS does with
# prompts while a script runs, or they replace objects in several steps and
# the person must not click into the middle of that. The window is locked
# for as long as they take.
RUN_OPS = frozenset([
    "project.open", "project.create", "project.create_standard", "project.close",
    "project.import_xml", "library.resolve_missing", "device.update", "online.login",
    "pou.write_diagram", "pou.finish_diagram", "hmi.put_pages", "hmi.finish_pages",
])


class ScriptRuns(object):
    """Runs a function with a script running, synchronously.

    `names` is the watcher's globals, where the CODESYS objects are looked
    up. Each script run has its own `online` and `system`, and only those
    work inside it, so they are put in place for the time of the run.
    """

    def __init__(self, names, folder, set_prompts=None):
        self.names = names
        self.path = os.path.join(folder, BRIDGE_FILE)
        self.set_prompts = set_prompts
        self.depth = 0
        self.count = 0
        self._command = None

    def _domain(self):
        import System
        return System.AppDomain.CurrentDomain

    def command(self):
        if self._command is None:
            for c in self.names["system"].commands:
                if str(c.guid).lower() == EXECUTE_SCRIPT_GUID:
                    self._command = c
                    break
        return self._command

    def problem(self):
        """Why no script run can be started here, or None."""
        try:
            if self.command() is None:
                return "This CODESYS has no command 'Execute Script File...'."
        except Exception as exc:
            return "The commands of CODESYS could not be read (%s)." % h.safe_text(exc)
        # A missing file would open an error window.
        if not os.path.isfile(self.path):
            return "The file %s is missing." % self.path
        return None

    def run(self, fn):
        if self.depth:
            return fn()
        why_not = self.problem()
        if why_not:
            raise RuntimeError(why_not)
        box = []

        def go(given):
            if box:
                return
            names, saved = self.names, {}
            self.depth += 1
            try:
                for key in list(given.keys()):
                    if key.startswith("_") or key == "System" or key not in names:
                        continue
                    if names[key] is not given[key]:
                        saved[key] = names[key]
                        names[key] = given[key]
                if self.set_prompts is not None:
                    self.set_prompts()
                box.append((True, fn()))
            except Exception as exc:
                box.append((False, exc))
            except:  # noqa: E722 -- nothing may leave the run, see _bridge_run.py
                box.append((False, RuntimeError(traceback.format_exc())))
            finally:
                for key in saved:
                    names[key] = saved[key]
                self.depth -= 1

        domain = self._domain()
        domain.SetData(BRIDGE_KEY, go)
        try:
            self.command().execute(self.path)
        finally:
            domain.SetData(BRIDGE_KEY, None)
        self.count += 1
        if not box:
            raise RuntimeError("CODESYS did not start the script run this needs. Nothing was done.")
        ok, value = box[0]
        if ok:
            return value
        raise value


class OnlineShim(object):
    """Stands in for `online` while no script runs.

    create_online_application and create_online_device are fetched in a
    script run. The object is used again only while it says it is logged in:
    one kept over an edit and a new download answers "Invalid variable
    reference". Everything else goes to the real object, which works
    without a run (gateways, credentials).
    """

    def __init__(self, real, runs, project_mark):
        self._real = real
        self._runs = runs
        self._project_mark = project_mark
        self._kept = {}
        self._spare = None
        self.checking = False

    def begin_command(self):
        self._spare = None

    def forget(self):
        """Nothing fetched so far is used again."""
        self._kept.clear()
        self._spare = None

    @staticmethod
    def _logged_in(got):
        try:
            return bool(got.is_logged_in)
        except Exception:
            return False

    def _fetch(self, method, obj):
        key = (method, self._project_mark(), str(obj.guid))
        got = self._kept.get(key)
        if got is not None:
            if self._logged_in(got):
                return got
            del self._kept[key]
        # The check for a real controller fetches the object just before
        # the command does. That one is as fresh as a second one would be.
        if self._spare is not None and self._spare[0] == key and not self.checking:
            got, self._spare = self._spare[1], None
            return got
        names = self._runs.names
        got = self._runs.run(lambda: getattr(names["online"], method)(obj))
        # One fetched while logged out is not kept: after an edit, a login
        # and a download it would say that it is logged in, and be stale.
        if self._logged_in(got):
            self._kept[key] = got
        if self.checking:
            self._spare = (key, got)
        return got

    def create_online_application(self, app=None):
        if app is None:
            app = h.primary_project().active_application
        return self._fetch("create_online_application", app)

    def create_online_device(self, dev):
        return self._fetch("create_online_device", dev)

    def __getattr__(self, name):
        return getattr(self._real, name)


# ---------------------------------------------------------------------------
# What the person changed
# ---------------------------------------------------------------------------

def _stub(key):
    from handlers import internal_h
    import System
    return internal_h._system_instance("ObjectMgr").GetMetaObjectStub(
        key[0], System.Guid(key[1]))


def object_mark(key):
    """A mark of an object that changes with every edit: typed, pasted or
    written by a tool, in text and in a diagram. None: it is gone."""
    try:
        stub = _stub(key)
    except Exception:
        return None
    if stub is None:
        return None
    return (str(stub.ModificationCounter), str(stub.TimeStamp))


def front_editor():
    """(project handle, guid) of the object in the editor in front, or None."""
    from handlers import internal_h
    view = internal_h._system_instance("Engine").Frame.EditorViewInFront
    if view is None:
        return None
    guid = internal_h._prop(view, "ObjectGuid")
    if guid is None:
        return None
    return (int(internal_h._prop(view, "ProjectHandle", 0) or 0), str(guid).lower())


class Person(object):
    """What the person did in the CODESYS window, so a tool does not write
    over it unnoticed.

    Before a key or a mouse click reaches CODESYS, the mark of the object in
    the front editor is kept. When the mark is another one by the time a
    command comes, the person changed that object. A command that would
    replace or delete it is then refused until the object was read again.

    Input that arrives while a command runs counts as well. Who changed the
    object then, the command or the person, cannot be told, so it counts as
    the person's: at worst the object has to be read once more.

    What is covered: every write of text, and the commands in REPLACES
    below. What this cannot see: a change that does not go through the
    editor in front (replace in the whole project, a refactoring, an edit in
    a dialog or in the tree), and work in a list or table that CODESYS has
    not taken over into the object yet. Not covered either: device
    parameters and I/O mappings, libraries, and the settings of the
    Visualization Manager.
    """

    # Ops that show the assistant the whole object. They only count with
    # `_shown`, which the tool sends whose answer is the object itself. A
    # tool that reads for its own use shows nothing.
    SHOWS = frozenset(["pou.get_text", "pou.read_diagram", "visu.elements", "textlist.read",
                       "imagepool.read", "alarm.read", "trend.read", "task.list"])
    # Ops that replace or delete an object or a part of it. A write of text
    # is checked where the text is written (check_text), a held write also
    # when it is finished (watch).
    REPLACES = frozenset(["pou.delete", "device.unplug", "visu.remove_elements",
                          "visu.set_properties", "visu.set_page", "textlist.write",
                          "imagepool.set_image", "imagepool.remove_image", "alarm.write",
                          "trend.write", "task.set", "task.delete"])
    WITH_BODY = ("PROGRAM", "FUNCTION_BLOCK", "FUNCTION", "METHOD")
    OPENING = frozenset(["project.open", "project.create"])
    CLOSING = frozenset(["project.close", "project.create_standard"])

    def __init__(self, mark=object_mark, front=front_editor, clock=time.time):
        self.mark = mark
        self.front = front
        self.clock = clock
        self.before = {}        # object: its mark before the person's input
        self.unseen = {}        # object: True, changed and not read since
        self.work = {}          # object: True, changed since the last save
        self.last_input = 0.0
        self.last_key = 0.0
        self._at_start = []
        self._exact = False
        self.last_start = 0.0   # when a key or a button last went down
        self._input_at = {}     # object: when that was in its editor
        self._in_command = False
        self._touched = {}      # object: True, input while this command runs
        self._watches = []      # see watch()

    def saw_input(self, is_key, starts=True):
        """Called before the input takes effect. Must not raise. `starts`:
        a key or a button goes down, which is where a change begins."""
        self.last_input = self.clock()
        if is_key:
            self.last_key = self.last_input
        if not starts:
            return
        self.last_start = self.last_input
        try:
            key = self.front()
            if key is None:
                return
            self._input_at[key] = self.last_input
            now = None
            if key not in self.before:
                now = self.before[key] = self.mark(key)
            if self._in_command:
                self._touched[key] = True
            for watch in self._watches:
                if key[1] in watch and watch[key[1]] is None:
                    watch[key[1]] = (key, self.mark(key) if now is None else now)
        except Exception:
            pass

    def concerned(self):
        """True while there is something of the person's to look after, also
        after the shared mode ended."""
        return bool(self.unseen or self.work)

    def begin(self):
        """The shared mode starts. What was not watched in the meantime says
        nothing about the person."""
        for key in list(self.before.keys()):
            if key not in self.unseen:
                del self.before[key]

    def watch(self, objects):
        """Notes from now on whether the person changes one of these. For a
        write that is held open over several commands."""
        watch = {}
        for obj in objects:
            guid = getattr(obj, "guid", None)
            if guid is not None:
                watch[str(guid).lower()] = None
        self._watches.append(watch)
        return watch

    def changed(self, watch, obj):
        """Whether the person changed `obj` since watch()."""
        first = watch.get(str(getattr(obj, "guid", None)).lower())
        return first is not None and self.mark(first[0]) != first[1]

    def unwatch(self, watch):
        self._watches = [w for w in self._watches if w is not watch]

    def look(self):
        """Find out what the person changed. Runs before every command."""
        clock = self.clock()
        for key in list(self.before.keys()):
            now = self.mark(key)
            if now is None:
                for store in (self.before, self.unseen, self.work, self._input_at):
                    store.pop(key, None)
            elif now != self.before[key] or 0 <= clock - self._input_at.get(key, 0.0) < SETTLE_S:
                # The second one: see SETTLE_S. It cannot be known yet.
                self.unseen[key] = True
                self.work[key] = True
        self._at_start = list(self.before.keys())
        self._in_command = True
        self._touched = {}
        if self.work:
            try:
                if not h.projects_obj().primary.dirty:
                    self.work.clear()
            except Exception:
                pass            # not known: the work still counts as unsaved

    def settle(self):
        """Runs after every command. What the command itself changed is not
        the person's, unless they used that object while it ran."""
        self._in_command = False
        for key in self._at_start:
            if key in self.unseen:
                continue
            if key in self._touched:
                now = self.mark(key)
                if now is not None and now != self.before.get(key):
                    self.unseen[key] = True
                    self.work[key] = True
                continue
            # Kept, with the mark the command left: an editor may hand over
            # what was typed in it much later.
            self.before[key] = self.mark(key)
        self._at_start = []
        self._touched = {}

    def _objects_of(self, op, args):
        """The objects a command shows, replaces or deletes."""
        proj = h.resolve_project(args)
        if op.startswith("visu."):
            from handlers import visu_h
            return [visu_h._find_visu(proj, args.get("visu"))]
        if op.startswith("task."):
            from handlers import task_h
            if op == "task.list":
                return task_h._find_by_type(task_h._scope(proj, args), task_h._TASK_GUID)
            return [task_h._resolve_task(proj, args)]
        if op.startswith(("textlist.", "imagepool.", "alarm.", "trend.")):
            from handlers import hmi_h
            if op.startswith("textlist."):
                return [hmi_h._find_textlist(proj, args.get("textlist"), args)]
            if op.startswith("imagepool."):
                if op == "imagepool.read" and not args.get("pool"):
                    return hmi_h._pools(proj)
                return [hmi_h._find_pool(proj, args.get("pool"), args)]
            app = hmi_h._app(proj, args)
            if op.startswith("alarm."):
                config = hmi_h._alarm_config(app, False)[0]
                return [] if config is None else [config] + list(config.get_children(True))
            trends = hmi_h._trends(app)
            return trends if op == "trend.read" else [hmi_h._named(trends, args.get("trend"))]
        if op == "device.unplug":
            from handlers import device_h
            found = device_h._device_arg(proj, args, op)
        else:
            found = h.find_object(proj, args.get("target"))
        if op in ("pou.delete", "device.unplug"):
            return [found] + list(found.get_children(True))
        return [found]

    def seen(self, op, args):
        """A read that worked: the assistant knows this object now."""
        if op not in self.SHOWS or not self.unseen:
            return
        if args.get("start_line") or args.get("end_line"):
            return              # a part of the text only
        try:
            objects = [o for o in self._objects_of(op, args) if o is not None]
            guids = [str(o.guid).lower() for o in objects]
            if op == "pou.get_text" and getattr(objects[0], "textual_implementation", None) is None \
                    and h.declared_kind(objects[0].textual_declaration.text) in self.WITH_BODY:
                return          # a diagram: only its declaration was shown
            if op == "pou.read_diagram" \
                    and getattr(objects[0], "textual_implementation", None) is not None:
                return          # no diagram: its text was not shown
        except Exception:
            return
        for key in list(self.unseen.keys()):
            # What they changed while it was read may not be in the answer.
            if key[1] in guids and key not in self._touched:
                self.unseen.pop(key, None)
                self.before[key] = self.mark(key)

    def _unseen_objects(self):
        """[(key, script object or None)] of what was changed and not read."""
        guids = {}
        try:
            for obj in h.projects_obj().primary.get_children(True):
                try:
                    guids[str(obj.guid).lower()] = obj
                except Exception:
                    continue
        except Exception:
            pass
        return [(key, guids.get(key[1])) for key in self.unseen]

    def unseen_names(self):
        """What the person changed and no tool has shown since, by path."""
        return sorted(h.tree_path(obj) if obj is not None else "(an object of another project)"
                      for _key, obj in self._unseen_objects())

    def _refuse(self, obj):
        raise _registry.Refused(
            "ChangedByPerson",
            "%s was changed by hand in the CODESYS window after it was last read here. "
            "Nothing was written. Read it again (codesys.pou.get_text, for a diagram "
            "codesys.pou.read_diagram, for a page codesys.visu.elements, for a text list, an "
            "image pool, alarms, a trend or a task the read or list tool of it), keep what "
            "the person did, and then write." % (h.tree_path(obj) if obj is not None else "An object"))

    def check_text(self, text_obj):
        """Runs before a text is replaced. A text does not say which object
        it belongs to, so it is known by what it holds."""
        if not self.unseen or self._exact:
            return
        try:
            now = h.read_text_object(text_obj)
        except Exception:
            return              # the write reports it
        if not now:
            return
        for _key, obj in self._unseen_objects():
            for attr in ("textual_declaration", "textual_implementation"):
                try:
                    theirs = getattr(obj, attr).text
                except Exception:
                    continue
                if theirs == now:
                    self._refuse(obj)

    def check(self, op, args):
        """Refuses a command that would lose what the person did."""
        # A revert from the review page is the person's own, and it only
        # writes over exactly what they were shown. The end of a held write
        # asks for itself (watch).
        expect = args.get("expect") or {}
        compared = op == "review.put_text" and all(
            part in expect for part, text in (args.get("to") or {}).items() if text is not None)
        self._exact = compared or op in ("pou.finish_diagram", "hmi.finish_pages") \
            or bool(args.get("expect_digest"))
        if self.work and (op in self.OPENING or
                          (op in self.CLOSING and args.get("discard_changes"))):
            raise _registry.Refused(
                "PersonsWork",
                "%s would close a project with changes the person made in the CODESYS window "
                "and that are not saved. Nothing was closed. Ask them to save or close it in the "
                "window, or save it with codesys.project.save." % op)
        if not self.unseen or self._exact:
            return
        if op in self.REPLACES:
            try:
                inside = [str(o.guid).lower() for o in self._objects_of(op, args)
                          if o is not None]
            except Exception:
                return          # the command reports it
            for key, obj in self._unseen_objects():
                if key[1] in inside:
                    self._refuse(obj)
        elif op == "pou.write_diagram":
            name = h.safe_text(args.get("name") or "").lower()
            for _key, obj in self._unseen_objects():
                if obj is not None and h._safe_name(obj).lower() == name:
                    self._refuse(obj)
        elif op == "hmi.put_pages":
            names = [h.safe_text(p.get("name") or "").lower()
                     for p in args.get("pages") or [] if isinstance(p, dict)]
            for _key, obj in self._unseen_objects():
                if obj is not None and h._safe_name(obj).lower() in names:
                    self._refuse(obj)
        elif op == "project.import_xml":
            # It may replace anything that has a name from the file.
            self._refuse(self._unseen_objects()[0][1])


# ---------------------------------------------------------------------------
# The timer
# ---------------------------------------------------------------------------

_KEYS = frozenset([0x100, 0x102, 0x104])                # key down, character, Alt key
# Mouse buttons go down, in the window and on its title bar and edges. The
# second press of a double click has a number of its own.
_BUTTONS = frozenset([0x201, 0x204, 0x207, 0x20B, 0xA1, 0xA4, 0xA7,
                      0x203, 0x206, 0x209, 0x20D, 0xA3, 0xA6, 0xA9])
# A button or a key goes up. Most buttons of a window act on that.
_BUTTONS_UP = frozenset([0x202, 0x205, 0x208, 0x20C, 0xA2, 0xA5, 0xA8])
_KEYS_UP = frozenset([0x101, 0x105])
# How long a mouse button that is down keeps commands waiting.
MOUSE_WAIT_S = 10.0
# The text editor of CODESYS hands over what was typed up to a second after
# the key (measured on SP22). Until then the object has its old mark and its
# old text, so a command waits until the person was quiet for this long.
SETTLE_S = 1.5
# When they go on and on, a command runs after this time. The object they
# are in then counts as changed.
TYPING_WAIT_S = 10.0
# Online ops that only read. One that fails on a stale object runs again.
ONLINE_READS = frozenset(["online.state", "online.read", "online.snapshot", "online.forced",
                          "online.preview"])
STALE = "invalid variable reference"


class SharedHost(object):
    """Drives the watcher from a timer, after its script has returned.

    beat(force)    writes the heartbeat. state(held) says what goes in it.
    pending()      the command files that wait, oldest first
    answer(path, kind, text)   takes a waiting command and answers it
    cycle()        runs what waits; "stop" or "online" ends the shared mode
    ended(how)     what follows, called from the Idle handler
    """

    def __init__(self, runs, person, beat, pending, answer, cycle, ended, log,
                 clock=time.time):
        self.runs = runs
        self.person = person
        self.beat = beat
        self.pending = pending
        self.answer = answer
        self.cycle = cycle
        self.ended = ended
        self.log = log
        self.clock = clock
        self.active = False
        self.busy = False
        self.due = False
        self.held = None        # why commands wait, a sentence, or None
        self.op_started = 0.0
        self.input_noted = False
        self.mouse_down = None  # when a mouse button went down, or None
        self._put_off = None    # since when a command waits for quiet
        self._complained = 0.0
        self._waiting = {}      # command file: when a tick first saw it
        self._timer = None
        self._on_tick = None
        self._on_idle = None
        self._filter = None

    def _forms(self):
        import clr
        clr.AddReference("System.Windows.Forms")
        import System.Windows.Forms as WF
        return WF

    def problem(self):
        """Why shared mode is not possible in this CODESYS, or None."""
        try:
            window = bool(self.runs.names["system"].ui_present)
        except Exception:
            window = True
        if not window:
            return ("CODESYS runs without a window (--headless), so there is nothing to "
                    "share, and it would end with the watcher script.")
        return self.runs.problem()

    def start(self):
        WF = self._forms()
        if self._on_idle is None:
            self._on_tick, self._on_idle = self.tick, self.idle
            WF.Application.Idle += self._on_idle
            self._filter = self._make_filter(WF)
            WF.Application.AddMessageFilter(self._filter)
            self._timer = WF.Timer()
            self._timer.Interval = TICK_MS
            self._timer.Tick += self._on_tick
        self.held = None
        self._waiting = {}
        self.due = True
        self.active = True
        self._timer.Start()

    def suspend(self):
        """The loop takes over. The handlers stay and do nothing."""
        self.active = False
        if self._timer is not None:
            self._timer.Stop()

    def close(self):
        self.suspend()
        if self._on_idle is None:
            return
        try:
            WF = self._forms()
            WF.Application.Idle -= self._on_idle
            WF.Application.RemoveMessageFilter(self._filter)
            self._timer.Tick -= self._on_tick
            self._timer.Dispose()
        except Exception:
            pass
        self._on_idle = self._timer = self._filter = None

    def _make_filter(self, WF):
        host = self

        class InputFilter(WF.IMessageFilter):
            def PreFilterMessage(self, message):
                try:
                    if host.active:
                        host.saw(int(getattr(message, "Value", message).Msg))
                except:  # noqa: E722 -- an error here would reach the person
                    pass
                return False
        return InputFilter()

    def saw(self, number):
        """Every message of the window passes here before it takes effect."""
        down = number in _KEYS or number in _BUTTONS
        if not down and number not in _KEYS_UP and number not in _BUTTONS_UP:
            return
        if number in _BUTTONS:
            self.mouse_down = self.clock()
        elif number in _BUTTONS_UP:
            self.mouse_down = None
        self.person.saw_input(number in _KEYS or number in _KEYS_UP, down)
        if self.busy and not self.input_noted:
            # A dialog that opens from now on may be the person's. The host
            # has to know before it opens, so this is written at once.
            self.input_noted = True
            self.beat(True)

    def _mouse_held(self):
        """The person drags something or is in the middle of a click. What
        that does comes when they let go, so no command starts now."""
        if self.mouse_down is None or not 0 <= self.clock() - self.mouse_down < MOUSE_WAIT_S:
            return False
        try:
            # A release outside the window does not pass the filter.
            if str(self._forms().Control.MouseButtons) != "None":
                return True
        except Exception:
            pass
        self.mouse_down = None
        return False

    def _not_quiet(self):
        """The person used the window a moment ago: see SETTLE_S."""
        now = self.clock()
        if not 0 <= now - self.person.last_start < SETTLE_S or not self.pending():
            self._put_off = None
            return False
        if self._put_off is None:
            self._put_off = now
        return now - self._put_off < TYPING_WAIT_S

    def _main_form(self):
        for form in self._forms().Application.OpenForms:
            if form.GetType().Name == "MainForm":
                return form
        return None

    def person_in_the_way(self):
        """Why nothing may run now, a sentence, or None.

        CanFocus of the main window is False under a modal dialog, one of
        CODESYS or a native message box. Enabled stays True there, and a
        native box is not among the open forms.
        """
        form = self._main_form()
        if form is None or form.CanFocus:
            return None
        title = ""
        try:
            for other in self._forms().Application.OpenForms:
                if other.Modal:
                    title = h.safe_text(other.Text or "")
        except Exception:
            pass
        return ("A dialog is open in the CODESYS window%s. It is the person's, so nothing "
                "is run until they close it." % (" ('%s')" % title if title else ""))

    def tick(self, sender, event):
        """Fires anywhere, also inside other work: only files are touched."""
        try:
            if not self.active:
                return
            self.beat(False)
            if not self.busy:
                self.due = True
                self._answer_waiting()
        except:  # noqa: E722 -- an error here would open a window
            self._complain("tick")

    def _answer_waiting(self):
        now, paths = self.clock(), self.pending()
        self._waiting = dict((p, self._waiting.get(p, now)) for p in paths)
        if not paths:
            if self.held:
                self.held = None
                self.beat(True)
            return
        # A tick marks the work as due and Idle does it right after. A file
        # that several ticks have seen is one that Idle could not take.
        if now - self._waiting[paths[0]] < 1.0:
            return
        why = None
        try:
            why = self.person_in_the_way()
        except Exception:
            pass
        if why is None and self._put_off is not None:
            why = "The person is typing or clicking in the CODESYS window."
        why = why or ("CODESYS is busy with something that was started in its window, a "
                      "build for example.")
        if why != self.held:
            self.held = why
            self.beat(True)
        for path in paths:
            cmd = h.read_json(path) or {}
            try:
                deadline = float(cmd.get("deadline_s") or 60.0)
            except (TypeError, ValueError):
                deadline = 60.0
            if cmd.get("op") in FINISHING_OPS:
                limit = max(1.0, deadline - 5.0)
            else:
                limit = min(HOLD_ANSWER_S, deadline / 2.0)
            if now - self._waiting[path] >= limit:
                self.answer(path, "PersonBusy", why + " The command was not run and nothing "
                            "was changed. Tell the user, and try again when they are done.")

    def idle(self, sender, event):
        """CODESYS has nothing to do: the place where commands run."""
        if not self.active or not self.due or self.busy or self._mouse_held() \
                or self._not_quiet():
            return
        self.due = False
        self.busy = True
        how = None
        try:
            why = self.person_in_the_way()
            if why is None:
                if self.held:
                    self.held = None
                    self.beat(True)
                how = self.cycle()
        except:  # noqa: E722 -- an error here would open a window
            self._complain("idle")
        finally:
            self.busy = False
        if how:
            # Still busy for the ticks: the loop may run inside this call.
            self.busy = True
            try:
                self.ended(how)
            except:  # noqa: E722
                self._complain("end of shared mode")
            finally:
                self.busy = False

    def begin_op(self):
        self.op_started = self.clock()
        self.input_noted = False

    def _complain(self, where):
        # A tick comes ten times a second: one line in ten seconds is enough.
        if 0 <= self.clock() - self._complained < 10.0:
            return
        self._complained = self.clock()
        try:
            self.log("shared mode, %s:\n%s" % (where, traceback.format_exc()))
        except:  # noqa: E722
            pass
