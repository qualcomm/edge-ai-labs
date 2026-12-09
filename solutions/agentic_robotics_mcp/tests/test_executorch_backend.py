"""The ExecuTorch backend against a fake qnn_llm_host, so these run on any platform."""

import json
import os
import re
from collections import deque

import pytest

from client.agent import Agent, llm_tools
from client.backends.executorch_pipe import (DEFAULTS, BackendError, ExecuTorchPipeBackend,
                                              MarkerFilter, host_environment, load_profile)
from client.client import BridgeClient, build_parser, model_choice
from client.tool_prompt import RESULT_PREFIX, correction
from tests.test_agent import ACTION_SCHEMA, MCP, mcp_tool

LOG_TAIL = "FATAL: could not load qnn_executorch_backend.dll."
SIT = '{"tool": "perform_action", "arguments": {"action": "sit"}}'


def profile(**overrides):
    return {**DEFAULTS, "name": "test-model", "host_exe": "host.exe", "pte": "model.pte",
            "tokenizer": "tokenizer.json", "decoder_model_version": "gemma4",
            "context_len": 600, "ar_len": 64, "budget_margin": 32, "turn_reserve": 100,
            "pipe_name": "test", "start_timeout": 5, **overrides}


class FakeHost:
    """Plays qnn_llm_host: one KV cache per process, end marker as text, abort on overflow.

    A reply is the text to generate, {"error": ...} for a failed request, or "crash".
    """

    def __init__(self, *replies, ready_after=0, exit_code=None, stream=True, seq_len=536):
        self.replies = deque(replies)
        self.ready_after = ready_after  # connection attempts refused while the model loads
        self.exit_code_on_start = exit_code
        self.stream = stream
        self.seq_len = seq_len  # what HostProcess passes: context_len - ar_len
        self.requests, self.starts, self.stops = [], 0, 0
        self.running = self.shut_down = False
        self.pid = 4321

    def start(self):
        self.starts += 1
        self.running = self.exit_code_on_start is None
        self.attempts = self.position = 0

    def exit_code(self):
        return None if self.running else (self.exit_code_on_start or 0)

    def connect(self):
        self.attempts += 1
        if self.attempts <= self.ready_after:
            raise FileNotFoundError("pipe not created yet")
        return FakeConnection(self)

    def stop(self, timeout=5):
        self.stops += 1
        self.running = False

    def log_tail(self):
        return LOG_TAIL


class FakeConnection:
    def __init__(self, host):
        self.host = host
        self.lines = deque()

    def write_line(self, message):
        host = self.host
        if not host.running:
            raise BrokenPipeError("host is gone")
        if message.get("cmd") == "shutdown":
            host.shut_down, host.running = True, False
            self.lines.append({"ok": True})
            return
        host.requests.append(message)
        reply = host.replies.popleft()
        prompt_tokens = len((message.get("system_prompt", "") + " " + message["prompt"]).split()) + 10
        if reply == "crash" or host.position + prompt_tokens >= host.seq_len:
            host.running = False  # the real host aborts the whole process
            return
        if isinstance(reply, dict):
            self.lines.append({"ok": False, **reply})
            return
        text = reply + "<turn|>"
        if host.stream:
            self.lines.extend({"delta": piece} for piece in [*re.findall(r"\S+\s*", reply), "<turn|>"])
        generated = len(reply.split()) + 1
        host.position += prompt_tokens + generated
        self.lines.append({"ok": True, "done": True, "text": text, "metrics": {
            "prompt_tokens": prompt_tokens, "generated_tokens": generated,
            "prefill_token_per_sec": 400.0, "decode_token_per_sec": 14.0}})

    def read_line(self):
        if self.lines:
            return self.lines.popleft()
        raise EOFError("the host closed the pipe")

    def close(self):
        pass


class Log:
    def __init__(self):
        self.entries = []

    def log(self, kind, **fields):
        self.entries.append({"event": kind, **fields})

    def trace(self, kind, **fields):
        pass

    def events(self, kind):
        return [entry for entry in self.entries if entry["event"] == kind]


def backend_for(host, **overrides):
    log, notes = Log(), []
    backend = ExecuTorchPipeBackend(profile(**overrides), log=log, host=host,
                                    notify=notes.append, poll_interval=0)
    return backend, log, notes


def chat(*turns):
    """A prompt-mode history: system prompt, then alternating user and assistant messages."""
    messages = [{"role": "system", "content": "You are a robot dog."}]
    for index, content in enumerate(turns):
        messages.append({"role": "user" if index % 2 == 0 else "assistant", "content": content})
    return messages


async def test_first_call_sends_the_system_prompt_then_only_new_user_messages():
    host = FakeHost("Hello.", "Rome.")
    backend, _, _ = backend_for(host)
    await backend.start()
    assert (await backend.complete(chat("hi")))["content"] == "Hello."
    await backend.complete(chat("hi", "Hello.", "capital of Italy?"))
    first, second = host.requests
    assert first == {"prompt": "hi", "system_prompt": "You are a robot dog.",
                     "stream": True, "include_metrics": True}
    # The host already holds the system prompt and its own reply.
    assert second == {"prompt": "capital of Italy?", "stream": True, "include_metrics": True}


