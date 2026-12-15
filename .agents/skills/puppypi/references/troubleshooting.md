# Targeted startup checks

- Camera failure: inspect `camera_source` in PuppyPi YAML and the detector's first error. Pi deployment and switching ROS stacks require a separate user checkpoint.
- A `/cmd_vel` publisher waiting for subscribers is expected during detector-only validation: the driver is intentionally absent. Do not start it merely to clear that message.
