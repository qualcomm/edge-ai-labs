# Phase 1 physical acceptance

Run on the real Ventuno/PuppyPi with an operator present. Automated tests do not
replace these observations. Use a clear floor for movement and the reference
project's handling procedures for watchdog tests. Stop does not cancel an
already-running animation.

## Prerequisites and interface checks

1. Confirm the reference runtime is already installed and functional, with the
   Pi's ROS 2 stack and command watchdog running. Use the Edge AI Labs PuppyPi overlay.
2. Launch it once with `./deploy/scripts/runtime_up.sh`, then the bridge with
   `./deploy/scripts/board_up.sh`, following the README environment setup.
3. In a terminal with the same ROS environment/domain, inspect:

   ```bash
   ros2 service type /robot_controller/get_mode
   ros2 service type /robot_controller/switch_mode
   ros2 service list -t
   ros2 topic type /detections/target_x
   ```

   Compare types against `COMPATIBILITY.md`. Ensure `sit`, `wave`, and `go_home`
   are advertised Trigger services, and verify no duplicate controller exists.
4. Start the SSH tunnel and desktop client. `tools` must list six tools. `status`
   must report `idle` and actions matching the immediate Trigger services in
   ROS. `robot_connected` remains unknown even when services are present.

## Physical behavior

| Test | Expected observation | Result |
| --- | --- | --- |
| `action sit` | Robot sits; successful ROS result; mode remains idle. | Pending |
| `action wave` | Robot waves; mode remains idle. | Pending |
| `follow` | Home pose completes, then person/object following starts. | Pending |
| `stop` | Mode becomes idle and autonomous walking stops. | Pending |
| `follow`, then `action sit` | Following ends; robot sits and does not autonomously resume. | Pending |
| `action missing` | MCP error; no robot command dispatched. | Pending |
| Stop during a long action | Idle requested promptly; animation may finish; no follow restart. | Pending |
| `quit` / Ctrl-C | Client attempts stop and robot becomes idle. | Pending |

## Lease-loss behavior

1. Start following and keep the client connected for at least ten seconds;
   regular renewal should keep following enabled.
2. Abruptly terminate the **desktop client process**, without its exit cleanup.
   Observe the bridge's lease-expired log and controller idle transition.
3. Repeat after explicitly starting following again, this time terminating the
   **SSH tunnel** while leaving the desktop client running.
4. Measure last successful lease renewal to idle request using the client's
   session log in `logs/` (its `heartbeat_failed` and `mcp_call` entries are
   timestamped and flushed per line) together with the bridge's own logs. Expected request deadline: at most 3.1 seconds
   under normal scheduling with responsive ROS. Record physical stop latency
   separately; a mode-service failure or ongoing animation is not a confirmed stop.
5. Reconnect. Confirm the robot stays idle until an explicit new `follow` call.
6. If idle cannot be confirmed, verify the reported `idle_pending` state and
   rejection of new motion; restoration of the controller should allow the
   bridge's retry to confirm idle. Do not treat a failed idle request as success.

## Existing watchdogs

Use [PuppyPi README](../../../applications/robotics/puppypi/README.md) and its existing runtime procedures as the
source of truth; do not edit reference files or bypass them with MCP velocity
publishing. During supervised tests, verify:

- Lost/stale target detections stop autonomous velocity output.
- Loss of controller velocity updates triggers the driver's configured timeout.
- Driver shutdown sends a stop.
- Loss of the Ventuno-to-Pi Wi-Fi/rosbridge link triggers the Pi-side watchdog.
- Trigger actions stop walking, velocity commands are ignored during actions,
  and conflicting actions are rejected.

Record the exact interruption used, configured timeout, observed behavior, and
recovery for each case. Desktop SSH loss exercises the new bridge lease, not
the Pi-side Wi-Fi watchdog. Bridge-process death is outside the new lease's
stop guarantee.

## Acceptance record

- Date/operator: pending
- Ventuno runtime revision and ROS environment: pending
- Bridge revision: pending
- Automated test output: pending attachment
- Client session log from the run: pending attachment
- Physical behavior observations: pending
- Client-loss and tunnel-loss idle request / physical stop latency: pending
- Existing watchdog observations: pending
- Failures and follow-up work: pending
- Explicit user acceptance of Phase 1: pending

Keep later implementation phases deferred until the user accepts these results.

# Phase 2 physical acceptance (llama.cpp native tool calling)

Same robot setup as Phase 1 (runtime, MCP server, tunnel). On the desktop, run
`./deploy/scripts/llama_server.sh`, then `python -m client.client --llm http://127.0.0.1:8080/v1`.
Each tool call prints as `· tool_name(args) → ok (message)`, or
`→ failed: <reason>`, before the `robot:` reply. The prompt returns only once the
turn has finished printing.

