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
& "$PrivateRoot\python\python.exe" "$Release\launch_raw_capture.py" --terminal $Terminal `
    --session $current --spool "$PrivateRoot\capture-private\xchief-demo.sqlite3" `
    --vendor "$PrivateRoot\vendor"
exit $LASTEXITCODE
