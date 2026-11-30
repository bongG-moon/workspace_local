[CmdletBinding()]
param([string]$OutputDirectory, [string]$SdkPackage, [string]$VerificationDirectory)
$ErrorActionPreference = 'Stop'
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $PSScriptRoot 'dist\click-diagnostic' }
if ($SdkPackage) {
    $lock = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'deploy\WebView2.lock.json') -Raw | ConvertFrom-Json
    if ((Get-FileHash -LiteralPath $SdkPackage -Algorithm SHA256).Hash.ToLowerInvariant() -ne $lock.sha256) {
        throw 'WebView2 SDK hash mismatch.'
    }
    $cache = Join-Path $PSScriptRoot 'build\desktop-sdk'
    New-Item -ItemType Directory -Path $cache -Force | Out-Null
    Copy-Item -LiteralPath $SdkPackage -Destination (Join-Path $cache ($lock.version + '.nupkg'))
}
& (Join-Path $PSScriptRoot 'scripts\Sync-WorkspaceVersion.ps1')
if (-not $VerificationDirectory) {
    # Desktop-managed temporary roots can exceed legacy Windows path limits.
    $VerificationDirectory = Join-Path $PSScriptRoot ('build\verify-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
}
& (Join-Path $PSScriptRoot 'deploy\New-WorkspaceStandalone.ps1') -OutputDirectory $OutputDirectory -VerificationDirectory $VerificationDirectory

$report = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'build\workspace-standalone-0.23.49-build.json') -Raw | ConvertFrom-Json
$bundles = @(Get-ChildItem -LiteralPath (Join-Path $report.stage 'bundle') -Filter '*.zip')
if ($bundles.Count -ne 1) { throw 'Expected exactly one diagnostic source bundle.' }
$sourceZip = Join-Path $OutputDirectory 'AX-Workspace-Click-Diagnostic-0.23.49-r5-source.zip'
if (Test-Path -LiteralPath $sourceZip) { throw 'Diagnostic source bundle already exists.' }
Copy-Item -LiteralPath $bundles[0].FullName -Destination $sourceZip
Get-FileHash -LiteralPath $sourceZip -Algorithm SHA256
