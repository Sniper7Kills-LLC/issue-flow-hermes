"""The housekeeping of the gateway looks each second, not each 60 seconds (contract 12.198).

The gateway polls the idle tasks of the plugins at each 60th look, so the first poll comes one hour after the start.
The part `isolation` of the spike cannot wait for it. Nothing else of Hermes is changed. Python loads only one file
with this name, so this one also loads the file that points discord.py at the fake Discord.
"""

import importlib.util
import os
import sys
import threading
import time

spec = importlib.util.spec_from_file_location("discord_shim", os.environ["SPIKE_DISCORD_SHIM"])
spec.loader.exec_module(importlib.util.module_from_spec(spec))


def look_each_second():
    while True:
        start = getattr(sys.modules.get("gateway.run"), "_start_gateway_housekeeping", None)
        if start is not None:
            start.__defaults__ = tuple(1 if value == 60 else value for value in start.__defaults__)
            return
        time.sleep(0.05)


if sys.orig_argv[-2:] == ["gateway", "run"]:
    threading.Thread(target=look_each_second, daemon=True).start()
