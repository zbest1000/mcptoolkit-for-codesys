# How it works (in plain English)

This page explains the whole system from the top down, and the reasoning behind
each part. It has no code, only the ideas.

## What this project is

CODESYS is professional software for programming industrial controllers (PLCs).
This project lets an AI assistant operate CODESYS for you: open
a project, write program blocks, compile, log into a real controller, read and
write live values, and so on. You talk to the assistant in plain language. The assistant uses
this server to do the actual clicking and typing inside CODESYS.

## What "MCP" means

MCP (Model Context Protocol) is a standard way for an AI assistant to use
external tools. A program that offers tools is called an *MCP server*. This
project is an MCP server whose tools all drive CODESYS (there are 165 of them,
such as "open project", "build" and "start the PLC").

When you connect this server to an assistant (Claude, Cursor or any other MCP
client), it can see those 165 tools and call
them on your behalf. You never call them directly. You ask the assistant.

## The key idea: two programs, two Pythons

Everything else follows from this. The system is two separate programs:

```
   You ── chat ──▶ AI agent ── MCP ──▶  THE SERVER  ── messages ──▶  THE WATCHER
                                     (modern Python)              (inside CODESYS)
                                                                       │
                                                                       ▼
                                                                   CODESYS does
                                                                   the real work
```

1. **The server**: a normal, modern Python program. Its job is to talk to
   The assistant (receive tool calls, send back results). It does not know how to
   operate CODESYS itself.
2. **The watcher**: a small script that runs inside CODESYS, using the old
   Python engine (IronPython 2.7) that CODESYS has built in. Its job is to
   perform the operations in CODESYS.

The split exists because CODESYS can only be automated from inside its own
built-in Python, which is an old version (IronPython 2.7) that can't speak to
modern AI tooling. So a modern Python "server" handles the assistant, and a
small "watcher" inside CODESYS does the work. They hand messages back and forth.

## How the two halves talk: a shared folder

The server and the watcher communicate through an ordinary folder on disk,
called the **workdir**. It has two mailboxes inside it:

- `commands/`: the server drops a request here ("open this project").
- `results/`: the watcher writes the answer back here.

The watcher constantly checks `commands/` for new files, does what each one says,
and writes the outcome to `results/`. The server then reads the result and hands
it back to the assistant.

A folder is used instead of a network connection for two reasons:

- The old Python inside CODESYS has fragile networking, and the CODESYS window
  can freeze (e.g. on a pop-up). A network connection would break or hang. A
  shared folder keeps working through all of that.
- It is simple. Each message is written to a temporary name first and
  then renamed, so the other side never reads a half-written file.

This folder is also the trust boundary: anyone who can write into it can
control CODESYS. That's why it must be a private, per-user folder. See
[security.md](security.md).

## Starting and stopping CODESYS

- **CODESYS starts on the first tool call, not when the server launches.**
  Opening CODESYS takes 30 to 90 seconds. If the server tried to do that at
  startup, the assistant's connection would time out (it only waits ~60 seconds to
  connect). So the server connects at once and starts CODESYS the first
  time the assistant uses a tool. The first tool call is therefore slow, and the
  rest are fast.
- **One CODESYS per workdir.** If a CODESYS+watcher is already running for that
  folder, the server attaches to it instead of opening a second one (this is
  called *adoption*, see [reliability.md](reliability.md)). Two IDEs sharing one
  mailbox would corrupt each other's messages, so this is enforced.
- **Stopping** is done politely (a "STOP" signal the watcher notices) and, if
  that's ignored, by force.

## Two ways to use the window

While a script runs, CODESYS locks its window. By default the watcher is such a
script, so the tools have CODESYS to themselves (mode `online`). In mode
`shared` the script has ended and a timer takes the requests, so you can work in
the window too. The assistant can switch without a restart. See
[shared-ide.md](shared-ide.md).

## Graphical writes are two steps

A write of ladder, FBD, SFC or CFC is held first. CODESYS imports the
program and exports it again, and the old program is only moved aside. The
server compares the export with what was sent. Then it keeps the write or
takes it back. Nothing of the old program is given up before the comparison.
A held write that is never finished is taken back by CODESYS before its next
command, after a minute of idle time, or when it stops. An object named
`<name>_mcp_old` that a write finds is reported in `warnings`.

## Review and pause

The server takes a baseline when a project is opened, or before the
assistant's first change. `codesys.review.changes` lists what differs from
it and answers `no_baseline: true` when none is stored. Accept, revert and
pause are for the person, on the [workspace page](dashboard.md) or with the
`pause` command. Name a `--workdir` outside the temp folder to keep the
review state across a temp clean-up.

## Where to go next

- See the live status of all this, and review changes, on the [workspace page](dashboard.md).
- Understand the unattended-operation safeguards in [reliability.md](reliability.md).
- Change behavior with [configuration.md](configuration.md).
- Build operator screens from a description with [hmi.md](hmi.md).
