[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$DiagnosticExecutable, [Parameter(Mandatory=$true)][string]$RuntimeFolder)
$ErrorActionPreference = 'Stop'
$launcher = Join-Path $PSScriptRoot 'Start-Runtime-Comparison.ps1'
$keys = @('WEBVIEW2_BROWSER_EXECUTABLE_FOLDER', 'WEBVIEW2_USER_DATA_FOLDER', 'AX_CLICK_DIAGNOSTIC_RUNTIME_COMPARISON')
$before = @{}
foreach ($key in $keys) { $before[$key] = [Environment]::GetEnvironmentVariable($key, 'Process') }
$profileRoot = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'CompanyAgent\ax-click-diagnostic\runtime-comparison'
$profilesBefore = @(if (Test-Path -LiteralPath $profileRoot) { Get-ChildItem -LiteralPath $profileRoot -Directory | Select-Object -ExpandProperty Name })
$errors = $null
[void][Management.Automation.Language.Parser]::ParseFile($launcher, [ref]$null, [ref]$errors)
if ($errors.Count) { throw 'Launcher syntax invalid.' }
& $launcher -DiagnosticExecutable $DiagnosticExecutable -RuntimeFolder $RuntimeFolder -WhatIf
foreach ($key in $keys) {
    if ([Environment]::GetEnvironmentVariable($key, 'Process') -cne $before[$key]) { throw 'Launcher changed parent environment.' }
}
$profilesAfter = @(if (Test-Path -LiteralPath $profileRoot) { Get-ChildItem -LiteralPath $profileRoot -Directory | Select-Object -ExpandProperty Name })
if (($profilesBefore -join '|') -cne ($profilesAfter -join '|')) { throw 'WhatIf created a profile.' }
$text = [IO.File]::ReadAllText($launcher)
foreach ($key in $keys) { if (-not $text.Contains("EnvironmentVariables['" + $key + "']")) { throw 'Child environment override missing.' } }
if ($text -match 'SetEnvironmentVariable|Set-ItemProperty|Remove-Item|ExecutionPolicy') { throw 'Unexpected global environment or policy mutation.' }
$out = Join-Path $PSScriptRoot '..\..\..\outputs\ax-click-diagnostic-0.23.49-r5\runtime-launcher-verification.json'
$result = [ordered]@{passed=$true; checks=@('PowerShell parser', 'Real executable and runtime folder accepted in WhatIf', 'Parent environment unchanged', 'WhatIf creates no profile', 'Child-only environment configuration present', 'No global settings mutation commands'); launcherSha256=(Get-FileHash -LiteralPath $launcher -Algorithm SHA256).Hash.ToLowerInvariant(); limitations=@('This is a dry-run and configuration test. A different engine is not launched by this test.');}
$result | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $out -Encoding UTF8
Write-Output ('Runtime launcher checks passed: ' + $result.checks.Count)
