param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[^-].*')][string]$Destination,
    [ValidateRange(1,65535)][int]$LocalPort = 8000,
    [ValidateRange(1,65535)][int]$RemotePort = 8000
)
& ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 -o ServerAliveCountMax=2 `
    -L "127.0.0.1:${LocalPort}:127.0.0.1:${RemotePort}" $Destination
exit $LASTEXITCODE
