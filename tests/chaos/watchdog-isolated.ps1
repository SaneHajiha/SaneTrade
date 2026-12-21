# Extract the two pure functions only. Never invoke the launcher or enumerate processes.
$ErrorActionPreference = 'Stop'
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    (Resolve-Path infra/run-raw-capture.ps1).Path, [ref]$null, [ref]$parseErrors)
if ($parseErrors.Count) { throw 'Launcher syntax' }
$defs = $ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $n.Name -in 'Test-CaptureTerminal','Get-CaptureDeadline'}, $false)
if ($defs.Count -ne 2) { throw 'Watchdog definitions' }
foreach ($definition in $defs) { . ([scriptblock]::Create($definition.Extent.Text)) }
$procs = @([pscustomobject]@{SessionId=2;Path='SYNTHETIC'})
if (Test-CaptureTerminal 0 SYNTHETIC $procs) {throw 'service session'}
if (Test-CaptureTerminal 3 SYNTHETIC $procs) {throw 'foreign session'}
if (Test-CaptureTerminal 2 OTHER $procs) {throw 'wrong path'}
if (Test-CaptureTerminal 2 SYNTHETIC @()) {throw 'empty list'}
if (-not (Test-CaptureTerminal 2 SYNTHETIC $procs)) {throw 'interactive match'}
$t = [DateTimeOffset]::UtcNow
if ((Get-CaptureDeadline $t ($t.AddSeconds(90)) $null).Expired) { throw 'deadline' }
foreach ($bad in @($null,$t.AddSeconds(-1),$t.AddSeconds(95))) {
    if (-not (Get-CaptureDeadline $t ($t.AddSeconds(91)) $bad).Expired) { throw 'invalid observation' }
}
if ((Get-CaptureDeadline $t ($t.AddSeconds(91)) ($t.AddSeconds(89))).Expired) {throw 'fresh heartbeat'}
'PASS SYNTHETIC interactive path/session and heartbeat boundaries (10 checks)'
