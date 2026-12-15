"""Tool-calling loop: an LLM backend chooses MCP tools.

In native mode the backend returns `tool_calls`; in prompt mode the tools are described
in the system prompt and the model's single JSON call is parsed strictly here.
"""

import json

from client.session_log import NullLog
from client.tool_prompt import (RESULT_PREFIX, STOP, Call, Invalid, Text, correction,
                                parse_reply, system_prompt)

SYSTEM_PROMPT = (
    "You are the voice of a physical PuppyPi robot dog, and you are also an ordinary helpful "
    "assistant. Call a tool whenever the user asks the robot to do something or asks about its "
    "state. When no tool fits the request, simply answer the user and talk about whatever they "
    "raise; never tell them you can only perform robot actions. "
    "Each tool returns JSON with an \"ok\" field. If ok is false, say the command failed and give "
    "the reason from the result's \"message\" field, quoting that reason rather than guessing; "
    "never claim success and never substitute a different reason. "
    "After every tool result, say in one short sentence what happened. Use start_following to "
    "follow the user and stop to stop. Use turn to turn left or right by a number of degrees (a "
    "quarter turn is 90, turning around is 180) and walk to go forward or backward: step normal "
    "for a plain \"move forward\" or \"back up\", step little for \"a little closer\", \"a bit\" "
    "or \"scoot back\". Walking forward stops by itself when something is close in front; then "
    "say so, quoting the result's message. Use describe_scene for every question about what you "
    "can see or what is around you, including follow-up questions about something already "
    "described: what it shows, its color, size or position, or whether something is there. Pass "
    "the user's question as the question argument. Always call describe_scene again for such a "
    "question, because earlier descriptions leave out most details and the scene may have "
    "changed; never answer it from an earlier description, and never say you cannot tell without "
    "calling describe_scene first. Relay its answer faithfully, even when that takes more than "
    "one sentence, without adding details it does not contain; if it cannot tell, say so. When one request asks for several moves, call the tools one at a time in order "
    "and give your one-sentence summary only after the last result, or as soon as one fails. "
    "When the user asks what abilities you have, list every allowed perform_action action, say "
    "you can also follow, turn, walk, describe what you see, stop and report status, and mention "
    "that you can chat about anything else too. A question about what there is to do in some "
    "place, or on any other subject, is ordinary conversation and must be answered on its own "
    "terms, not with your list of abilities. Keep replies about the robot short."
)

HIDDEN_TOOLS = {"renew_control_lease"}  # client housekeeping, driven by the heartbeat
MAX_ROUNDS = 5


def llm_tools(mcp_tools, actions):
    """Convert MCP tool definitions to OpenAI tools, listing discovered actions as an enum."""
    tools = []
    for tool in mcp_tools:
        if tool.name in HIDDEN_TOOLS:
            continue
        parameters = json.loads(json.dumps(tool.input_schema))
        if tool.name == "perform_action" and actions:
            parameters["properties"]["action"]["enum"] = list(actions)
        tools.append({"type": "function", "function": {
            "name": tool.name, "description": tool.description or "", "parameters": parameters,
        }})
    return tools


class TextGate:
    """Prompt mode: show plain text as it streams, but never the JSON of a tool call."""

    def __init__(self, on_text):
        self.on_text = on_text
        self.held = ""
        self.showing = None

    def __call__(self, chunk):
        if self.showing is None:
            self.held += chunk
            if not (head := self.held.lstrip()):
                return
            self.showing = head[0] not in "{`"
            chunk, self.held = self.held, ""
        if self.showing:
            self.on_text(chunk)