async def test_streamed_text_reaches_the_caller_without_the_end_marker():
    backend, log, _ = backend_for(FakeHost("The capital is Paris."))
    await backend.start()
    streamed = []
    message = await backend.complete(chat("capital?"), on_text=streamed.append)
    assert message == {"role": "assistant", "content": "The capital is Paris.", "tool_calls": []}
    assert "".join(streamed) == "The capital is Paris." and "<turn|>" not in "".join(streamed)
    metrics, = log.events("backend_metrics")
    assert metrics["decode_tokens_per_second"] == 14.0 and metrics["position"] > 0


def test_end_marker_is_dropped_even_when_split_across_deltas():
    markers = MarkerFilter(["<turn|>"])
    assert [markers(chunk) for chunk in ["Hi", "<tu", "rn|>"]] == ["Hi", "", ""]
    assert markers.flush() == ""
    # A lone "<" that never becomes a marker is still shown.
    assert [markers("a <"), markers("b")] == ["a ", "<b"]


async def test_a_host_without_streaming_still_shows_the_reply():
    backend, _, _ = backend_for(FakeHost("Sitting.", stream=False))
    await backend.start()
    streamed = []
    await backend.complete(chat("sit"), on_text=streamed.append)
    assert streamed == ["Sitting."]


async def test_a_failed_request_raises_the_host_error():
    backend, _, _ = backend_for(FakeHost({"error": "generate failed with error 1"}))
    await backend.start()
    with pytest.raises(BackendError, match="generate failed with error 1"):
        await backend.complete(chat("hi"))


async def test_a_new_turn_restarts_the_host_before_the_context_overflows():
    host = FakeHost(*["word " * 60] * 20)
    backend, log, notes = backend_for(host)
    await backend.start()
    turns = []
    for index in range(8):
        turns.append(f"turn {index}")
        await backend.complete(chat(*turns))
        turns.append("word " * 60)
    # The fake aborts on overflow exactly as the host does, so getting here means no crash.
    assert host.starts > 1 and log.events("context_reset")[0]["reason"] == "context_budget"
    restarted = next(request for request in host.requests[1:] if "system_prompt" in request)
    assert restarted["prompt"].startswith("turn ") and "word" not in restarted["prompt"]
    assert any("starts fresh" in note for note in notes)


async def test_a_restart_mid_turn_never_resends_the_users_request():
    result = RESULT_PREFIX + json.dumps({"ok": True, "message": "sit done"})
    host = FakeHost(SIT, "Sitting.")
    backend, log, _ = backend_for(host)
    await backend.start()
    await backend.complete(chat("please sit"))
    backend.position = backend.limit - 5  # the call filled the context
    await backend.complete(chat("please sit", SIT, result))
    assert host.starts == 2 and log.events("context_reset")[0]["turn_start"] is False
    # Only the result: replaying "please sit" could make the robot sit twice.
    assert host.requests[-1]["prompt"] == result and "system_prompt" in host.requests[-1]


async def test_a_correction_is_not_treated_as_a_new_turn():
    host = FakeHost('{"tool": "dance"}', SIT)
    backend, log, _ = backend_for(host, turn_reserve=10_000)
    await backend.start()
    await backend.complete(chat("dance"))
    # A huge turn reserve would force a restart at a turn start, but not mid-turn.
    await backend.complete(chat("dance", '{"tool": "dance"}', correction('unknown tool "dance"')))
    assert host.starts == 1 and not log.events("context_reset")


async def test_a_crashed_host_is_reported_then_restarted_fresh():
    host = FakeHost("crash", "Hello again.")
    backend, log, _ = backend_for(host)
    await backend.start()
    with pytest.raises(BackendError, match="stopped mid-reply") as raised:
        await backend.complete(chat("hi"))
    assert LOG_TAIL in str(raised.value)
    # The failed request gets no assistant reply, and must never be replayed.
    message = await backend.complete(chat("hi") + [{"role": "user", "content": "are you there?"}])
    assert message["content"] == "Hello again." and host.starts == 2
    assert host.requests[-1]["prompt"] == "are you there?" and "system_prompt" in host.requests[-1]
    assert log.events("context_reset")[0]["reason"] == "host_exit"


async def test_waits_for_the_pipe_while_the_model_loads():
    host = FakeHost("Hi.", ready_after=3)
    backend, log, notes = backend_for(host)
    await backend.start()
    assert host.attempts == 4 and log.events("backend_start")[0]["pid"] == 4321
    assert notes[0].startswith("Starting test-model") and notes[-1].startswith("Ready in")


async def test_start_timeout_names_the_environment_to_check():
    host = FakeHost(ready_after=10**9)
    backend, _, _ = backend_for(host, start_timeout=0)
    with pytest.raises(BackendError) as raised:
        await backend.start()
    message = str(raised.value)
    assert "did not open" in message and "QNN_SDK_ROOT" in message and "ADSP_LIBRARY_PATH" in message
    assert host.stops == 1


