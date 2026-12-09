"""Exercise the actual interactive entrypoint, including clean process exit."""

import asyncio
import json
import os
import sys

from tests.test_mcp import running_server


async def test_interactive_process_follows_and_stops_on_quit(tmp_path):
    async with running_server() as (url, ros, control):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["BRIDGE_LOG_DIR"] = str(tmp_path)
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "client.client", "--url", url, "--tool-mode", "prompt",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        output = bytearray()

        async def drain():
            while chunk := await process.stdout.read(4096):
                output.extend(chunk)

        draining = asyncio.create_task(drain())
        try:
            process.stdin.write(b"follow\n")
            await process.stdin.drain()
            async with asyncio.timeout(5):
                while b'"lease_id"' not in output:
                    await asyncio.sleep(0.01)
            assert ros.mode == "object_follow"
            process.stdin.write(b"quit\n")
            await process.stdin.drain()
            process.stdin.close()
            await asyncio.wait_for(process.wait(), 5)
            await draining
            stderr = (await process.stderr.read()).decode()
            assert process.returncode == 0, stderr
            assert ros.mode == "idle" and control.lease_id is None
            # The run leaves one parseable session log, which acceptance records attach.
            log, = tmp_path.glob("*-chat.jsonl")
            entries = [json.loads(line) for line in log.read_text().splitlines()]
            events = [entry["event"] for entry in entries]
            assert events[0] == "session" and "mcp_call" in events
            assert entries[0]["tool_mode"] == "prompt"
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
            await draining


async def test_unreachable_endpoint_reports_cause_and_launch_hint(tmp_path):
    import socket

    # Reserve a local port without listening, so connection attempts are refused.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{reserved.getsockname()[1]}/mcp"
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["BRIDGE_LOG_DIR"] = str(tmp_path)
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "client.client", "--url", url,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), 10)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    message = stderr.decode()
    assert process.returncode == 1
    assert url in message and "ConnectError" in message
    assert "deploy/scripts/board_up.sh" in message
    assert "TaskGroup" not in message
