# Agentic Robotics with MCP

A desktop client controls the PuppyPi through an MCP server on the VENTUNO Q.
Use typed commands or let a local model choose the MCP tools. The model can run
with llama.cpp on Linux or WSL, or with ExecuTorch on a Snapdragon X Elite.

## Overview

```text
Desktop client → SSH tunnel → Ventuno MCP server → ROS 2 services → PuppyPi
```

The desktop reaches the board's MCP endpoint at `http://127.0.0.1:8000/mcp`
through an SSH tunnel.

| Task | Start here |
| --- | --- |
| Set up or operate the PuppyPi directly | [PuppyPi quick start](../../applications/robotics/puppypi/README.md#quick-start) and [direct ROS 2 commands](../../applications/robotics/puppypi/README.md#run) |
| Prepare the VENTUNO Q through detector readiness | [PuppyPi board startup skill](../../.agents/skills/agentic-robotics-mcp/SKILL.md) |

## Quick start

On a fresh installation, complete [One-time setup](#one-time-setup) first.
Keep the Ventuno and desktop terminals open as you start each component.
Use your own board and Pi addresses in place of the examples in the guides.
See [Finding IP addresses](docs/operations.md#finding-ip-addresses).

### Ventuno terminal environment

Run these commands in every Ventuno terminal used for the runtime, MCP server,
or ROS 2 checks.

```bash
# From the edge-ai-labs repository root
source /opt/ros/jazzy/setup.bash
source .venv/bin/activate
source applications/robotics/puppypi/ros/install/setup.bash
```

### 1. Ventuno — start the robot runtime

If the Pi's IP changed, follow [Set the Pi's address](../../applications/robotics/puppypi/README.md#set-the-pis-address).
After a Pi power cycle, follow [Switch the Pi to ROS 2](../../applications/robotics/puppypi/README.md#switch-the-pi-to-ros-2).

Put the PuppyPi on a clear floor. The driver runs `go_home` at startup. Reuse
an existing full runtime configured to start in `idle`. Before starting a new
runtime or changing its stream port, stop any existing runtime and any
standalone detector, controller, or driver nodes.

From the repository root, choose one command:

```bash
# Without the debug stream
./solutions/agentic_robotics_mcp/deploy/scripts/runtime_up.sh

# With the debug stream on port 8090
./solutions/agentic_robotics_mcp/deploy/scripts/runtime_up.sh --stream

# With the debug stream on a custom port (9000 is an example)
./solutions/agentic_robotics_mcp/deploy/scripts/runtime_up.sh --stream 9000
```

Wait for `Object detector started`, `Mode manager started in 'idle' mode`, and
`rosbridge <pi-ip>:9090 connected` in the runtime logs.

With streaming enabled, wait for the detector's `Debug stream on ...` message.
Open `http://<ventuno-ip>:8090/` to view RF-DETR object detections and the Depth
Anything depth map. If you pass `--stream <port>`, choose a free port and use
that port in the URL.

### 2. Ventuno — start the MCP server

Open a second Ventuno terminal with the [same environment](#ventuno-terminal-environment).
From the Edge AI Labs root, run:

```bash
./solutions/agentic_robotics_mcp/deploy/scripts/board_up.sh
```

By default, Uvicorn reports that it is listening on `127.0.0.1:8000`.

### 3. Desktop — open the tunnel and run the client

- Linux or WSL (x86_64) with llama.cpp on CPU or GPU. [Linux/WSL quick start](docs/setup/wsl-x86_64.md#quick-start)
- Snapdragon X Elite (Windows ARM64) with ExecuTorch on the NPU. [Windows ARM64 quick start](docs/setup/x-elite-arm64.md#quick-start)

## One-time setup

### Ventuno

1. Set up the [Ventuno Python environment](../../platforms/ventuno_q/README.md),
   then build the shared ROS underlay and PuppyPi overlay. [ROS workspace setup](../../common/ros/README.md)
2. From the Edge AI Labs root on the Ventuno, install the bridge dependencies
   into the project environment.

   ```bash
   source .venv/bin/activate
   python -m pip install -r solutions/agentic_robotics_mcp/board/requirements.txt
   python -m pip check
   ```

### Desktop

- [Linux/WSL setup for llama.cpp](docs/setup/wsl-x86_64.md#one-time-setup)
- [Windows ARM64 setup for Snapdragon X Elite](docs/setup/x-elite-arm64.md#one-time-setup)

## Further reading

- Client commands, tool modes, and session logs. [Using the client](docs/client-usage.md)
- Available tools, results, control leases, and stop behavior. [MCP tool contract](docs/mcp/tool-contract.md)
- Runtime verification, configuration, troubleshooting, and tests. [Bridge operations](docs/operations.md)
- Validated configurations and physical test results. [Compatibility record](COMPATIBILITY.md) · [Acceptance checklist](tests/e2e_smoke.md)
