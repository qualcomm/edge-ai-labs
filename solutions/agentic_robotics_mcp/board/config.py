"""Small environment-based configuration for the board process."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    control_namespace: str = "/puppypi_control"
    controller_namespace: str = "/robot_controller"
    # object_detector's InternVL3 scene description (robot_controller_interfaces/srv/Describe).
    describe_service: str = "/object_detector/describe"
    service_timeout: float = 3.0
    action_timeout: float = 40.0
    # A describe takes about 2.5-6 s on the board; well inside the client's 50 s read timeout.
    describe_timeout: float = 30.0
    # The detector's vlm_seq_len (384) also holds the ~260-token image, so a long question
    # leaves little room for the answer.
    describe_question_max_chars: int = 160
    lease_seconds: float = 3.0
    # walk(step): "move forward" walks for walk_normal_seconds, "a little closer" for walk_little_seconds.
    walk_normal_seconds: float = 3.0
    walk_little_seconds: float = 1.0
    watchdog_interval: float = 0.1
    idle_retry_interval: float = 1.0
    port: int = 8000
    # Longer than a person's pause between commands: uvicorn's 5s default closes
    # idle connections just as the next tool call is being written to them.
    http_keepalive_seconds: int = 300

    @classmethod
    def from_env(cls):
        config = cls(
            control_namespace=os.getenv("ROBOT_CONTROL_NAMESPACE", "/puppypi_control"),
            controller_namespace=os.getenv("ROBOT_CONTROLLER_NAMESPACE", "/robot_controller"),
            describe_service=os.getenv("ROBOT_DESCRIBE_SERVICE", "/object_detector/describe"),
            port=int(os.getenv("BRIDGE_PORT", "8000")),
        )
        for namespace in (config.control_namespace, config.controller_namespace, config.describe_service):
            if not namespace.startswith("/") or namespace == "/" or "//" in namespace:
                raise ValueError("ROS namespaces and service names must be absolute, non-root names")
        if not 1 <= config.port <= 65535:
            raise ValueError("BRIDGE_PORT must be between 1 and 65535")
        return config

