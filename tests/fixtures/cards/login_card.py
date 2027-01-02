"""One `blocker_auth` of the REAL Hermes, with no provider (contract 12.195).

Run it with the Python of the Hermes environment, on a new HERMES_HOME that holds the profile
`if-worker`. No worker starts.

Arguments: the source folder of Hermes, the board, and `make` or `look`. `make` makes a card whose
start fails with an error that names a login, lets the dispatcher hold it, and prints the card id.
`look` is a dry run of the dispatcher. It prints the held cards and the cards that it would start.
"""
import json
import sys

source, board, step = sys.argv[1:4]
sys.path.insert(0, source)
from hermes_cli import kanban_db as kb  # noqa: E402
from hermes_cli.kanban_db_boards import create_board  # noqa: E402
from hermes_cli.kanban_db_connect import connect  # noqa: E402
from hermes_cli.kanban_db_dispatch import dispatch_once  # noqa: E402


def failed_login(task, workspace, **_):
    raise RuntimeError("401: authentication failed, log in again")


if step == "make":
    create_board(board)
conn = connect(board=board)
if step == "make":
    card = kb.create_task(conn, title="#19 demo", assignee="if-worker", board=board)
    # The first tick records the failed start, and the second one holds the card.
    dispatch_once(conn, spawn_fn=failed_login, board=board)
    dispatch_once(conn, spawn_fn=failed_login, board=board)
    print(card)
else:
    result = dispatch_once(conn, spawn_fn=failed_login, dry_run=True, board=board)
    print(json.dumps({"held": result.respawn_guarded, "would_start": [row[0] for row in result.spawned]}))
conn.close()
