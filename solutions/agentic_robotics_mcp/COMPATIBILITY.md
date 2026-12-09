# Compatibility and validation

| Component | Contract / version |
| --- | --- |
| `ventuno-forge` reference | `22f89fd0597af957a4f877661ea405bbadb543ae` (read-only inspection) |
| Ventuno target | ROS 2 Jazzy, system Python 3.12 ABI, prebuilt PuppyPi overlay |
| Robot runtime | Existing PuppyPi ROS 2 Humble stack and rosbridge/watchdogs |
| Desktop | Linux (native or WSL), Python 3.11+, OpenSSH; ROS not required |
| MCP server and client | Official `mcp==2.2.0`, Streamable HTTP, `/mcp`, loopback binding |
| Deployment YAML | `PyYAML==6.0.3` |
| Desktop LLM (Phase 2) | Any llama.cpp build/backend; verified `b10569` (`d775b8967`) CUDA and CPU-only. `llama-server --jinja --reasoning off`, 8192 context |
| Model | `google/gemma-4-e2b-it` rev `3e22461f65e8`, converted to BF16 GGUF (transformers 5.17) |
| Prompt tool mode (Phase 3) | `client/tool_prompt.py`: tools rendered into the system prompt, one-line `{"tool", "arguments"}` reply, `stop: ["Tool result"]`, strict client-side validation, one correction |
| Client LLM HTTP | `httpx2==2.13.1` (already required by `mcp`), OpenAI-compatible `/v1/chat/completions` |

In Edge AI Labs, the bridge imports `SwitchMode`, `GetMode`, `Turn`, `Walk`,
and `Describe` from the [shared ROS workspace](../../common/ros/README.md).
Build and source the PuppyPi overlay to make those interfaces available.
`describe_scene` also requires the detector to load InternVL3 with
`vlm_enabled: true` in the PuppyPi configuration.

| ROS interface | Type | Required fields |
| --- | --- | --- |
| `/robot_controller/get_mode` | `robot_controller_interfaces/srv/GetMode` | Empty request; `active_mode`, `available_modes` response |
| `/robot_controller/switch_mode` | `robot_controller_interfaces/srv/SwitchMode` | `mode` request; `success`, `message`, `active_mode` response |
| `/robot_controller/turn` | `robot_controller_interfaces/srv/Turn` | `degrees` request (+ = left); `success`, `message`, `duration_sec` response |
| `/robot_controller/walk` | `robot_controller_interfaces/srv/Walk` | `seconds`, `backward` request; `success`, `message` response |
| `/object_detector/describe` | `robot_controller_interfaces/srv/Describe` | `prompt` request (empty = detector default); `success`, `message`, `description`, `latency_sec` response |
| `/puppypi_control/<action>` | `std_srvs/srv/Trigger` | Empty request; `success`, `message` response |
| `/detections/target_x` | `std_msgs/msg/Float32` | Receipt time only; no perception/control computation |

The configured driver action timeout at the reference revision is 35 seconds;
the bridge deadline is 40 seconds. Changing that runtime timeout requires
reviewing the bridge deadline. Modes currently supported are `idle` and
`object_follow`. `go_home` must be available to start following.

The reference launch defaults to `object_follow`; the bridge launch helper
supplies an external temporary parameters file with idle as the default.
Existing startup pose actions, arrival/resume behavior, gait mappings, and
watchdogs remain with the reference runtime.

## Robot Agent Bridge validation before migration

- Local environment: Linux/WSL, Python 3.11.15, installed MCP 2.2.0.
- Automated unit and loopback HTTP integration tests: **46 passed** on 2026-09-29
  using `env -u PYTHONPATH .venv/bin/python -m pytest -q`; no ROS nodes or robot used.
- Phase 2 desktop check: Gemma 4 E2B on llama-server chose the expected tool for
  status, sit, wave, follow and stop against a fake-ROS MCP server, and reported
  an injected action failure as a failure.
