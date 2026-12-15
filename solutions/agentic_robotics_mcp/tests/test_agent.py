import json
from types import SimpleNamespace

import pytest

from client.agent import MAX_ROUNDS, Agent, llm_tools
from client.client import BridgeClient
from client.tool_prompt import STOP
from tests.fakes import FakeBackend

ACTION_SCHEMA = {"type": "object", "properties": {"action": {"type": "string"}}, "required": ["action"]}


def mcp_tool(name, schema=None):
    return SimpleNamespace(name=name, description=f"{name} tool",
                           input_schema=schema or {"type": "object", "properties": {}})


class MCP:
    def __init__(self, payloads=None):
        self.payloads = payloads or {}
        self.calls = []

    async def call_tool(self, name, arguments, **kwargs):
        self.calls.append((name, arguments))
        payload = self.payloads.get(name, {"ok": True, "message": f"{name} done"})
        return SimpleNamespace(structured_content=payload, is_error=not payload["ok"])


def tool_call(name, arguments="{}", call_id="call-1"):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}},
    ]}


TOOLS = [mcp_tool("perform_action", ACTION_SCHEMA), mcp_tool("start_following"), mcp_tool("stop")]


def agent_for(mcp, *replies, tool_mode="native"):
    """An agent on a scripted backend, plus the list of what each backend call was given."""
    backend = FakeBackend(*replies)
    tools = llm_tools(TOOLS, ["sit", "wave"])
    return Agent(BridgeClient(mcp), tools, backend, tool_mode=tool_mode), backend.requests


def text(content):
    return {"role": "assistant", "content": content}


SIT = '{"tool": "perform_action", "arguments": {"action": "sit"}}'


def test_tools_hide_lease_renewal_and_list_discovered_actions():
    tools = llm_tools([mcp_tool("perform_action", ACTION_SCHEMA), mcp_tool("renew_control_lease")],
                      ["sit", "wave"])
    assert [tool["function"]["name"] for tool in tools] == ["perform_action"]
    assert tools[0]["function"]["parameters"]["properties"]["action"]["enum"] == ["sit", "wave"]
    assert "enum" not in ACTION_SCHEMA["properties"]["action"]


async def test_tool_call_runs_mcp_and_returns_final_answer():
    mcp = MCP()
    agent, requests = agent_for(mcp, tool_call("perform_action", '{"action": "sit"}'),
                                {"role": "assistant", "content": "Sitting."})
    assert await agent.ask("sit") == "Sitting."
    assert mcp.calls == [("perform_action", {"action": "sit"})]
    assert requests[0]["tools"] and requests[0]["stop"] is None
    assert requests[0]["messages"][-1] == {"role": "user", "content": "sit"}
    result = requests[1]["messages"][-1]
    assert result["role"] == "tool" and result["tool_call_id"] == "call-1"
    assert json.loads(result["content"]) == {"ok": True, "message": "perform_action done"}


async def test_failed_tool_result_reaches_model_unchanged():
    failure = {"ok": False, "message": "Action is not available: backflip", "available_actions": ["sit"]}
    agent, requests = agent_for(MCP({"perform_action": failure}),
                                tool_call("perform_action", '{"action": "backflip"}'),
                                {"role": "assistant", "content": "I can't do that."})
    await agent.ask("do a backflip")
    assert json.loads(requests[1]["messages"][-1]["content"]) == failure
    # Without this instruction the model invents its own, usually wrong, reason for the failure.
    assert '"message" field' in requests[0]["messages"][0]["content"]


async def test_plain_question_is_answered_without_touching_the_robot():
    mcp = MCP()
    agent, _ = agent_for(mcp, {"role": "assistant", "content": "Long walks on the beach."})
    assert await agent.ask("what could we do in France?") == "Long walks on the beach."
    assert mcp.calls == []


