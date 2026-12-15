"""Interactive desktop MCP client with an independent control heartbeat."""

import argparse
import asyncio
import contextlib
import json
import os
import shlex
import sys
import threading

from mcp import Client

try:  # Line editing and history for input(); absent on Windows.
    import readline  # noqa: F401
except ImportError:
    pass

from client.session_log import NullLog, SessionLog

BOLD, DIM, RED = "1", "2", "31"
COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def paint(code, text):
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def print_json(value):
    print(json.dumps(value, indent=2), flush=True)


def format_tool_call(name, arguments, payload):
    """One readable line per tool call: what was asked of the robot and how it went."""
    shown = ", ".join(f"{key}={json.dumps(value)}" for key, value in (arguments or {}).items())
    message = payload.get("message")
    if payload.get("ok"):
        return paint(DIM, f"  \u00b7 {name}({shown}) \u2192 ok" + (f" ({message})" if message else ""))
    return paint(RED, f"  \u00b7 {name}({shown}) \u2192 failed: {message or 'no reason given'}")


class TurnPrinter:
    """Print the reply as it streams, keeping tool lines off the text being written."""

    def __init__(self):
        self.open_line = False
        self.wrote_text = False

    def text(self, chunk):
        if not self.open_line:
            print(f"{paint(BOLD, 'robot:')} ", end="", flush=True)
            self.open_line = True
        self.wrote_text = True
        print(chunk, end="", flush=True)

    def tool(self, line):
        self.finish()
        print(line, flush=True)

    def finish(self):
        if self.open_line:
            print(flush=True)
            self.open_line = False


class SessionLost(Exception):
    """The MCP session was established and then dropped."""


class ConsoleEcho:
    """Debug entries must not land in the middle of a reply that is still streaming."""

    def __init__(self):
        self.printer = None

    def __call__(self, entry):
        if self.printer:
            self.printer.finish()
        print(paint(DIM, entry), flush=True)


def describe_error(exc):
    """Show the actual transport errors inside an asyncio/AnyIO task group."""
    children = getattr(exc, "exceptions", ())
    if children:
        return "; ".join(dict.fromkeys(describe_error(child) for child in children))
    message = str(exc)
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


class BridgeClient:
    def __init__(self, client, report=print_json, log=None):
        self.client = client
        self.report = report
        self.log = log or NullLog()
        self.lease_id = None
        self.heartbeat_task = None
        self.stop_generation = 0

    def start(self):
        self.heartbeat_task = asyncio.create_task(self._heartbeat())

    async def call(self, name, arguments=None):
        if name == "stop" or (name == "set_mode" and (arguments or {}).get("mode") == "idle"):
            self.stop_generation += 1
            self.lease_id = None
        generation = self.stop_generation
        reply = await self.client.call_tool(name, arguments or {}, read_timeout_seconds=50)
        payload = reply.structured_content
        if not isinstance(payload, dict):
            payload = {"ok": not reply.is_error, "message": " ".join(
                item.text for item in reply.content if hasattr(item, "text")
            )}
        if payload.get("ok") and payload.get("lease_id") and generation == self.stop_generation:
            self.lease_id = payload["lease_id"]
        # What actually crossed the wire, for both the typed and the chat front ends.
        self.log.log("mcp_call", name=name, arguments=arguments or {}, result=payload)
        return payload

    async def _heartbeat(self):
        while True:
            await asyncio.sleep(1.0)
            lease_id = self.lease_id
            if lease_id is None:
                continue
            try:
                reply = await self.client.call_tool(
                    "renew_control_lease", {"lease_id": lease_id}, read_timeout_seconds=2.0
                )
                if reply.is_error:
                    raise RuntimeError("Control lease was rejected; following will not resume automatically")
            except Exception as exc:
                if lease_id == self.lease_id:
                    self.lease_id = None
                self.log.log("heartbeat_failed", lease_id=lease_id, error=describe_error(exc))
                self.report({"ok": False, "message": f"Heartbeat failed: {describe_error(exc)}"})

    async def close(self):
        self.lease_id = None
        if self.heartbeat_task:
            self.heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.heartbeat_task
        try:
            reply = await self.client.call_tool("stop", {}, read_timeout_seconds=7)
            if reply.is_error:
                self.report(reply.structured_content or {"ok": False, "message": "Exit stop failed"})
        except Exception as exc:
            self.report({"ok": False, "message": f"Could not confirm exit stop: {describe_error(exc)}"})


HELP = ("Commands: tools, status, follow, stop, action NAME, mode MODE, "
        "turn left|right DEGREES, walk forward|backward [little], describe [QUESTION], help, quit")


