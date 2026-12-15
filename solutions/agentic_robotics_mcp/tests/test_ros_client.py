import asyncio
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from board.config import Config
from board.control import RosError
from board.ros_client import RosClient, discover_trigger_names


def test_discovery_filters_namespace_depth_and_type():
    services = [
        ("/puppypi_control/sit", ["std_srvs/srv/Trigger"]),
        ("/puppypi_control/go_home", ["std_srvs/srv/Trigger"]),
        ("/puppypi_control/set_running", ["std_srvs/srv/SetBool"]),
        ("/puppypi_control/nested/wave", ["std_srvs/srv/Trigger"]),
        ("/puppypi_control_other/wave", ["std_srvs/srv/Trigger"]),
        ("/elsewhere/wave", ["std_srvs/srv/Trigger"]),
        ("/puppypi_control/", ["std_srvs/srv/Trigger"]),
    ]
    assert discover_trigger_names(services, "/puppypi_control/") == ["go_home", "sit"]


def client_fixture(ready=True):
    ros = RosClient.__new__(RosClient)
    ros.config = Config(service_timeout=0.05)
    future = Future()
    removed = []
    client = SimpleNamespace(
        srv_name="/test", service_is_ready=lambda: ready,
        call_async=lambda request: future, remove_pending_request=removed.append,
    )
    return ros, client, future, removed


async def test_ros_future_completes_from_executor_thread():
    ros, client, future, _ = client_fixture()
    pending = asyncio.create_task(ros._call(client, object(), 1))
    await asyncio.to_thread(future.set_result, "reply")
    assert await pending == "reply"


async def test_ros_timeout_does_not_claim_cancellation():
    ros, client, future, removed = client_fixture()
    with pytest.raises(RosError, match="completion is unknown"):
        await ros._call(client, object(), 0.01)
    assert removed == [future] and not future.cancelled()
    future.set_result("late reply")
    await asyncio.sleep(0)


async def test_ros_unavailable():
    ros, client, future, _ = client_fixture(ready=False)
    with pytest.raises(RosError, match="unavailable"):
        await ros._call(client, object(), 0.01)
    assert not future.done()


async def test_ros_future_failure():
    ros, client, future, _ = client_fixture()
    future.set_exception(RuntimeError("broken link"))
    with pytest.raises(RosError, match="broken link"):
        await ros._call(client, object(), 1)


async def test_stop_during_dds_readiness_wait_prevents_dispatch():
    ros, client, future, _ = client_fixture()
    ready = False
    current = True
    dispatched = []
    client.service_is_ready = lambda: ready
    client.call_async = lambda request: dispatched.append(request) or future
    pending = asyncio.create_task(ros._call(client, object(), 1, guard=lambda: current))
    await asyncio.sleep(0)
    current = False
    ready = True
    with pytest.raises(RosError, match="interrupted"):
        await pending
    assert dispatched == []


async def test_ros_readiness_exception_is_a_reportable_failure():
    ros, client, _, _ = client_fixture()

    def broken():
        raise RuntimeError("ROS context failed")

    client.service_is_ready = broken
    with pytest.raises(RosError, match="ROS context failed"):
        await ros._call(client, object(), 1)
