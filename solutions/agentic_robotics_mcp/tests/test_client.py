import asyncio
from types import SimpleNamespace

import pytest

import client.client as client_module
from client.client import (
    BridgeClient, ConsoleEcho, SessionLost, TurnPrinter, format_tool_call, parse_command,
)


def test_command_parser():
    assert parse_command("action wave") == ("perform_action", {"action": "wave"})
    assert parse_command("mode object_follow") == ("set_mode", {"mode": "object_follow"})
    assert parse_command("stop") == ("stop", {})
    assert parse_command("turn left 90") == ("turn", {"direction": "left", "degrees": 90.0})
    assert parse_command("walk forward") == ("walk", {"direction": "forward", "step": "normal"})
    assert parse_command("walk backward little") == ("walk", {"direction": "backward", "step": "little"})
    assert parse_command("describe") == ("describe_scene", {})
    # A question is plain text: an apostrophe must not trip the shell-style parser.
    assert parse_command("describe what's on  the floor?") == (
        "describe_scene", {"question": "what's on  the floor?"})
    with pytest.raises(ValueError):
        parse_command("action wave extra")
    with pytest.raises(ValueError):
        parse_command("turn left ninety")


def test_tool_call_lines_show_the_call_and_its_outcome():
    assert format_tool_call("perform_action", {"action": "sit"}, {"ok": True}) == (
        '  \u00b7 perform_action(action="sit") \u2192 ok'
    )
    assert format_tool_call("get_robot_status", {}, {"ok": True, "message": "idle"}) == (
        "  \u00b7 get_robot_status() \u2192 ok (idle)"
    )
    # The operator must see the reason the robot actually gave, not a summary of it.
    assert format_tool_call("perform_action", {"action": "lie_down"},
                            {"ok": False, "message": "action running: sit"}) == (
        '  \u00b7 perform_action(action="lie_down") \u2192 failed: action running: sit'
    )
    assert "no reason given" in format_tool_call("stop", None, {"ok": False})


def test_streamed_text_is_printed_under_one_prefix(capsys):
    printer = TurnPrinter()
    for chunk in ("Sit", "ting", "."):
        printer.text(chunk)
    printer.finish()
    assert capsys.readouterr().out == "robot: Sitting.\n"
    assert printer.wrote_text


def test_tool_lines_break_out_of_the_text_being_streamed(capsys):
    printer = TurnPrinter()
    printer.text("Let me try.")
    printer.tool("  tool line")
    printer.text("Done.")
    printer.finish()
    assert capsys.readouterr().out == "robot: Let me try.\n  tool line\nrobot: Done.\n"


def test_nothing_streamed_leaves_the_caller_free_to_print(capsys):
    printer = TurnPrinter()
    printer.tool("  tool line")
    printer.finish()
    assert not printer.wrote_text
    assert capsys.readouterr().out == "  tool line\n"


def test_debug_echo_closes_a_streaming_line_first(capsys):
    echo = ConsoleEcho()
    echo.printer = TurnPrinter()
    echo.printer.text("Sitting.")
    echo("{}")
    assert capsys.readouterr().out == "robot: Sitting.\n{}\n"


async def test_late_follow_reply_after_stop_does_not_install_lease():
    follow_entered, release = asyncio.Event(), asyncio.Event()

    class MCP:
        async def call_tool(self, name, arguments, **kwargs):
            payload = {"ok": True}
            if name == "start_following":
                follow_entered.set()
                await release.wait()
                payload["lease_id"] = "old-lease"
            return SimpleNamespace(structured_content=payload, is_error=False)

    bridge = BridgeClient(MCP())
    follow = asyncio.create_task(bridge.call("start_following"))
    await follow_entered.wait()
    await bridge.call("stop")
    release.set()
    await follow
    assert bridge.lease_id is None


async def test_drop_after_connecting_is_reported_as_a_lost_session(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIDGE_LOG_DIR", str(tmp_path))

    async def drop(url, llm, debug, log, echo, state, tool_mode):
        state["connected"] = True
        raise RuntimeError("Server disconnected without sending a response.")

    monkeypatch.setattr(client_module, "_session", drop)
    with pytest.raises(SessionLost):
        await client_module.run("http://127.0.0.1:8000/mcp")


async def test_failure_before_connecting_keeps_the_original_error(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIDGE_LOG_DIR", str(tmp_path))

    async def refuse(url, llm, debug, log, echo, state, tool_mode):
        raise ConnectionRefusedError("nothing listening")

    monkeypatch.setattr(client_module, "_session", refuse)
    with pytest.raises(ConnectionRefusedError):
        await client_module.run("http://127.0.0.1:8000/mcp")
