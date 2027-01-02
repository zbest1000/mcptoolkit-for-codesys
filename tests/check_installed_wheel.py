"""Run by CI against the installed wheel, from outside the source tree.

Not a pytest file: it checks the package the way a user gets it.
"""
from __future__ import annotations

import sys
from pathlib import Path

import mcptoolkit_for_codesys
from mcptoolkit_for_codesys.tools import REGISTRY

package = Path(mcptoolkit_for_codesys.__file__).resolve().parent
problems = []

if "site-packages" not in package.parts:
    problems.append("imported from %s, not from the installed wheel" % package)

# The watcher scripts are copied next to the package at build time. Without
# them the server starts and then cannot drive CODESYS.
scripts = package / "scripts"
for needed in ("watcher.py", "_codesys_helpers.py", "_registry.py",
               "_shared.py", "_bridge_run.py",
               "handlers/__init__.py", "handlers/online_h.py"):
    if not (scripts / needed).is_file():
        problems.append("missing from the wheel: scripts/" + needed)

from mcptoolkit_for_codesys import resources
for uri in resources.RESOURCES:
    try:
        resources.text(uri)
    except OSError:
        problems.append("missing from the wheel: resource " + uri)

tools = REGISTRY.specs()
if len(tools) < 90:
    problems.append("only %d tools registered" % len(tools))

if problems:
    print("\n".join(problems))
    sys.exit(1)
print("OK: %s, version %s, %d tools, scripts present"
      % (package, mcptoolkit_for_codesys.__version__, len(tools)))
