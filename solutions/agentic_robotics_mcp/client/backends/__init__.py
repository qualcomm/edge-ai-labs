"""LLM backends: whatever turns the conversation so far into the next assistant message."""

from typing import Protocol


class Backend(Protocol):
    supports_tools: bool  # native tool_calls available
    label: str  # names the model or server in error messages
    hint: str  # what to check when a request fails

    async def start(self) -> None:
        """Get ready to serve, for backends that run their own model process."""

    async def complete(self, messages, *, tools=None, stop=None, on_text=None) -> dict:
        """Return one assistant message, {"role", "content", "tool_calls"}.

        `tools` are OpenAI tool definitions, sent only in native mode; `stop` lists strings
        that end generation; `on_text` receives reply text as the model produces it.
        """

    async def close(self) -> None: ...
