# Targeted startup checks

- Missing overlay: build `common/ros` first, then `applications/robotics/puppypi/ros` with their build scripts. Do not copy `build/`, `install/`, or `log/` from another checkout.
- Wrong interpreter/import origin: use a fresh shell, source Jazzy, activate this checkout's `.venv`, then source its PuppyPi overlay. Entry-point shebangs contain the build interpreter; rebuild after changing environment location.
- Dependency failure: inspect the first error and pinned `platforms/ventuno_q/requirements.txt`. It includes CPU-only Torch and the editable runtime; run pip from the repository root. Do not upgrade dependencies to conceal a mismatch.
- Model lookup: RF-DETR pairs, local configs, and Depth Anything default to `backends/executorch/models`; runners default to `platforms/ventuno_q/runners`. Inspect `VENTUNO_MODELS_DIR` and `VENTUNO_RUNNERS_DIR` for stale overrides.
- External dependencies: InternVL uses `INTERNVL_2B_DIR` or `~/derrjohn_local/models/InternVL3-2B_QCS8275_ctxt_1000`. QNN runners currently depend on the board's separate ExecuTorch backend build and QNN/DSP libraries. Do not claim a self-contained installation.
- Camera failure: inspect `camera_source` in PuppyPi YAML and the detector's first error. Pi deployment and switching ROS stacks require a separate user checkpoint.
- A `/cmd_vel` publisher waiting for subscribers is expected during detector-only validation: the driver is intentionally absent. Do not start it merely to clear that message.