def parse_command(line):
    # Before shlex: a question is plain text and may hold an apostrophe ("what's that?").
    command, _, question = line.strip().partition(" ")
    if command == "describe":
        question = question.strip()
        return "describe_scene", ({"question": question} if question else {})
    words = shlex.split(line)
    if len(words) == 1 and words[0] in {"status", "follow", "stop"}:
        return {"status": "get_robot_status", "follow": "start_following", "stop": "stop"}[words[0]], {}
    if len(words) == 2 and words[0] in {"action", "mode"}:
        return ("perform_action", {"action": words[1]}) if words[0] == "action" else ("set_mode", {"mode": words[1]})
    if len(words) in {2, 3} and words[0] == "walk":
        step = words[2] if len(words) == 3 else "normal"
        return "walk", {"direction": words[1], "step": step}
    if len(words) == 3 and words[0] == "turn":
        try:
            degrees = float(words[2])
        except ValueError:
            raise ValueError(HELP) from None
        return "turn", {"direction": words[1], "degrees": degrees}
    raise ValueError(HELP)


def input_queue(loop, prompt="robot> ", ready=None):
    queue = asyncio.Queue()

    def read():
        while True:
            if ready is not None:
                # Hold the prompt until the previous turn has finished printing.
                ready.wait()
                ready.clear()
            try:
                line = input(prompt)
            except EOFError:
                line = "quit"
            if loop.is_closed():
                return
            loop.call_soon_threadsafe(queue.put_nowait, line)
            if line.strip() in {"quit", "exit"}:
                return

    # A blocked terminal read must not hold up Ctrl-C cleanup.
    threading.Thread(target=read, name="terminal-input", daemon=True).start()
    return queue


async def run(url, model=None, debug=False, tool_mode="native"):
    """`model` picks the chat backend ({"backend": "llamacpp", "url"} or {"backend":
    "executorch", "profile", "profile_path"}); without one the client is the command REPL.
    Returns False when the model could not be started."""
    echo = ConsoleEcho()
    log = SessionLog(debug=debug, echo=echo)
    print(paint(DIM, f"Logging to {log.path}"))
    model = model or {}
    log.log("session", mcp_url=url, llm_url=model.get("url"), backend=model.get("backend"),
            model_profile=model.get("profile_path"), debug=debug, tool_mode=tool_mode)
    state = {"connected": False}
    try:
        return await _session(url, model, debug, log, echo, state, tool_mode)
    except Exception as exc:
        log.log("session_failed", error=describe_error(exc), connected=state["connected"])
        if state["connected"]:
            raise SessionLost(describe_error(exc)) from exc
        raise
    finally:
        log.close()


async def _session(url, model, debug, log, echo, state, tool_mode="native"):
    async with Client(url, read_timeout_seconds=50) as mcp:
        state["connected"] = True
        log.log("connected", mcp_url=url)
        bridge = BridgeClient(mcp, log=log)
        bridge.start()
        if model:
            try:
                return await chat(mcp, bridge, model, log, echo, tool_mode)
            finally:
                await bridge.close()
        pending = set()
        print(HELP)
        queue = input_queue(asyncio.get_running_loop())

        async def execute(line):
            try:
                if line == "tools":
                    tools = await mcp.list_tools()
                    print_json([tool.model_dump(by_alias=True, exclude_none=True) for tool in tools.tools])
                else:
                    name, arguments = parse_command(line)
                    print_json(await bridge.call(name, arguments))
            except Exception as exc:
                print_json({"ok": False, "message": describe_error(exc)})

        try:
            while True:
                line = (await queue.get()).strip()
                if line in {"quit", "exit"}:
                    break
                if line in {"help", ""}:
                    print(HELP)
                    continue
                task = asyncio.create_task(execute(line))
                pending.add(task)
                task.add_done_callback(pending.discard)
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            await bridge.close()


def make_backend(model, log):
    if model["backend"] == "executorch":
        from client.backends.executorch_pipe import ExecuTorchPipeBackend

        # The host's own output sits next to the session log it belongs to.
        host_log = log.path and log.path.with_name(log.path.name.replace("-chat.jsonl", "-host.log"))
        return ExecuTorchPipeBackend(model["profile"], log=log, host_log=host_log,
                                     notify=lambda text: print(paint(DIM, text), flush=True))
    from client.backends.openai_http import OpenAIHttpBackend

    return OpenAIHttpBackend(model["url"], log=log)


