param(
    [Parameter(Mandatory)][string]$Release,
    [Parameter(Mandatory)][string]$PrivateRoot,
    [Parameter(Mandatory)][string]$Terminal
)
$ErrorActionPreference = 'Stop'
function Test-CaptureTerminal([int]$Session, [string]$Expected, [object[]]$Candidates) {
    if ($Session -le 0 -or -not $Expected) { return $false }
    foreach ($candidate in $Candidates) {
        if ($candidate.SessionId -eq $Session -and $candidate.Path -eq $Expected) { return $true }
    }
    return $false
}

function Get-CaptureDeadline([DateTimeOffset]$Last, [DateTimeOffset]$Now, $Observed) {
    if ($null -ne $Observed -and $Observed -gt $Last -and $Observed -le $Now) {
        $Last = $Observed
    }
    return @{Last=$Last; Expired=(($Now - $Last).TotalSeconds -gt 90)}
}

$current = (Get-Process -Id $PID).SessionId
$terminals = @(Get-Process terminal64 -ErrorAction SilentlyContinue)
if (-not (Test-CaptureTerminal $current $Terminal $terminals)) { exit 3 }
$spool = Join-Path $PrivateRoot 'capture-private'
$statusPath = Join-Path $spool 'xchief-demo.heartbeat'
$arguments = '"{0}\launch_raw_capture.py" --terminal "{1}" --session {2} --spool "{3}\xchief-demo.sqlite3" --vendor "{4}\vendor"' -f $Release, $Terminal, $current, $spool, $PrivateRoot
$child = Start-Process -FilePath "$PrivateRoot\python\python.exe" -ArgumentList $arguments `
    -WindowStyle Hidden -PassThru -RedirectStandardError "$spool\capture-last-stderr.log"
$lastHeartbeat = [DateTimeOffset]::UtcNow
try {
    while (-not $child.WaitForExit(5000)) {
        $observed = $null
        try {
            $observed = [DateTimeOffset](Get-Item -LiteralPath $statusPath).LastWriteTimeUtc
        } catch {
            # A missing or unreadable status file cannot reset the watchdog.
        }
        $deadline = Get-CaptureDeadline $lastHeartbeat ([DateTimeOffset]::UtcNow) $observed
        $lastHeartbeat = $deadline.Last
        if ($deadline.Expired) {
            Stop-Process -InputObject $child -ErrorAction SilentlyContinue
            exit 4
        }
    }
    # A collector has no normal exit while its scheduled task is enabled.
    exit 5
} finally {
    if (-not $child.HasExited) { Stop-Process -InputObject $child -ErrorAction SilentlyContinue }
}
