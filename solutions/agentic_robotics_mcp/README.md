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

For hardware setup and direct ROS 2 operation, see the
[PuppyPi Pro setup and operation guide](../../applications/robotics/puppypi/README.md).

| Task | Start here |
| --- | --- |
| Run the desktop client | [Linux or WSL](docs/setup/wsl-x86_64.md) or [Windows ARM64](docs/setup/x-elite-arm64.md) |
| Prepare the VENTUNO Q through detector readiness | [PuppyPi board startup skill](../../.agents/skills/agentic-robotics-mcp/SKILL.md) |
| Inspect available robot tools and their results | [MCP tool contract](docs/mcp/tool-contract.md) |

## Quick start

On a fresh installation, complete [One-time setup](#one-time-setup) first.
Keep the Ventuno and desktop terminals open as you start each component.
Use your own board and Pi addresses in place of the examples in the guides.
See [Finding IP addresses](docs/operations.md#finding-ip-addresses).

### Ventuno terminal environment

In each Ventuno terminal, start from the Edge AI Labs repository root and follow
the [PuppyPi startup instructions](../../applications/robotics/puppypi/README.md#startup).

### 1. Ventuno — start the robot runtime

If the Pi's IP changed, follow [Set the Pi's address](../../applications/robotics/puppypi/README.md#set-the-pis-address).
After a Pi power cycle, follow [Switch the Pi to ROS 2](../../applications/robotics/puppypi/README.md#switch-the-pi-to-ros-2).

Put the PuppyPi on a clear floor. The driver runs `go_home` at startup. If the
bridge runtime is already running with `idle` as its default mode, reuse it.
Otherwise, run this from the Edge AI Labs root on the Ventuno:

```bash
./solutions/agentic_robotics_mcp/deploy/scripts/runtime_up.sh
```

Wait for `rosbridge <pi-ip>:9090 connected` in the driver log.

### 2. Ventuno — start the MCP server

Open a second Ventuno terminal with the [same environment](#ventuno-terminal-environment).
From the Edge AI Labs root, run:

```bash
./solutions/agentic_robotics_mcp/deploy/scripts/board_up.sh
```

Wait for Uvicorn to report that it is listening on `127.0.0.1:8000`.

### 3. Desktop — open the tunnel and run the client

- Linux or WSL (x86_64) with llama.cpp on CPU or GPU. [Linux/WSL quick start](docs/setup/wsl-x86_64.md#quick-start)
- Snapdragon X Elite (Windows ARM64) with ExecuTorch on the NPU. [Windows ARM64 quick start](docs/setup/x-elite-arm64.md#quick-start)

## One-time setup

### Ventuno

1. Set up the Ventuno environment and build the shared ROS underlay and PuppyPi
   overlay. [Shared ROS workspace setup](../../common/ros/README.md)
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
