import asyncio

import pytest

from board.control import RobotControl, RosError
from tests.fakes import Clock, FakeRos


@pytest.fixture
def setup():
    ros, clock = FakeRos(), Clock()
    return RobotControl(ros, clock=clock), ros, clock


async def test_follow_prepares_home_and_creates_lease(setup):
    control, ros, clock = setup
    reply = await control.start_following()
    assert reply["ok"] and reply["lease_id"]
    assert ros.calls == [("mode", "idle"), ("action", "go_home"), ("mode", "object_follow")]
    assert control.lease_deadline == clock() + 3


async def test_action_exits_follow_and_stays_idle(setup):
    control, ros, _ = setup
    lease = (await control.start_following())["lease_id"]
    assert (await control.perform_action("sit"))["ok"]
    assert ros.calls[-2:] == [("mode", "idle"), ("action", "sit")]
    assert ros.mode == "idle" and control.lease_id is None
    assert not (await control.renew_control_lease(lease))["ok"]


@pytest.mark.parametrize("action", ["missing", "../sit", "/puppypi_control/sit", "set_running"])
async def test_invalid_action_has_no_side_effect(setup, action):
    control, ros, _ = setup
    assert not (await control.perform_action(action))["ok"]
    assert ros.calls == []


async def test_live_discovery_and_unknown_connectivity(setup):
    control, ros, _ = setup
    ros.age = 9.0
    status = await control.get_robot_status()
    assert status["available_actions"] == ros.actions
    assert status["robot_connected"] is None
    assert status["target_observation_age_seconds"] == 9
    ros.actions.remove("wave")
    assert "wave" not in (await control.get_robot_status())["available_actions"]
    assert not (await control.perform_action("wave"))["ok"]
    ros.mode_error = "controller unavailable"
    status = await control.get_robot_status()
    assert status["mode"] is None and not status["ok"]
    assert ros.calls == []


async def test_status_does_not_renew_or_stop_expired_lease(setup):
    control, ros, clock = setup
    await control.start_following()
    deadline = control.lease_deadline
    clock.advance(4)
    status = await control.get_robot_status()
    assert not status["lease"]["active"]
    assert control.lease_deadline == deadline and ros.mode == "object_follow"


async def test_renew_and_expire_at_deadline(setup):
    control, ros, clock = setup
    lease = (await control.start_following())["lease_id"]
    clock.advance(2)
    assert (await control.renew_control_lease(lease))["ok"]
    clock.advance(2.9)
    await control.check_watchdog()
    assert ros.mode == "object_follow"
    clock.advance(0.1)
    await control.check_watchdog()
    assert ros.mode == "idle" and control.lease_id is None
    assert not (await control.renew_control_lease(lease))["ok"]


async def test_late_renewal_cannot_resurrect_follow(setup):
    control, ros, clock = setup
    lease = (await control.start_following())["lease_id"]
    clock.advance(3)
    assert not (await control.renew_control_lease(lease))["ok"]
    assert ros.mode == "idle"


async def test_wrong_lease_does_not_extend_deadline(setup):
    control, _, clock = setup
    await control.start_following()
    deadline = control.lease_deadline
    clock.advance(1)
    assert not (await control.renew_control_lease("wrong"))["ok"]
    assert control.lease_deadline == deadline


async def test_idle_failure_blocks_motion_and_retries_once_per_second(setup):
    control, ros, clock = setup
    await control.start_following()
    ros.idle_error = "controller unavailable"
    clock.advance(3)
    await control.check_watchdog()
    assert control.idle_required
    assert not (await control.start_following())["ok"]
    assert not (await control.perform_action("sit"))["ok"]
    count = len(ros.calls)
    clock.advance(0.9)
    await control.check_watchdog()
    assert len(ros.calls) == count
    ros.idle_error = None
    clock.advance(0.1)
    await control.check_watchdog()
    assert not control.idle_required and ros.mode == "idle"
    assert (await control.perform_action("sit"))["ok"]


