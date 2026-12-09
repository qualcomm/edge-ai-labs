"""A compiled .pte on the Snapdragon NPU, through ExecuTorch's qnn_llm_host.exe.

The host loads the model once and serves newline-delimited JSON over a Windows named pipe.
It applies the chat template itself and keeps one KV cache for the life of the process, so
this backend sends only the messages the cache has not seen, and restarts the host for a
fresh conversation. A prompt that overflows the compiled context aborts the host process
outright, so the budget is tracked here and the host is restarted before that can happen.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from client.session_log import NullLog
from client.tool_prompt import CORRECTION_PREFIX, RESULT_PREFIX

REQUIRED = ("name", "host_exe", "pte", "tokenizer", "decoder_model_version",
            "context_len", "ar_len", "pipe_name")
DEFAULTS = {"budget_margin": 256, "turn_reserve": 1024, "start_timeout": 120,
            "end_markers": ["<turn|>"], "temperature": None, "env": {}}
ENV_HINT = ("Check the profile's env: QNN_SDK_ROOT, Path (the qnn_executorch_backend.dll and "
            "QNN lib\\aarch64-windows-msvc directories) and ADSP_LIBRARY_PATH.")
TEMPLATE_TOKENS = 32  # the host's turn markers around each prompt


class BackendError(Exception):
    """The host could not start, failed a request, or stopped."""


def load_profile(path):
    """Read a model profile; relative model paths are taken from the profile's folder."""
    path = Path(path)
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BackendError(f"Model profile not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise BackendError(f"Model profile {path} is not valid JSON: {exc}") from None
    if missing := [key for key in REQUIRED if key not in profile]:
        raise BackendError(f"Model profile {path} is missing {', '.join(missing)}")
    profile = {**DEFAULTS, **profile}
    for key in ("host_exe", "pte", "tokenizer"):
        profile[key] = str(path.parent / profile[key])
        if not Path(profile[key]).is_file():
            raise BackendError(f"Model profile {path}: {key} not found: {profile[key]}")
    return profile


def host_environment(spec, base=None):
    """Apply a profile's env: values set in order with ${VAR} expanded, then "PATH+" prepended.

    Windows variable names are case-insensitive, so lookups ignore case.
    """
    env = dict(os.environ if base is None else base)

    def key_for(name):
        return next((key for key in env if key.upper() == name.upper()), name)

    def expand(value):
        def lookup(match):
            key = key_for(match.group(1))
            if key not in env:
                raise BackendError(f"Model profile env: ${{{match.group(1)}}} is not set")
            return env[key]
        return re.sub(r"\$\{(\w+)\}", lookup, value)

    for name, value in spec.items():
        if name != "PATH+":
            env[key_for(name)] = expand(value)
    if prepend := spec.get("PATH+"):
        path_key = key_for("PATH")
        env[path_key] = os.pathsep.join([*map(expand, prepend), env.get(path_key, "")])
    return env


class PipeConnection:
    """Newline-delimited JSON over a Windows named pipe. Blocking: call it from a thread."""

    def __init__(self, handle):
        self.handle = handle
        self.buffer = b""

    @classmethod
    def open(cls, name):
        return cls(open(rf"\\.\pipe\{name}", "r+b", buffering=0))

    def write_line(self, message):
        data = (json.dumps(message) + "\n").encode()
        while data:
            data = data[self.handle.write(data):]

    def read_line(self):
        while b"\n" not in self.buffer:
            chunk = self.handle.read(65536)
            if not chunk:
                raise EOFError("the host closed the pipe")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)

    def close(self):
        self.handle.close()


