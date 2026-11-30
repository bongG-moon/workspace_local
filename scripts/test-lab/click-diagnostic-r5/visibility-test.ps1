[CmdletBinding()]
param([string]$Stage, [string]$OutputDirectory, [switch]$BuildOnly)
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
if (-not $Stage) { $Stage = Join-Path $repoRoot 'build\click-diagnostic-0.23.49-r5' }
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $repoRoot ('outputs\ax-click-diagnostic-0.23.49-r5\visibility\' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
$stageRoot = (Resolve-Path -LiteralPath $Stage).Path
$outputRoot = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $outputRoot -Force | Out-Null
$source = Join-Path $stageRoot 'deploy\Workspace.Desktop.cs'
$module = Join-Path $stageRoot 'local_app\web\click-diagnostic.js'
$nativeText = [IO.File]::ReadAllText($source)
$marker = 'internal sealed class ClickDiagnosticPanel : System.Windows.Forms.FlowLayoutPanel'
$offset = $nativeText.IndexOf($marker, [StringComparison]::Ordinal)
if ($offset -lt 0 -or $nativeText.IndexOf($marker, $offset + $marker.Length, [StringComparison]::Ordinal) -ge 0) { throw 'Expected exactly one native diagnostic panel.' }
$extracted = Join-Path $outputRoot 'Exact-ClickDiagnosticPanel.cs'
[IO.File]::WriteAllText($extracted, "using System;`r`n" + $nativeText.Substring($offset), [Text.UTF8Encoding]::new($false))
$sdk = Join-Path $stageRoot 'build\desktop-host'
foreach ($name in @('Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll')) {
    Copy-Item -LiteralPath (Join-Path $sdk $name) -Destination (Join-Path $outputRoot $name)
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$exe = Join-Path $outputRoot 'ClickDiagnostic.LiveWebViewSmoke.exe'
$harness = Join-Path $PSScriptRoot 'visibility-test.cs'
$compileArguments = @('/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001', ('/out:' + $exe),
    ('/win32manifest:' + (Join-Path $stageRoot 'deploy\CompanyWorkspace.Standalone.manifest')),
    '/reference:System.dll', '/reference:System.Core.dll', '/reference:System.Drawing.dll', '/reference:System.Windows.Forms.dll', '/reference:System.Web.Extensions.dll',
    ('/reference:' + (Join-Path $outputRoot 'Microsoft.Web.WebView2.Core.dll')),
    ('/reference:' + (Join-Path $outputRoot 'Microsoft.Web.WebView2.WinForms.dll')), $harness, $extracted)
& $compiler $compileArguments
if ($LASTEXITCODE -ne 0) { throw 'Real WebView2 smoke harness did not compile.' }
$provenance = [ordered]@{ nativeSource = $source; nativeSourceSha256 = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant();
    extractedClassSha256 = (Get-FileHash -LiteralPath $extracted -Algorithm SHA256).Hash.ToLowerInvariant();
    webModule = $module; webModuleSha256 = (Get-FileHash -LiteralPath $module -Algorithm SHA256).Hash.ToLowerInvariant();
    webStylesSha256 = (Get-FileHash -LiteralPath ([IO.Path]::ChangeExtension($module, '.css')) -Algorithm SHA256).Hash.ToLowerInvariant();
    processManifestSha256 = (Get-FileHash -LiteralPath (Join-Path $stageRoot 'deploy\CompanyWorkspace.Standalone.manifest') -Algorithm SHA256).Hash.ToLowerInvariant();
    harnessSha256 = (Get-FileHash -LiteralPath $harness -Algorithm SHA256).Hash.ToLowerInvariant();
    launcherSha256 = (Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash.ToLowerInvariant();
    executableSha256 = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant() }
$provenance | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $outputRoot 'provenance.json') -Encoding UTF8
if ($BuildOnly) { Write-Output ('Real WebView2 smoke harness compiled: ' + $exe); return }
$arguments = '"' + $module + '" "' + $outputRoot + '"'
$process = Start-Process -FilePath $exe -ArgumentList $arguments -PassThru -WindowStyle Hidden
if (-not $process.WaitForExit(45000)) {
    Stop-Process -Id $process.Id -ErrorAction SilentlyContinue
    throw 'Real WebView2 smoke exceeded its 45-second outer deadline.'
}
$process.Refresh()
$resultPath = Join-Path $outputRoot 'result.json'
if (-not (Test-Path -LiteralPath $resultPath)) { throw 'Real WebView2 smoke exited without a result.' }
$result = Get-Content -LiteralPath $resultPath -Raw | ConvertFrom-Json
if ($process.ExitCode -ne 0 -or -not $result.passed) { throw ('Real WebView2 smoke failed: ' + $result.exception + ' / ' + $result.error) }
Write-Output ('Real WebView2 smoke passed: ' + $result.checks.Count + ' checks; ' + $resultPath)
