"""One `rate_limit_cooldown` of the REAL Hermes, with no provider (contract 12.195).

Run it with the Python of the Hermes environment, on a new HERMES_HOME that holds the profile
`if-worker`. A small process takes the place of the worker: it ends with the exit code that a worker
has at a quota. The dispatcher of Hermes does the rest, in two ticks. No worker client and no
gateway starts.

Arguments: the source folder of Hermes, the board, and the time that the provider names
(`YYYY-MM-DDTHH:MM:SSZ`), or nothing when it names none. A fourth argument is a JSON object with more
fields of the card, for example its model. Prints the card id.
"""
import json
import os
import subprocess
import sys

source, board, resets = sys.argv[1], sys.argv[2], sys.argv[3]
fields = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
sys.path.insert(0, source)
from hermes_cli import kanban_db as kb  # noqa: E402
from hermes_cli.kanban_db_boards import create_board  # noqa: E402
from hermes_cli.kanban_db_connect import connect  # noqa: E402
from hermes_cli.kanban_db_dispatch import dispatch_once  # noqa: E402

workers = []


def worker_at_a_quota(task, workspace, **_):
    if resets:
        log = kb.worker_log_path(task.id, board=board)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f"The usage limit is reached. It resets at {resets}\n")
    workers.append(subprocess.Popen([sys.executable, "-c", f"raise SystemExit({kb.KANBAN_RATE_LIMIT_EXIT_CODE})"]))
    return workers[-1].pid


create_board(board)
conn = connect(board=board)
card = kb.create_task(conn, title="#19 demo", assignee="if-worker", board=board, **fields)
dispatch_once(conn, spawn_fn=worker_at_a_quota, board=board)
# Wait for the end and leave the exit status: the dispatcher collects it.
os.waitid(os.P_PID, workers[0].pid, os.WEXITED | os.WNOWAIT)
dispatch_once(conn, spawn_fn=worker_at_a_quota, board=board)
conn.close()
print(card)
