# -*- coding: utf-8 -*-
"""
Shared registry for watcher-side handlers. IronPython 2.7 — keep simple.

Handler signature:
    def fn(args_dict) -> result_dict
Raise on error; the dispatcher in watcher.py converts exceptions to error results.
"""

HANDLERS = {}


class Refused(RuntimeError):
    """Raised by a handler, or before one runs, for a command that is not
    run on purpose. `kind` becomes the error_kind of the result, and the
    sentence is the error, without a traceback."""

    def __init__(self, kind, message, data=None):
        RuntimeError.__init__(self, message)
        self.kind = kind
        self.message_text = message
        self.data = data or {}


def handler(op):
    def _wrap(fn):
        if op in HANDLERS:
            raise RuntimeError("duplicate handler registration: " + op)
        HANDLERS[op] = fn
        return fn

    return _wrap


def find(op):
    return HANDLERS.get(op)


def names():
    keys = list(HANDLERS.keys())
    keys.sort()
    return keys


# ---------------------------------------------------------------------------
# Hooks. A handler module that keeps something open between two commands
# registers here, so that it is settled when the second command never comes.
#
#   before(fn)    fn(op, args, gave_way) runs before every command. It may
#                 return a list of sentences: they go into the result of
#                 that command as data["unfinished_writes"]. gave_way is
#                 True for a command that came with `_yield` (a read of
#                 the review or the page): such a command is not handed
#                 sentences, they wait for the next one that is not.
#   idle(fn)      fn() runs while the watcher waits for commands.
#   stopping(fn)  fn() runs when the watcher ends.
#   holding(fn)   fn() runs for a command that gives way (it carries
#                 `_yield`). It may return a list with one sentence: the
#                 command is then not run and gets that sentence as its
#                 error, with error_kind WriteHeld.
#
# A hook that raises is reported by the watcher and does not stop a command.
# ---------------------------------------------------------------------------
BEFORE = []
IDLE = []
STOPPING = []
HOLDING = []


def before(fn):
    BEFORE.append(fn)
    return fn


def idle(fn):
    IDLE.append(fn)
    return fn


def stopping(fn):
    STOPPING.append(fn)
    return fn


def holding(fn):
    HOLDING.append(fn)
    return fn


def run_hooks(hooks, args=(), failed=None):
    """Run each hook; returns the sentences they gave. `failed(text)` is
    told of a hook that raised."""
    said = []
    for fn in list(hooks):
        try:
            got = fn(*args)
        except Exception as exc:
            if failed is not None:
                try:
                    failed("hook %s raised: %r" % (getattr(fn, "__name__", "?"), exc))
                except Exception:
                    pass
            continue
        if got:
            said.extend(got)
    return said
