# Using the client

Without `--llm` or `--backend executorch`, the client takes typed commands:

```text
tools
status
action sit
action wave
turn left 90
walk forward
walk backward little
describe
describe is the door open?
follow
stop
mode idle
quit
```

Commands return JSON. Stop and status remain available while an action is
running. `quit`, EOF, and Ctrl-C attempt a stop before exiting. The client's
background task renews a follow lease every second; terminal input and other
commands do not block it. Connection failures are reported without automatic
reconnection or motion retries.

## Tool modes

`--tool-mode` chooses how the model asks for a tool. Chat works the same in both.

- `native` (default with `--llm`): llama-server's native tool calling. Tool
  definitions go in the request and come back as `tool_calls`.
- `prompt` (always used by `--backend executorch`): the tools are listed in the
  system prompt, and the model asks for one by replying with a single line,
  `{"tool": "perform_action", "arguments": {"action": "sit"}}`.
  Any other reply is ordinary text.

  The client checks that line strictly before anything reaches the robot:
  - the tool must exist;
  - the arguments must match the MCP schema;
  - the action must be one of the discovered actions.

  An invalid call gets one correction request. If the second attempt is also
  invalid, nothing is sent to the robot, and the reply says so. Whatever the model
  writes after its call (it tends to narrate an outcome it cannot know yet) is
  discarded: it is never shown or run, but it is kept in the log.

```bash
python -m client.client --llm http://127.0.0.1:8080/v1 --tool-mode prompt
```

The two modes should behave the same; the Phase 3 table in
[the acceptance checklist](../tests/e2e_smoke.md) compares them. Each prompt-mode
reply logs a `prompt_parse` entry with the model's raw text and how it was
judged. Use `--debug` to see the prompt itself.

## Logs

Every client run writes one JSON Lines file to `logs/`, named
`<date>T<time>-chat.jsonl` so plain sorting is chronological. It records the
session, the tool definitions sent to the model, each user line, each assembled
assistant message with its `tool_calls`, each tool call with both the raw
argument string the model emitted and the parsed arguments, every MCP result,
and the final reply. Lines are flushed as they are written, so a killed client
still leaves a usable file — which is what the lease-loss measurements in
[the physical acceptance checklist](../tests/e2e_smoke.md) need.

Add `--debug` to also record the full request body for every round and every
raw stream delta, and to echo each entry to the terminal as it is written:

```bash
python -m client.client --llm http://127.0.0.1:8080/v1 --debug
```

Logs are not committed. Set `BRIDGE_LOG_DIR` to write them elsewhere.
