# Bridge operations

## Ventuno runtime details and verification

The launch scripts use the active Python environment and ROS overlay. The
runtime helper reads the PuppyPi configuration from the enclosing Edge AI Labs
checkout. Restart the runtime to pick up configuration changes.

The runtime helper starts the existing perception, controller, and driver with
a temporary configuration that defaults to `idle`. It changes only
`robot_controller.ros__parameters.default_mode` in a copy under the bridge's
`.runtime/` directory, leaving the reference YAML unchanged. Logs also go there,
and the temporary configuration is removed on normal exit. The driver's
existing startup `go_home` pose still runs.

Pass `--stream` to `runtime_up.sh` to view RF-DETR detections and the Depth
Anything map at `http://<ventuno-ip>:8090/`. To use a different port, pass it
after `--stream` and use the same port in the URL.

To verify startup, open another Ventuno terminal with the
[environment](../README.md#ventuno-terminal-environment) sourced, then run:

```bash
ros2 service call /robot_controller/get_mode robot_controller_interfaces/srv/GetMode '{}'
ros2 service list -t
ss -ltn 'sport = :8000'
```

Confirm the controller reports `idle`, the `sit`, `wave`, and `go_home` Trigger
services are present, and the MCP server is listening.

## Configuration

| Variable | Default / meaning |
| --- | --- |
| `EDGE_AI_LABS_ROOT` | Optional path to a different Edge AI Labs checkout for the PuppyPi config. |
| `BRIDGE_PORT` | `8000`; MCP still binds only to loopback. |
| `ROBOT_CONTROLLER_NAMESPACE` | `/robot_controller`; existing mode-service namespace. |
| `ROBOT_CONTROL_NAMESPACE` | `/puppypi_control`; discovery/action namespace. |
| `ROBOT_DESCRIBE_SERVICE` | `/object_detector/describe`; the detector's InternVL3 scene-description service. |
| ROS environment | Inherit the runtime's `ROS_DOMAIN_ID`, discovery and middleware settings. |
| `BRIDGE_LOG_DIR` | `logs/` in `solutions/agentic_robotics_mcp`; where the desktop client writes its session log. |

The llama.cpp variables (`GEMMA_GGUF`, `LLAMA_SERVER`, …) are in the
[WSL guide](setup/wsl-x86_64.md#llamacpp-and-your-model-step-3); the
ExecuTorch settings live in the model profile, see the
[X Elite guide](setup/x-elite-arm64.md#executorch-on-the-npu).

Namespace overrides affect the bridge, not the reference runtime configuration.
Keep them consistent with the actual launched services. Timing values are
explicit constants in `board/config.py` rather than additional deployment knobs.
For alternate ports, open two desktop terminals in `solutions/agentic_robotics_mcp`.
Run `./deploy/scripts/tunnel.sh arduino@192.168.1.141 LOCAL REMOTE` in the first. In
the second, activate the client environment and run
`python -m client.client --url http://127.0.0.1:LOCAL/mcp`.

## Troubleshooting

- **Tunnel says `channel ... open failed: connect failed: Connection refused`:**
  SSH connected, but the forwarded connection to Ventuno's `127.0.0.1:8000`
  was refused. Start the MCP server on the Ventuno, keep that terminal open,
  and check its startup output. [Bridge quick start](../README.md#quick-start)
  In another Ventuno terminal, `ss -ltn 'sport = :8000'` should show a listener.
  If you set `BRIDGE_PORT`, forward to that remote port instead. The tunnel
  opening successfully does not prove that the MCP server is running.
- **`Lost the MCP connection mid-session: RemoteProtocolError: Server
  disconnected without sending a response.`:** the board closed a pooled HTTP
  connection while the client was writing the next tool call to it. Uvicorn's
  default idle keep-alive is five seconds, about the gap between two spoken
  commands, so the bridge now sets `http_keepalive_seconds` (300) in
  `board/config.py`. Restart the MCP server to pick it up. If it recurs,
  check the board terminal: a connection refused instead means the server died.
- **`Permission denied` running a deploy script:** the executable bit was lost
  when copying. Run `chmod +x deploy/scripts/*.sh` once.
- **`python client.client` reports a missing file:** use
  `python -m client.client` from `solutions/agentic_robotics_mcp`, with your client
  environment activated.
- **`rclpy` or custom service imports fail:** use a Python environment based on
  the system Python matching Jazzy, and source the
  [environment](../README.md#ventuno-terminal-environment) before starting the bridge.
- **No actions / unknown mode:** check the selected ROS domain, running nodes,
  service namespaces, and sourced overlay. Service discovery alone cannot tell
  whether rosbridge is connected to the Pi.
- **`rosbridge not connected`, action running, or timeout:** inspect the existing
  driver logs. Do not retry a timed-out action blindly; its outcome is unknown.
- **Heartbeat failed / following stops after three seconds:** keep the desktop
  client running, check SSH forwarding, then explicitly issue `follow` again.
  Other MCP hosts must implement the same heartbeat; a one-off follow call expires.
- **Idle pending:** inspect controller availability. The bridge retries idle and
  blocks motion until it receives an idle confirmation.
- **Reference node dependency errors:** its built executable uses its original
  runtime Python environment. The bridge does not repair or install into that environment.

## Finding IP addresses

- **Ventuno:** on the board, run `hostname -I`. Use its Wi-Fi address with
  `deploy/scripts/tunnel.sh` / `deploy/scripts/tunnel.ps1`.
- **PuppyPi's Pi:** on the Pi, run `hostname -I`, or look for `raspberrypi` in
  your router's DHCP client list. If mDNS works on your network,
  `ping raspberrypi.local` also shows it.
- **Confirm:** `ssh arduino@<ventuno-ip>` works from the desktop,
  `ssh pi@<pi-ip>` works from the Ventuno, and the runtime log shows
  `rosbridge <pi-ip>:9090 connected`.

A DHCP reservation on your router keeps both addresses from changing.

## Tests and acceptance

From `solutions/agentic_robotics_mcp` with your development environment activated:

```bash
python -m pip install -r requirements-dev.txt
# Linux: avoid unrelated ROS pytest plugins inherited from a sourced shell.
env -u PYTHONPATH python -m pytest -q
```

On Windows, run `python -m pytest -q`; the bash launcher tests are skipped there.

Tests use fake ROS services, controlled clocks, and actual loopback HTTP MCP
connections. They do not move hardware. See [the physical acceptance checklist](../tests/e2e_smoke.md)
and [compatibility and validation record](../COMPATIBILITY.md).

Phases 1–5 are accepted on the PuppyPi, Phase 5 (ExecuTorch on the NPU) on
2026-10-05; the [acceptance checklist](../tests/e2e_smoke.md) has the per-phase
records.