async def test_report_receives_the_parsed_arguments():
    reported = []
    agent, _ = agent_for(MCP(), tool_call("perform_action", '{"action": "sit"}'),
                         {"role": "assistant", "content": "Sitting."})
    await agent.ask("sit", report=lambda *call: reported.append(call))
    assert reported == [("perform_action", {"action": "sit"},
                         {"ok": True, "message": "perform_action done"})]


async def test_follow_through_agent_installs_lease():
    mcp = MCP({"start_following": {"ok": True, "message": "following", "lease_id": "lease-1"}})
    agent, _ = agent_for(mcp, tool_call("start_following"), {"role": "assistant", "content": "Following."})
    await agent.ask("follow me")
    assert agent.bridge.lease_id == "lease-1"


async def test_unknown_tool_and_bad_arguments_become_error_results():
    mcp = MCP()
    agent, requests = agent_for(mcp, tool_call("renew_control_lease", '{"lease_id": "x"}'),
                                tool_call("perform_action", "{not json", call_id="call-2"),
                                {"role": "assistant", "content": "Something went wrong."})
    assert await agent.ask("hi") == "Something went wrong."
    assert mcp.calls == []
    assert json.loads(requests[1]["messages"][-1]["content"])["ok"] is False
    assert json.loads(requests[2]["messages"][-1]["content"])["ok"] is False


async def test_round_cap_stops_a_looping_model():
    mcp = MCP()
    agent, requests = agent_for(mcp, *[tool_call("stop")] * MAX_ROUNDS)
    assert "too many tool calls" in await agent.ask("stop")
    assert len(requests) == MAX_ROUNDS


async def test_streamed_text_reaches_the_caller_in_order():
    agent, _ = agent_for(MCP(), ["Sit", "ting", "."])
    streamed = []
    assert await agent.ask("sit", on_text=streamed.append) == "Sitting."
    assert streamed == ["Sit", "ting", "."]


async def test_prompt_mode_describes_tools_in_the_prompt_not_the_request():
    agent, requests = agent_for(MCP(), text("Hi!"), tool_mode="prompt")
    await agent.ask("hello")
    assert requests[0]["tools"] is None and requests[0]["stop"] == STOP == ["Tool result"]
    system = requests[0]["messages"][0]["content"]
    assert "action must be one of: sit, wave." in system and '"message" field' in system


async def test_prompt_mode_call_reaches_the_robot_and_its_json_is_never_shown():
    mcp = MCP()
    # Gemma narrates an outcome after its call; that tail must not reach the user or the history.
    agent, requests = agent_for(mcp, text(SIT + "\nI am sitting now."), text("Sitting."),
                                tool_mode="prompt")
    streamed, reported = [], []
    reply = await agent.ask("sit", on_text=streamed.append,
                            report=lambda *call: reported.append(call))
    assert reply == "Sitting." and streamed == ["Sitting."]
    assert mcp.calls == [("perform_action", {"action": "sit"})]
    assert reported == [("perform_action", {"action": "sit"}, {"ok": True, "message": "perform_action done"})]
    call, result = requests[1]["messages"][-2:]
    assert call == {"role": "assistant", "content": SIT}
    assert result["role"] == "user" and result["content"].startswith("Tool result: ")
    assert json.loads(result["content"].removeprefix("Tool result: ")) == {
        "ok": True, "message": "perform_action done"}


async def test_prompt_mode_failure_reaches_the_model_unchanged():
    failure = {"ok": False, "message": "An action is already running: sit"}
    agent, requests = agent_for(MCP({"perform_action": failure}), text(SIT), text("Busy."),
                                tool_mode="prompt")
    await agent.ask("sit")
    assert json.loads(requests[1]["messages"][-1]["content"].removeprefix("Tool result: ")) == failure


async def test_prompt_mode_corrects_a_bad_call_once_then_moves():
    mcp = MCP()
    agent, requests = agent_for(mcp, text('{"tool": "perform_action", "arguments": {"action": "backflip"}}'),
                                text(SIT), text("Sitting."), tool_mode="prompt")
    assert await agent.ask("sit") == "Sitting."
    assert mcp.calls == [("perform_action", {"action": "sit"})]
    correction = requests[1]["messages"][-1]
    assert correction["role"] == "user" and 'action "backflip" is not one of: sit, wave' in correction["content"]


