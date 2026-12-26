param(
    [Parameter(Mandatory)][string]$Identity,
    [string]$Core = '192.168.190.100',
    [string]$User = 'root',
    [switch]$Once
)

$ErrorActionPreference = 'Stop'
$key = (Resolve-Path -LiteralPath $Identity).Path
$mutex = [Threading.Mutex]::new($false, 'Local\SaneTradePreviewTunnel18001')
$ownsMutex = $false
try {
    try { $ownsMutex = $mutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) { throw 'Preview reconnect is already running in this session.' }
    if (Get-NetTCPConnection -LocalPort 18001 -State Listen -ErrorAction SilentlyContinue) {
        throw 'Local port 18001 is already occupied. Confirm the existing listener before restarting.'
    }

    $options = @{ Identity = $key; Core = $Core; User = $User; LocalPort = 18001; RemotePort = 8001 }
    $delay = 2
    do {
        $started = [DateTimeOffset]::UtcNow
        & (Join-Path $PSScriptRoot 'start-panel-tunnel.ps1') @options
        $code = $LASTEXITCODE
        if ($Once) { exit $code }
        if (([DateTimeOffset]::UtcNow - $started).TotalSeconds -ge 60) { $delay = 2 }
        Start-Sleep -Seconds $delay
        $delay = [Math]::Min(60, $delay * 2)
    } while ($true)
} finally {
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
