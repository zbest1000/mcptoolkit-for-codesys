# Documentation

Plain-English explanations of what each part of this project is and why it
exists. Start here to understand how the system works.

| Doc | What it covers |
|---|---|
| [concepts.md](concepts.md) | How the assistant, the server, and CODESYS fit together, and why it's built as two programs talking through a folder. Read this first. |
| [shared-ide.md](shared-ide.md) | Working in the same CODESYS window as the assistant, switching between the two modes, and changing one part of a diagram. |
| [dashboard.md](dashboard.md) | The workspace page: live status, project tree, code and diagram viewer, build problems, and the review list with accept, revert and pause. |
| [reliability.md](reliability.md) | How the server keeps a GUI program running unattended: heartbeats, auto-recovery, IDE adoption, and the pop-up dialog guard. |
| [configuration.md](configuration.md) | Every setting (command-line flags and environment variables) explained plainly, with when you'd use each. |
| [security.md](security.md) | The safety model: what can go wrong, the trust boundary, and the guard rails around controlling a real PLC. |
| [hmi.md](hmi.md) | Operator screens from a description: the screen description, panels and palettes, the symbol set, the design check, templates, process diagrams, faceplates, building again without losing hand edits, and the limits. |

### Related guides (in the project root)

- [../SETUP.md](../SETUP.md): step-by-step install for non-technical users.
- [../REMOTE.md](../REMOTE.md): running the assistant and CODESYS on different machines over SSH (the "runbook").
- [../README.md](../README.md): the full tool-by-tool reference.
- [../CHANGES.md](../CHANGES.md): version history.