class HostProcess:
    """One qnn_llm_host.exe for a profile; its output goes to the host log."""

    def __init__(self, profile, log_path=None):
        self.profile = profile
        self.log_path = log_path
        self.process = None

    def start(self):
        profile = self.profile
        command = [profile["host_exe"], "--model_path", profile["pte"],
                   "--tokenizer_path", profile["tokenizer"],
                   "--decoder_model_version", profile["decoder_model_version"],
                   "--pipe_name", profile["pipe_name"],
                   # The whole-process ceiling; requests never send their own seq_len.
                   "--seq_len", str(profile["context_len"] - profile["ar_len"])]
        if profile["temperature"] is not None:
            command += ["--temperature", str(profile["temperature"])]
        output = open(self.log_path, "ab") if self.log_path else subprocess.DEVNULL
        try:
            self.process = subprocess.Popen(
                command, env=host_environment(profile["env"]), stdout=output,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            if output is not subprocess.DEVNULL:
                output.close()

    @property
    def pid(self):
        return self.process and self.process.pid

    def exit_code(self):
        """None while the host is running."""
        return self.process.poll() if self.process else None

    def connect(self):
        return PipeConnection.open(self.profile["pipe_name"])

    def stop(self, timeout=5):
        if self.process and self.process.poll() is None:
            try:
                self.process.wait(timeout)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def log_tail(self, lines=8):
        if not self.log_path or not Path(self.log_path).exists():
            return ""
        text = Path(self.log_path).read_text(encoding="utf-8", errors="replace")
        return "\n".join(text.splitlines()[-lines:])


class MarkerFilter:
    """Drop the end-of-turn marker the host passes through as text, even split across deltas."""

    def __init__(self, markers):
        self.markers = [marker for marker in markers if marker]
        self.held = ""

    def __call__(self, chunk):
        text = self.held + chunk
        for marker in self.markers:
            text = text.replace(marker, "")
        # Hold back a tail that could still grow into a marker.
        keep = max((size for marker in self.markers for size in range(1, len(marker))
                    if text.endswith(marker[:size])), default=0)
        self.held = text[len(text) - keep:] if keep else ""
        return text[:len(text) - keep]

    def flush(self):
        text, self.held = self.held, ""
        return text


def estimate_tokens(text):
    # Deliberately high (about four characters per token in practice): overflow is a crash.
    return len(text.encode()) // 2 + TEMPLATE_TOKENS


class ExecuTorchPipeBackend:
    supports_tools = False

    def __init__(self, profile, *, log=None, host=None, host_log=None, notify=None,
                 poll_interval=0.2):
        self.profile = profile
        self.log = log or NullLog()
        self.host = host or HostProcess(profile, host_log)
        self.notify = notify or (lambda text: None)
        self.poll_interval = poll_interval
        self.label = f"{profile['name']} (qnn_llm_host)"
        self.hint = (f"See the host log: {host_log}" if host_log else
                     "Run the host by hand to see its output.")
        self.limit = profile["context_len"] - profile["ar_len"] - profile["budget_margin"]
        self.connection = None
        self.sent = 0  # messages already in the host's KV cache
        self.position = 0  # tokens in that cache

    async def start(self):
        self.notify(f"Starting {self.profile['name']} on the NPU...")
        started = time.monotonic()
        await asyncio.to_thread(self.host.start)
        deadline = started + self.profile["start_timeout"]
        while True:
            if (code := self.host.exit_code()) is not None:
                raise BackendError(self._failure(
                    f"qnn_llm_host exited with code {code} before opening its pipe. {ENV_HINT}"))
            try:
                self.connection = await asyncio.to_thread(self.host.connect)
                break
            except OSError:
                pass  # the pipe does not exist until the model has loaded
            if time.monotonic() >= deadline:
                await asyncio.to_thread(self.host.stop, 0)
                raise BackendError(self._failure(
                    f"qnn_llm_host did not open \\\\.\\pipe\\{self.profile['pipe_name']} within "
                    f"{self.profile['start_timeout']} s. {ENV_HINT}"))
            await asyncio.sleep(self.poll_interval)
        self.sent = self.position = 0
        seconds = round(time.monotonic() - started, 2)
        self.log.log("backend_start", backend="executorch", profile=self.profile["name"],
                     pid=self.host.pid, seconds=seconds)
        self.notify(f"Ready in {seconds:.1f} s.")

    async def complete(self, messages, *, tools=None, stop=None, on_text=None):
        """`tools` and `stop` are ignored: prompt mode only, and the host has no stop strings."""
        # Decided before any restart: a fresh host gets only these, never the user's earlier
        # requests, so no action can run twice.
        new = self._unsent(messages)
        prompt = "\n\n".join(message["content"] for message in new)
        turn_start = not new[0]["content"].startswith((RESULT_PREFIX, CORRECTION_PREFIX))
        # A whole turn may still add tool calls and results, so a new turn needs room for them.
        reserve = self.profile["turn_reserve"] if turn_start else 0
        if self.connection is None:
            await self._restart("host_exit", turn_start=turn_start)
        elif self.sent and self.position + estimate_tokens(prompt) + reserve > self.limit:
            await self._restart("context_budget", turn_start=turn_start)
        request = {"prompt": prompt, "stream": True, "include_metrics": True}
        if not self.sent:
            request["system_prompt"] = messages[0]["content"]
            if estimate_tokens(request["system_prompt"] + prompt) > self.limit:
                raise BackendError("The system prompt and this message do not fit the "
                                   f"{self.profile['context_len']}-token context.")
        try:
            text, metrics = await self._exchange(request, on_text)
        finally:
            # Even a failed request counts as sent: replaying it later could repeat an action.
            self.sent = len(messages)
        self.position += metrics.get("prompt_tokens", 0) + metrics.get("generated_tokens", 0)
        self.log.log("backend_metrics", prompt_tokens=metrics.get("prompt_tokens"),
                     generated_tokens=metrics.get("generated_tokens"),
                     prefill_tokens_per_second=metrics.get("prefill_token_per_sec"),
                     decode_tokens_per_second=metrics.get("decode_token_per_sec"),
                     position=self.position)
        return {"role": "assistant", "content": text, "tool_calls": []}

    def _unsent(self, messages):
        """User messages the cache has not seen; assistant replies are already in it."""
        start = self.sent or 1  # messages[0] is the system prompt, sent separately
        new = [message for message in messages[start:] if message["role"] != "assistant"]
        if not new:
            raise BackendError("Nothing new to send to the model")
        return new

    async def _exchange(self, request, on_text):
        markers = MarkerFilter(self.profile["end_markers"])
        streamed = False
        try:
            await asyncio.to_thread(self.connection.write_line, request)
            while "ok" not in (line := await asyncio.to_thread(self.connection.read_line)):
                if (shown := markers(line.get("delta", ""))) and on_text:
                    on_text(shown)
                    streamed = True
        except (OSError, EOFError, ValueError) as exc:
            await self._lost()
            raise BackendError(self._failure(f"qnn_llm_host stopped mid-reply ({exc}).")) from exc
        if not line["ok"]:
            raise BackendError(f"qnn_llm_host: {line.get('error', 'request failed')}")
        if (rest := markers.flush()) and on_text:
            on_text(rest)
            streamed = True
        text = line.get("text", "")
        for marker in self.profile["end_markers"]:
            text = text.replace(marker, "")
        if on_text and not streamed and text:
            on_text(text)  # a host built without streaming sends only the final line
        return text, line.get("metrics") or {}

    async def _restart(self, reason, turn_start=True):
        self.log.log("context_reset", reason=reason, position=self.position,
                     turn_start=turn_start)
        if reason == "context_budget":
            self.notify("The conversation filled the model's context, so it starts fresh "
                        "from here.")
        else:
            self.notify("Restarting the model host after it stopped.")
        await self._stop()
        await self.start()

    async def _lost(self):
        """The pipe broke: make sure the process is gone, so the next call starts fresh."""
        if self.connection:
            self.connection.close()
            self.connection = None
        await asyncio.to_thread(self.host.stop, 0)

    async def _stop(self):
        if self.connection:
            try:
                await asyncio.to_thread(self.connection.write_line, {"cmd": "shutdown"})
                await asyncio.wait_for(asyncio.to_thread(self.connection.read_line), 5)
            except (OSError, EOFError, ValueError, asyncio.TimeoutError):
                pass  # stop() below kills a host that did not exit on its own
            self.connection.close()
            self.connection = None
        await asyncio.to_thread(self.host.stop)

    def _failure(self, message):
        tail = self.host.log_tail()
        return f"{message}\nLast host output:\n{tail}" if tail else message

    async def close(self):
        await self._stop()
