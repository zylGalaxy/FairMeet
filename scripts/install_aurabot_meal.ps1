param([string]$StackRoot)
$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (!$StackRoot) { $StackRoot = Join-Path $projectRoot 'runs\aurabot-stack' }
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Run uv sync --locked first.' }
$dataRoot = Join-Path $StackRoot 'aurabot-data'
if (!(Test-Path -LiteralPath (Join-Path $dataRoot 'config.json') -PathType Leaf)) {
    throw 'Aurabot local configuration not found. Start the standalone host first.'
}
$destination = Join-Path $dataRoot 'modules\fairmeet-meal'
New-Item -ItemType Directory -Path $destination -Force | Out-Null
@{ root = $projectRoot; python = $python } | ConvertTo-Json |
    Set-Content -LiteralPath (Join-Path $destination 'runtime.json') -Encoding utf8
# Entry last: the module loader sees a complete installation.
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'aurabot-meal\index.mjs') -Destination (Join-Path $destination 'index.mjs') -Force
Write-Output "Installed meal module: $destination"
Write-Output 'Existing allowlist, model, gateway and sending settings were preserved.'
