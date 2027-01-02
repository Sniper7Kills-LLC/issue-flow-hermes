"""The REAL Hermes on its own code, for contract 12.196. Arguments: the source folder, the home, the action.

`check` is one update check of a gateway with its unattended update. `load` is the load of the plugins at a start.
`versions` asks what Hermes does with a version that it does not know. The last line of the output is JSON."""
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
home, action = Path(sys.argv[2]), sys.argv[3]

from hermes_cli.plugins_manifest import running_hermes_version, version_satisfies  # noqa: E402

if action == "check":
    import hermes_logging
    from hermes_cli.plugins_cadence import maybe_run_gateway_check

    hermes_logging.setup_logging(hermes_home=home, mode="gateway")
    maybe_run_gateway_check()
    answer = None
elif action == "load":
    from hermes_cli.plugins import discover_plugins, get_plugin_manager

    discover_plugins(force=True)
    answer = {row["name"]: row["error"] for row in get_plugin_manager().list_plugins() if row["name"] == "issue-flow"}
else:
    answer = {"running": running_hermes_version(), "unknownPasses": version_satisfies(">=99.0.0", "unknown"),
              "fourthNumber": version_satisfies(">=1.1.2", "1.1.2.0"), "older": version_satisfies(">=1.1.2", "1.1.1")}
print(json.dumps(answer))
