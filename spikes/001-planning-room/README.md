# Spike 001: planning room (issue #2, task 1)

Run on 2026-12-05 on the build machine, Hermes v0.23.6 (`a6d60eda2aa6`), one gateway on the
default profile with `multiplex_profiles: true`. Test project `acme / widgets`. Members:
`if-pm` (`claude-opus-5-5`, lead) and `if-checker` (`claude-sonnet-5-5`, read-only guard).

Throwaway code. `room.py` needs the `websockets` package, so it runs with the Python of the
Hermes install:

```
PY=<a Python that has the websockets package; the one of the Hermes install has it>
$PY room.py caps
$PY room.py create --room ifp-spike-widgets --name "acme / widgets planning (spike)" \
    --member if-pm:pm:PM --member if-checker:checker:Checker
$PY room.py context --room ifp-spike-widgets --purpose "..." --notes-file notes.txt --routing lead --lead if-pm
$PY room.py send --room ifp-spike-widgets --text "..."
$PY room.py wait --room ifp-spike-widgets
$PY room.py log --room ifp-spike-widgets
```

`transcript.json` is the full room log of the run (32 events).

## Verdict: VALIDATED, with four design changes

A script can create a room that seats the `if-*` profiles, set its context, post to it and
read the result, with no config change and no gateway restart. The discussion ran with no
Webapp open.

## Answers to the questions of task 1

| Question | Answer | Evidence |
|---|---|---|
| How does a script seat served sibling profiles? | With a host-scoped ticket from `hermes gateway tickets --serve`. Write `{"id":1,"purpose":"interactive"}` on stdin; the reply line holds a single-use ticket (30 s). Dial `<api_origin>/api/ws` from the hello line with the subprotocols `hermes-gateway-v1` and `hermes-gateway-ticket.<ticket>`. No `hosted_rooms.profiles` entry is needed. | Run live. `groups.capabilities` over `hermes gateway attach`: `seatable_profiles: ["default"]`. Over the host ticket: all nine served profiles. Source: `hermes_cli/gateway_runtime_tickets.py:144-146`, `gateway/session_controls.py:200-203`, `gateway/session_group_controls.py:228` |
| `groups.create` | Works. A second call with the same `room_id` returns the same room with `idempotent: true`. A member needs `member_id`, `profile`, `handle`; `display_name` is optional | Run live |
| `groups.context` | Works: `purpose`, `notes`, `routing`, `lead_member_id`, and a required `event_id` (the retry key) | Run live |
| `groups.send` | Works. Payload is exactly `{"thread_id", "text"}`; `event_id` is the retry key. The driver starts by itself | Run live |
| Working directory of a member turn | The operator's home directory (`/home/sniper7kills`) for both members. Not the clone, not the profile directory. The session row of each member has the same `cwd` | Run live (`pwd` in both turns; `state.db`) |
| Does a member's `clarify` reach the operator? | No. A room turn has no `clarify` tool: Hermes removes it on purpose. The member asks in its reply with `@user` | Run live (the PM reported no such tool). Source: `gateway/session_hosted_rpc.py:92-97` |
| Does the read-only guard fire in a room turn? | Yes. `touch <clone>/guard-probe.txt` by `if-checker` was blocked with the guard's message, and the file does not exist | Run live |
| Token cost of one capped discussion | $0.11 by Hermes's estimate: 3 rounds, 5 replies and 1 pass, 46 seconds. `if-pm` $0.077 (1,896 output tokens, 101,127 cache-read, 3,770 cache-write), `if-checker` $0.035 (1,717 output, 62,643 cache-read, 4,690 cache-write) | Run live, difference of the two `bot_room` session rows before and after |

The whole run (three operator messages before it, the capped discussion, first-turn prompt
cache writes included) cost $0.39: `if-pm` $0.285, `if-checker` $0.109.

Limits of the cost number: two members, replies of about 1,000 characters, no tool call in
the capped discussion, and a room that was 15 minutes old. Five members and a room with a
long history cost more for each turn, because each turn re-reads that member's whole room
session (26,000 tokens of fixed prompt for `if-pm`, 11,000 for `if-checker`, before any
message).

## What the run showed that the issue did not know

1. **Back-and-forth happens only through @mentions.** After the first round, a member gets
   another turn only when another member @mentions it (source:
   `gateway/hosted_room_discussion.py`, "Later rounds are opt-in"). Run live, thread
   `review1`: the checker posted eight findings without `@pm`, and the discussion settled
   with no answer from the PM. Thread `review2`, where both were told to @mention each
   other, ran the full three rounds and ended in an agreed list. So each role's `SOUL.md`
   must say: end a finding with `@pm`; and the PM's must say: @mention the member whose
   answer is needed.
2. **With routing `everyone`, the first round runs in parallel.** The PM passed after 9
   seconds, before the checker's findings existed (24 seconds). For a review, the kickoff
   must @mention the reviewers only, or the room must use routing `lead`.
3. **Threads do not share messages.** A member sees only the messages of the thread of the
   current message. In `review2` the PM could not see the checker's list from `review1`.
   The script must use one fixed `thread_id` for a room.
4. **One hidden session per member per room**, across all threads (the session id did not
   change over four messages). This confirms the "long rooms degrade" risk.
5. **A room turn does not use `platform_toolsets.cli`.** The policy of a room turn is built
   from source `gui` and then named platform `bot_room` (`gateway/session_hosted_rpc.py:98-99`). `install.sh` sets the
   tool restrictions of the `if-*` roles under `cli` only. The guard hook still runs (it is
   a hook, not a toolset). Not checked: which toolsets each role really had in the room.
6. **Routing `lead` with a message that @mentions both members**: both answered, the
   checker first. The lead did not gate it. With an unaddressed message the lead answered
   and the checker took a turn and passed.
7. **The discussion that hit the cap ended with `room.activity` `bounded` / `max_rounds`**;
   the ones that ran out of things to say ended `settled` / `silent_round`. A script can
   tell the two apart from `groups.log`.
8. `groups.state` gives `driver_status.working` and `blocked`; polling it is enough to wait
   for a discussion.

## Not answered by this spike

- Whether the room appears in the Webapp (Bots tab) and can be continued there. The room
  `ifp-spike-widgets` is left in place for that check. Remove it with
  `room.py disband --room ifp-spike-widgets`.
- Whether the Projects page can call `groups.*` through `host.request`, and whether a
  plugin can open a room.
- A command approval in a room turn (no member ran a command that needs one).
- A member that writes files (the PM was told not to).
- More than two members, and the `auto` routing mode.

## Recommendation for the real build

- `projects.py planning-room` gets its ticket from `hermes gateway tickets --serve` and
  talks WebSocket JSON-RPC. The contract allows the standard library only, so it needs a
  small WebSocket client of its own (text frames, client masking, one request and one
  reply for each call), or an exception to that rule for this command.
- Room id `ifp-<slug>`; one thread id (`main`); `event_id` values derived from the content,
  as `room.py` does, so a second run changes nothing.
- The notes must give the absolute path of the clone and tell each member to `cd` there
  first: the turn starts in the operator's home directory.
- No `clarify` in team mode: questions to the operator go in the reply with `@user`.
- Before the four role profiles are written, set their tool restrictions for the platform
  a room turn uses, and check it in a room.
- Default to three members, as the issue suggests, until a five-member run is measured.
