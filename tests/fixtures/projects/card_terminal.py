"""Print the environment that Hermes gives a process which a Kanban worker starts (contract 12.191).

The Python of an installed Hermes runs this, with the source folder of Hermes as its argument. HERMES_HOME is a new folder of
the test. The standard input is the environment of the worker as a JSON object. The output is the one of the process.
"""

import json
import sys

sys.path.insert(0, sys.argv[1])

from agent.delegation_context import scrub_kanban_env  # noqa: E402

print(json.dumps(scrub_kanban_env(json.load(sys.stdin))))