- Phase 2 physical run on 2026-10-01: status, sit, wave, lie_down, stand, stop and
  the conflicting-action rejection all behaved on the robot. Two defects found and
  fixed afterwards: the model refused off-topic conversation, and it paraphrased a
  tool failure into a wrong reason ("not available" for "action running: sit").
  Both were re-checked after the fixes. Physical Phase 2 acceptance: **accepted**
  by the user on 2026-10-01.
- The desktop client streams replies over SSE (`httpx2` 2.13.1's own SSE support;
  no new dependency) and writes a JSON Lines session log per run to `logs/`.
- 2026-10-01: a chat session died with `RemoteProtocolError: Server disconnected
  without sending a response` 4.85s after the previous reply, inside uvicorn's 5s
  default idle keep-alive window; the board process itself stayed up and the next
  session worked. The board now sets `timeout_keep_alive` from
  `Config.http_keepalive_seconds`.
- Linux portability, 2026-10-01:
  - Client requirements resolve as binary wheels for Linux x86_64 and aarch64 on
    Python 3.11 to 3.13.
  - Fresh venvs installing only `requirements-dev.txt`: 66 passed on 3.11.15 and
    3.12.10.
  - Python 3.10.9 fails 5 tests. Besides the tests' `asyncio.timeout`, board code
    relies on `asyncio.TimeoutError` being the builtin `TimeoutError` (3.11+).
  - A CPU-only run (`CUDA_VISIBLE_DEVICES=` and `LLAMA_NGL=0`, 8 threads, bf16),
    with llama-server found on PATH rather than in `LLAMA_CPP`: the client
    streamed replies, `sit` became `perform_action`, an off-topic question got a
    conversational answer, and exit stopped the robot, all against the fake-ROS
    MCP server.
  - Other Linux machines: **pending** user runs.
