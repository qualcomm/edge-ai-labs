# deploy/

Launchers and config for running the bridge. See the top-level
[README](../README.md) for the full setup, and the desktop guides for
[x86_64 WSL](../docs/setup/wsl-x86_64.md) and
[Snapdragon X Elite](../docs/setup/x-elite-arm64.md).

| Path | Runs on | What it does |
| --- | --- | --- |
| `run_x_elite.ps1` | X Elite (Windows ARM64) | One command: opens the tunnel and starts the client on the NPU (ExecuTorch). `--initial` first sets up the venv, SSH key and model profile. Other arguments, such as `--debug`, go to the client. |
| `scripts/runtime_up.sh` | Ventuno | Starts the PuppyPi ROS 2 runtime from Edge AI Labs, with the controller defaulting to `idle`. Run it first. `--stream [PORT]` serves the detector's debug view (RF-DETR boxes, Depth Anything) on port 8090 or PORT and prints its URL (the Ventuno address on the network that reaches the Pi). Without it there is no video. |
| `scripts/board_up.sh` | Ventuno | Starts the MCP server (`board.mcp_server`) that the client talks to. Run it after `runtime_up.sh`. |
| `scripts/tunnel.sh` | Linux / WSL desktop | SSH tunnel that forwards local port 8000 to the Ventuno's MCP server. Usage: `tunnel.sh user@ventuno [local-port [remote-port]]`. |
| `scripts/tunnel.ps1` | Windows | The same tunnel, for PowerShell. `run_x_elite.ps1` launches it for you. |
| `scripts/llama_server.sh` | Linux / WSL desktop | Serves a Gemma GGUF with llama.cpp's `llama-server` (CPU/GPU) for `--backend llamacpp`. Not needed for ExecuTorch. |
| `runtime.py` | Ventuno | Python module behind `runtime_up.sh`. It writes a temporary copy of the PuppyPi config with `default_mode: idle` and launches `ros2 launch` with it. The original file is never modified. |
| `models/*.example.json` | X Elite | Model profiles for `--backend executorch`: host exe, `.pte`, tokenizer, context size and QNN environment. Copy one, or let `run_x_elite.ps1 --initial` write it. Real profiles (non-`.example`) are gitignored. |

**Typical order:**
- **Ventuno:** `runtime_up.sh`, then `board_up.sh`.
- **Desktop:** `tunnel` + client, or `run_x_elite.ps1` on the X Elite, which does both.
