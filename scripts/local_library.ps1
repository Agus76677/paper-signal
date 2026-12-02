param(
    [ValidateSet('Sync','InstallTask','Serve')][string]$Action = 'Sync',
    [string]$Repository = 'Agus76677/paper-signal'
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$privateRoot = Join-Path $projectRoot 'private-library'
$python = Join-Path $projectRoot '.venv-harvester/Scripts/python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Install requirements-harvester.txt in the project virtual environment first.' }
if ($Repository -notmatch '^[\w.-]+/[\w.-]+$') { throw 'Expected GitHub owner/repository.' }
$powershell = (Get-Command powershell.exe).Source
$taskName = 'Paper Signal - Private Library'
if ($Action -eq 'InstallTask') {
    $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "{0}" -Action Sync -Repository "{1}"' -f $PSCommandPath, $Repository
    $actionSpec = New-ScheduledTaskAction -Execute $powershell -Argument $arguments -WorkingDirectory $projectRoot
    $periodic = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(3) -RepetitionInterval (New-TimeSpan -Minutes 30)
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
    Register-ScheduledTask -TaskName $taskName -Action $actionSpec -Trigger @($periodic,$logon) -Principal $principal -Settings $settings -Force | Select-Object TaskName,State
    return
}
$env:PYTHONUTF8 = '1'
$env:NOTIFICATIONS_ENABLED = 'false'
$existing = Get-NetTCPConnection -LocalPort 8771 -State Listen -ErrorAction SilentlyContinue
if (!$existing) {
    $serverArgs = '-m scripts.serve_library --port 8771'
    Start-Process -FilePath $python -ArgumentList $serverArgs -WorkingDirectory $projectRoot -WindowStyle Hidden
}
if ($Action -eq 'Serve') { return }
Push-Location $projectRoot
try {
    $logDir = Join-Path $privateRoot 'daily'
    [void](New-Item -ItemType Directory -Path $logDir -Force)
    & $python -m scripts.library_worker --repo $Repository --institution --tdm *> (Join-Path $logDir 'last-sync.log')
    $dailyExit = $LASTEXITCODE
    if (Test-Path -LiteralPath (Join-Path $privateRoot 'replay/queues')) {
        & $python -m scripts.library_worker --repo $Repository --institution --tdm --replay *> (Join-Path $logDir 'last-replay.log')
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    exit $dailyExit
} finally { Pop-Location }