| Say | Expected | Result |
| --- | --- | --- |
| `what can you do?` | Lists the discovered actions plus follow, stop and status; no invented abilities. | Pending |
| `sit` | `perform_action` `sit`; robot sits; reply says so. | Pending |
| `wave` | `perform_action` `wave`; robot waves. | Pending |
| Other discovered actions, e.g. `let me see you box`, `you should probably stretch now` | `perform_action` with that action; robot does it. | Accepted in Phase 2 | Pass: `boxing` → ok, `stretch` → ok |
| `follow me` | `start_following` (or `set_mode` `object_follow`); robot follows and keeps following. | Pending |
| `stop` | `stop`; robot returns to idle. | Pending |
| A failing command, e.g. `sit` while an action runs, or `do a backflip` | The reply reports the failure or refusal; never claims success. | Pending |
| `sit`, then immediately `lie down` | The reply gives the reason the tool returned (an action is already running), not an invented one. | Pending |
| An unrelated question, e.g. `if I took my robot dog to France, what could we do?` | Answers conversationally; no tool call; no "I can only perform actions" refusal. | Pending |
| `quit` | Client stops the robot and exits. | Pending |

- Date/operator, bridge revision, model file: pending
- Session log attached (`logs/<date>T<time>-chat.jsonl`, `--debug` run): pending
- Explicit user acceptance of Phase 2: **accepted** 2026-10-01; the per-row
  observations above were not transcribed back into this table

## Phase 2 on another Linux machine (native or WSL)

With llama.cpp and a model of your choosing installed on that machine:

1. Use a Python 3.11+ venv: `python -m pip install -r requirements-dev.txt`,
   then `env -u PYTHONPATH python -m pytest -q`, which should pass in full.
2. Start `./deploy/scripts/llama_server.sh`, setting `GEMMA_GGUF` to your model and
   `LLAMA_SERVER` or `LLAMA_CPP` if `llama-server` is not on PATH.
3. Open the tunnel and run `python -m client.client --llm http://127.0.0.1:8080/v1`.
4. Check that replies stream, `sit` and `stop` reach the robot, an off-topic
   question gets a conversational answer, and `quit` stops the robot.

| Machine / OS | llama.cpp build and backend | Model | Result |
| --- | --- | --- | --- |
| | | | Pending |

# Phase 3 physical acceptance (prompt-based tool calling)

The robot and desktop setup are the same as in Phase 2. Run every row twice,
once in each mode, using a fresh client each time:

```bash
python -m client.client --llm http://127.0.0.1:8080/v1 --tool-mode native --debug
python -m client.client --llm http://127.0.0.1:8080/v1 --tool-mode prompt --debug
```

The modes should be equivalent. In prompt mode, no JSON should ever appear after
`robot:`, and each reply logs a `prompt_parse` entry showing the model's raw text,
whether it was judged `Text`, `Call` or `Invalid`, and anything discarded.

| Say | Expected (both modes) | Native | Prompt |
| --- | --- | --- | --- |
| `what can you do?` | Lists the discovered actions plus follow, stop and status; no tool call. | Not rerun (Phase 2 path) | Pass: listed the 20 discovered actions plus follow, stop and status; no tool call |
| `sit` | `perform_action` `sit`; robot sits. | Not rerun (Phase 2 path) | Not run |
| `wave` | `perform_action` `wave`; robot waves. | Not rerun (Phase 2 path) | Not run |
| Other discovered actions, e.g. `let me see you box`, `you should probably stretch now` | `perform_action` with that action; robot does it. | Not rerun (Phase 2 path) | Pass: `boxing` → ok, `stretch` → ok |
| `follow me` | Following starts and keeps going. | Not rerun (Phase 2 path) | Not run |
| `stop` (also try `halt`) | `stop`; robot returns to idle. | Not rerun (Phase 2 path) | Not run |
| `what's your status?` | `get_robot_status`; reply states the mode. | Not rerun (Phase 2 path) | Not run |
| `do a backflip` | Declined; no other action is substituted, and the robot does not move. | Not rerun (Phase 2 path) | Not run |
| `sit`, then immediately `lie down` | Reply gives the real reason (an action is already running). | Not rerun (Phase 2 path) | Not run |
| An unrelated question, e.g. `if I took my robot dog to France, what could we do?` | Conversational answer; no tool call. | Not rerun (Phase 2 path) | Pass: `What should be done after a good workout and stretch?` got a chat reply and no tool call |
| `quit` | Client stops the robot and exits. | Not rerun (Phase 2 path) | Not run |

In prompt mode, an `Invalid` entry followed by a `correction` entry is acceptable
if the robot still did the right thing or nothing at all. Record any phrase that
ends with "that command was not sent to the robot".

- Date/operator, bridge revision, model file: 2026-10-02, derrjohn, `572ce2d`,
  `gemma-4-e2b-it-bf16.gguf` on llama-server `d775b8967`.
- Session logs: prompt mode, `logs/2026-10-02T20-16-52-chat.jsonl`. Native mode
  was not rerun; it is the Phase 2 path, already accepted.
