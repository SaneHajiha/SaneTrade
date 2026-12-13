param(
    [Parameter(Mandatory)][string]$PrivateRoot,
    [Parameter(Mandatory)][string]$Revision,
    [string]$Terminal = 'C:\Program Files\xChief MT5\terminal64.exe'
)
$ErrorActionPreference = 'Stop'
if ($Revision -notmatch '^[a-f0-9]{40}$') { throw 'Expected a full commit SHA' }
$root = (Resolve-Path -LiteralPath $PrivateRoot).Path
$acl = Get-Acl -LiteralPath $root
if (-not $acl.AreAccessRulesProtected) { throw 'Capture root must have a protected ACL' }
$process = Get-Process terminal64 | Where-Object {
    $_.SessionId -gt 0 -and $_.Path -eq $Terminal
} | Select-Object -First 1
if (-not $process) { throw 'Open the read-only xChief terminal before installing capture' }
$owner = Invoke-CimMethod -InputObject (Get-CimInstance Win32_Process -Filter "ProcessId=$($process.Id)") -MethodName GetOwner
$identity = [Security.Principal.NTAccount]::new("$($owner.Domain)\$($owner.User)")
$ownerSid = $identity.Translate([Security.Principal.SecurityIdentifier]).Value
$allowed = @($ownerSid, 'S-1-5-18')
foreach ($rule in $acl.Access) {
    if ($rule.AccessControlType -eq 'Allow' -and
        $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -notin $allowed) {
        throw 'Unexpected access grant on the private capture root'
    }
}
$release = Join-Path $root "capture-$Revision"
$python = Join-Path $root 'python\python.exe'
$vendor = Join-Path $root 'vendor'
$launcher = Join-Path $release 'run-raw-capture.ps1'
foreach ($required in $release, $launcher, $python, $vendor) {
    if (-not (Test-Path -LiteralPath $required)) { throw 'Incomplete isolated release' }
}
$spool = Join-Path $root 'capture-private'
New-Item -ItemType Directory -Force $spool | Out-Null
$spoolAcl = Get-Acl -LiteralPath $spool
foreach ($rule in $spoolAcl.Access) {
    if ($rule.AccessControlType -eq 'Allow' -and
        $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -notin $allowed) {
        throw 'Unexpected access grant on the raw spool'
    }
}
$principal = New-ScheduledTaskPrincipal -UserId $identity.Value -LogonType Interactive -RunLevel Limited
$onLogin = New-ScheduledTaskTrigger -AtLogOn -User $identity.Value
# The terminal may open after the logon task has exited. The same interactive task
# retries without launching MT5, and IgnoreNew preserves an already-running collector.
$retry = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 2) -RepetitionDuration (New-TimeSpan -Days 3650)
$arguments = '-NoProfile -NonInteractive -File "{0}" -Release "{1}" -PrivateRoot "{2}" -Terminal "{3}"' -f $launcher, $release, $root, $Terminal
$action = New-ScheduledTaskAction -Execute "$PSHOME\powershell.exe" -Argument $arguments
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 2) -MultipleInstances IgnoreNew `
    -StartWhenAvailable
$name = 'SaneTrade-RawCapture'
$current = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($current -and $current.State -eq 'Running') {
    throw 'Stop the previous SaneTrade task before switching releases'
}
Register-ScheduledTask -TaskName $name -Action $action -Trigger @($onLogin, $retry) -Settings $settings -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $name
Write-Output 'Private ACL checked and interactive capture task started.'
