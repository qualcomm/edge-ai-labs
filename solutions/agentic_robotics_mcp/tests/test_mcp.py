import asyncio
from contextlib import asynccontextmanager, nullcontext
import socket
import time

from mcp import Client
import uvicorn

from board.control import RobotControl
from board.mcp_server import create_app
from client.client import BridgeClient
from tests.fakes import FakeRos


@asynccontextmanager
async def running_server():
    ros = FakeRos()
    control = RobotControl(ros)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(control), log_level="error", lifespan="on"))
    server.capture_signals = nullcontext
    serving = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if serving.done():
                    await serving
                await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{port}/mcp", ros, control
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, 5)
        sock.close()


async def test_http_schemas_results_errors_and_normal_exit():
    async with running_server() as (url, ros, control):
        async with Client(url) as mcp:
            tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}
            assert set(tools) == {"get_robot_status", "start_following", "stop", "perform_action",
                                  "turn", "walk", "describe_scene", "set_mode", "renew_control_lease"}
            describe = tools["describe_scene"]
            assert describe.input_schema["properties"]["question"]["type"] == "string"
            assert "question" not in describe.input_schema.get("required", [])
            assert describe.annotations.read_only_hint
            # Prompt mode shows only the first sentence: it must carry the call-again rule.
            from client.agent import llm_tools
            from client.tool_prompt import render_tools
            line = render_tools(llm_tools([describe], []))
            assert "follow-up questions" in line and "call it again for each new question" in line
            seen = await mcp.call_tool("describe_scene", {"question": "what's here?"})
            assert not seen.is_error and seen.structured_content["description"]
            assert ros.calls[-1] == ("describe", "what's here?")
            assert not (await mcp.call_tool("describe_scene")).is_error
            assert tools["perform_action"].input_schema["properties"]["action"]["type"] == "string"
            turn = tools["turn"].input_schema["properties"]
            assert turn["direction"]["enum"] == ["left", "right"] and turn["degrees"]["type"] == "number"
            walk = tools["walk"].input_schema["properties"]
            assert walk["direction"]["enum"] == ["forward", "backward"] and "seconds" not in walk
            assert walk["step"]["enum"] == ["normal", "little"] and walk["step"]["default"] == "normal"
            walked = await mcp.call_tool("walk", {"direction": "forward", "step": "little"})
            assert not walked.is_error and ros.calls[-1] == ("walk", 1.0, False)
            turned = await mcp.call_tool("turn", {"direction": "right", "degrees": 90})
            assert not turned.is_error and ros.calls[-1] == ("turn", -90)
            assert (await mcp.call_tool("turn", {"direction": "up", "degrees": 90})).is_error
            status = await mcp.call_tool("get_robot_status")
            assert not status.is_error and status.structured_content["available_actions"] == ros.actions
            bad = await mcp.call_tool("perform_action", {"action": "missing"})
            assert bad.is_error and not bad.structured_content["ok"]
            invalid = await mcp.call_tool("perform_action", {})
            assert invalid.is_error
            bridge = BridgeClient(mcp, report=lambda _: None)
            bridge.start()
            assert (await bridge.call("start_following"))["ok"]
            await bridge.close()
            assert ros.mode == "idle" and control.lease_id is None
    assert ros.closed


async def test_desktop_heartbeat_keeps_following_alive_then_loss_stops():
    async with running_server() as (url, ros, control):
        async with Client(url) as mcp:
            bridge = BridgeClient(mcp, report=lambda _: None)
            bridge.start()
            await bridge.call("start_following")
            await asyncio.sleep(3.2)
            assert ros.mode == "object_follow"
            # Simulate abrupt client loss: no graceful bridge.close()/stop call.
            bridge.heartbeat_task.cancel()
            await asyncio.gather(bridge.heartbeat_task, return_exceptions=True)
            last_renewal = control.lease_deadline - 3
        async with asyncio.timeout(3.3):
            while ros.mode != "idle":
                await asyncio.sleep(0.01)
        assert time.monotonic() - last_renewal < 3.2  # 100 ms tick plus scheduling tolerance
        async with Client(url) as reconnected:
            status = await reconnected.call_tool("get_robot_status")
            assert status.structured_content["mode"] == "idle"
            assert control.lease_id is None


async def test_http_stop_and_heartbeat_remain_responsive_during_action():
    async with running_server() as (url, ros, control):
        async with Client(url) as mcp:
            follow = await mcp.call_tool("start_following")
            lease = follow.structured_content["lease_id"]
            ros.action_entered.clear()
            ros.action_gate = asyncio.Event()
            action = asyncio.create_task(mcp.call_tool("perform_action", {"action": "wave"}))
            await ros.action_entered.wait()
            heartbeat = await asyncio.wait_for(mcp.call_tool("renew_control_lease", {"lease_id": lease}), 1)
            assert heartbeat.is_error  # action invalidated the lease, but request wasn't blocked
            stopped = await asyncio.wait_for(mcp.call_tool("stop"), 1)
            assert not stopped.is_error and ros.mode == "idle"
            ros.action_gate.set()
            assert (await action).is_error
