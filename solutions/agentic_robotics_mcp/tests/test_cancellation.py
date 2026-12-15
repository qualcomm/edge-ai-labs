import asyncio

import pytest

from board.control import RobotControl
from tests.fakes import FakeRos


async def test_cancelled_request_retains_busy_until_action_reply():
    ros = FakeRos()
    ros.action_gate = asyncio.Event()
    control = RobotControl(ros)
    request = asyncio.create_task(control.start_following())
    await ros.action_entered.wait()
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert ros.mode == "idle" and control.busy
    assert not (await control.perform_action("sit"))["ok"]
    ros.action_gate.set()
    assert not (await control.motion_task)["ok"]
    assert not control.busy
    assert ("mode", "object_follow") not in ros.calls


async def test_expiry_during_follow_switch_does_not_restore_lease():
    from tests.fakes import Clock

    clock, ros = Clock(), FakeRos()
    ros.follow_gate = asyncio.Event()
    control = RobotControl(ros, clock=clock)
    request = asyncio.create_task(control.start_following())
    await ros.follow_entered.wait()
    clock.advance(3)
    watchdog = asyncio.create_task(control.check_watchdog())
    await asyncio.sleep(0)
    assert control.lease_id is None
    ros.follow_gate.set()
    assert not (await request)["ok"]
    await watchdog
    assert ros.mode == "idle" and control.lease_id is None
