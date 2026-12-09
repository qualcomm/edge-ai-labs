"""The only ROS-dependent module. Never publishes robot commands."""

import asyncio
import threading
import time

from board.config import Config
from board.control import RosError

TRIGGER_TYPE = "std_srvs/srv/Trigger"


def discover_trigger_names(services, namespace):
    prefix = namespace.rstrip("/") + "/"
    return sorted({
        name[len(prefix):]
        for name, types in services
        if name.startswith(prefix) and TRIGGER_TYPE in types
        and name[len(prefix):] and "/" not in name[len(prefix):]
    })


class RosClient:
    def __init__(self, config=None):
        import rclpy
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.node import Node
        from robot_controller_interfaces.srv import Describe, GetMode, SwitchMode, Turn, Walk
        from std_msgs.msg import Float32
        from std_srvs.srv import Trigger

        self.config = config or Config()
        self.context = Context()
        rclpy.init(context=self.context)
        self.node = Node("robot_agent_bridge", context=self.context)
        self.trigger_type = Trigger
        self.get_mode_type = GetMode
        self.switch_mode_type = SwitchMode
        self.turn_type = Turn
        self.walk_type = Walk
        self.describe_type = Describe
        namespace = self.config.controller_namespace.rstrip("/")
        self.get_client = self.node.create_client(GetMode, namespace + "/get_mode")
        self.switch_client = self.node.create_client(SwitchMode, namespace + "/switch_mode")
        # Timed motions: the controller publishes the Twists; this bridge only asks.
        self.turn_client = self.node.create_client(Turn, namespace + "/turn")
        self.walk_client = self.node.create_client(Walk, namespace + "/walk")
        # Scene description: InternVL3 in object_detector, on its latest camera frame.
        self.describe_client = self.node.create_client(Describe, self.config.describe_service)
        self.action_clients = {}
        self.observation_lock = threading.Lock()
        self.last_observation = None
        self.subscription = self.node.create_subscription(
            Float32, "/detections/target_x", self._observe, 10
        )
        self.executor = SingleThreadedExecutor(context=self.context)
        self.executor.add_node(self.node)
        self.thread = threading.Thread(target=self.executor.spin, name="ros-executor", daemon=True)
        self.thread.start()

    def _observe(self, _message):
        with self.observation_lock:
            self.last_observation = time.monotonic()

    def observation_age(self):
        with self.observation_lock:
            return None if self.last_observation is None else time.monotonic() - self.last_observation

    def _service_graph(self):
        try:
            return self.node.get_service_names_and_types()
        except Exception as exc:
            raise RosError(f"ROS discovery failed: {exc}") from exc

    async def discover_actions(self):
        deadline = time.monotonic() + self.config.service_timeout
        while True:
            names = discover_trigger_names(
                self._service_graph(), self.config.control_namespace
            )
            if names or time.monotonic() >= deadline:
                return names
            await asyncio.sleep(0.05)

    async def _call(self, client, request, timeout, *, guard=None):
        try:
            return await self._call_impl(client, request, timeout, guard=guard)
        except RosError:
            raise
        except Exception as exc:
            raise RosError(f"ROS request failed: {exc}") from exc

    async def _call_impl(self, client, request, timeout, *, guard=None):
        deadline = time.monotonic() + timeout
        # Discovery must not consume the longer action-completion allowance.
        ready_deadline = min(deadline, time.monotonic() + self.config.service_timeout)
        while not client.service_is_ready():
            if time.monotonic() >= ready_deadline:
                raise RosError(f"ROS service unavailable: {client.srv_name}")
            await asyncio.sleep(0.05)
        if guard is not None and not guard():
            raise RosError("Operation interrupted before ROS dispatch")
        loop = asyncio.get_running_loop()
        completed = loop.create_future()
        try:
            ros_future = client.call_async(request)
        except Exception as exc:
            raise RosError(f"ROS request failed: {exc}") from exc

        def deliver(future):
            if completed.done():
                return
            try:
                reply = future.result()
                if reply is None:
                    raise RosError("ROS request ended without a response; completion is unknown")
                completed.set_result(reply)
            except Exception as exc:
                completed.set_exception(RosError(f"ROS request failed: {exc}"))

        def done(future):
            if not loop.is_closed():
                loop.call_soon_threadsafe(deliver, future)

        ros_future.add_done_callback(done)
        try:
            return await asyncio.wait_for(completed, max(0, deadline - time.monotonic()))
        except TimeoutError as exc:
            raise RosError(f"ROS timeout: {client.srv_name}; completion is unknown; do not retry automatically") from exc
        finally:
            # Removing our pending reply does not cancel a dispatched robot action.
            if not ros_future.done():
                client.remove_pending_request(ros_future)

    async def get_mode(self):
        reply = await self._call(self.get_client, self.get_mode_type.Request(), self.config.service_timeout)
        return {"active_mode": reply.active_mode or None, "available_modes": list(reply.available_modes)}

    async def switch_mode(self, mode, *, guard=None):
        request = self.switch_mode_type.Request()
        request.mode = mode
        reply = await self._call(self.switch_client, request, self.config.service_timeout, guard=guard)
        return {"success": reply.success, "message": reply.message, "active_mode": reply.active_mode}

    async def perform_action(self, action, *, guard=None):
        # Validate against the graph again; arbitrary service names cannot be supplied.
        names = discover_trigger_names(self._service_graph(), self.config.control_namespace)
        if action not in names:
            raise RosError(f"Action is no longer available: {action}")
        if action not in self.action_clients:
            self.action_clients[action] = self.node.create_client(
                self.trigger_type, self.config.control_namespace.rstrip("/") + "/" + action
            )
        client = self.action_clients[action]
        # New DDS clients can take time to become ready even after graph discovery.
        # Check the operation generation after that wait, immediately before dispatch.
        reply = await self._call(client, self.trigger_type.Request(), self.config.action_timeout, guard=guard)
        return {"success": reply.success, "message": reply.message}

    async def turn(self, degrees, *, guard=None):
        request = self.turn_type.Request()
        request.degrees = float(degrees)
        reply = await self._call(self.turn_client, request, self.config.action_timeout, guard=guard)
        return {"success": reply.success, "message": reply.message, "duration_sec": reply.duration_sec}

    async def walk(self, seconds, backward, *, guard=None):
        request = self.walk_type.Request()
        request.seconds = float(seconds)
        request.backward = bool(backward)
        reply = await self._call(self.walk_client, request, self.config.action_timeout, guard=guard)
        return {"success": reply.success, "message": reply.message}

    async def describe(self, prompt):
        request = self.describe_type.Request()
        request.prompt = prompt
        reply = await self._call(self.describe_client, request, self.config.describe_timeout)
        return {"success": reply.success, "message": reply.message,
                "description": reply.description, "latency_sec": reply.latency_sec}

    def close(self):
        self.executor.shutdown(timeout_sec=3.0)
        self.thread.join(timeout=3.0)
        self.node.destroy_node()
        self.context.try_shutdown()

