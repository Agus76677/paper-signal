param(
    [ValidateSet('doctor','ui','get')][string]$Action = 'doctor',
    [string[]]$Dois = @()
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$env:AUTO_PAPER_HOME = Join-Path $projectRoot 'private-library/tool-config'
$env:PYTHONUTF8 = '1'
$env:NOTIFICATIONS_ENABLED = 'false'
$commandPath = Join-Path $projectRoot '.venv-harvester/Scripts/auto-paper-download.exe'
if (-not (Test-Path -LiteralPath $commandPath)) { throw 'Install the isolated harvester environment first; see FULLTEXT_RECOVERY.md.' }
Push-Location $projectRoot
try {
    if ($Action -eq 'doctor') { & $commandPath doctor }
    elseif ($Action -eq 'ui') { & $commandPath ui -o (Join-Path $projectRoot 'private-library/imports') }
    else {
        if ($Dois.Count -eq 0) { throw 'Specify -Dois with the exact target DOIs.' }
        & $commandPath get @Dois -o (Join-Path $projectRoot 'private-library/imports') --json
    }
} finally { Pop-Location }