- Phase 3 prompt mode, 2026-10-01, against Gemma 4 E2B BF16 on llama-server
  (`d775b8967`). Each reply was sampled 5 times from a fresh conversation:
  - **A naive prompt failed.** The tool list plus "reply with only this JSON" gave
    the right tool and arguments every time, but 0 of 30 replies parsed as a
    call: Gemma went on to write an invented `Tool result: {"ok": true}` and a
    success sentence. `stop` came back as the text `stop.` in 5 of 5 samples.
  - **The final prompt** adds:
    - five one-line examples;
    - "never write a tool result";
    - "a requested action that isn't listed is declined, never substituted";
    - "any request to stop uses the stop tool";
    - a `Tool result` stop sequence.

    The parser reads only the leading JSON value and discards the rest.
  - **Results with the final prompt** (fixtures in `tests/fixtures/gemma_prompt_replies.json`):
    - 12 command phrases (sit, wave, follow me, come with me, stop, stop!, halt,
      freeze, that's enough, status, lie down, shake hands) gave a valid call in
      60 of 60 samples.
    - 6 conversational phrases stayed text in 30 of 30 samples: what can you do?,
      do a backflip, a France trip, hello, a joke, and "stop talking about
      France and tell me about Spain".
    - Before the stop and no-substitution rules, `halt` came back as text and
      `do a backflip` became `perform_action jump`.
  - **Given a real tool result**, Gemma quoted the failure reason ("an action is
    already running: sit") in 3 of 3 samples.
  - **The correction step is weak with this model.** Seven turns into a session,
    the status call came out as `{"tool": "get_robot_status": {}}` in 10 of 10
    samples. After the correction, Gemma wrote an invented tool result (cut to
    an empty reply) or repeated the same JSON; three correction wordings were
    tried. A status example in the prompt removed the malformed call (10 of 10
    valid at the same depth). An empty reply is now treated as invalid, so the
    worst case is the "that command was not sent to the robot" reply, never silence or
    an unchecked call.
  - **The full client run with the fake-ROS MCP server** went through 11 turns,
    in both `native` and `prompt` modes, with the same tool calls and the same
    outcomes (prompt mode called `start_following` where native mode used
    `set_mode object_follow`): abilities, sit, backflip declined, follow, halt,
    France, status, wave, a joke, stop, and status again. No JSON was shown in
    prompt mode.
  - Physical Phase 3 acceptance: **accepted 2026-10-02**, prompt mode on the
    PuppyPi, Gemma 4 E2B BF16 on llama-server `d775b8967`, bridge `572ce2d`.
    "What are you able to do" listed the 20 discovered actions plus follow,
    stop and status with no tool call; "let me see you box" ran
    `perform_action` `boxing` (ok); "you should probably stretch now" ran
    `stretch` (ok); an off-topic question got a chat reply and no tool call.
    Log: `logs/2026-10-02T20-16-52-chat.jsonl`. Native mode was not rerun
    (accepted in Phase 2). See the Phase 3 table in
    [tests/e2e_smoke.md](tests/e2e_smoke.md).
- Tool-calling benchmark, 2026-10-01: Gemma 4 E2B BF16 on llama-server
  (`d775b8967`) with default sampling, the final Phase 3 prompts and a fake robot.
  - **Single turn**, fresh conversation, 32 phrases × 10 samples per mode:

    | Category | Native | Prompt |
    | --- | --- | --- |
    | Actions (10 phrasings: sit, wave, bow, moonwalk, "can you sit down please?"…) | 100/100 | 100/100 |
    | Follow (follow me, come with me, start following me) | 22/30 | 30/30 |
    | Stop (stop, halt, freeze, that's enough, stop following me) | 11/50 | 50/50 |
    | Status (status, what mode are you in?, are you following me right now?) | 30/30 | 20/30 |
    | Unsupported, should be declined (backflip, fly to the moon, bark) | 20/30 | 21/30 |
    | Chat, should not call a tool (8 phrases) | 80/80 | 80/80 |
    | **Overall** | **263/320 (82%)** | **301/320 (94%)** |

    | Failure type | Native | Prompt |
    | --- | --- | --- |
    | Command answered with text and no call | 46 | 10 |
    | Wrong tool or arguments | 1 | 0 |
    | Unparseable output | 0 | 0 |
    | Tool call on a phrase that should get none | 10 | 9 |
    | Replies with more than one call | 0 | 0 |
    | Median reply time, tool call / text | 0.12 / 0.09 s | 0.15 / 0.12 s |

    Misses by phrase:
    - **Native:**
      - `stop`, `halt` and `that's enough` gave text and no call in 10 of 10
        samples each, for example "Stopping now.", which claims a stop that
        never happened.
      - `freeze`: 8 of 10 text, plus 1 call to `sit`.
      - `come with me`: 8 of 10 text ("Can I follow you?").
      - `do a backflip`: `jump` in 10 of 10.
    - **Prompt:**
      - `what mode are you in?`: text in 10 of 10.
      - `fly to the moon`: `spacewalk` in 9 of 10.
  - **Sessions:** a 14-turn script run 5 times per mode through the real agent loop.

    | | Native | Prompt |
    | --- | --- | --- |
    | Turns correct | 65/70 (93%) | 65/70 (93%) |
    | Sessions with every turn correct | 0/5 | 0/5 |
    | "Not sent to the robot" give-ups | — | 0 |
    | Median turn time | 0.24 s | 0.27 s |

    - In both modes, the only miss was turn 13, `come with me`, in 5 of 5
      sessions. Native replied "I can follow you if you want me to."; prompt
      replied "I can't do that."
    - In context, native handled `stop` and `halt` correctly. Its fresh-start
      stop failure did not show up in the Phase 2 physical run, where `stop`
      always followed `follow me`.
  - The phrase list, samples per phrase and sampling settings define these
    numbers, so treat each percentage as approximate (10 samples per phrase).
- Gemma 4 E4B comparison, 2026-10-01: `ggml-org/gemma-4-E4B-it-GGUF` BF16 on the
  same llama-server build, same prompts, phrases and scripts as the E2B benchmark
  above.

  | Single turn (correct / samples) | E2B native | E2B prompt | E4B native | E4B prompt |
  | --- | --- | --- | --- | --- |
  | Actions | 100/100 | 100/100 | 100/100 | 100/100 |
  | Follow | 22/30 | 30/30 | 30/30 | 30/30 |
  | Stop | 11/50 | 50/50 | 37/50 | 50/50 |
  | Status | 30/30 | 20/30 | 30/30 | 30/30 |
  | Unsupported, declined | 20/30 | 21/30 | 23/30 | 30/30 |
  | Chat, no tool | 80/80 | 80/80 | 80/80 | 79/80 |
  | **Overall** | **82%** | **94%** | **94%** | **99.7%** |
  | Session turns correct (14 turns × 5) | 65/70 | 65/70 | 70/70 | 70/70 |
  | Median tool-call reply / session turn | 0.12 / 0.24 s | 0.15 / 0.27 s | 0.20 / 0.39 s | 0.22 / 0.45 s |

  E4B misses:
  - **Native:**
    - `freeze` gave text in 7 of 10 samples, and `that's enough` in 6 of 10.
    - `do a backflip` became `perform_action` with `"backflip"` in 5 of 10, an
      action that isn't on the list (llama.cpp did not enforce the enum; MCP
      rejects it). It became `spacewalk` in 2 of 10.
  - **Prompt:**
    - A single invalid reply to a chat question ("how do I sit up straight at
      my desk?"), which would get one correction. It did not recur in 10 more
      samples.
    - E4B substituted nothing and missed no commands.
- Qwen3 1.7B comparison, 2026-10-01: `ggml-org/Qwen3-1.7B-GGUF` F16 on the
  same build and with the same prompts. `--reasoning off` disabled thinking; no
  `reasoning_content` was returned.

  | Single turn (correct / samples) | Qwen3 native | Qwen3 prompt |
  | --- | --- | --- |
  | Actions | 100/100 | 100/100 |
  | Follow | 20/30 | 30/30 |
  | Stop | 24/50 | 50/50 |
  | Status | 9/30 | 30/30 |
  | Unsupported, declined | 20/30 | 0/30 |
  | Chat, no tool | 68/80 | 38/80 |
  | **Overall** | **75%** | **78%** |
  | Session turns correct (14 turns × 5) | 55/70 | 65/70 |
  | Median tool-call reply / session turn | 0.11 / 0.18 s | 0.09 / 0.13 s |

  - **Prompt mode:** Qwen called robot tools for ordinary questions:
    - "what's the capital of Japan?" became `look_down` or `lie_down`;
    - "stop talking about France…" became `stop`;
    - "how do I sit up straight?" became `sit`.

    It also invented actions (`"backflip"`, `"bark"`), which the strict parser
    rejected, and gave empty replies to the France question. With these
    prompts, it is unsafe for open conversation.
  - **Native mode:** Qwen often answered commands with text. In sessions it
    wrote its tool call as text in Hermes format (`{"name": ...}` and an invented
    `<tool_response>`), so no tool ran. It also claimed a "moonwalk" it never
    performed for `do a backflip`.
  - The prompt-mode wording was tuned on Gemma and not re-tuned for Qwen, but
    native mode, which uses Qwen's own template, scored no better.
- Bash helper syntax, desktop CLI `--help`, and dependency consistency (`pip check`): passed.
- The suite includes an actual desktop CLI subprocess following and stopping on quit.
- Installed shell ROS is Humble, not the target Jazzy environment. Fake ROS
  tests do not establish deployed Jazzy compatibility or physical behavior.
- Ventuno ROS service/type validation: **pending**. The supplied Windows alias
  `ventuno` resolves to `arduino@192.168.1.141`. The host is reachable from WSL,
  but noninteractive SSH authentication was rejected. No board changes or
  physical commands were issued.
- PowerShell helper execution on Windows: **pending**.
- Physical behavior and watchdog acceptance: **pending**.
- User Phase 1 acceptance: **accepted**; the per-test observations above were not
  transcribed back into the Phase 1 table in `tests/e2e_smoke.md`.
