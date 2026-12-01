[CmdletBinding()]
param([string]$OutputDirectory, [string]$HostExecutable, [switch]$Live, [switch]$Baseline, [switch]$ThreadOnly, [switch]$ContinueForeground, [switch]$CompileOnly)
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $repoRoot 'build\qa-notification-card' }
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
if ($Live -and $Baseline) { throw 'Select Live or Baseline, not both.' }
if (($ThreadOnly -or $ContinueForeground) -and -not ($Live -or $Baseline)) { throw 'Activation scope switches require Live or Baseline.' }
if ($ContinueForeground -and -not $ThreadOnly) { throw 'ContinueForeground requires ThreadOnly as its initial scope.' }
if (-not $HostExecutable) {
    $hostDirectory = & (Join-Path $repoRoot 'deploy\New-WorkspaceDesktop.ps1')
    $HostExecutable = Join-Path $hostDirectory 'Workspace.Desktop.exe'
}
$HostExecutable = (Resolve-Path -LiteralPath $HostExecutable).Path
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$testExe = Join-Path $OutputDirectory 'TestNotificationCard.exe'
$source = Join-Path $PSScriptRoot 'test-notification-card.cs'
$arguments = @('/nologo','/target:exe','/platform:x64','/codepage:65001',('/out:' + $testExe),
    ('/win32manifest:' + (Join-Path $repoRoot 'deploy\CompanyWorkspace.Standalone.manifest')),
    '/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll',
    '/reference:System.Windows.Forms.dll','/reference:Accessibility.dll',$source)
$compileOutput = & $compiler @arguments 2>&1
if ($LASTEXITCODE -ne 0) { throw ($compileOutput -join [Environment]::NewLine) }
if ($CompileOnly) { return $testExe }
$testArguments = @($HostExecutable, $OutputDirectory)
if ($Live) { $testArguments += '--live' }
if ($Baseline) { $testArguments += '--baseline' }
if ($ThreadOnly) { $testArguments += '--thread-only' }
if ($ContinueForeground) { $testArguments += '--continue-foreground' }
& $testExe @testArguments
if ($LASTEXITCODE -ne 0) { throw 'Native notification card checks failed.' }
