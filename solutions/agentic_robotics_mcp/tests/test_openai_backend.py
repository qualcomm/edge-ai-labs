import json

import httpx2
import pytest

from client.agent import Agent, llm_tools
from client.backends.openai_http import OpenAIHttpBackend, merge_delta
from client.client import BridgeClient
from tests.test_agent import ACTION_SCHEMA, MCP, mcp_tool


def sse(chunks):
    async def body():
        for chunk in chunks:
            yield f"data: {json.dumps(chunk)}\n\n".encode()
        yield b"data: [DONE]\n\n"

    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body())


def backend_for(*replies):
    """Serve each request the next list of streaming chunks; record URL and body."""
    requests = []

    def handle(request):
        requests.append({"url": str(request.url), "body": json.loads(request.content)})
        return sse(replies[len(requests) - 1])

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
    return OpenAIHttpBackend("http://llm/v1/", http=http), requests


def deltas(*deltas):
    return [{"choices": [{"delta": delta}]} for delta in deltas]


def test_merge_delta_assembles_fragmented_tool_calls():
    message = {"role": "assistant", "content": "", "tool_calls": []}
    for delta in [
        {"tool_calls": [{"index": 0, "id": "call", "type": "function",
                         "function": {"name": "perform_", "arguments": '{"act'}}]},
        {"tool_calls": [{"index": 0, "function": {"name": "action", "arguments": 'ion": "s'}}]},
        {"tool_calls": [{"index": 0, "function": {"arguments": 'it"}'}}]},
    ]:
        merge_delta(message, delta)
    assert message["tool_calls"] == [{"id": "call", "type": "function", "function": {
        "name": "perform_action", "arguments": '{"action": "sit"}'}}]


async def test_request_carries_tools_and_stop_only_when_given():
    backend, requests = backend_for(deltas({"content": "a"}), deltas({"content": "b"}))
    history = [{"role": "user", "content": "hi"}]
    await backend.complete(history, tools=[{"type": "function"}])
    await backend.complete(history, stop=["Tool result"])
    native, prompt = (request["body"] for request in requests)
    assert requests[0]["url"] == "http://llm/v1/chat/completions"
    assert native == {"messages": history, "stream": True, "tools": [{"type": "function"}]}
    assert prompt == {"messages": history, "stream": True, "stop": ["Tool result"]}


async def test_streamed_text_reaches_the_caller_in_order():
    backend, _ = backend_for(deltas(*({"role": "assistant", "content": piece} for piece in ("Sit", "ting", "."))))
    streamed = []
    message = await backend.complete([], on_text=streamed.append)
    assert message == {"role": "assistant", "content": "Sitting.", "tool_calls": []}
    assert streamed == ["Sit", "ting", "."]


async def test_fragmented_tool_call_still_reaches_the_robot():
    mcp = MCP()
    backend, _ = backend_for(
        deltas({"role": "assistant", "tool_calls": [
                    {"index": 0, "id": "c1", "type": "function",
                     "function": {"name": "perform_action", "arguments": '{"action"'}}]},
               {"tool_calls": [{"index": 0, "function": {"arguments": ': "sit"}'}}]}),
        deltas({"role": "assistant", "content": "Sitting."}),
    )
    agent = Agent(BridgeClient(mcp), llm_tools([mcp_tool("perform_action", ACTION_SCHEMA)], ["sit"]), backend)
    assert await agent.ask("sit") == "Sitting."
    assert mcp.calls == [("perform_action", {"action": "sit"})]


async def test_server_error_is_raised_with_its_body():
    def handle(request):
        return httpx2.Response(503, json={"error": "model not loaded"})

    backend = OpenAIHttpBackend("http://llm/v1", http=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)))
    with pytest.raises(httpx2.HTTPStatusError) as raised:
        await backend.complete([])
    assert "model not loaded" in raised.value.response.text


async def test_close_closes_the_http_client():
    backend, _ = backend_for()
    await backend.close()
    assert backend.http.is_closed
