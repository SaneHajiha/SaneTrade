param([Parameter(Mandatory)][string]$PrivateRoot, [Parameter(Mandatory)][string]$Core)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $PrivateRoot).Path
$material = Join-Path $root 'replica'
$capture = Join-Path $root 'capture-private'
$task = Get-ScheduledTask -TaskName 'SaneTrade-RawCapture'
$identity = [Security.Principal.NTAccount]::new($task.Principal.UserId)
$sid = $identity.Translate([Security.Principal.SecurityIdentifier]).Value
$allowed = @($sid, 'S-1-5-18')
foreach ($path in @($root, $material, $capture, "$material\client.key", "$material\client.crt", "$material\issuer.crt")) {
    foreach ($rule in (Get-Acl -LiteralPath $path).Access) {
        if ($rule.AccessControlType -eq 'Allow' -and
            $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -notin $allowed) {
            throw 'Unexpected grant on the replica material'
        }
    }
}
$principal = New-ScheduledTaskPrincipal -UserId $identity.Value -LogonType Interactive -RunLevel Limited
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$onLogin = New-ScheduledTaskTrigger -AtLogOn -User $identity.Value
$arguments = '"{0}\raw_replication.py" upload --store "{1}\xchief-demo.sqlite3" --peer {2} --cert "{0}\client.crt" --key "{0}\client.key" --ca "{0}\issuer.crt"' -f $material, $capture, ([ipaddress]::Parse($Core).ToString())
$action = New-ScheduledTaskAction -Execute "$root\python\python.exe" -Argument $arguments
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -StartWhenAvailable -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'SaneTrade-RawReplication' -Action $action -Trigger @($repeat, $onLogin) -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName 'SaneTrade-RawReplication'