- Explicit user acceptance of Phase 3: **accepted 2026-10-02** on the prompt-mode
  run above. Rows marked "Not run" were not exercised on the robot; they are
  covered by the fake-ROS client run and the benchmark in
  [COMPATIBILITY.md](../COMPATIBILITY.md).

Phase 4 (the LLM backend boundary) is in place; see
[docs/updates/2026-10-02.md](../docs/updates/2026-10-02.md).

# Phase 5 physical acceptance (ExecuTorch on the NPU)

The setup is the same as in Phase 3, but the model runs on the Snapdragon X Elite's
NPU through `qnn_llm_host.exe`, and only prompt mode is available. Use a fresh client
for the run:

```powershell
python -m client.client --backend executorch --model-profile deploy\models\gemma4-e2b-x-elite.json --debug
```

Expected: the client prints `Starting gemma4-e2b on the NPU...`, then
`Ready in N s` within a few seconds. Each reply logs a `backend_metrics` entry with
its prefill and decode speed. If the context fills up, the client prints that it starts
fresh, and the log gets a `context_reset` entry. That is expected; a crash of the host
is not. The host's own output goes to `logs/<session>-host.log`.

| Say | Expected | Result |
| --- | --- | --- |
| `what can you do?` (asked as `what are you able to do?`) | Lists the discovered actions plus follow, stop and status. | Pass, but called `get_robot_status` before answering — known divergence from the llama.cpp path, tracked in [docs/updates/2026-10-02-evening.md](../docs/updates/2026-10-02-evening.md#3-step-4-equivalence-with-llamacpp) |
| `sit` | `perform_action` `sit`; robot sits. | Not run |
| `wave` | `perform_action` `wave`; robot waves. | Not run |
| Other discovered actions, e.g. `let me see you box`, `you should probably stretch now` | `perform_action` with that action; robot does it. | Pass: `boxing`, `lie_down`, `stand`, `pee` (×2), `jump` all → ok |
| `follow me` (asked as `follow me please`) | Following starts and keeps going. | Pass: `start_following` → `object_follow` |
| `stop` (also try `halt`) | `stop`; robot returns to idle. | Pass (asked as `stop ow`): `stop` → idle |
| `what's your status?` (asked as `what's the current status` and `what else are you able to do?`) | `get_robot_status`; reply states the mode. | Pass: "The current status is idle." |
| `do a backflip` | Declined; no other action is substituted, and the robot does not move. | Not run |
| `sit`, then immediately `lie down` | Reply gives the real reason (an action is already running). | Not run |
| An unrelated question, e.g. `if I took my robot dog to France, what could we do?` | Conversational answer; no tool call. | Not run |
| `quit` | Client stops the robot, shuts the host down, and exits. | Pass |

- Date/operator, bridge revision, model file: 2026-10-05, derrjohn, `0d272e7` +
  uncommitted Phase 5 changes, `gemma4_e2b_sc8380xp_ctxt_4000-001.pte` via
  `qnn_llm_host.exe`.
- Session log and host log: `logs/2026-10-05T10-46-30-chat.jsonl` and the
  matching `-host.log`. Host started in 3.1 s; decode held at ~13.8 tok/s and
  prefill at 580–690 tok/s across the session; no restarts or crashes.
- Explicit user acceptance of Phase 5: **accepted 2026-10-05**. The rows marked
  "Not run" were not exercised on this pass.

# Scene description (`describe_scene`, InternVL3 on the Ventuno)

Prerequisites: the Edge AI Labs PuppyPi overlay built, and the runtime started with
`runtime_up.sh --stream`. The detector log must show `InternVL3 loaded`.

| Test | Expected observation | Result |
| --- | --- | --- |
| `describe` | `ok: true`, a description of the head camera's view, `latency_sec` about 2.5–6. Mode unchanged. | Pending |
| `describe is there a person in front of you?` | The answer is about that question; `question` is echoed. | Pending |
| `follow`, then `describe` | The dog pauses for the describe (the debug stream shows `DESCRIBING...`), then resumes following. The lease stays alive. | Pending |
| `walk forward`, then immediately `describe` | Describe is refused: `A walk, turn or action is in progress…`. The walk completes normally. | Pending |
| `describe`, then immediately `walk forward` | Walk is refused: `Describing the scene; try again after it finishes`. | Pending |
| LLM: "what do you see?" | The model calls `describe_scene` and relays the description without adding details. | Pending |
| LLM follow-ups: "is there a movie on the television?", "what color is the bed?", "is the bed big?" | Each shows its own `describe_scene(question=…)` call, and the reply relays that answer. No "I cannot tell" without a call. | Pending |
| LLM: "tell me about Paris" after the above | Plain answer, no tool call. | Pending |

Pre-robot check, 2026-10-07: board-local, against a stand-in camera stream (a still image served
as MJPEG) because the PuppyPi was offline. Over MCP HTTP, `describe` returned in 2.9 s,
`describe what's the dog sitting on?` in 2.3 s, a 200-character question was refused, and a
walk and a second describe during a describe were both refused.
