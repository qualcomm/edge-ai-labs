import threading
import time

import rclpy
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

import roslibpy
from roslibpy.comm.comm_autobahn import AutobahnRosBridgeClientFactory

from geometry_msgs.msg import Twist
from std_srvs.srv import SetBool, Trigger
from .mapping import (
    BACKEND_SETBOOL_TYPE,
    SETBOOL_COMMANDS,
    STOP,
    TRIGGER_COMMANDS,
    BackendCall,
    twist_to_puppy_velocity,
)

VELOCITY_TYPE = "puppy_control_msgs/msg/Velocity"


class PuppyPiDriver(Node):

    def __init__(self):
        super().__init__("puppypi_driver")

        self.declare_parameter("cmd_vel_topic", "/cmd_vel")
        # No default: the Pi's address lives only in config/puppypi.yaml.
        self.declare_parameter("rosbridge_host", "")
        self.declare_parameter("rosbridge_port", 9090)
        self.declare_parameter("rosbridge_max_reconnect_delay_sec", 5.0)
        self.declare_parameter("velocity_topic", "/puppy_control/velocity")
        self.declare_parameter("linear_scale_cm_s", 16.0)
        self.declare_parameter("max_linear_cm_s", 25.0)
        self.declare_parameter("angular_scale_rad_s", 1.0)
        self.declare_parameter("max_yaw_rate", 0.7)
        self.declare_parameter("deadband", 0.01)
        # Trigger command run once rosbridge first connects ("" = none).
        self.declare_parameter("startup_command", "")
        self.declare_parameter("heartbeat_hz", 10.0)
        self.declare_parameter("cmd_timeout_sec", 0.5)
        self.declare_parameter("control_namespace", "/puppypi_control")
        self.declare_parameter("action_timeout_sec", 35.0)

        self.last_command = STOP
        self.last_cmd_time = None
        self.timed_out = True

        # Services run on their own executor threads so a long action does
        # not block /cmd_vel or the heartbeat; this lock guards shared state.
        self.state_lock = threading.Lock()
        self.action_running = None

        self.startup_command = self.get_parameter("startup_command").value
        if self.startup_command and self.startup_command not in TRIGGER_COMMANDS:
            raise ValueError(
                    f"startup_command '{self.startup_command}' is not a Trigger command; "
                    f"use one of: {', '.join(TRIGGER_COMMANDS)}"
                    )

        self._connect_rosbridge()

        self.cmd_vel_subscription = self.create_subscription(
                Twist,
                self.get_parameter("cmd_vel_topic").value,
                self.cmd_vel_callback,
                10
                )

        heartbeat_hz = self.get_parameter("heartbeat_hz").value
        self.heartbeat_timer = self.create_timer(1.0 / heartbeat_hz, self.heartbeat)

        self._create_control_services()

        # A leftover `ros2 run` next to the launch's driver doubles every
        # command and action. First check after discovery has had time.
        self.duplicate_check_timer = self.create_timer(3.0, self.check_duplicate_drivers)

        self.get_logger().info("PuppyPi driver started")

    def check_duplicate_drivers(self):
        self.duplicate_check_timer.timer_period_ns = int(10e9)
        count = sum(1 for name, _ in self.get_node_names_and_namespaces()
                    if name == self.get_name())
        if count > 1:
            self.get_logger().error(
                    f"{count} {self.get_name()} nodes running; every command and action "
                    f"runs {count} times. Stop the extra one (ros2 node list)")

    def _connect_rosbridge(self):
        host = self.get_parameter("rosbridge_host").value
        port = self.get_parameter("rosbridge_port").value

        if not host:
            raise ValueError(
                    "rosbridge_host is not set. Launch with follow.launch.py, or pass "
                    "--params-file $(ros2 pkg prefix puppypi_driver)"
                    "/share/puppypi_driver/config/puppypi.yaml"
                    )

        # Twisted's default back-off grows to an hour; keep retries tight.
        AutobahnRosBridgeClientFactory.set_max_delay(
                self.get_parameter("rosbridge_max_reconnect_delay_sec").value
                )

        self.ros = roslibpy.Ros(host=host, port=port)
        self._on_close = lambda *_: self.get_logger().warning(
                f"rosbridge {host}:{port} disconnected, reconnecting")
        self.ros.on("close", self._on_close)
        self.ros.on_ready(lambda *_: self._on_first_connect(host, port))

        self.velocity_topic = roslibpy.Topic(
                self.ros,
                self.get_parameter("velocity_topic").value,
                VELOCITY_TYPE,
                queue_size=1
                )

        try:
            self.ros.run(timeout=10)
        except Exception as exc:
            # The reactor keeps retrying in the background.
            self.get_logger().error(f"rosbridge {host}:{port} not reachable yet: {exc}")

    def _on_first_connect(self, host, port):
        # roslibpy runs this once, in its own thread, so blocking is fine.
        self.get_logger().info(f"rosbridge {host}:{port} connected")
        if self.startup_command:
            self.run_trigger(self.startup_command, TRIGGER_COMMANDS[self.startup_command])

    def _create_control_services(self):
        namespace = self.get_parameter("control_namespace").value.rstrip("/")
        group = ReentrantCallbackGroup()
        self.control_services = []

        for name, backend in TRIGGER_COMMANDS.items():
            self.control_services.append(self.create_service(
                    Trigger,
                    f"{namespace}/{name}",
                    lambda request, response, name=name, backend=backend:
                        self.trigger_callback(name, backend, response),
                    callback_group=group
                    ))

        for name, backend_service in SETBOOL_COMMANDS.items():
            self.control_services.append(self.create_service(
                    SetBool,
                    f"{namespace}/{name}",
                    lambda request, response, name=name, backend_service=backend_service:
                        self.setbool_callback(name, backend_service, request, response),
                    callback_group=group
                    ))

        self.get_logger().info(
                f"{len(self.control_services)} control services under {namespace}/")

    def trigger_callback(self, name, backend: BackendCall, response):
        response.success, response.message = self.run_trigger(name, backend)
        return response

    def run_trigger(self, name, backend: BackendCall):
        with self.state_lock:
            if self.action_running is not None:
                return False, f"action running: {self.action_running}"
            if not self.ros.is_connected:
                return False, "rosbridge not connected"
            self.action_running = name
            # Discrete commands take over from walking.
            self.last_command = STOP
            self.timed_out = True
        self.send(STOP)

        self.get_logger().info(f"{name} -> {backend.service} {backend.args}")
        try:
            success, message = self.call_backend(backend)
        finally:
            with self.state_lock:
                self.action_running = None

        self.get_logger().info(f"{name} {'done' if success else 'failed'}: {message}")
        return success, message

    def setbool_callback(self, name, backend_service, request, response):
        backend = BackendCall(backend_service, BACKEND_SETBOOL_TYPE, {"data": request.data})
        if not self.ros.is_connected:
            response.success, response.message = False, "rosbridge not connected"
        else:
            self.get_logger().info(f"{name} -> {backend.service} {backend.args}")
            response.success, response.message = self.call_backend(backend)
        self.get_logger().info(
                f"{name}({request.data}) {'done' if response.success else 'failed'}: "
                f"{response.message}")
        return response

    def call_backend(self, backend: BackendCall):
        """Call a puppy_control service over rosbridge; block this thread until it replies."""
        done = threading.Event()
        result = {}

        def on_reply(reply):
            result["reply"] = reply
            done.set()

        def on_error(error):
            result["error"] = error
            done.set()

        service = roslibpy.Service(self.ros, backend.service, backend.service_type)
        service.call(roslibpy.ServiceRequest(backend.args), on_reply, on_error)

        timeout = self.get_parameter("action_timeout_sec").value
        if not done.wait(timeout):
            return False, f"no reply from {backend.service} within {timeout:.0f}s"
        if "error" in result:
            return False, f"{backend.service} failed: {result['error']}"

        reply = result["reply"]
        # std_srvs/Empty replies with {}; SetBool/SetRunActionName carry success.
        return bool(reply.get("success", True)), reply.get("message", "") or "ok"

    def cmd_vel_callback(self, msg: Twist):
        if self.action_running is not None:
            self.get_logger().warning(
                    f"action '{self.action_running}' running, cmd_vel ignored",
                    throttle_duration_sec=2.0)
            return

        command = twist_to_puppy_velocity(
                msg.linear.x,
                msg.angular.z,
                self.get_parameter("linear_scale_cm_s").value,
                self.get_parameter("max_linear_cm_s").value,
                self.get_parameter("angular_scale_rad_s").value,
                self.get_parameter("max_yaw_rate").value,
                self.get_parameter("deadband").value,
                )

        with self.state_lock:
            changed = command != self.last_command
            self.last_command = command
            self.last_cmd_time = self.get_clock().now()
            self.timed_out = False

        if changed:
            self.send(command)
            self.get_logger().info(
                    f"linear.x={msg.linear.x:.2f},"
                    f"angular.z={msg.angular.z:.2f} "
                    f"-> x={command.x:.1f}cm/s, yaw_rate={command.yaw_rate:.2f}rad/s"
                    )

    def heartbeat(self):
        with self.state_lock:
            if self.timed_out or self.last_cmd_time is None:
                return

            cmd_timeout_sec = self.get_parameter("cmd_timeout_sec").value
            elapsed = (self.get_clock().now() - self.last_cmd_time).nanoseconds / 1e9

            if elapsed > cmd_timeout_sec:
                self.timed_out = True
                was_moving = not self.last_command.is_stop
                self.last_command = STOP
                command = STOP
            elif not self.last_command.is_stop:
                # A stop is sent once; only motion is refreshed.
                was_moving = False
                command = self.last_command
            else:
                return

        if was_moving:
            self.get_logger().warning(f"No cmd_vel for {elapsed:.2f}s, sending stop")
        self.send(command)

    def send(self, command):
        # Publishing while disconnected would queue the message and replay a
        # stale command on reconnect, so drop it instead.
        if not self.ros.is_connected:
            self.get_logger().warning("rosbridge not connected, command dropped",
                                      throttle_duration_sec=2.0)
            return
        self.velocity_topic.publish(roslibpy.Message(command.to_message()))

    def shutdown(self):
        self.send(STOP)
        # publish() hands off to the reactor thread; let the stop flush first.
        time.sleep(0.3)
        self.ros.off("close", self._on_close)
        self.ros.terminate()


def main(args=None):
    rclpy.init(args=args)

    try:
        node = PuppyPiDriver()
    except ValueError as exc:
        rclpy.logging.get_logger("puppypi_driver").fatal(str(exc))
        rclpy.try_shutdown()
        return 1

    executor = MultiThreadedExecutor()
    executor.add_node(node)

    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