async def test_stop_during_home_never_activates_follow(setup):
    control, ros, _ = setup
    ros.action_gate = asyncio.Event()
    operation = asyncio.create_task(control.start_following())
    await ros.action_entered.wait()
    assert (await asyncio.wait_for(control.stop(), 0.2))["ok"]
    assert not (await control.perform_action("wave"))["ok"]
    ros.action_gate.set()
    assert not (await operation)["ok"]
    assert ("mode", "object_follow") not in ros.calls


async def test_stop_while_switch_in_flight_finishes_idle(setup):
    control, ros, _ = setup
    ros.follow_gate = asyncio.Event()
    operation = asyncio.create_task(control.start_following())
    await ros.follow_entered.wait()
    stopped = asyncio.create_task(control.stop())
    await asyncio.sleep(0)
    ros.follow_gate.set()
    assert not (await operation)["ok"]
    assert (await stopped)["ok"] and ros.mode == "idle"


async def test_stop_during_discovery_prevents_action_dispatch(setup):
    control, ros, _ = setup
    ros.discovery_gate = asyncio.Event()
    operation = asyncio.create_task(control.perform_action("sit"))
    await asyncio.sleep(0)
    await control.stop()
    ros.discovery_gate.set()
    assert not (await operation)["ok"]
    assert ("action", "sit") not in ros.calls


async def test_single_lease_and_set_mode_aliases(setup):
    control, ros, _ = setup
    assert not (await control.set_mode("dance"))["ok"]
    assert ros.calls == []
    lease = (await control.set_mode("object_follow"))["lease_id"]
    assert not (await control.start_following())["ok"]
    await control.set_mode("idle")
    assert not (await control.renew_control_lease(lease))["ok"]


@pytest.mark.parametrize("failure", ["rosbridge not connected", RosError("timeout; completion unknown")])
async def test_action_failure_is_preserved_and_not_retried(setup, failure):
    control, ros, _ = setup
    ros.action_error = failure
    reply = await control.start_following()
    assert not reply["ok"] and str(failure) in reply["message"]
    assert ros.calls.count(("action", "go_home")) == 1
    assert ("mode", "object_follow") not in ros.calls


async def test_turn_goes_idle_then_turns_signed_and_stays_idle(setup):
    control, ros, _ = setup
    reply = await control.turn("left", 90)
    assert reply["ok"] and reply["mode"] == "idle"
    assert reply["direction"] == "left" and reply["degrees"] == 90 and reply["duration_sec"] == 2.25
    assert ros.calls == [("mode", "idle"), ("turn", 90)]
    assert (await control.turn("right", 45))["ok"]
    assert ros.calls[-1] == ("turn", -45)


async def test_walk_steps_map_to_configured_seconds(setup):
    control, ros, _ = setup
    reply = await control.walk("forward")
    assert reply["ok"] and reply["step"] == "normal" and reply["seconds"] == 3.0
    assert (await control.walk("backward", "little"))["seconds"] == 1.0
    assert ros.calls == [("mode", "idle"), ("walk", 3.0, False), ("mode", "idle"), ("walk", 1.0, True)]


@pytest.mark.parametrize("tool, direction, amount", [
    ("turn", "up", 90), ("turn", "left", 0), ("turn", "left", -90), ("turn", "left", True),
    ("walk", "left", "normal"), ("walk", "forward", "far"), ("walk", "forward", 2),
])
async def test_invalid_timed_motion_has_no_side_effect(setup, tool, direction, amount):
    control, ros, _ = setup
    assert not (await getattr(control, tool)(direction, amount))["ok"]
    assert ros.calls == []


async def test_turn_ends_follow_lease(setup):
    control, ros, _ = setup
    lease = (await control.start_following())["lease_id"]
    assert (await control.turn("left", 30))["ok"]
    assert ros.mode == "idle" and control.lease_id is None
    assert not (await control.renew_control_lease(lease))["ok"]