async def test_prompt_mode_gives_up_after_one_failed_correction():
    mcp = MCP()
    agent, requests = agent_for(mcp, text('{"tool": "dance", "arguments": {}}'), text("{not json"),
                                tool_mode="prompt")
    reply = await agent.ask("dance")
    assert mcp.calls == [] and len(requests) == 2
    assert "was not sent to the robot" in reply and "malformed JSON" in reply


async def test_prompt_mode_plain_text_streams_and_skips_the_robot():
    mcp = MCP()
    agent, _ = agent_for(mcp, [" ", "Long walks", "."], tool_mode="prompt")
    streamed = []
    assert await agent.ask("what could we do in France?", on_text=streamed.append) == " Long walks."
    assert streamed == [" Long walks", "."] and mcp.calls == []


async def test_prompt_mode_never_answers_with_silence():
    mcp = MCP()
    agent, _ = agent_for(mcp, text('{"tool": "get_robot_status": {}}'), text(""), tool_mode="prompt")
    reply = await agent.ask("what's your status?")
    assert "was not sent to the robot" in reply and mcp.calls == []


def test_native_mode_needs_a_backend_with_tool_calling():
    tools = llm_tools(TOOLS, ["sit"])
    with pytest.raises(ValueError, match="--tool-mode prompt"):
        Agent(BridgeClient(MCP()), tools, FakeBackend(supports_tools=False))
    Agent(BridgeClient(MCP()), tools, FakeBackend(supports_tools=False), tool_mode="prompt")


async def test_closing_the_agent_closes_its_backend():
    agent, _ = agent_for(MCP())
    await agent.close()
    assert agent.backend.closed


async def test_prompt_mode_describe_question_reaches_the_robot_and_the_description_reaches_the_model():
    schema = {"type": "object", "properties": {"question": {"type": "string", "default": ""}}}
    description = {"ok": True, "message": "ok", "description": "A red ball lies by the sofa."}
    mcp = MCP({"describe_scene": description})
    backend = FakeBackend(
        text('{"tool": "describe_scene", "arguments": {"question": "Is there a ball?"}}'),
        text("Yes, a red ball by the sofa."))
    agent = Agent(BridgeClient(mcp), llm_tools([mcp_tool("describe_scene", schema)], []), backend,
                  tool_mode="prompt")
    assert await agent.ask("is there a ball?") == "Yes, a red ball by the sofa."
    assert mcp.calls == [("describe_scene", {"question": "Is there a ball?"})]
    assert "- describe_scene(): describe_scene tool." in backend.requests[0]["messages"][0]["content"]
    result = backend.requests[1]["messages"][-1]["content"]
    assert json.loads(result.removeprefix("Tool result: ")) == description


async def test_prompt_mode_follow_up_scene_question_calls_describe_again():
    schema = {"type": "object", "properties": {"question": {"type": "string", "default": ""}}}
    mcp = MCP({"describe_scene": {"ok": True, "message": "ok", "description": "A blue bed."}})
    backend = FakeBackend(
        text('{"tool": "describe_scene", "arguments": {"question": "What do you see?"}}'), text("A bed."),
        text('{"tool": "describe_scene", "arguments": {"question": "What color is the bed?"}}'), text("Blue."))
    agent = Agent(BridgeClient(mcp), llm_tools([mcp_tool("describe_scene", schema)], []), backend,
                  tool_mode="prompt")
    await agent.ask("what do you see?")
    assert await agent.ask("what color is the bed?") == "Blue."
    assert mcp.calls == [("describe_scene", {"question": "What do you see?"}),
                         ("describe_scene", {"question": "What color is the bed?"})]
    system = backend.requests[0]["messages"][0]["content"]
    assert 'User: what color is the bed? -> {"tool": "describe_scene"' in system
    assert "Always call describe_scene again" in system
