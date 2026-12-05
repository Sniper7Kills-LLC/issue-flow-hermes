#!/usr/bin/env python3
"""Spike tool for issue #2: drive Hermes group chat rooms (`groups.*`) from a script.

Throwaway. It needs the `websockets` package, so run it with the Python of the Hermes
install (see README.md). The real `projects.py planning-room` must not depend on it.

    room.py [--scope host|profile] caps
    room.py list
    room.py create  --room ID --name NAME --member PROFILE[:HANDLE[:DISPLAY]] ...
    room.py context --room ID --purpose TEXT --notes-file F [--routing lead --lead PROFILE]
    room.py send    --room ID --text TEXT [--thread T]
    room.py state   --room ID
    room.py log     --room ID [--since N]
    room.py wait    --room ID [--timeout S]      poll state until the driver is idle
    room.py disband --room ID

Output: one JSON object on stdout. A ticket is never printed.
"""
import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import time

import websockets

HERMES = os.environ.get("ISSUE_FLOW_HERMES_BIN", "hermes")
WS_PROTOCOL = "hermes-gateway-v1"


def fail(message):
    print(f"room.py: {message}", file=sys.stderr)
    raise SystemExit(1)


def dial_target(scope):
    """(url, subprotocols). `host`: `hermes gateway tickets --serve` mints the ticket the
    desktop app gets (every served profile). `profile`: `hermes gateway attach`."""
    if scope == "profile":
        done = subprocess.run([HERMES, "gateway", "attach", "--json"], capture_output=True, text=True)
        if done.returncode != 0:
            fail(f"gateway attach failed (exit {done.returncode})")
        reply = json.loads(done.stdout)
        return reply["url"], reply["protocols"]
    done = subprocess.run([HERMES, "gateway", "tickets", "--serve"], capture_output=True, text=True,
                          input='{"id":1,"purpose":"interactive"}\n')
    lines = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
    hello = next((line for line in lines if line.get("type") == "hello"), None)
    answer = next((line for line in lines if line.get("id") == 1), None)
    if hello is None or answer is None or not answer.get("ok"):
        code = (answer or {}).get("error", {}).get("code") or (lines[0].get("error", {}).get("code") if lines else None)
        fail(f"gateway tickets --serve gave no ticket ({code or 'no reply'})")
    origin = hello["endpoint"]["api_origin"]
    url = origin.replace("http://", "ws://").replace("https://", "wss://") + "/api/ws"
    return url, [WS_PROTOCOL, f"hermes-gateway-ticket.{answer['ticket']}"]


async def call_async(scope, method, params, timeout=60):
    url, protocols = dial_target(scope)
    async with websockets.connect(url, subprotocols=protocols, max_size=None) as ws:
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))
        deadline = time.monotonic() + timeout
        while True:
            frame = json.loads(await asyncio.wait_for(ws.recv(), max(0.1, deadline - time.monotonic())))
            if frame.get("id") == 1:
                return frame


def call(scope, method, params, timeout=60):
    frame = asyncio.run(call_async(scope, method, params, timeout))
    if "error" in frame:
        fail(f"{method}: {json.dumps(frame['error'])[:600]}")
    return frame["result"]


def event_id(*parts):
    return "ifp-" + hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:32]


def member(spec):
    profile, _, rest = spec.partition(":")
    handle, _, display = rest.partition(":")
    entry = {"member_id": profile, "profile": profile, "handle": handle or profile.removeprefix("if-")}
    if display:
        entry["display_name"] = display
    return entry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", choices=("host", "profile"), default="host")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("caps")
    sub.add_parser("list")
    p = sub.add_parser("create")
    p.add_argument("--room", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--member", action="append", required=True)
    p = sub.add_parser("context")
    p.add_argument("--room", required=True)
    p.add_argument("--purpose", required=True)
    p.add_argument("--notes-file", required=True)
    p.add_argument("--routing", choices=("everyone", "lead", "auto"))
    p.add_argument("--lead")
    p = sub.add_parser("send")
    p.add_argument("--room", required=True)
    p.add_argument("--text", required=True)
    p.add_argument("--thread", default="main")
    for name in ("state", "disband"):
        sub.add_parser(name).add_argument("--room", required=True)
    p = sub.add_parser("log")
    p.add_argument("--room", required=True)
    p.add_argument("--since", type=int, default=0)
    p = sub.add_parser("wait")
    p.add_argument("--room", required=True)
    p.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()

    if args.cmd == "caps":
        result = call(args.scope, "groups.capabilities", {})
        link = result.get("room_link") or {}
        result = {key: result.get(key) for key in ("protocol_version", "driver", "persistent_process",
                                                   "seatable_profiles", "methods")}
        result["room_link"] = {"enabled": link.get("enabled"), "reason": link.get("reason")}
    elif args.cmd == "list":
        rooms = call(args.scope, "groups.list", {})["rooms"]
        result = {"rooms": [{"room_id": r["room_id"], "name": r["name"],
                             "members": [m.get("profile") for m in r["members"]]} for r in rooms]}
    elif args.cmd == "create":
        result = call(args.scope, "groups.create", {"room_id": args.room, "name": args.name,
                                                    "members": [member(spec) for spec in args.member]})
    elif args.cmd == "context":
        with open(args.notes_file, encoding="utf-8") as handle:
            notes = handle.read()
        params = {"room_id": args.room, "purpose": args.purpose, "notes": notes,
                  "event_id": event_id(args.room, "context", args.purpose, notes, args.routing or "", args.lead or "")}
        if args.routing:
            params["routing"] = args.routing
        if args.lead:
            params["lead_member_id"] = args.lead
        result = call(args.scope, "groups.context", params)
    elif args.cmd == "send":
        result = call(args.scope, "groups.send", {
            "room_id": args.room, "event_id": event_id(args.room, "send", args.thread, args.text),
            "payload": {"thread_id": args.thread, "text": args.text}})
    elif args.cmd == "state":
        result = call(args.scope, "groups.state", {"room_id": args.room})
    elif args.cmd == "log":
        result = call(args.scope, "groups.log", {"room_id": args.room, "since_seq": args.since})
    elif args.cmd == "disband":
        result = call(args.scope, "groups.disband", {"room_id": args.room})
    else:  # wait
        deadline, idle, status = time.monotonic() + args.timeout, 0, {}
        while time.monotonic() < deadline:
            status = call(args.scope, "groups.state", {"room_id": args.room}).get("driver_status") or {}
            idle = idle + 1 if not status.get("working") else 0
            if status.get("blocked") or idle >= 3:
                break
            time.sleep(10)
        result = {"working": status.get("working"), "blocked": status.get("blocked"),
                  "counts": status.get("counts"), "pending_actions": status.get("pending_actions"),
                  "last_error": status.get("last_error")}
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
