import asyncio
from copy import deepcopy

from board.control import RosError


class FakeBackend:
    """Scripted LLM replies; records what the agent asked for on every call.

    A reply is an assistant message dict, or a list of text chunks streamed one by one.
    """

    def __init__(self, *replies, supports_tools=True):
        self.replies = replies
        self.supports_tools = supports_tools
        self.requests = []
        self.closed = False

    async def complete(self, messages, *, tools=None, stop=None, on_text=None):
        # A copy, because the agent keeps appending to the same history list.
        self.requests.append({"messages": deepcopy(messages), "tools": tools, "stop": stop})
        reply = self.replies[len(self.requests) - 1]
        chunks = reply if isinstance(reply, list) else [reply.get("content") or ""]
        for chunk in chunks:
            if on_text and chunk:
                on_text(chunk)
        tool_calls = [] if isinstance(reply, list) else deepcopy(reply.get("tool_calls") or [])
        return {"role": "assistant", "content": "".join(chunks), "tool_calls": tool_calls}

    async def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeRos:
    def __init__(self):
        self.mode = "idle"
        self.actions = ["go_home", "sit", "wave"]
        self.calls = []
        self.action_gate = None
        self.action_entered = asyncio.Event()
        self.follow_gate = None
        self.follow_entered = asyncio.Event()
        self.discovery_gate = None
        self.idle_error = None
        self.action_error = None
        self.mode_error = None
        self.age = None
        self.describe_gate = None
        self.describe_entered = asyncio.Event()
        self.describe_error = None
        self.closed = False

    async def get_mode(self):
        if self.mode_error:
            raise RosError(self.mode_error)
        return {"active_mode": self.mode, "available_modes": ["idle", "object_follow"]}

    async def discover_actions(self):
        if self.discovery_gate:
            await self.discovery_gate.wait()
        return list(self.actions)

    def observation_age(self):
        return self.age

    async def switch_mode(self, mode, *, guard=None):
        if guard is not None and not guard():
            raise RosError("Operation interrupted before ROS dispatch")
        self.calls.append(("mode", mode))
        if mode == "idle" and self.idle_error:
            raise RosError(self.idle_error)
        if mode == "object_follow":
            self.follow_entered.set()
            if self.follow_gate:
                await self.follow_gate.wait()
        self.mode = mode
        return {"success": True, "message": f"Switched to {mode}", "active_mode": mode}

    async def perform_action(self, action, *, guard=None):
        if guard is not None and not guard():
            raise RosError("Operation interrupted before ROS dispatch")
        self.calls.append(("action", action))
        self.action_entered.set()
        if self.action_gate:
            await self.action_gate.wait()
        if isinstance(self.action_error, Exception):
            raise self.action_error
        return {"success": not bool(self.action_error), "message": self.action_error or "ok"}

    async def _timed(self, call, guard):
        if guard is not None and not guard():
            raise RosError("Operation interrupted before ROS dispatch")
        self.calls.append(call)
        self.action_entered.set()
        if self.action_gate:
            await self.action_gate.wait()
        if isinstance(self.action_error, Exception):
            raise self.action_error
        return {"success": not bool(self.action_error), "message": self.action_error or "ok"}

    async def turn(self, degrees, *, guard=None):
        reply = await self._timed(("turn", degrees), guard)
        return {**reply, "duration_sec": abs(degrees) / 40.0}

    async def walk(self, seconds, backward, *, guard=None):
        return await self._timed(("walk", seconds, backward), guard)

    async def describe(self, prompt):
        self.calls.append(("describe", prompt))
        self.describe_entered.set()
        if self.describe_gate:
            await self.describe_gate.wait()
        if isinstance(self.describe_error, Exception):
            raise self.describe_error
        if self.describe_error:
            return {"success": False, "message": self.describe_error, "description": "", "latency_sec": 0.0}
        return {"success": True, "message": "ok", "description": "A white dog sits on green grass.",
                "latency_sec": 2.512}

    def close(self):
        self.closed = True
