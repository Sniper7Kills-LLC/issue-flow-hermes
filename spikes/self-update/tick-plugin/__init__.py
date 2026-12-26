"""Three commands of the spike. Each one calls a function of Hermes that has no command of its own.

`hermes spike-tick`: one update check. The gateway calls `maybe_run_gateway_check` in its housekeeping
thread (gateway/run.py). No gateway runs in the spike. The check is due once in 24 hours, so the marker
goes first.
`hermes spike-idle`: one poll of the idle tasks, as the housekeeping of the gateway does it.
`hermes spike-scan <folder>`: the security scan, with the rule of each finding that stops an update.
"""

import json
import logging
import os
import sys
from pathlib import Path


def _tick(_args):
    from hermes_cli.plugins_cadence import maybe_run_gateway_check
    log = logging.getLogger("spike-tick")
    log.setLevel(logging.INFO)
    log.propagate = False
    log.addHandler(logging.StreamHandler(sys.stdout))
    home = Path(os.environ["HERMES_HOME"])
    (home / "plugin-update-checks" / "last-run").unlink(missing_ok=True)
    for row in maybe_run_gateway_check(log=log) or []:
        if row.name != "spike-tick":
            print("check: %s class=%s update=%s %s" % (row.name, row.klass, row.update_available, row.reason))
    told = home / "plugin-update-checks" / "auto-apply.json"
    print("told: %s" % (json.dumps(json.loads(told.read_text(encoding="utf-8"))) if told.is_file() else "nothing"))


def _idle(_args):
    from hermes_cli.plugins_idle_tasks import run_plugin_idle_tasks
    started = run_plugin_idle_tasks(idle_for_seconds=float("inf"))
    for worker in started.values():
        worker.join()
    print("idle tasks that ran: %s" % (", ".join(sorted(started)) or "none"))


def _scan(args):
    from hermes_cli.plugins_install_scan import PLUGIN_SCANNER_VERSION, scan_plugin
    result = scan_plugin(Path(args.folder))
    counts = {}
    for finding in result.findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
        if finding.severity in ("critical", "high"):
            print("%s %s %s:%s" % (finding.severity, finding.pattern_id, finding.file, finding.line))
    print("%s: %s, %s" % (PLUGIN_SCANNER_VERSION, result.verdict, json.dumps(counts, sort_keys=True)))


def register(ctx):
    ctx.register_cli_command("spike-tick", "One update check of the gateway.", lambda parser: None, _tick)
    ctx.register_cli_command("spike-idle", "One poll of the idle tasks.", lambda parser: None, _idle)
    ctx.register_cli_command("spike-scan", "The security scan of a folder.",
                             lambda parser: parser.add_argument("folder"), _scan)
