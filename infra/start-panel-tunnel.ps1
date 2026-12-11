param(
    [Parameter(Mandatory)][string]$Identity,
    [string]$Core = '192.168.190.100',
    [string]$User = 'root',
    [ValidateRange(1024, 65535)][int]$LocalPort = 18000,
    [ValidateSet(8000, 8001)][int]$RemotePort = 8000
)
$ErrorActionPreference = 'Stop'
$key = (Resolve-Path -LiteralPath $Identity).Path
& ssh.exe -F none -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes `
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 `
    -i $key -NT -L "127.0.0.1:${LocalPort}:127.0.0.1:${RemotePort}" "$User@$Core"
exit $LASTEXITCODE
