"""Build the project website into a folder of static files.

    python site/build.py [output-dir]      (default: _site)

The page is one HTML file with no scripts and no external assets. The tool
list and the version come from the installed package, so the page cannot
drift from the code: the Pages workflow installs the package and runs this.
"""
from __future__ import annotations

import html
import sys
from pathlib import Path

from mcptoolkit_for_codesys import __version__
import mcptoolkit_for_codesys.server  # noqa: F401  (registers every tool)
from mcptoolkit_for_codesys.tools import REGISTRY

REPO = "https://github.com/zbest1000/mcptoolkit-for-codesys"

AREAS = [
    ("project", "Projects", "Create, open, save, export and compare projects."),
    ("pou", "Code", "Programs, function blocks, types and variables."),
    ("build", "Build", "Compile and read errors with the line they point at."),
    ("task", "Tasks", "Task type, timing and which programs a task calls."),
    ("device", "Devices", "The device tree, parameters and the path to the PLC."),
    ("library", "Libraries", "References, missing libraries and repositories."),
    ("symbol", "Symbols", "What is exported to OPC UA and other clients."),
    ("online", "Online", "Log in, run, read, write, force and watch live values."),
    ("system", "System", "Installations and packages."),
    ("meta", "Server", "Health and diagnosis of the server itself."),
]

HIGHLIGHTS = [
    ("Write and change PLC code",
     "Projects, programs, function blocks with methods and properties, data "
     "types and global variable lists. Edit a single variable without "
     "rewriting the declaration."),
    ("Build and see what is wrong",
     "Each error comes back with its object, its position and the line of "
     "code it points at."),
    ("Try it without a PLC",
     "Simulation mode runs the application inside CODESYS. Log in, start, "
     "read, write and watch values with no hardware."),
    ("Real controllers are off by default",
     "Out of the box the tools reach simulation only. You choose at start "
     "whether the assistant may read a real controller or change it. "
     "Changing one needs the controller named and an operator who types a "
     "passphrase on the computer itself."),
    ("Safe on live equipment",
     "Starting, resetting, writing, forcing and a login that downloads need "
     "an explicit confirm. A dry run shows what a call would do, and on "
     "which controller, and changes nothing."),
    ("Runs unattended",
     "A background guard answers harmless dialogs, a hung IDE is detected, "
     "and a timed-out or cancelled call does not run later."),
    ("Works with your tools",
     "Any Model Context Protocol client. Export a project as a text tree to "
     "keep it in git."),
]


def esc(text: str) -> str:
    return html.escape(text, quote=True)


_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "incl.", "approx.")


def first_sentence(text: str) -> str:
    """The first sentence of a tool description, for the tool list.

    A full stop inside an abbreviation or inside parentheses does not end
    the sentence: "Read a value (e.g. a counter)" used to come out as
    "Read a value (e.g.".
    """
    text = " ".join(text.split()).replace("`", "")
    text = text.replace(" \u2014 ", ", ").replace("\u2014", ", ").replace("\u2192", "to")
    depth = 0
    for i, ch in enumerate(text):
        if i >= 200:
            break
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch in ".:" and depth == 0 and text[i + 1:i + 2] == " ":
            if ch == "." and text[:i + 1].lower().endswith(_ABBREVIATIONS):
                continue
            return text[:i] + "."
    if len(text) <= 200:
        return text
    cut = text[:197].rsplit(" ", 1)[0]
    if cut.count("(") > cut.count(")"):
        cut = cut[:cut.rindex("(")].rstrip(" ,;")
    return cut + "..."


def tools_by_area() -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {key: [] for key, _, _ in AREAS}
    for spec in REGISTRY.specs():
        parts = spec.name.split(".")
        area = parts[1] if len(parts) > 2 and parts[1] in out else "meta"
        out[area].append((spec.to_mcp_tool().name, first_sentence(spec.description)))
    return out


