# Desktop: Snapdragon X Elite (Windows ARM64)

The client runs natively on Windows, including the Snapdragon X Elite (ARM64),
without WSL. Use a separate Windows checkout and virtual environment; do not
reuse a WSL `.venv`. It needs the built-in OpenSSH client (`ssh -V`), an ARM64
Python 3.11+, and a working SSH login to `arduino@192.168.1.141`.

Start the Ventuno side first; see the
[README Quick start](../../README.md#quick-start). First time on this desktop?
Complete [one-time setup](#one-time-setup) below, then return here.

> **Your Ventuno's address may differ.** `192.168.1.141` (user `arduino`) is an
> example. Substitute your board's user and address everywhere in this guide;
> see [Finding IP addresses](../operations.md#finding-ip-addresses).

## Quick start

From `solutions/agentic_robotics_mcp` in your Windows Edge AI Labs checkout, activate the virtual environment, then run the
script:

```powershell
.\.venv\Scripts\Activate.ps1
.\deploy\run_x_elite.ps1 --initial   # first run only: adds the SSH key, writes the model profile
.\deploy\run_x_elite.ps1             # every time after
.\deploy\run_x_elite.ps1 --debug     # any extra argument passes through to the client
```

The script opens the SSH tunnel for you. A tunnel already open on port 8000 is
reused and left running; otherwise one opens in its own window and closes when
the client exits. It then starts the client with the model on the NPU
(ExecuTorch). You should see `Starting gemma4-e2b on the NPU...`, then
`Ready in N s`. At `you>`, talk to the robot as described in
[Using the client](../client-usage.md).

**What `--initial` does:**
- Sets up the SSH key login to `arduino@192.168.1.141`. It asks for the board's
  password once.
- Writes `deploy\models\gemma4-e2b-x-elite.json` from the example. The paths come
  from `-Playground`, `-ExecuTorch` and `-QnnSdkRoot`; the first two default to
  checkouts alongside the Edge AI Labs checkout. Pass them explicitly if yours live
  elsewhere.
- It would also create `.venv` and install the requirements, but
  [one-time setup](#one-time-setup) has already done that, so those steps are
  skipped. Every step is skipped when it is already done, so rerunning
  `--initial` is safe.

The script targets `arduino@192.168.1.141` by default. If your Ventuno has a
different address, pass it with `-Destination` on every run, including the
`--initial` one, since that is the host the SSH key is installed on:

```powershell
.\deploy\run_x_elite.ps1 -Destination arduino@<your-ventuno-ip>   # add --initial on the first run
```

If PowerShell refuses `Activate.ps1` or the script with "running scripts is
disabled", run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

## One-time setup

From `solutions/agentic_robotics_mcp`, create the virtual environment with
**ARM64** Python 3.11+ and install the requirements, then stop; the [Quick start](#quick-start) does the rest.

```powershell
py -0p                                   # list your Pythons; pick the one ending in -arm64
py -V:3.12-arm64 -m venv .venv
.\.venv\Scripts\python.exe -c "import platform; print(platform.machine())"  # must print ARM64
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

On a machine that also has x64 Pythons, `py -3` may pick an x64 one, which runs
under emulation, so name the ARM64 interpreter explicitly and check the result.

Every dependency installs from a native `win_arm64` wheel. On Windows ARM64, the
root `requirements.txt` caps `cryptography` at the last version that ships one.
If pip ever tries to build a package from source (it needs Rust or a C
toolchain), add `--only-binary=:all:` so it picks the newest version that has an
ARM64 wheel.

## Individual steps

What the script does, one command at a time. Use these if the script fails, or
to run something it does not cover, such as typed commands or a remote
llama-server. They assume the [one-time setup](#one-time-setup) is done.

### SSH key

A key login keeps the tunnel from asking for a password each time. Windows has
no `ssh-copy-id`, so append the key by hand, once:

```powershell
ssh-keygen -t ed25519   # skip if ~\.ssh\id_ed25519.pub already exists
Get-Content $env:USERPROFILE\.ssh\id_ed25519.pub | ssh arduino@192.168.1.141 "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
```

### Tunnel and client

Open the tunnel and leave it running:

```powershell
.\deploy\scripts\tunnel.ps1 -Destination arduino@192.168.1.141
```

In another PowerShell terminal, from the same checkout, with the venv
activated:

```powershell
python -m client.client
```

There is no line history at the prompt on Windows, because `readline` is not
available. For alternate ports, pass `-LocalPort LOCAL -RemotePort REMOTE` to
`tunnel.ps1`, and `--url http://127.0.0.1:LOCAL/mcp` to the client.

### ExecuTorch on the NPU

`--backend executorch` runs a compiled `.pte` on the Snapdragon NPU through
ExecuTorch's `qnn_llm_host.exe`. The client starts the host itself, talks to it
over a named pipe, and shuts it down on exit, so no llama-server is needed. This
backend has no native tool calling, so it always uses prompt mode.

A model profile says which host, model and runtime environment to use.
`run_x_elite.ps1 --initial` writes one for you. To do it by hand instead, copy
the example once and change the paths to match your machine:

```powershell
Copy-Item deploy\models\gemma4-e2b-x-elite.example.json deploy\models\gemma4-e2b-x-elite.json
.\.venv\Scripts\python.exe -m client.client --backend executorch --model-profile deploy\models\gemma4-e2b-x-elite.json
```

The profile also sets the compiled context (`context_len`, `ar_len`) and the QNN
environment the host needs (`QNN_SDK_ROOT`, `ADSP_LIBRARY_PATH`, and the DLL
directories prepended to `PATH`). Profiles other than `*.example.json` are not
committed. To swap models, add another profile; no code changes are needed.

- **Startup:** the client prints `Starting <name> on the NPU...`, then
  `Ready in N s` (about 3 s for Gemma 4 E2B). If the host exits or never opens
  its pipe, the error shows the host's last output. Most often a variable in the
  profile's `env` is wrong.
- **Fresh conversations:** the host keeps one conversation per process, and a
  prompt that overflows the compiled context crashes it. So the client keeps
  count of tokens, and before the context fills it restarts the host and carries
  on from the current message. You will see "starts fresh from here"; the model
  forgets the earlier turns. A request the robot already ran is never sent again.
- **Logs:** each reply's prefill and decode speed is in the session log as
  `backend_metrics`. The host's own output goes to `logs/<session>-host.log`.

### llama-server on another machine

To use llama.cpp instead of the NPU, run llama-server on another machine. Start
it there with `./deploy/scripts/llama_server.sh --host 0.0.0.0` and allow port
8080 through that machine's firewall. Then run:

```powershell
.\.venv\Scripts\python.exe -m client.client --llm http://<server-ip>:8080/v1 --tool-mode prompt
```

### Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The `deploy/scripts/*.sh` launcher tests are skipped on Windows, because those
scripts run only on the Ventuno and Linux desktops.
