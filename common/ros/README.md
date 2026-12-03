# Shared ROS workspace

This Jazzy underlay contains `object_detector`, `robot_controller`, and
`robot_controller_interfaces`. PuppyPi's hardware adapter and launch/configuration
live in `applications/robotics/puppypi/ros`.

Complete [Ventuno environment setup](../../platforms/ventuno_q/README.md), then
run `./common/ros/build.sh` from the repository root, followed by
`./applications/robotics/puppypi/ros/build.sh`. Both scripts invoke colcon with
the repository-root venv interpreter. Generated `build`, `install`, and `log`
directories are local and must not be copied from another checkout.

Source the PuppyPi overlay in a fresh terminal to load both workspaces. The
shared packages depend on `ventuno_inference` in `platforms/ventuno_q/runtime`;
PuppyPi uses roslibpy and does not need the Bittle Arduino Bridge client.

The interfaces include SwitchMode, GetMode, Turn, Walk, and Describe.
See [PuppyPi operation and tuning](../../applications/robotics/puppypi/README.md)
and the package sources for the current parameters and behavior.

Non-motion regression tests, after sourcing the PuppyPi overlay:

```bash
python -m pytest -q platforms/ventuno_q/runtime/tests \
  common/ros/src/object_detector/test/test_target.py \
  common/ros/src/robot_controller/test/test_object_follow.py \
  common/ros/src/robot_controller/test/test_timed_motion.py \
  applications/robotics/puppypi/ros/src/puppypi_driver/test/test_mapping.py
```

These unit tests do not establish camera freshness, robot stopping, or physical
behavior. Those require the user-directed hardware checkpoints.
