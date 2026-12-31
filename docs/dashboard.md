# The workspace page (dashboard)

## What it is

A web page that runs next to the server. It shows what CODESYS is doing,
what is in the project, and what the assistant changed. You decide there
what stays: accept a change, revert it, or pause the assistant.

It is a program of its own. The server and its tools know nothing of it, and
it uses only Python's built-in libraries.

## Why it exists

The design from [concepts.md](concepts.md) has two programs passing messages
through a folder, with CODESYS running in the background, so you cannot see
into it. You cannot tell whether CODESYS is alive, busy or blocked by a
pop-up window. And when the assistant has worked for a while, you want to
see what it changed before you keep it.

## How to run it

Run it in a terminal, pointing at the same workdir as the server:

```
mcptoolkit-for-codesys-dashboard --workdir <same dir the server uses>
```

It prints a link and a token. Open the link in a browser and enter the
token when the page asks. The token is kept in memory only, so a reload asks
again. Without a terminal (started by `pythonw` or through a pipe) no token
is shown and the page shows status only.

| Switch | What it does |
|---|---|
| `--workdir` | The workdir of the server. |
| `--port` | Port, default 8765. `0` picks a free one. |
| `--host` | Address to listen on. Default 127.0.0.1, this computer only. |
| `--host-name` | With `--host`: a name the page may be opened under. Other names are refused. |
| `--look-only` | No actions. The page shows and reads again, and decides nothing. |
| `--refresh-s` | Read the project again at least this often while a page is open and CODESYS is idle. Default 30. |
| `--max-connections` | Requests served at one time. Default 32. |
| `--timeout-scale` | Multiply the time the page waits for CODESYS. Also `MCPTOOLKIT_TIMEOUT_SCALE`. |
| `--fixture` | Development host: run the page against a recorded project, with no CODESYS. Not with `--workdir`. |
| `--fixture-pace` | With `--fixture`: play the recorded changes one by one, this many seconds apart. |

## What is on the page

- Status: the pill, the cards, the dialog banner and the log, described
  below.
- Project tree. Follow mode opens the object the assistant works on.
- Viewer. Structured text with colours and line numbers. Ladder, FBD, SFC
  and CFC as drawings made from what the read tool returns. A diagram the
  page cannot draw is shown as a list of its elements, with a note. The
  drawings are this project's own and are not CODESYS's rendering.
- Build problems from the last build.
- Review list: every object that differs from what you last accepted, with
  the text before and after.

On a screen narrower than 1000 px the page shows one of Project, the open
object, or Review at a time. The watcher status is the line at the foot.
The page has a light and a dark scheme and works with the keyboard: arrow
keys move through the tabs and the tree.

In a CFC drawing a dot is a connection, and a crossing without a dot is
not. A dashed straight wire means no free path was found, and the notes
above the drawing say so. Very dense charts can have several of these.

## Review

A baseline is taken when a project is opened, or before the assistant's
first change. Reading never takes one. If none is stored the page says so
and has a button to start one. Save as carries the review state to the new
path.

- Accept moves the baseline to what is there now. Accept all accepts only
  the rows that are shown.
- Revert puts the object back to the baseline. It is refused when the object
  changed since you looked at it. Read again and decide then.
- Undo takes back the last revert, also when the revert got no answer.
- Accept, Revert and Accept all ask for a second click.

Not possible yet, and refused with the reason: revert of an object that was
added, removed or only renamed, text put over a diagram, a diagram in a
method, and a diagram at the top of the project tree. On SP19 and SP20 a
diagram is put back with the write tool of its language, because those
versions refuse their own ladder export.

A page command gives way to a diagram write that is being compared. It
answers busy and you try again.

## Pause

Pause holds the assistant back. Tools that change the project, the
controller or files are refused. Reading tools work. The pause survives a
restart, and no tool ends it. The same from a terminal:

```
mcptoolkit-for-codesys pause on --note "I am checking the pump logic"
mcptoolkit-for-codesys pause status
mcptoolkit-for-codesys pause off
```

A command that was already sent to CODESYS when you pause may still run.

## The status part

### The status pill (top)
A colored badge summarizing the watcher's health:

| Pill | Meaning |
|---|---|
| **healthy** (green) | CODESYS is alive and responding normally. |
| **hung** (amber) | CODESYS is alive but stuck: silent too long while idle, or a single operation has run well past its deadline. Usually a pop-up dialog is blocking it. |
| **dead** (red) | The CODESYS process is gone. |
| **none** (grey) | No watcher has started yet. |

### The cards (the row of boxes)

| Card | What it tells you | A "bad" value means |
|---|---|---|
| **pid** | The CODESYS process ID. | `none` means CODESYS isn't running. |
| **state** | `idle` (waiting for work) or `busy` (running an operation). | |
| **busy op** | Which operation is currently running (e.g. `build.build`). | If it sits on the same op for a long time, that op may be stuck. |
| **heartbeat age** | Seconds since the watcher last "checked in". | A large and growing number means it's frozen. |
| **ready age** | Seconds since CODESYS finished starting up. | |
| **ops** | How many operations the watcher knows how to do. | `0` means the watcher didn't load properly. |
| **cmd queue** | Requests waiting to be processed. | Growing and not draining → the watcher is stuck. |
| **pending results** | Finished answers not yet collected. | |

### The dialog banner
If CODESYS has popped up a modal window (which would block everything until
someone responds), an amber banner shows its title, message, and buttons,
which is what CODESYS is asking. This is usually the reason for a "hung"
status. Routine, safe pop-ups are auto-answered by the dialog guard (see
[reliability.md](reliability.md)), so anything you see here is something it
didn't recognize as safe.

### The log tail
The last 40 lines of the watcher's log, colored by severity (errors in red,
warnings in amber). Good for seeing what just happened.

## A note on safety

The page listens on 127.0.0.1 by default, so only your own machine can open
it. Project content and every action need the token from the terminal. The
page cannot change the PLC access level and never handles the passphrase.
The details are in [security.md](security.md).

## Credit

A live panel with a review list and a pause is an idea from
[`johannesPettersson80/codesys-mcp-toolkit`](https://github.com/johannesPettersson80/codesys-mcp-toolkit)
(MIT licence), and the second click for Revert and Accept all follows
theirs. The code here is my own.
