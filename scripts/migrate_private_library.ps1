param()

$ErrorActionPreference = 'Stop'
$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $repositoryRoot '.venv-harvester\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Python 3.12 environment not found. Create .venv-harvester using the project setup instructions first.'
}

& $python -c 'import boto3' 2>$null
if ($LASTEXITCODE -ne 0) {
    throw 'Install the R2 client first: .venv-harvester/Scripts/python.exe -m pip install boto3==1.44.18'
}

function Read-SecretText([string] $prompt) {
    $secureValue = Read-Host -Prompt $prompt -AsSecureString
    if ($secureValue.Length -eq 0) {
        throw 'A required Cloudflare R2 value was empty.'
    }
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureValue)
    try {
        [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
        $secureValue.Dispose()
    }
}

$environmentNames = @(
    'CLOUDFLARE_R2_ACCOUNT_ID',
    'CLOUDFLARE_R2_ACCESS_KEY_ID',
    'CLOUDFLARE_R2_SECRET_ACCESS_KEY',
    'CLOUDFLARE_R2_BUCKET'
)
$previousValues = @{}
foreach ($name in $environmentNames) {
    $previousValues[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

try {
    $env:CLOUDFLARE_R2_ACCOUNT_ID = Read-SecretText 'Cloudflare account ID'
    $env:CLOUDFLARE_R2_ACCESS_KEY_ID = Read-SecretText 'R2 access key ID'
    $env:CLOUDFLARE_R2_SECRET_ACCESS_KEY = Read-SecretText 'R2 secret access key'
    $env:CLOUDFLARE_R2_BUCKET = 'paper-signal-private'

    Push-Location $repositoryRoot
    try {
        & $python -m scripts.cloud_storage push
        if ($LASTEXITCODE -ne 0) {
            throw 'Private-library upload failed; see the error above and retry after fixing the cause.'
        }
    }
    finally {
        Pop-Location
    }
}
finally {
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable($name, $previousValues[$name], 'Process')
    }
}
