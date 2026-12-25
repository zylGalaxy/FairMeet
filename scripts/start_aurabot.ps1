param([switch]$Open)

$ErrorActionPreference = 'Stop'
$stackRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\runs\aurabot-stack'))
$entry = Join-Path $stackRoot 'node_modules\@deepseek-ai\dsh\lib\bin.js'
$recordPath = Join-Path $stackRoot 'server.json'
$nodePath = (Get-Command node -ErrorAction Stop).Source
$url = 'http://127.0.0.1:3080/'
if (!(Test-Path -LiteralPath $entry -PathType Leaf)) {
    throw "DSH is not installed under $stackRoot. See docs/AURABOT_LOCAL_SETUP_2026-11-02.md."
}

if (Test-Path -LiteralPath $recordPath) {
    $record = Get-Content -LiteralPath $recordPath -Raw | ConvertFrom-Json
    $running = Get-Process -Id $record.processId -ErrorAction SilentlyContinue
    if ($running -and $running.StartTime.ToUniversalTime().Ticks.ToString() -eq $record.startTicks) {
        Write-Output "Aurabot is already running: $url"
        if ($Open) {
            $line = Get-Content -LiteralPath (Join-Path $stackRoot 'server.out.log') |
                Where-Object { $_ -match '^dsh web: (http://127\.0\.0\.1:3080/\?token=\S+)$' } |
                Select-Object -Last 1
            if ($line -match '^dsh web: (\S+)$') { Start-Process $Matches[1] }
            else { Start-Process $url }
        }
        return
    }
}
if (Get-NetTCPConnection -State Listen -LocalPort 3080 -ErrorAction SilentlyContinue) {
    throw 'Port 3080 is already in use. Stop its owner before starting this stack.'
}

$oldHome = $env:DSH_HOME
$oldData = $env:AURABOT_DATA_DIR
try {
    $env:DSH_HOME = Join-Path $stackRoot 'dsh-home'
    $env:AURABOT_DATA_DIR = Join-Path $stackRoot 'aurabot-data'
    $process = Start-Process -FilePath $nodePath -ArgumentList @(
        ('"' + $entry + '"'), 'web', '--host', '127.0.0.1', '--port', '3080', '--no-open'
    ) -WorkingDirectory $stackRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $stackRoot 'server.out.log') `
        -RedirectStandardError (Join-Path $stackRoot 'server.err.log')
    @{
        processId = $process.Id
        startTicks = $process.StartTime.ToUniversalTime().Ticks.ToString()
        entry = $entry
        nodePath = $nodePath
    } | ConvertTo-Json | Set-Content -LiteralPath $recordPath -Encoding utf8
} finally {
    $env:DSH_HOME = $oldHome
    $env:AURABOT_DATA_DIR = $oldData
}

$ready = $false
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    $process.Refresh()
    if ($process.HasExited) { throw "DSH exited. Inspect $stackRoot\server.err.log locally." }
    try {
        $state = Invoke-RestMethod ($url + 'aurabot/api/state') -TimeoutSec 2
        if ($state.ok) { $ready = $true; break }
    } catch { Start-Sleep -Milliseconds 500 }
}
if (!$ready) { throw "Aurabot did not become ready. Inspect $stackRoot\server.err.log locally." }
Write-Output "Aurabot $($state.version) is ready: $url"
Write-Output "QQ gateway: $($state.onebot.state); enabled: $($state.config.enabled); dry run: $($state.config.dryRun)"
if ($Open) {
    $line = Get-Content -LiteralPath (Join-Path $stackRoot 'server.out.log') |
        Where-Object { $_ -match '^dsh web: (http://127\.0\.0\.1:3080/\?token=\S+)$' } |
        Select-Object -Last 1
    if ($line -match '^dsh web: (\S+)$') { Start-Process $Matches[1] }
    else { Start-Process $url }
}