async def test_a_host_that_exits_at_startup_shows_its_output():
    backend, _, _ = backend_for(FakeHost(exit_code=1))
    with pytest.raises(BackendError, match="exited with code 1") as raised:
        await backend.start()
    assert LOG_TAIL in str(raised.value)


async def test_requests_never_carry_seq_len_and_close_shuts_the_host_down():
    host = FakeHost("Hi.", "Bye.")
    backend, _, _ = backend_for(host)
    await backend.start()
    await backend.complete(chat("hi"))
    await backend.complete(chat("hi", "Hi.", "bye"))
    await backend.close()
    # seq_len is a whole-process ceiling; one sent per request would override the host's.
    assert all("seq_len" not in request for request in host.requests)
    assert host.shut_down and host.stops == 1


async def test_agent_tool_call_reaches_the_robot_through_the_pipe():
    mcp = MCP()
    host = FakeHost(SIT, "Sitting.", seq_len=3872)
    backend, _, _ = backend_for(host, context_len=4000, ar_len=128, budget_margin=256)
    await backend.start()
    agent = Agent(BridgeClient(mcp), llm_tools([mcp_tool("perform_action", ACTION_SCHEMA)], ["sit"]),
                  backend, tool_mode="prompt")
    assert await agent.ask("sit") == "Sitting."
    assert mcp.calls == [("perform_action", {"action": "sit"})]
    assert host.requests[1]["prompt"].startswith(RESULT_PREFIX)


def test_native_tool_mode_is_refused_for_executorch():
    with pytest.raises(ValueError, match="--tool-mode prompt"):
        Agent(BridgeClient(MCP()), [], ExecuTorchPipeBackend(profile(), host=FakeHost()))


def test_profile_env_expands_variables_and_prepends_path():
    spec = {"QNN_SDK_ROOT": "C:/QAIRT", "ADSP_LIBRARY_PATH": "${QNN_SDK_ROOT}/lib/hexagon-v73/unsigned",
            "PATH+": ["C:/backend", "${QNN_SDK_ROOT}/lib/aarch64-windows-msvc"]}
    env = host_environment(spec, base={"Path": "C:/Windows", "HOME": "x"})
    assert env["ADSP_LIBRARY_PATH"] == "C:/QAIRT/lib/hexagon-v73/unsigned"
    # The existing variable keeps its spelling; Windows names are case-insensitive.
    assert env["Path"] == os.pathsep.join(
        ["C:/backend", "C:/QAIRT/lib/aarch64-windows-msvc", "C:/Windows"]
    )
    assert "PATH" not in env
    with pytest.raises(BackendError, match="UNSET_ROOT"):
        host_environment({"X": "${UNSET_ROOT}/bin"}, base={})


def test_load_profile_resolves_paths_and_reports_what_is_missing(tmp_path):
    for name in ("host.exe", "model.pte", "tokenizer.json"):
        (tmp_path / name).write_text("")
    fields = {key: value for key, value in profile().items() if key not in DEFAULTS}
    path = tmp_path / "model.json"
    path.write_text(json.dumps(fields))
    loaded = load_profile(path)
    assert loaded["pte"] == str(tmp_path / "model.pte") and loaded["turn_reserve"] == 1024
    path.write_text(json.dumps({**fields, "pte": "missing.pte"}))
    with pytest.raises(BackendError, match="pte not found"):
        load_profile(path)
    path.write_text(json.dumps({key: value for key, value in fields.items() if key != "context_len"}))
    with pytest.raises(BackendError, match="missing context_len"):
        load_profile(path)
    with pytest.raises(BackendError, match="not found"):
        load_profile(tmp_path / "nope.json")


def choose(*argv):
    parser = build_parser()
    return model_choice(parser, parser.parse_args(argv))


def test_cli_picks_the_backend_and_its_tool_mode(tmp_path):
    for name in ("host.exe", "model.pte", "tokenizer.json"):
        (tmp_path / name).write_text("")
    path = tmp_path / "model.json"
    path.write_text(json.dumps({key: value for key, value in profile().items() if key not in DEFAULTS}))
    model, tool_mode = choose("--backend", "executorch", "--model-profile", str(path))
    assert model["backend"] == "executorch" and model["profile"]["name"] == "test-model"
    assert tool_mode == "prompt"
    assert choose("--llm", "http://x/v1") == ({"backend": "llamacpp", "url": "http://x/v1"}, "native")
    assert choose("--llm", "http://x/v1", "--tool-mode", "prompt")[1] == "prompt"
    assert choose() == (None, "native")


@pytest.mark.parametrize("argv,message", [
    (["--backend", "executorch"], "needs --model-profile"),
    (["--backend", "executorch", "--model-profile", "p.json", "--tool-mode", "native"],
     "no native tool calling"),
    (["--backend", "executorch", "--model-profile", "p.json", "--llm", "http://x/v1"], "--llm"),
    (["--model-profile", "p.json"], "needs --backend executorch"),
    (["--backend", "executorch", "--model-profile", "does-not-exist.json"], "not found"),
])
def test_cli_rejects_inconsistent_backend_flags(argv, message, capsys):
    with pytest.raises(SystemExit) as raised:
        choose(*argv)
    assert raised.value.code == 2 and message in capsys.readouterr().err
