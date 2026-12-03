from dataclasses import dataclass

# puppy_control's VelocityFun silently ignores anything outside these limits
# (|x| > 35 cm/s, y != 0, |yaw_rate| > 51 deg/s), so the driver clamps to them.
HIWONDER_MAX_LINEAR_CM_S = 35.0
HIWONDER_MAX_YAW_RATE = 0.89  # rad/s, just under radians(51)


@dataclass(frozen=True)
class PuppyVelocity:
    x: float         # cm/s, forward positive
    yaw_rate: float  # rad/s, counter-clockwise positive

    @property
    def is_stop(self) -> bool:
        return self.x == 0.0 and self.yaw_rate == 0.0

    def to_message(self) -> dict:
        # puppy_control_msgs/Velocity {float32 x, y, yaw_rate}; lateral y is unsupported.
        return {"x": self.x, "y": 0.0, "yaw_rate": self.yaw_rate}


STOP = PuppyVelocity(x=0.0, yaw_rate=0.0)


@dataclass(frozen=True)
class BackendCall:
    service: str       # puppy_control service on the Pi
    service_type: str  # its ROS 2 type, as rosbridge expects it
    args: dict


GO_HOME = BackendCall("/puppy_control/go_home", "std_srvs/srv/Empty", {})


def action_group(file_name: str) -> BackendCall:
    # wait=True: the backend call returns once the action has finished.
    return BackendCall("/puppy_control/runActionGroup",
                       "puppy_control_msgs/srv/SetRunActionName",
                       {"name": file_name, "wait": True})


# /puppypi_control/<name> (std_srvs/Trigger) -> backend call.
# Keep in sync with "PuppyPi control API" in puppypi/README.md.
TRIGGER_COMMANDS = {
    "go_home": GO_HOME,
    "stand": action_group("stand.d6ac"),
    "sit": action_group("sit.d6ac"),
    "lie_down": action_group("lie_down.d6ac"),
    "look_down": action_group("look_down.d6ac"),
    "bow": action_group("bow.d6ac"),
    "wave": action_group("wave.d6ac"),
    "nod": action_group("nod.d6ac"),
    "shake_head": action_group("shake_head.d6ac"),
    "shake_hands": action_group("shake_hands.d6ac"),
    "stretch": action_group("stretch.d6ac"),
    "push_up": action_group("push-up.d6ac"),
    "pee": action_group("pee.d6ac"),
    "moonwalk": action_group("moonwalk.d6ac"),
    "spacewalk": action_group("spacewalk.d6ac"),
    "boxing": action_group("boxing.d6ac"),
    "jump": action_group("jump.d6ac"),
    "kick_ball_left": action_group("kick_ball_left.d6ac"),
    "kick_ball_right": action_group("kick_ball_right.d6ac"),
    "two_legs_stand": action_group("2_legs_stand.d6ac"),
}

# /puppypi_control/<name> (std_srvs/SetBool) -> backend std_srvs/SetBool service.
SETBOOL_COMMANDS = {
    "set_running": "/puppy_control/set_running",
    "set_self_balancing": "/puppy_control/set_self_balancing",
    "set_mark_time": "/puppy_control/set_mark_time",
}
BACKEND_SETBOOL_TYPE = "std_srvs/srv/SetBool"


def clamp(value: float, limit: float) -> float:
    return max(-limit, min(limit, value))


def apply_deadband(value: float, deadband: float) -> float:
    return 0.0 if abs(value) <= deadband else value


def twist_to_puppy_velocity(linear_x: float,
                            angular_z: float,
                            linear_scale_cm_s: float,
                            max_linear_cm_s: float,
                            angular_scale_rad_s: float,
                            max_yaw_rate: float,
                            deadband: float) -> PuppyVelocity:
    linear_x = apply_deadband(linear_x, deadband)
    angular_z = apply_deadband(angular_z, deadband)

    max_linear_cm_s = min(max_linear_cm_s, HIWONDER_MAX_LINEAR_CM_S)
    max_yaw_rate = min(max_yaw_rate, HIWONDER_MAX_YAW_RATE)

    return PuppyVelocity(
        x=clamp(linear_x * linear_scale_cm_s, max_linear_cm_s),
        yaw_rate=clamp(angular_z * angular_scale_rad_s, max_yaw_rate),
    )