async def chat(mcp, bridge, model, log=None, echo=None, tool_mode="native"):
    """Send each line to the model; tool calls run one turn at a time through the bridge.

    Returns False when the model could not be started."""
    from client.agent import Agent, llm_tools

    log = log or NullLog()
    backend = make_backend(model, log)
    try:
        await backend.start()
    except Exception as exc:
        await backend.close()
        log.log("backend_failed", error=describe_error(exc))
        print(paint(RED, f"Could not start {backend.label}: {describe_error(exc)}"), flush=True)
        return False
    status = await bridge.call("get_robot_status")
    tools = llm_tools((await mcp.list_tools()).tools, status.get("available_actions"))
    agent = Agent(bridge, tools, backend, log=log, tool_mode=tool_mode)
    print(paint(BOLD, "Talk to the robot in plain language."))
    print(paint(DIM, "It can move, follow you, stop and report its status, and it will chat "
                     "about anything else. Type quit to exit."))
    ready = threading.Event()
    ready.set()
    queue = input_queue(asyncio.get_running_loop(), prompt="\nyou> ", ready=ready)
    try:
        while (line := (await queue.get()).strip()) not in {"quit", "exit"}:
            if not line:
                ready.set()
                continue
            printer = TurnPrinter()
            if echo:
                echo.printer = printer
            try:
                reply = await agent.ask(
                    line, on_text=printer.text,
                    report=lambda name, arguments, payload: printer.tool(
                        format_tool_call(name, arguments, payload)))
                printer.finish()
                # Anything the model did not stream, such as the round-cap notice.
                if not printer.wrote_text and reply:
                    print(f"{paint(BOLD, 'robot:')} {reply}", flush=True)
            except Exception as exc:
                printer.finish()
                print(paint(RED, f"LLM request failed ({backend.label}): "
                                 f"{describe_error(exc)}. {backend.hint}"), flush=True)
            ready.set()
    finally:
        await agent.close()
    return True


def model_choice(parser, args):
    """The chat backend the flags select (None for the command REPL), and the tool mode."""
    if args.backend == "executorch":
        from client.backends.executorch_pipe import BackendError, load_profile

        if not args.model_profile:
            parser.error("--backend executorch needs --model-profile PATH")
        if args.llm:
            parser.error("--llm is a llama.cpp server URL; --backend executorch uses --model-profile")
        if args.tool_mode == "native":
            parser.error("the ExecuTorch backend has no native tool calling; it always uses "
                         "--tool-mode prompt")
        try:
            profile = load_profile(args.model_profile)
        except BackendError as exc:
            parser.error(str(exc))
        return ({"backend": "executorch", "profile": profile, "profile_path": args.model_profile},
                "prompt")
    if args.model_profile:
        parser.error("--model-profile needs --backend executorch")
    model = {"backend": "llamacpp", "url": args.llm} if args.llm else None
    return model, args.tool_mode or "native"


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000/mcp")
    parser.add_argument("--backend", choices=["llamacpp", "executorch"], default="llamacpp",
                        help="llamacpp: an OpenAI-compatible server at --llm (llama-server or any "
                             "other); executorch: a compiled .pte on the NPU, from --model-profile")
    parser.add_argument("--llm", metavar="URL",
                        help="chat through an OpenAI-compatible server, e.g. http://127.0.0.1:8080/v1")
    parser.add_argument("--model-profile", metavar="PATH",
                        help="ExecuTorch model profile, e.g. deploy/models/gemma4-e2b-x-elite.json")
    parser.add_argument("--debug", action="store_true",
                        help="log request bodies and stream deltas, and echo each log entry")
    parser.add_argument("--tool-mode", choices=["native", "prompt"],
                        help="native (llamacpp default): the server's tool_calls; prompt "
                             "(executorch, always): tools described in the prompt and the "
                             "model's JSON call parsed by the client")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    model, tool_mode = model_choice(parser, args)
    try:
        if asyncio.run(run(args.url, model, args.debug, tool_mode)) is False:
            raise SystemExit(1)
    except KeyboardInterrupt:
        pass
    except SessionLost as exc:
        print(f"Lost the MCP connection mid-session: {exc}", file=sys.stderr)
        print(
            "The board closed the connection rather than refusing it, so the server was "
            "reachable. Check the board terminal for an error, then restart the client.",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc
    except Exception as exc:
        print(f"MCP connection failed ({args.url}): {describe_error(exc)}", file=sys.stderr)
        print(
            "Check that deploy/scripts/board_up.sh is running on Ventuno and the SSH tunnel "
            "forwards to its listening port (default 8000).",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
