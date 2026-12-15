"""Streamable HTTP MCP server, bound to loopback for SSH forwarding."""

import asyncio
from contextlib import asynccontextmanager
import json
import logging
from typing import Literal

from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
import uvicorn

from board.config import Config
from board.control import RobotControl


def tool_result(payload):
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload))],
        structured_content=payload,
        is_error=not payload["ok"],
    )


def create_app(control):
    server = MCPServer("Robot Agent Bridge", instructions=(
        "Robot actions affect physical hardware. Following requires automatic lease renewal. "
        "Stop requests idle but cannot cancel a running discrete action; it does interrupt "
        "turn and walk. Turn and walk also stop early when a person is within stop distance. "
        "Walking forward also stops, or does not start, when anything is close in front or the "
        "camera view is lost. describe_scene pauses perception for a few seconds and is refused "
        "while a walk, turn or action is running."
    ))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def get_robot_status() -> CallToolResult:
        """Read mode, discovered actions, lease status, and target observation age."""
        return tool_result(await control.get_robot_status())

    @server.tool()
    async def start_following() -> CallToolResult:
        """Prepare walking pose and follow. Renew the returned lease every second."""
        return tool_result(await control.start_following())

    @server.tool()
    async def stop() -> CallToolResult:
        """Invalidate following and request idle; cannot cancel a dispatched action."""
        return tool_result(await control.stop())

    @server.tool()
    async def perform_action(action: str) -> CallToolResult:
        """Run a discovered Trigger action after switching to idle, and remain idle."""
        return tool_result(await control.perform_action(action))

    @server.tool()
    async def turn(direction: Literal["left", "right"], degrees: float) -> CallToolResult:
        """Turn in place by an angle in degrees, then stay idle. Open-loop timing; stops early for a person in the way."""
        return tool_result(await control.turn(direction, degrees))

    @server.tool()
    async def walk(direction: Literal["forward", "backward"],
                   step: Literal["normal", "little"] = "normal") -> CallToolResult:
        """Walk straight one step, then stay idle. step normal (about 3 s) for "move forward" or "back up"; little (about 1 s) for "a little closer", "a bit", "scoot back". Walking forward stops on its own when something is close in front."""
        return tool_result(await control.walk(direction, step))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def describe_scene(question: str = "") -> CallToolResult:
        """Look through the camera and answer any question about what the robot sees, including follow-up questions about colors, sizes or details; call it again for each new question. Uses the onboard vision model and takes a few seconds; the robot pauses briefly while it looks."""
        return tool_result(await control.describe_scene(question))

    @server.tool()
    async def set_mode(mode: str) -> CallToolResult:
        """Set idle or object_follow using the same stop/follow lifecycle."""
        return tool_result(await control.set_mode(mode))

    @server.tool()
    async def renew_control_lease(lease_id: str) -> CallToolResult:
        """Client housekeeping: renew a live follow lease; never restarts following."""
        return tool_result(await control.renew_control_lease(lease_id))

    app = server.streamable_http_app(host="127.0.0.1", json_response=True)
    sdk_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        control.start()
        try:
            async with sdk_lifespan(app):
                yield
        finally:
            try:
                await control.close()
            finally:
                await asyncio.to_thread(control.ros.close)

    app.router.lifespan_context = lifespan
    return app


def main():
    from board.ros_client import RosClient

    logging.basicConfig(level=logging.INFO)
    config = Config.from_env()
    ros = RosClient(config)
    app = create_app(RobotControl(ros, config))
    uvicorn.run(app, host="127.0.0.1", port=config.port, timeout_graceful_shutdown=5,
                timeout_keep_alive=config.http_keepalive_seconds)


if __name__ == "__main__":
    main()
