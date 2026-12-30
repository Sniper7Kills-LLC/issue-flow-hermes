"""Create one card as the tool `kanban_create` of Hermes does in a chat (contract 12.168).

The Python of an installed Hermes runs this, with the source folder of Hermes as its argument. HERMES_HOME is a new folder of
the test. HERMES_SESSION_PLATFORM and HERMES_SESSION_CHAT_ID name the chat, as the gateway does. It prints the id of the card,
the parameters of the tool and the chats that get the notices of the card.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])

from hermes_cli import kanban_db, kanban_db_connect, kanban_db_notify  # noqa: E402
from tools import kanban_tools                                         # noqa: E402

# Hermes takes the boards of ~/.hermes for each HERMES_HOME below it. So a wrong HOME would mean a live board.
home = Path(os.environ["HERMES_HOME"]).resolve()
board = kanban_db.kanban_db_path().resolve()
if board != home / "kanban.db" or board.exists() or not (home / "marker-of-the-test").exists():
    sys.exit(f"card_notice.py: {board} is not a new board of a test")

answer = json.loads(kanban_tools._handle_create({"title": "Build it", "assignee": "if-worker"}))
with kanban_db_connect.connect_closing() as conn:
    subscriptions = kanban_db_notify.list_notify_subs(conn, answer["task_id"])
print(json.dumps({"card": answer["task_id"], "subscribed": answer["subscribed"],
                  "parameters": sorted(kanban_tools.KANBAN_CREATE_SCHEMA["parameters"]["properties"]),
                  "chats": [[s["platform"], s["chat_id"], s["delivery_mode"]] for s in subscriptions]}))
