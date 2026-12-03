param(
    [string] $PythonPath,
    [string] $LibraryPath
)

$ErrorActionPreference = 'Stop'
$repository = 'Agus76677/paper-signal'
$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = $PythonPath
if ([string]::IsNullOrWhiteSpace($python)) {
    $python = Join-Path $repositoryRoot '.venv-harvester\Scripts\python.exe'
}
elseif (-not [IO.Path]::IsPathRooted($python)) {
    $python = Join-Path $repositoryRoot $python
}
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Python 3.12 environment not found. Pass -PythonPath to an existing Python 3.12 executable.'
}
$python = (Resolve-Path -LiteralPath $python).Path
$library = $LibraryPath
if ([string]::IsNullOrWhiteSpace($library)) {
    $library = Join-Path $repositoryRoot 'private-library'
}
elseif (-not [IO.Path]::IsPathRooted($library)) {
    $library = Join-Path $repositoryRoot $library
}
if (-not (Test-Path -LiteralPath $library -PathType Container)) {
    throw 'Private library directory not found. Pass -LibraryPath to the existing private-library directory.'
}
$library = (Resolve-Path -LiteralPath $library).Path

& $python -c 'import boto3' 2>$null
if ($LASTEXITCODE -ne 0) {
    throw 'Install the R2 client first: .venv-harvester/Scripts/python.exe -m pip install boto3==1.44.18'
}
& gh auth status 2>$null
if ($LASTEXITCODE -ne 0) {
    throw 'Sign in to GitHub CLI first with gh auth login.'
}

function Read-SecretText([string] $prompt) {
    $secureValue = Read-Host -Prompt $prompt -AsSecureString
    if ($secureValue.Length -eq 0) {
        throw 'A required secret was empty.'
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

function Set-RepositorySecret([string] $name, [string] $value) {
    $gh = (Get-Command gh -CommandType Application -ErrorAction Stop).Source
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $gh
    $start.Arguments = "secret set $name --repo $repository"
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true

    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $start
    if (-not $process.Start()) {
        throw "Could not store GitHub secret $name."
    }
    $process.StandardInput.Write($value)
    $process.StandardInput.Close()
    $stdout = $process.StandardOutput.ReadToEnd()
    $stderr = $process.StandardError.ReadToEnd()
    $process.WaitForExit()
    $exitCode = $process.ExitCode
    $process.Dispose()
    if ($exitCode -ne 0) {
        throw "Could not store GitHub secret $name. Check GitHub CLI permissions and retry."
    }
}

$secrets = @{}
$environmentNames = @(
    'CLOUDFLARE_R2_ACCOUNT_ID',
    'CLOUDFLARE_R2_ACCESS_KEY_ID',
    'CLOUDFLARE_R2_SECRET_ACCESS_KEY',
    'CLOUDFLARE_R2_BUCKET',
    'PAPER_SIGNAL_PRIVATE_LIBRARY'
)
$previousValues = @{}
foreach ($name in $environmentNames) {
    $previousValues[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

try {
    $env:PAPER_SIGNAL_PRIVATE_LIBRARY = $library
    Push-Location $repositoryRoot
    try {
        & $python -m scripts.cloud_storage inventory
        if ($LASTEXITCODE -ne 0) {
            throw 'Could not inventory the selected private-library directory.'
        }
    }
    finally {
        Pop-Location
    }

    Write-Host 'Enter values at the hidden prompts. Make sure the school password has already been rotated.'
    $secrets.CLOUDFLARE_API_TOKEN = Read-SecretText 'Cloudflare API token'
    $secrets.CLOUDFLARE_R2_ACCOUNT_ID = Read-SecretText 'Cloudflare account ID'
    $secrets.CLOUDFLARE_R2_ACCESS_KEY_ID = Read-SecretText 'R2 access key ID'
    $secrets.CLOUDFLARE_R2_SECRET_ACCESS_KEY = Read-SecretText 'R2 secret access key'
    $secrets.PRIVATE_READER_PASSWORD = Read-SecretText 'Choose a private-reader password (32+ characters)'
    $secrets.INSTITUTION_USERNAME = Read-SecretText 'School account username'
    $secrets.INSTITUTION_PASSWORD = Read-SecretText 'Rotated school password'

    if ($secrets.PRIVATE_READER_PASSWORD.Length -lt 32) {
        throw 'The private-reader password must contain at least 32 characters.'
    }

    $sessionBytes = New-Object byte[] 48
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $random.GetBytes($sessionBytes)
    }
    finally {
        $random.Dispose()
    }
    $secrets.PRIVATE_READER_SESSION_KEY = [Convert]::ToBase64String($sessionBytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')

    foreach ($name in @(
        'CLOUDFLARE_API_TOKEN', 'CLOUDFLARE_R2_ACCOUNT_ID',
        'CLOUDFLARE_R2_ACCESS_KEY_ID', 'CLOUDFLARE_R2_SECRET_ACCESS_KEY',
        'PRIVATE_READER_PASSWORD', 'PRIVATE_READER_SESSION_KEY',
        'INSTITUTION_USERNAME', 'INSTITUTION_PASSWORD'
    )) {
        Set-RepositorySecret $name $secrets[$name]
    }

    $env:CLOUDFLARE_R2_ACCOUNT_ID = $secrets.CLOUDFLARE_R2_ACCOUNT_ID
    $env:CLOUDFLARE_R2_ACCESS_KEY_ID = $secrets.CLOUDFLARE_R2_ACCESS_KEY_ID
    $env:CLOUDFLARE_R2_SECRET_ACCESS_KEY = $secrets.CLOUDFLARE_R2_SECRET_ACCESS_KEY
    $env:CLOUDFLARE_R2_BUCKET = 'paper-signal-private'
    $env:PAPER_SIGNAL_PRIVATE_LIBRARY = $library

    Push-Location $repositoryRoot
    try {
        & $python -m scripts.cloud_storage push
        if ($LASTEXITCODE -ne 0) {
            throw 'Private-library upload failed; fix the reported cause and rerun this setup script.'
        }
    }
    finally {
        Pop-Location
    }
    Write-Host 'GitHub secrets are configured and the allowlisted private library was uploaded to R2.'
}
finally {
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable($name, $previousValues[$name], 'Process')
    }
    $secrets.Clear()
    $secrets = $null
    $sessionBytes = $null
}
