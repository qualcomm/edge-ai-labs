---
name: ventuno-puppypi-startup
description: Set up or activate the VENTUNO Q PuppyPi Python and ROS environment, then verify detector-only startup. Use for fresh setup, startup instructions, or readiness checks; stop before robot drivers or movement.
---

# VENTUNO Q PuppyPi startup

Work from this repository's root. Keep legacy checkouts read-only. Do not assume
activation creates an environment or builds ROS packages. For an instructions-only
request, provide commands without executing them.

## Choose the necessary path

Confirm VENTUNO Q, Python 3.12, and ROS Jazzy availability when not already known.
On the board, identify it through `/sys/firmware/devicetree/base/compatible`:
`arduino,monza` is VENTUNO Q. If prerequisites are missing, report them; this
workflow does not install ROS, provision the Pi, or flash firmware.

Fresh setup (the existing build scripts expect the repository-root `.venv`):

```bash
source /opt/ros/jazzy/setup.bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r platforms/ventuno_q/requirements.txt
./common/ros/build.sh
./applications/robotics/puppypi/ros/build.sh
source applications/robotics/puppypi/ros/install/setup.bash
```

Existing installation, in each fresh terminal:

```bash
source /opt/ros/jazzy/setup.bash
source .venv/bin/activate
source applications/robotics/puppypi/ros/install/setup.bash
```

Use [requirements](../../../platforms/ventuno_q/requirements.txt) and the two
build scripts as the implementation source of truth. Do not reinstall or rebuild
a verified installation merely to activate it; never silently reuse another
checkout's environment. Do not delete an existing environment for a fresh test.

## Verify and stop

Check `sys.executable`, `ventuno_inference.__file__`, and `ros2 pkg prefix` for
`object_detector`, `robot_controller`, and `puppypi_driver`: they must resolve
inside this checkout. Check model/runner paths before loading models.

When detector-only hardware validation is requested, with the driver stopped:

```bash
ros2 run object_detector object_detector --ros-args \
  --params-file applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml \
  -p debug_stream_port:=8090
```

Ask the user to confirm the camera/depth view at `http://<ventuno-ip>:8090/`,
freshness, and inference timing. Stop at this checkpoint. Do not start the
controller, driver, follow launch, or any pose/motion service. The live driver's
startup `go_home` moves the robot.

Read [troubleshooting](references/troubleshooting.md) only for failed checks.
Report verified steps, remaining prerequisites, and the next checkpoint briefly.