CSS = """
:root{--bg:#fbfaf7;--fg:#1c1b19;--muted:#5d5a55;--line:#e3e0d9;--card:#fff;
--accent:#0b6e4f;--accent-fg:#fff;--code:#f1efe9}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--fg:#ecebe7;
--muted:#a3a09a;--line:#2e2d2a;--card:#1c1c1a;--accent:#4cc79b;
--accent-fg:#0d1512;--code:#222220}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:17px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--accent)}
main,header,footer{max-width:1040px;margin:0 auto;padding:0 24px}
header{padding-top:72px;padding-bottom:40px}
h1{font-size:clamp(2rem,5vw,3.2rem);line-height:1.1;margin:0 0 16px;
letter-spacing:-.02em}
h2{font-size:1.6rem;margin:64px 0 8px;letter-spacing:-.01em}
h3{font-size:1.05rem;margin:0 0 6px}
p{margin:0 0 16px}
.lead{font-size:1.2rem;color:var(--muted);max-width:44em}
.sub{color:var(--muted);max-width:46em}
.actions{display:flex;flex-wrap:wrap;gap:12px;margin-top:28px}
.btn{display:inline-block;padding:10px 18px;border-radius:8px;
text-decoration:none;font-weight:600;border:1px solid var(--line);
color:var(--fg);background:var(--card)}
.btn.primary{background:var(--accent);color:var(--accent-fg);
border-color:var(--accent)}
.grid{display:grid;gap:16px;
grid-template-columns:repeat(auto-fit,minmax(280px,1fr));margin-top:24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:20px}
.card p{margin:0;color:var(--muted);font-size:.97rem}
pre{background:var(--code);border:1px solid var(--line);border-radius:10px;
padding:16px;overflow-x:auto;font:14px/1.5 ui-monospace,Consolas,monospace}
code{font-family:ui-monospace,Consolas,monospace;font-size:.92em;
background:var(--code);padding:1px 5px;border-radius:4px}
pre code{background:none;padding:0}
pre.wrap{white-space:pre-wrap}
ol.steps{padding-left:1.2em}
ol.steps li{margin-bottom:18px}
details{background:var(--card);border:1px solid var(--line);
border-radius:12px;margin-top:12px}
summary{cursor:pointer;padding:14px 20px;font-weight:600;
display:flex;justify-content:space-between;gap:16px}
summary span{color:var(--muted);font-weight:400}
details ul{list-style:none;margin:0;padding:0 20px 14px}
details li{padding:8px 0;border-top:1px solid var(--line);font-size:.95rem}
details li code{font-weight:600}
details li div{color:var(--muted)}
table{border-collapse:collapse;width:100%;margin-top:16px;font-size:.97rem}
th,td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);
vertical-align:top}
th{color:var(--muted);font-weight:600}
.note{border-left:3px solid var(--accent);padding:4px 0 4px 16px;
color:var(--muted);margin-top:20px}
footer{margin-top:80px;padding-top:24px;padding-bottom:48px;
border-top:1px solid var(--line);color:var(--muted);font-size:.92rem}
"""

CONFIG = """{
  "mcpServers": {
    "codesys": {
      "command": "C:\\\\Users\\\\you\\\\AppData\\\\Local\\\\mcptoolkit-for-codesys\\\\venv\\\\Scripts\\\\mcptoolkit-for-codesys.exe",
      "args": ["--sp", "22"]
    }
  }
}"""

INSTALL = "irm https://raw.githubusercontent.com/zbest1000/mcptoolkit-for-codesys/main/install.ps1 | iex"


