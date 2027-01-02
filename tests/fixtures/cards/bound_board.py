"""A board of the REAL Hermes that is bound to a project (contract 12.204).

Run it with the Python of the Hermes environment, on a new HERMES_HOME that holds the profile
`if-verifier`. No worker starts.

Arguments: the source folder of Hermes, the board, and one step.
- `bind REPO` makes the project `demo` for REPO and binds a new board to it, as the dashboard does.
- `dispatch` runs one tick of the dispatcher with a start function that starts no process. The
  dispatcher makes the workspace of each ready card first. A dry run makes none. Prints, for each
  card that it would start, the workspace, the branch and the project of the card.
"""
import json
import sys

source, board, step = sys.argv[1:4]
sys.path.insert(0, source)
from hermes_cli import kanban_db as kb  # noqa: E402
from hermes_cli import projects_db  # noqa: E402
from hermes_cli.kanban_db_boards import create_board  # noqa: E402
from hermes_cli.kanban_db_connect import connect  # noqa: E402
from hermes_cli.kanban_db_dispatch import dispatch_once  # noqa: E402

if step == "bind":
    repo = sys.argv[4]
    with projects_db.connect_closing() as conn:
        project = projects_db.create_project(conn, name="demo", slug="demo", primary_path=repo)
    create_board(board, project_id=project, project_profile="default", default_workdir=repo)
    print(json.dumps(project))
else:
    cards = []

    def start_nothing(task, workspace, **_):
        cards.append({"card": task.id, "kind": task.workspace_kind, "workspace": workspace,
                      "branch": task.branch_name, "project": task.project_id})

    conn = connect(board=board)
    dispatch_once(conn, spawn_fn=start_nothing, board=board)
    # The dispatcher stores the branch after it read the card.
    for card in cards:
        card["branch"] = kb.get_task(conn, card["card"]).branch_name
    conn.close()
    print(json.dumps(cards))
