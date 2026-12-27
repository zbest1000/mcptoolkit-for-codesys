# How it works (in plain English)

This page explains the whole system from the top down, and the reasoning behind
each part. It has no code, only the ideas.

## What this project is

CODESYS is professional software for programming industrial controllers (PLCs).
This project lets an AI assistant, Claude, operate CODESYS for you: open
a project, write program blocks, compile, log into a real controller, read and
write live values, and so on. You talk to Claude in plain language. Claude uses
this server to do the actual clicking and typing inside CODESYS.

## What "MCP" means

MCP (Model Context Protocol) is a standard way for an AI assistant to use
external tools. A program that offers tools is called an *MCP server*. This
project is an MCP server whose tools all drive CODESYS (there are 151 of them,
such as "open project", "build" and "start the PLC").

When you connect this server to Claude, Claude can see those 151 tools and call
them on your behalf. You never call them directly. You ask Claude.

## The key idea: two programs, two Pythons

Everything else follows from this. The system is two separate programs:

```
   You ── chat ──▶ Claude ── MCP ──▶  THE SERVER  ── messages ──▶  THE WATCHER
                                     (modern Python)              (inside CODESYS)
                                                                       │
                                                                       ▼
                                                                   CODESYS does
                                                                   the real work
```

1. **The server**: a normal, modern Python program. Its job is to talk to
   Claude (receive tool calls, send back results). It does not know how to
   operate CODESYS itself.
2. **The watcher**: a small script that runs inside CODESYS, using the old
   Python engine (IronPython 2.7) that CODESYS has built in. Its job is to
   perform the operations in CODESYS.

The split exists because CODESYS can only be automated from inside its own
built-in Python, which is an old version (IronPython 2.7) that can't speak to
modern AI tooling. So a modern Python "server" handles Claude, and a
small "watcher" inside CODESYS does the work. They hand messages back and forth.

## How the two halves talk: a shared folder

The server and the watcher communicate through an ordinary folder on disk,
called the **workdir**. It has two mailboxes inside it:

- `commands/`: the server drops a request here ("open this project").
- `results/`: the watcher writes the answer back here.

The watcher constantly checks `commands/` for new files, does what each one says,
and writes the outcome to `results/`. The server then reads the result and hands
it back to Claude.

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
  startup, Claude's connection would time out (it only waits ~60 seconds to
  connect). So the server connects at once and starts CODESYS the first
  time Claude uses a tool. The first tool call is therefore slow, and the
  rest are fast.
- **One CODESYS per workdir.** If a CODESYS+watcher is already running for that
  folder, the server attaches to it instead of opening a second one (this is
  called *adoption*, see [reliability.md](reliability.md)). Two IDEs sharing one
  mailbox would corrupt each other's messages, so this is enforced.
- **Stopping** is done politely (a "STOP" signal the watcher notices) and, if
  that's ignored, by force.

## Where to go next

- See the live status of all this on the [watch page](dashboard.md).
- Understand the unattended-operation safeguards in [reliability.md](reliability.md).
- Change behavior with [configuration.md](configuration.md).