def render() -> str:
    groups = tools_by_area()
    total = sum(len(v) for v in groups.values())
    cards = "\n".join(
        f'<div class="card"><h3>{esc(t)}</h3><p>{esc(d)}</p></div>'
        for t, d in HIGHLIGHTS
    )
    areas = []
    for key, title, blurb in AREAS:
        tools = groups[key]
        if not tools:
            continue
        items = "\n".join(
            f"<li><code>{esc(name)}</code><div>{esc(desc)}</div></li>"
            for name, desc in tools
        )
        areas.append(
            f"<details><summary>{esc(title)} "
            f"<span>{len(tools)} tools. {esc(blurb)}</span></summary>"
            f"<ul>{items}</ul></details>"
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>mcptoolkit-for-codesys: drive the CODESYS IDE from an AI assistant</title>
<meta name="description" content="An open source Model Context Protocol server that lets any AI assistant or agent work in the CODESYS V3.5 PLC programming environment.">
<style>{CSS}</style>
</head>
<body>
<header>
<h1>Let an AI assistant work in CODESYS</h1>
<p class="lead">mcptoolkit-for-codesys is an open source Model Context Protocol
server. It lets any AI agent or MCP client open projects, write PLC code,
build, configure devices and talk to a running controller in CODESYS V3.5,
while you watch it happen in the IDE.</p>
<div class="actions">
<a class="btn primary" href="{REPO}">View on GitHub</a>
<a class="btn" href="{REPO}/blob/main/SETUP.md">Setup guide</a>
<a class="btn" href="#tools">All {total} tools</a>
</div>
</header>
<main>

<section>
<h2>What you can ask for</h2>
<p class="sub">You describe the work in plain language. The assistant picks
the tools.</p>
<pre class="wrap"><code>Create a standard project at C:\\work\\demo.project, add a function block Motor with a Start method, build it, and tell me whether it compiles.</code></pre>
<div class="grid">
{cards}
</div>
</section>

<section>
<h2>Get started</h2>
<p class="sub">You need Windows, CODESYS V3.5 with the CODESYS Scripting
package, and Python 3.11 or newer.</p>
<ol class="steps">
<li><strong>Install.</strong> Paste this line into PowerShell. There is
nothing to clone or unpack.
<pre class="wrap"><code>{esc(INSTALL)}</code></pre>
It installs the server into its own folder and adds it to Claude Desktop,
Claude Code and Cursor when it finds them. Run it again to update.</li>
<li><strong>Restart your MCP client.</strong> For a client the installer does
not know, add this to its MCP settings yourself:
<pre><code>{esc(CONFIG)}</code></pre></li>
<li><strong>Ask for something.</strong> The first request opens CODESYS,
which takes a minute or so. After that each step is quick.</li>
</ol>
<p>The <a href="{REPO}/blob/main/SETUP.md">setup guide</a> walks through each
step without assuming programming experience.</p>
</section>

<section id="tools">
<h2>{total} tools</h2>
<p class="sub">Generated from version {esc(__version__)} of the code.</p>
{"".join(areas)}
</section>

<section>
<h2>What it has been tested on</h2>
<table>
<tr><th>CODESYS</th><th>Result</th></tr>
<tr><td>V3.5 SP22 Patch 1</td><td>Live test suite passes, including the online cycle in simulation mode.</td></tr>
<tr><td>V3.5 SP20 Patch 1</td><td>Live test suite passes, including the online cycle in simulation mode.</td></tr>
<tr><td>V3.5 SP19 Patch 7</td><td>Live test suite passes, including the online cycle in simulation mode.</td></tr>
</table>
<p class="note">These runs were on a sandbox system. Other service packs,
slow virtual machines and logging in to real hardware through a path set by
the tools have not been tested. If you try one, an
<a href="{REPO}/issues">issue</a> saying what you saw is welcome.</p>
</section>

<section>
<h2>Learn more</h2>
<div class="grid">
<div class="card"><h3><a href="{REPO}/blob/main/docs/concepts.md">How it works</a></h3><p>The server, the watcher inside CODESYS, and how they talk.</p></div>
<div class="card"><h3><a href="{REPO}/blob/main/docs/shared-ide.md">Shared window</a></h3><p>Work in the same CODESYS window as the assistant.</p></div>
<div class="card"><h3><a href="{REPO}/blob/main/docs/configuration.md">Configuration</a></h3><p>Every flag and environment variable.</p></div>
<div class="card"><h3><a href="{REPO}/blob/main/docs/security.md">Security</a></h3><p>What the server can do on your machine and how it is limited.</p></div>
<div class="card"><h3><a href="{REPO}/blob/main/docs/reliability.md">Reliability</a></h3><p>Dialogs, hangs, timeouts and recovery.</p></div>
<div class="card"><h3><a href="{REPO}/blob/main/docs/hmi.md">HMI screens</a></h3><p>Operator screens from a description, with a design check.</p></div>
<div class="card"><h3><a href="{REPO}/blob/main/REMOTE.md">Remote use</a></h3><p>Drive CODESYS on another PC over SSH.</p></div>
<div class="card"><h3><a href="{REPO}/blob/main/CHANGES.md">Changes</a></h3><p>What changed in each version, and who helped.</p></div>
</div>
</section>

</main>
<footer>
<p>MIT licensed. Built by its <a href="{REPO}/graphs/contributors">contributors</a>.
This is an independent open source project. It is not affiliated with or
endorsed by CODESYS GmbH. CODESYS is a registered trademark of CODESYS GmbH.</p>
</footer>
</body>
</html>
"""


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "_site")
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(render(), encoding="utf-8", newline="\n")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    print(f"wrote {out / 'index.html'}")


if __name__ == "__main__":
    main()
