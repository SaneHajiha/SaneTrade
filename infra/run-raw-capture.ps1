param(
    [Parameter(Mandatory)][string]$Release,
    [Parameter(Mandatory)][string]$PrivateRoot,
    [Parameter(Mandatory)][string]$Terminal
)
$ErrorActionPreference = 'Stop'
$current = (Get-Process -Id $PID).SessionId
if ($current -eq 0 -or -not (Get-Process terminal64 -ErrorAction SilentlyContinue | Where-Object {
    $_.SessionId -eq $current -and $_.Path -eq $Terminal
})) {
    exit 3
}
$spool = Join-Path $PrivateRoot 'capture-private'
$statusPath = Join-Path $spool 'xchief-demo.heartbeat'
$arguments = '"{0}\launch_raw_capture.py" --terminal "{1}" --session {2} --spool "{3}\xchief-demo.sqlite3" --vendor "{4}\vendor"' -f $Release, $Terminal, $current, $spool, $PrivateRoot
$child = Start-Process -FilePath "$PrivateRoot\python\python.exe" -ArgumentList $arguments `
    -WindowStyle Hidden -PassThru -RedirectStandardError "$spool\capture-last-stderr.log"
$lastHeartbeat = [DateTimeOffset]::UtcNow
try {
    while (-not $child.WaitForExit(5000)) {
        try {
            $observed = [DateTimeOffset](Get-Item -LiteralPath $statusPath).LastWriteTimeUtc
            if ($observed -gt $lastHeartbeat -and $observed -le [DateTimeOffset]::UtcNow) {
                $lastHeartbeat = $observed
            }
        } catch {
            # A missing or unreadable status file cannot reset the watchdog.
        }
        if ([DateTimeOffset]::UtcNow - $lastHeartbeat -gt (New-TimeSpan -Seconds 90)) {
            Stop-Process -InputObject $child -ErrorAction SilentlyContinue
            exit 4
        }
    }
    # A collector has no normal exit while its scheduled task is enabled.
    exit 5
} finally {
    if (-not $child.HasExited) { Stop-Process -InputObject $child -ErrorAction SilentlyContinue }
}
