import json
from pathlib import Path

import pytest

from client.tool_prompt import Call, Invalid, Text, parse_reply, render_tools

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "gemma_prompt_replies.json").read_text())
TOOLS = FIXTURE["tools"]


def test_rendered_tools_carry_only_what_the_model_needs():
    rendered = render_tools(TOOLS)
    assert "- perform_action(action): Run a discovered Trigger action" in rendered
    assert "action must be one of: bow, boxing," in rendered and "wave." in rendered
    # Only the first sentence of a description: the lease detail is client housekeeping.
    assert "- start_following(): Prepare walking pose and follow." in rendered
    assert "Renew" not in rendered and "renew_control_lease" not in rendered


@pytest.mark.parametrize("reply", FIXTURE["replies"],
                         ids=lambda reply: f"{reply['source'].split(',')[0]}:{reply['say']}")
def test_captured_replies_are_classified(reply):
    parsed = parse_reply(reply["raw"], TOOLS)
    expect = reply["expect"]
    if "call" in expect:
        assert isinstance(parsed, Call) and [parsed.name, parsed.arguments] == expect["call"]
    elif "text" in expect:
        assert parsed == Text(reply["raw"])
    else:
        assert isinstance(parsed, Invalid) and expect["invalid"] in parsed.reason


def test_invented_result_after_a_call_is_set_aside_not_run():
    parsed = parse_reply('{"tool": "stop", "arguments": {}}\nTool result: {"ok": true}\nI stopped.', TOOLS)
    assert parsed == Call("stop", {}, 'Tool result: {"ok": true}\nI stopped.')


def test_multiline_json_call_is_accepted():
    parsed = parse_reply('{\n  "tool": "perform_action",\n  "arguments": {"action": "sit"}\n}', TOOLS)
    assert parsed == Call("perform_action", {"action": "sit"})


def test_boolean_is_not_accepted_as_a_string_or_integer():
    schema = [{"function": {"name": "t", "description": "", "parameters": {
        "type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}}}]
    assert isinstance(parse_reply('{"tool": "t", "arguments": {"n": true}}', schema), Invalid)
    assert parse_reply('{"tool": "t", "arguments": {"n": 2}}', schema) == Call("t", {"n": 2})


def test_empty_reply_is_an_invalid_attempt_not_a_silent_answer():
    assert parse_reply("  \n", TOOLS) == Invalid("the reply was empty")


MOTION_TOOLS = [{"function": {"name": "turn", "description": "Turn in place by an angle in degrees, then stay idle. More.",
                              "parameters": {"type": "object", "required": ["direction", "degrees"], "properties": {
                                  "direction": {"type": "string", "enum": ["left", "right"]},
                                  "degrees": {"type": "number"}}}}}]


def test_motion_tool_renders_enum_and_accepts_integer_degrees():
    assert render_tools(MOTION_TOOLS) == (
        "- turn(direction, degrees): Turn in place by an angle in degrees, then stay idle."
        " direction must be one of: left, right.")
    reply = '{"tool": "turn", "arguments": {"direction": "right", "degrees": 90}}'
    assert parse_reply(reply, MOTION_TOOLS) == Call("turn", {"direction": "right", "degrees": 90})
    assert isinstance(parse_reply('{"tool": "turn", "arguments": {"direction": "around", "degrees": 90}}',
                                  MOTION_TOOLS), Invalid)
    assert isinstance(parse_reply('{"tool": "turn", "arguments": {"direction": "left", "degrees": "90"}}',
                                  MOTION_TOOLS), Invalid)
