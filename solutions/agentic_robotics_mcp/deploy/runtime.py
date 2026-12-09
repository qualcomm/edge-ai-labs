"""Launch the existing runtime with a temporary, idle-default configuration."""

import argparse
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile

import yaml


def idle_configuration(source):
    config = yaml.safe_load(source)
    config["robot_controller"]["ros__parameters"]["default_mode"] = "idle"
    return config


def address_toward(host):
    """This board's address on the network that reaches `host` (UDP connect sends nothing, so it works
    offline); None when `host` is unset or unroutable."""
    if not host:
        return None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((host, 9))
            return probe.getsockname()[0]
    except OSError:
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stream", nargs="?", type=int, const=8090, default=None, metavar="PORT",
        help="serve the detector's debug view (RF-DETR boxes, Depth Anything) on PORT (default 8090)",
    )
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    labs = Path(os.environ.get("EDGE_AI_LABS_ROOT", root.parents[1])).expanduser().resolve()
    runtime_dir = root / ".runtime"
    runtime_dir.mkdir(exist_ok=True)
    source = labs / "applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml"
    with tempfile.TemporaryDirectory(prefix="launch-", dir=runtime_dir) as temporary:
        params = Path(temporary) / "puppypi-idle.yaml"
        config = idle_configuration(source.read_text())
        params.write_text(yaml.safe_dump(config, sort_keys=False))
        command = ["ros2", "launch", "puppypi_driver", "follow.launch.py"]
        if args.stream:
            command.append(f"debug_stream_port:={args.stream}")
            pi = config.get("puppypi_driver", {}).get("ros__parameters", {}).get("rosbridge_host")
            print(f"Debug stream: http://{address_toward(pi) or '<ventuno-ip>'}:{args.stream}/", flush=True)
        command.append(f"params_file:={params}")
        process = subprocess.Popen(command, cwd=root, start_new_session=True)

        def forward(signum, _frame):
            if process.poll() is None:
                os.killpg(process.pid, signum)

        previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            code = process.wait()
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
        raise SystemExit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main()
