"""An OpenAI-compatible chat completions server, such as llama-server, over streaming HTTP."""

import json

import httpx2

from client.session_log import NullLog


def merge_delta(message, delta):
    """Fold one streaming delta into the assistant message being assembled."""
    message["content"] += delta.get("content") or ""
    for part in delta.get("tool_calls") or []:
        calls = message["tool_calls"]
        index = part.get("index", 0)
        while len(calls) <= index:
            calls.append({"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
        call = calls[index]
        # Every field can arrive in fragments, so append rather than assign.
        call["id"] += part.get("id") or ""
        call["type"] = part.get("type") or call["type"]
        function = part.get("function") or {}
        call["function"]["name"] += function.get("name") or ""
        call["function"]["arguments"] += function.get("arguments") or ""
    return message


class OpenAIHttpBackend:
    supports_tools = True
    hint = "Is deploy/scripts/llama_server.sh running?"

    def __init__(self, llm_url, http=None, log=None):
        self.label = llm_url
        self.url = llm_url.rstrip("/") + "/chat/completions"
        self.http = http or httpx2.AsyncClient(timeout=120)
        self.log = log or NullLog()

    async def start(self):
        pass  # the server is started separately, with deploy/scripts/llama_server.sh

    async def complete(self, messages, *, tools=None, stop=None, on_text=None):
        """Read one server-sent-event reply, assembling its deltas into a single message."""
        body = {"messages": messages, "stream": True}
        if tools is not None:
            body["tools"] = tools
        if stop is not None:
            body["stop"] = stop
        self.log.trace("request", body=body)
        message = {"role": "assistant", "content": "", "tool_calls": []}
        async with self.http.sse(self.url, method="POST", json=body) as events:
            if events.response.status_code >= 400:
                # Read the body before raising, so the error says what the server objected to.
                await events.response.aread()
                events.response.raise_for_status()
            async for event in events:
                if event.data == "[DONE]":
                    break
                try:
                    chunk = json.loads(event.data)
                except json.JSONDecodeError:
                    continue
                self.log.trace("delta", chunk=chunk)
                delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                if on_text and (streamed := delta.get("content")):
                    on_text(streamed)
                merge_delta(message, delta)
        return message

    async def close(self):
        await self.http.aclose()