async def test_turn_while_busy_is_rejected(setup):
    control, ros, _ = setup
    ros.action_gate = asyncio.Event()
    first = asyncio.create_task(control.turn("left", 360))
    await ros.action_entered.wait()
    assert not (await control.walk("forward"))["ok"]
    ros.action_gate.set()
    assert (await first)["ok"]


async def test_person_stop_reason_is_reported_without_extra_stop(setup):
    control, ros, _ = setup
    ros.action_error = "stopped after 0.8 s: person within stop distance (area 0.55 >= 0.42)"
    reply = await control.walk("forward")
    assert not reply["ok"] and reply["message"] == ros.action_error
    assert ros.calls == [("mode", "idle"), ("walk", 3.0, False)]


async def test_obstacle_stop_reason_is_reported(setup):
    control, ros, _ = setup
    ros.action_error = "something is in front of me: object area 0.51 >= 0.42"
    reply = await control.walk("forward", "little")
    assert not reply["ok"] and reply["message"] == ros.action_error and reply["step"] == "little"


async def test_describe_returns_the_description_and_changes_nothing(setup):
    control, ros, _ = setup
    reply = await control.describe_scene()
    assert reply["ok"] and reply["description"] == "A white dog sits on green grass."
    assert reply["latency_sec"] == 2.51 and reply["question"] is None
    assert ros.calls == [("describe", "")] and ros.mode == "idle"


async def test_describe_passes_the_question_with_whitespace_normalized(setup):
    control, ros, _ = setup
    reply = await control.describe_scene("  is there a\tball   on the floor? ")
    assert reply["ok"] and reply["question"] == "is there a ball on the floor?"
    assert ros.calls == [("describe", "is there a ball on the floor?")]


@pytest.mark.parametrize("question", ["x" * 161, 42, None])
async def test_invalid_describe_question_is_rejected_before_ros(setup, question):
    control, ros, _ = setup
    assert not (await control.describe_scene(question))["ok"]
    assert ros.calls == []


async def test_describe_during_motion_is_rejected(setup):
    control, ros, _ = setup
    ros.action_gate = asyncio.Event()
    walk = asyncio.create_task(control.walk("forward"))
    await ros.action_entered.wait()
    reply = await control.describe_scene()
    assert not reply["ok"] and "in progress" in reply["message"]
    ros.action_gate.set()
    assert (await walk)["ok"]
    assert ("describe", "") not in ros.calls


async def test_motion_and_second_describe_are_rejected_while_describing(setup):
    control, ros, _ = setup
    ros.describe_gate = asyncio.Event()
    describe = asyncio.create_task(control.describe_scene())
    await ros.describe_entered.wait()
    assert (await control.get_robot_status())["describing"]
    walk = await control.walk("forward")
    assert not walk["ok"] and "Describing" in walk["message"]
    assert not (await control.describe_scene())["ok"]
    ros.describe_gate.set()
    assert (await describe)["ok"]
    assert not (await control.get_robot_status())["describing"]
    assert ros.calls == [("describe", "")]


async def test_describe_while_following_keeps_mode_and_lease(setup):
    control, ros, _ = setup
    lease = (await control.start_following())["lease_id"]
    calls = len(ros.calls)
    assert (await control.describe_scene())["ok"]
    assert ros.mode == "object_follow" and control.lease_id == lease
    assert ros.calls[calls:] == [("describe", "")]
    assert (await control.renew_control_lease(lease))["ok"]


@pytest.mark.parametrize("failure", ["describe unavailable: vlm_enabled is false", RosError("ROS timeout")])
async def test_describe_failure_is_reported_without_stopping(setup, failure):
    control, ros, _ = setup
    lease = (await control.start_following())["lease_id"]
    ros.describe_error = failure
    reply = await control.describe_scene()
    assert not reply["ok"] and reply["message"] == str(failure)
    assert ros.mode == "object_follow" and control.lease_id == lease and not control.describing
