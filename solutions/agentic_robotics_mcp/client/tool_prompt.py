"""Prompt-based tool calling: tools described as text, one JSON call strictly parsed."""

import json
import re
from dataclasses import dataclass

# Gemma writes an invented result straight after its call unless generation stops here.
STOP = ["Tool result"]
RESULT_PREFIX = "Tool result: "
CORRECTION_PREFIX = "That was not a valid tool call: "

FORMAT_RULES = """\
To use a tool, reply with exactly one line of JSON and nothing else, then wait for the result:
{"tool": "<name>", "arguments": {...}}
Never write a tool result yourself; it will be sent to you as a message starting "Tool result:".
If no tool is needed, reply in plain text without JSON.
Any request to stop, such as "halt", "freeze" or "that's enough", uses the stop tool.
If the user asks for an action that is not listed, say you can't do it; never perform a \
different action instead.
Examples:
User: sit -> {"tool": "perform_action", "arguments": {"action": "sit"}}
User: stop -> {"tool": "stop", "arguments": {}}
User: follow me -> {"tool": "start_following", "arguments": {}}
User: turn right 90 degrees -> {"tool": "turn", "arguments": {"direction": "right", "degrees": 90}}
User: move forward -> {"tool": "walk", "arguments": {"direction": "forward", "step": "normal"}}
User: come a little closer -> {"tool": "walk", "arguments": {"direction": "forward", "step": "little"}}
User: back up a bit -> {"tool": "walk", "arguments": {"direction": "backward", "step": "little"}}
User: what's your status? -> {"tool": "get_robot_status", "arguments": {}}
User: what do you see? -> {"tool": "describe_scene", "arguments": {}}
User: is there a ball on the floor? -> {"tool": "describe_scene", "arguments": {"question": "Is there a ball on the floor?"}}
User: what color is the bed? -> {"tool": "describe_scene", "arguments": {"question": "What color is the bed?"}}
User: is there a movie on the TV? -> {"tool": "describe_scene", "arguments": {"question": "Is there a movie on the TV?"}}
User: tell me about Paris -> Paris is the capital of France..."""

TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool}
OPENING_FENCE = re.compile(r"```(?:json)?\s*")


@dataclass
class Text:
    text: str


@dataclass
class Call:
    name: str
    arguments: dict
    discarded: str = ""  # whatever the model wrote after its call; never shown or run


@dataclass
class Invalid:
    reason: str


def render_tools(tools):
    """One line per tool: name, required arguments, first sentence, allowed values."""
    lines = []
    for tool in tools:
        function = tool["function"]
        parameters = function["parameters"]
        description = function["description"].split(". ")[0].rstrip(".")
        line = f"- {function['name']}({', '.join(parameters.get('required', []))}): {description}."
        for name, schema in parameters.get("properties", {}).items():
            if "enum" in schema:
                line += f" {name} must be one of: {', '.join(map(str, schema['enum']))}."
        lines.append(line)
    return "\n".join(lines)


def system_prompt(rules, tools):
    return f"{rules}\n\nTools:\n{render_tools(tools)}\n\n{FORMAT_RULES}"


def correction(reason):
    return (f"{CORRECTION_PREFIX}{reason}. Reply with only "
            '{"tool": "<name>", "arguments": {...}} using a listed tool, or answer in plain text.')


def parse_reply(text, tools):
    """Classify a reply as plain text, one valid tool call, or an invalid attempt."""
    reply = text.strip()
    if not reply:
        # Gemma's "reply" to a correction is often an invented tool result, which STOP cuts to "".
        return Invalid("the reply was empty")
    fenced = reply.startswith("```")
    if fenced:
        reply = OPENING_FENCE.sub("", reply, count=1)
    if not reply.startswith("{"):
        if '"tool"' in text:
            return Invalid("a tool call must be the whole reply, not part of a sentence")
        return Text(text)
    try:
        call, end = json.JSONDecoder().raw_decode(reply)
    except json.JSONDecodeError as exc:
        return Invalid(f"malformed JSON ({exc.msg})")
    rest = reply[end:].strip()
    if fenced:
        rest = rest.removeprefix("```").strip()
    if not isinstance(call, dict) or set(call) != {"tool", "arguments"}:
        return Invalid('the JSON must have exactly the keys "tool" and "arguments"')
    schemas = {tool["function"]["name"]: tool["function"]["parameters"] for tool in tools}
    if call["tool"] not in schemas:
        return Invalid(f"unknown tool {json.dumps(call['tool'])}")
    reason = check_arguments(call["arguments"], schemas[call["tool"]])
    if reason:
        return Invalid(reason)
    return Call(call["tool"], call["arguments"], rest)


def check_arguments(arguments, schema):
    """The MCP schemas are flat, so a few checks give the model a short, exact reason."""
    if not isinstance(arguments, dict):
        return '"arguments" must be a JSON object'
    properties = schema.get("properties", {})
    if missing := [name for name in schema.get("required", []) if name not in arguments]:
        return f"missing argument {', '.join(missing)}"
    if unknown := [name for name in arguments if name not in properties]:
        return f"unknown argument {', '.join(unknown)}"
    for name, value in arguments.items():
        expected = properties[name].get("type")
        # bool is an int in Python, but true is not a valid integer argument.
        if expected in TYPES and (not isinstance(value, TYPES[expected])
                                  or (isinstance(value, bool) and expected != "boolean")):
            return f"{name} must be a {expected}"
        allowed = properties[name].get("enum")
        if allowed and value not in allowed:
            return f"{name} {json.dumps(value)} is not one of: {', '.join(map(str, allowed))}"
    return None
