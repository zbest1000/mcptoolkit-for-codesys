# Keeping it running unattended

## The problem

CODESYS is a graphical program, driven on its main window thread. Two things can
freeze it:

1. A **pop-up dialog** (e.g. "Upgrade the project's storage format?"). CODESYS
   waits for someone to click, but with an AI driving it, nobody is there.
2. A **wedged operation**: something that should take seconds but hangs.

When the assistant is operating CODESYS, often without a person watching, the system has
to detect and handle these by itself. The sections below say how, and why each piece exists.

## Heartbeat and liveness

The watcher writes a tiny "I'm alive" record (a **heartbeat**) to the workdir
every couple of seconds while idle, and at the start/end of each operation while
busy. The server reads it and classifies the watcher as:

- **healthy**: alive and responding.
- **hung**: alive but stuck, meaning silent for more than ~30 seconds while idle, or a
  single operation has run more than ~30 seconds past its own deadline.
- **dead**: the process is gone.

*Why:* this is the difference between "patiently waiting on a long build" and
"frozen and never coming back." Without it, the server couldn't tell them apart.

## Automatic recovery

If the watcher is found hung, and a server started that CODESYS, the server
kills it and starts a fresh one on the next tool call. *Why:* the system recovers
without you restarting anything.

A CODESYS that you started by hand is never killed. If it stops answering,
the tool call says so and leaves it running, because it may hold work you have
not saved.

A CODESYS in [shared mode](shared-ide.md) is never killed either, whoever
started it, because a person works in it. A long command of theirs also stops
the heartbeat for a while. When the server ends, that CODESYS stays open.

If CODESYS exits while a call is waiting on it, the call ends within a few
seconds with a message that says so, instead of waiting out its timeout.

## IDE adoption (no duplicate IDEs)

When the server needs CODESYS, it first checks whether one is already running
for that workdir. If so, it attaches to the existing one instead of opening a
second.

*Why this matters:*

- Two CODESYS instances sharing one mailbox folder would read each other's
  messages and corrupt results. Only ever one per workdir is allowed.
- It makes restarts cheap: a restarted server adopts the running IDE instead of
  paying the 60 to 90 second startup again.
- It enables the remote "watch the IDE on screen" trick: you start CODESYS
  visibly yourself, and the server adopts it (see [../REMOTE.md](../REMOTE.md)).

An adopted IDE (one the server didn't start itself) is left running when
the server disconnects, because the server only shuts down IDEs it launched. So a remote
client closing never closes an IDE you opened.

Before it attaches, the server checks that the process named in the workdir
really is that CODESYS. After a reboot or a crash the old number can belong to
a different program, and that one is left alone.

## The dialog guard

A background task on the server side watches for pop-up windows on CODESYS and
auto-clicks the safe ones:

- It clicks **Yes / OK / Continue / Save** on the routine prompts that scripted
  operations legitimately trigger (like the storage-format upgrade).
- It never clicks No/Cancel, and it refuses to touch any dialog whose text
  looks destructive (contains words like *delete, overwrite, erase, reset*) or
  that is about the controller (*download, online change, login, force*).
- It only acts while CODESYS is starting or a tool call is waiting. At any
  other time a dialog in a visible CODESYS is one you opened, and it is yours.
- In shared mode it touches only a dialog that a command raised. While the
  person has a dialog open, tools wait, and after about 20 seconds the call
  answers `PersonBusy`.
- A dialog it doesn't recognize is left alone and shown to you instead
  (you'll see it on the [watch page](dashboard.md)).

*Why:* without this, a single "click Yes to continue" pop-up would freeze a
scripted job forever. The guard handles the safe, expected ones and
leaves risky decisions to you.

## The hang-proof health checks

**`codesys.diagnose`** answers even when everything else is stuck, because
it reads only the server-side signals (process ID, heartbeat, the IDE's visible
windows) and never waits on the watcher. It does not start CODESYS and does
not restart a hung one. It is the first thing to call when something looks
frozen: it reports liveness and names the pop-up dialog that's
blocking the IDE, if any.

**`codesys.health`** is a fuller snapshot of both the server and watcher
sides. Its server half always answers. Its watcher half is asked with a short
timeout, so on a stuck watcher it comes back after a few seconds and says the
watcher did not answer.

*Why:* if a health check had to go *through* the stuck watcher to report status,
it would hang too. `diagnose` deliberately doesn't, so you can always find out
what's wrong.
