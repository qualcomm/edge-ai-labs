# Opens the tunnel and runs the NPU client. --initial first sets up the venv,
# SSH key and model profile; other arguments (e.g. --debug) go to the client.
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$Destination = "arduino@192.168.1.141",
    [string]$Playground = "$PSScriptRoot\..\..\..\..\x-elite-playground\executorch",
    [string]$ExecuTorch = "$PSScriptRoot\..\..\..\..\executorch",
    [string]$QnnSdkRoot = $(if ($env:QNN_SDK_ROOT) { $env:QNN_SDK_ROOT } else { "C:\Qualcomm\AIStack\QAIRT\2.46.0.260424" }),
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$ClientArgs = @()
)
$ErrorActionPreference = "Stop"
$root = Resolve-Path "$PSScriptRoot\.."
$py = "$root\.venv\Scripts\python.exe"
$modelProfile = "deploy\models\gemma4-e2b-x-elite.json"
$initial = $ClientArgs -contains "--initial"
$rest = @($ClientArgs | Where-Object { $_ -ne "--initial" })
function Fail($msg) { Write-Host $msg -ForegroundColor Red; exit 1 }
function Slash($p) { [IO.Path]::GetFullPath($p).TrimEnd("\") -replace "\\", "/" }
Push-Location $root
$tunnel = $null
$code = 1
try {

if ($initial) {
    if (-not (Test-Path $py)) {
        $arm = py -0p | Select-String -- "-arm64\s+\*?\s*(.+)$" | Select-Object -First 1
        if (-not $arm) { Fail "No ARM64 Python found. Install an ARM64 Python 3.11+ from python.org." }
        & $arm.Matches[0].Groups[1].Value.Trim() -m venv .venv
        if ($LASTEXITCODE) { Fail "Could not create .venv." }
    }
    & $py -c "import platform, sys; assert platform.machine() == 'ARM64' and sys.version_info >= (3, 11)"
    if ($LASTEXITCODE) { Fail ".venv is not ARM64 Python 3.11+. Delete .venv and rerun with --initial." }
    & $py -m pip install -r requirements-dev.txt
    if ($LASTEXITCODE) { Fail "pip install failed." }

    $key = "$env:USERPROFILE\.ssh\id_ed25519"
    if (-not (Test-Path "$key.pub")) { ssh-keygen -t ed25519 -f $key }
    ssh -o BatchMode=yes -o ConnectTimeout=5 $Destination exit
    if ($LASTEXITCODE) {
        Write-Host "Adding your SSH key to $Destination (asks for its password once)..."
        Get-Content "$key.pub" | ssh -o ConnectTimeout=5 $Destination "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
        if ($LASTEXITCODE) { Write-Host "Could not reach $Destination; set up the SSH key later." -ForegroundColor Yellow }
    }

    if (-not (Test-Path $modelProfile)) {
        $text = (Get-Content deploy\models\gemma4-e2b-x-elite.example.json -Raw).
            Replace("C:/path/to/x-elite-playground/executorch", (Slash $Playground)).
            Replace("C:/path/to/executorch", (Slash $ExecuTorch)).
            Replace("C:/Qualcomm/AIStack/QAIRT/2.46.0.260424", (Slash $QnnSdkRoot))
        [IO.File]::WriteAllText("$root\$modelProfile", $text)
        & $py -c "from client.backends.executorch_pipe import load_profile; load_profile(r'$modelProfile')"
        if ($LASTEXITCODE) { Remove-Item $modelProfile; Fail "Model profile not written; fix -Playground, -ExecuTorch or -QnnSdkRoot." }
        Write-Host "Wrote $modelProfile"
    }
}
if (-not (Test-Path $py)) { Fail "No .venv found. Run .\deploy\run_x_elite.ps1 --initial first." }

function Test-Tunnel {
    $c = New-Object Net.Sockets.TcpClient
    try { $c.ConnectAsync("127.0.0.1", 8000).Wait(500) } catch { $false } finally { $c.Close() }
}
if (-not (Test-Tunnel)) {
    $tunnel = Start-Process powershell -PassThru -ArgumentList "-NoProfile", "-File", "`"$PSScriptRoot\scripts\tunnel.ps1`"", "-Destination", $Destination
    $deadline = (Get-Date).AddSeconds(60)
    while (-not (Test-Tunnel)) {
        if ($tunnel.HasExited) { Fail "The tunnel exited. Run .\deploy\scripts\tunnel.ps1 -Destination $Destination to see why." }
        if ((Get-Date) -gt $deadline) { Fail "The tunnel is not up after 60 s." }
        Start-Sleep -Milliseconds 500
    }
}
& $py -m client.client --backend executorch --model-profile $modelProfile @rest
$code = $LASTEXITCODE

} finally {
    if ($tunnel -and -not $tunnel.HasExited) { taskkill /T /F /PID $tunnel.Id | Out-Null }
    Pop-Location
}
exit $code
