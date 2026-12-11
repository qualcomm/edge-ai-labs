# PuppyPi Pro

Hiwonder PuppyPi Pro person-following, driven from the Ventuno Q. The Ventuno
runs perception and control; the PuppyPi's own Raspberry Pi 5 keeps running
Hiwonder's gait engine (`puppy_control`), in the ROS 2 (Humble) version that
Hiwonder ships but leaves switched off at boot.

> **Hardware warning.** Commands from this stack make the dog walk. Run motion
> tests with the dog lifted or on a clear floor. The Pi watchdog that stops the
> dog on a Wi-Fi drop runs as part of the Pi's ROS 2 stack.

## Quick Start

Run the driver and send one command to watch the dog walk.

> First time on this Ventuno? Do [shared ROS workspace setup](../../../common/ros/README.md) once, then come back.
> The PuppyPi must be powered on and on the same Wi-Fi as the Ventuno, and the
> dog on a clear floor.

### Startup

From the `edge-ai-labs` repository root, run these commands in each Ventuno terminal.

```bash
# ROS 2 Jazzy
source /opt/ros/jazzy/setup.bash

# Project environment
source .venv/bin/activate

# PuppyPi overlay
source applications/robotics/puppypi/ros/install/setup.bash
```

> The PuppyPi overlay chains in `common/ros` and `/opt/ros/jazzy`.

### Set the Pi's address

Only when the Pi's IP changes (e.g. new Wi-Fi). Edit two lines in
`applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml`:

```yaml
rosbridge_host: "192.168.1.191"
```
```yaml
camera_source: "http://192.168.1.191:8080/stream?topic=/image_raw&type=mjpeg&quality=80"
```

No rebuild needed.

### Switch the Pi to ROS 2

Skip this step if the Pi is already running the ROS 2 stack.

Once per Pi power-on: the Pi always boots into Hiwonder's ROS 1 stack.

```bash
ssh pi@192.168.1.191 bash /home/pi/docker_ros2/tmp/ventuno/use_ros2.sh
```

Wait for:

```text
ROS 2 puppy_control + rosbridge :9090 up
camera stream http://192.168.1.191:8080/stream?topic=/image_raw
```

Open the camera URL in a browser to see what the dog sees. `use_ros2.sh
camera:=false` starts the stack without the camera.


### Run

**Terminal 1 — driver**

```bash
ros2 run puppypi_driver puppypi_driver --ros-args \
    --params-file applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml
```

Wait for:

```text
[puppypi_driver]: rosbridge 192.168.1.191:9090 connected
```

**Optional — stream object detection and depth**

In a separate terminal with the same startup environment, run:

```bash
ros2 run object_detector object_detector --ros-args \
    --params-file applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml \
    -p debug_stream_port:=8090
```

Open `http://<ventuno-ip>:8090/` to see RF-DETR detections and the Depth Anything map.
Use your Ventuno's IP address. If port `8090` is in use, choose a free port on
the Ventuno and use the same port in the command and browser URL.

**Terminal 2 — move the dog**

Put it in a walking-ready pose first:

```bash
ros2 service call /puppypi_control/go_home std_srvs/srv/Trigger
```

Walk forward for 2 seconds:

```bash
ros2 topic pub --times 10 -r 5 /cmd_vel geometry_msgs/msg/Twist "{linear: {x: 0.5}}"
```

Turn left for 2 seconds:

```bash
ros2 topic pub --times 10 -r 5 /cmd_vel geometry_msgs/msg/Twist "{angular: {z: 0.5}}"
```

Turn by an angle, or walk for a time (`robot_controller` must be in `idle`
mode; each call returns once the motion is done or something stopped it):

```bash
ros2 service call /robot_controller/turn robot_controller_interfaces/srv/Turn "{degrees: 90.0}"   # left
ros2 service call /robot_controller/turn robot_controller_interfaces/srv/Turn "{degrees: -90.0}"  # right
ros2 service call /robot_controller/walk robot_controller_interfaces/srv/Walk "{seconds: 2.0}"
```

Sit, stand, lie down:

```bash
ros2 service call /puppypi_control/sit std_srvs/srv/Trigger
ros2 service call /puppypi_control/stand std_srvs/srv/Trigger
ros2 service call /puppypi_control/lie_down std_srvs/srv/Trigger
```