class Agent:
    def __init__(self, bridge, tools, backend, log=None, tool_mode="native"):
        if tool_mode == "native" and not backend.supports_tools:
            raise ValueError(f"{type(backend).__name__} has no native tool calling; "
                             "use --tool-mode prompt")
        self.bridge = bridge
        self.tools = tools
        self.names = {tool["function"]["name"] for tool in tools}
        self.backend = backend
        self.tool_mode = tool_mode
        prompt = SYSTEM_PROMPT if tool_mode == "native" else system_prompt(SYSTEM_PROMPT, tools)
        self.messages = [{"role": "system", "content": prompt}]
        self.log = log or NullLog()
        self.log.log("tools", tools=tools, tool_mode=tool_mode)

    async def ask(self, text, report=None, on_text=None):
        """Stream one exchange; `on_text` receives reply text as the model produces it."""
        self.log.log("user", text=text)
        self.messages.append({"role": "user", "content": text})
        if self.tool_mode == "prompt":
            return await self._ask_prompt(report, on_text)
        for _ in range(MAX_ROUNDS):
            message = await self._complete(on_text)
            calls = message["tool_calls"]
            self.messages.append({key: value for key, value in message.items() if value})
            if not calls:
                self.log.log("reply", text=message["content"])
                return message["content"]
            for call in calls:
                payload = await self._execute(call["function"], report)
                self.messages.append({
                    "role": "tool", "tool_call_id": call.get("id", ""), "content": json.dumps(payload),
                })
        return self._round_cap()

    async def _ask_prompt(self, report, on_text):
        """One JSON call per reply; a malformed call gets a single correction, then gives up."""
        corrected = False
        for _ in range(MAX_ROUNDS):
            raw = (await self._complete(on_text and TextGate(on_text)))["content"]
            parsed = parse_reply(raw, self.tools)
            self.log.log("prompt_parse", raw=raw, result=type(parsed).__name__,
                         reason=getattr(parsed, "reason", None),
                         discarded=getattr(parsed, "discarded", None))
            if isinstance(parsed, Text):
                self.messages.append({"role": "assistant", "content": raw})
                self.log.log("reply", text=raw)
                return raw
            if isinstance(parsed, Invalid):
                if corrected:
                    reply = (f"I couldn't turn that into a valid robot command ({parsed.reason}), "
                             "so that command was not sent to the robot.")
                    self.messages.append({"role": "assistant", "content": reply})
                    self.log.log("reply", text=reply)
                    return reply
                corrected = True
                self.log.log("correction", reason=parsed.reason)
                self.messages += [{"role": "assistant", "content": raw},
                                  {"role": "user", "content": correction(parsed.reason)}]
                continue
            # Keep only the call itself, so later turns never see the model's invented outcome.
            arguments = json.dumps(parsed.arguments)
            self.messages.append({"role": "assistant", "content": json.dumps(
                {"tool": parsed.name, "arguments": parsed.arguments})})
            payload = await self._execute({"name": parsed.name, "arguments": arguments}, report)
            self.messages.append({"role": "user", "content": RESULT_PREFIX + json.dumps(payload)})
        return self._round_cap()

    async def _execute(self, function, report):
        arguments, payload = await self._run(function)
        # The raw string is what the model actually emitted, malformed JSON included.
        self.log.log("tool_call", name=function.get("name"), raw_arguments=function.get("arguments"),
                     arguments=arguments, result=payload)
        if report:
            report(function["name"], arguments, payload)
        return payload

    def _round_cap(self):
        self.log.log("round_cap", rounds=MAX_ROUNDS)
        return "Stopped after too many tool calls without a final answer."

    async def _complete(self, on_text):
        native = self.tool_mode == "native"
        message = await self.backend.complete(self.messages, tools=self.tools if native else None,
                                              stop=None if native else STOP, on_text=on_text)
        self.log.log("assistant", message=message)
        return message

    async def _run(self, function):
        """Return the parsed arguments, so callers can show the call, and the tool result."""
        name = function.get("name")
        if name not in self.names:
            return None, {"ok": False, "message": f"Unknown tool: {name}"}
        try:
            arguments = json.loads(function.get("arguments") or "{}")
        except json.JSONDecodeError as exc:
            return None, {"ok": False, "message": f"Invalid tool arguments: {exc}"}
        try:
            return arguments, await self.bridge.call(name, arguments)
        except Exception as exc:
            return arguments, {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

    async def close(self):
        await self.backend.close()
