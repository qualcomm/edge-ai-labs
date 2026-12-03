import math
import re

import pytest

from puppypi_driver.mapping import (
    GO_HOME,
    HIWONDER_MAX_LINEAR_CM_S,
    HIWONDER_MAX_YAW_RATE,
    SETBOOL_COMMANDS,
    STOP,
    TRIGGER_COMMANDS,
    twist_to_puppy_velocity,
)

DEFAULTS = dict(
    linear_scale_cm_s=16.0,
    max_linear_cm_s=25.0,
    angular_scale_rad_s=1.0,
    max_yaw_rate=0.7,
    deadband=0.01,
)


def test_zero_twist_is_stop():
    assert twist_to_puppy_velocity(0.0, 0.0, **DEFAULTS) == STOP
    assert STOP.is_stop


def test_forward_is_proportional():
    # robot_controller's default forward_linear_x (0.5) is dropped by
    # Hiwonder's /cmd_vel handler; here it becomes 8 cm/s.
    assert twist_to_puppy_velocity(0.5, 0.0, **DEFAULTS).x == pytest.approx(8.0)
    assert twist_to_puppy_velocity(1.0, 0.0, **DEFAULTS).x == pytest.approx(16.0)


def test_backward_and_turn_signs():
    assert twist_to_puppy_velocity(-0.5, 0.0, **DEFAULTS).x == pytest.approx(-8.0)
    assert twist_to_puppy_velocity(0.0, 0.5, **DEFAULTS).yaw_rate == pytest.approx(0.5)
    assert twist_to_puppy_velocity(0.0, -0.5, **DEFAULTS).yaw_rate == pytest.approx(-0.5)


def test_clamped_to_params():
    command = twist_to_puppy_velocity(10.0, -10.0, **DEFAULTS)
    assert command.x == pytest.approx(25.0)
    assert command.yaw_rate == pytest.approx(-0.7)


def test_clamped_to_hiwonder_limits_even_if_params_exceed():
    params = dict(DEFAULTS, max_linear_cm_s=100.0, max_yaw_rate=5.0)
    command = twist_to_puppy_velocity(10.0, 10.0, **params)
    assert command.x == pytest.approx(HIWONDER_MAX_LINEAR_CM_S)
    assert command.yaw_rate == pytest.approx(HIWONDER_MAX_YAW_RATE)
    assert HIWONDER_MAX_YAW_RATE < math.radians(51)


def test_deadband():
    assert twist_to_puppy_velocity(0.005, -0.01, **DEFAULTS) == STOP


def test_message_has_no_lateral():
    msg = twist_to_puppy_velocity(0.5, 0.2, **DEFAULTS).to_message()
    assert msg == {"x": pytest.approx(8.0), "y": 0.0, "yaw_rate": pytest.approx(0.2)}


# --- /puppypi_control/* mapping --------------------------------------------

# A ROS 2 name token: letter or underscore first, then alphanumerics/underscore.
ROS_NAME_TOKEN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def test_command_names_are_valid_ros_names():
    for name in list(TRIGGER_COMMANDS) + list(SETBOOL_COMMANDS):
        assert ROS_NAME_TOKEN.match(name), name


def test_trigger_and_setbool_names_do_not_overlap():
    assert not set(TRIGGER_COMMANDS) & set(SETBOOL_COMMANDS)


def test_go_home_maps_to_backend_go_home():
    assert TRIGGER_COMMANDS["go_home"] == GO_HOME
    assert GO_HOME.service == "/puppy_control/go_home"
    assert GO_HOME.service_type == "std_srvs/srv/Empty"


def test_action_groups_wait_and_use_d6ac_files():
    for name, backend in TRIGGER_COMMANDS.items():
        if name == "go_home":
            continue
        assert backend.service == "/puppy_control/runActionGroup", name
        assert backend.service_type == "puppy_control_msgs/srv/SetRunActionName", name
        assert backend.args["wait"] is True, name
        assert backend.args["name"].endswith(".d6ac"), name
        assert "/" not in backend.args["name"], name


def test_renamed_action_groups():
    assert TRIGGER_COMMANDS["two_legs_stand"].args["name"] == "2_legs_stand.d6ac"
    assert TRIGGER_COMMANDS["push_up"].args["name"] == "push-up.d6ac"
    assert TRIGGER_COMMANDS["sit"].args["name"] == "sit.d6ac"


def test_setbool_commands_forward_to_same_named_backend_service():
    for name, backend_service in SETBOOL_COMMANDS.items():
        assert backend_service == f"/puppy_control/{name}"
