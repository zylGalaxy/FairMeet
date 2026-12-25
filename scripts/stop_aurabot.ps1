$ErrorActionPreference = 'Stop'
$stackRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\runs\aurabot-stack'))
$recordPath = Join-Path $stackRoot 'server.json'
if (!(Test-Path -LiteralPath $recordPath -PathType Leaf)) {
    Write-Output 'No managed Aurabot process is recorded.'
    return
}
$record = Get-Content -LiteralPath $recordPath -Raw | ConvertFrom-Json
$process = Get-Process -Id $record.processId -ErrorAction SilentlyContinue
if (!$process) { Write-Output 'Aurabot is already stopped.'; return }
$details = Get-CimInstance Win32_Process -Filter "ProcessId = $($process.Id)"
$expectedEntry = Join-Path $stackRoot 'node_modules\@deepseek-ai\dsh\lib\bin.js'
if ($process.StartTime.ToUniversalTime().Ticks.ToString() -ne $record.startTicks -or
    $record.entry -ne $expectedEntry -or
    $process.Path -ne $record.nodePath -or
    !$details.CommandLine.Contains($expectedEntry)) {
    throw 'The recorded process does not match this Aurabot stack. No process was stopped.'
}
Stop-Process -Id $process.Id
$process.WaitForExit(5000) | Out-Null
Write-Output 'Aurabot stopped.'
