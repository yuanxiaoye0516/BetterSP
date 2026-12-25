param(
    [ValidateSet("preview","enable","disable","status")][string]$Mode = "preview",
    [ValidateSet("daily_suite","hotel","coffee","vine")][string]$Activity = "daily_suite",
    [string]$At = "",
    [ValidateSet("Daily","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday")]
    [string]$Day = "Daily"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\pythonw.exe"
$name = "BetterSP-$Activity"
$tag = "BetterSP interactive wake | $root | $Activity"
if ($Mode -ne "preview") {
    $old = Get-ScheduledTask -TaskPath "\" | Where-Object TaskName -eq $name
    if ($old -and $old.Description -ne $tag) { throw "Name conflict" }
    if ($Mode -eq "status") {
        if ($old) {
            $trigger = $old.Triggers[0]
            $info = Get-ScheduledTaskInfo -InputObject $old
            [pscustomobject]@{state=[string]$old.State; start=$trigger.StartBoundary;
                days=$trigger.DaysOfWeek; wake=$old.Settings.WakeToRun;
                next=$info.NextRunTime.ToString("s"); lastCode=$info.LastTaskResult} | ConvertTo-Json -Compress
        } else { '{"state":"absent"}' }
        exit 0
    }
    if ($Mode -eq "disable") {
        if ($old) { Unregister-ScheduledTask -InputObject $old -Confirm:$false }
        '{"state":"removed"}'
        exit 0
    }
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Missing pythonw" }
$time = [DateTime]::ParseExact($At, "HH:mm", [Globalization.CultureInfo]::InvariantCulture)
$action = New-ScheduledTaskAction -Execute $python -Argument "-m bettersp.wake $Activity" -WorkingDirectory $root
if ($Day -eq "Daily") {
    $trigger = New-ScheduledTaskTrigger -Daily -At $time
} else {
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Day -At $time
}
$who = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $who -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -WakeToRun -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)
$plan = New-ScheduledTask -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description $tag
if ($Mode -eq "enable") {
    Register-ScheduledTask -TaskName $name -TaskPath "\" -InputObject $plan -Force | Out-Null
}
[pscustomobject]@{state=$Mode; task=$name; at=$At; day=$Day; wake=$plan.Settings.WakeToRun;
    logon=[string]$plan.Principal.LogonType; runLevel=[string]$plan.Principal.RunLevel;
    instances=[string]$plan.Settings.MultipleInstances} | ConvertTo-Json -Compress
