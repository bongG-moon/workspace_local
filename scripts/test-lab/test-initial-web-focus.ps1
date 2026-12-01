[CmdletBinding()]
param([string]$OutputDirectory, [string]$SdkDirectory, [switch]$CompileOnly)
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $repoRoot 'build\qa-initial-web-focus' }
if (-not $SdkDirectory) { $SdkDirectory = Join-Path $repoRoot 'build\desktop-host' }
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
$SdkDirectory = [IO.Path]::GetFullPath($SdkDirectory)
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
foreach ($name in @('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll')) {
    $sourcePath = Join-Path $SdkDirectory $name
    if (-not (Test-Path -LiteralPath $sourcePath)) { throw "Build deploy/New-WorkspaceDesktop.ps1 first; missing SDK asset: $name" }
    Copy-Item -LiteralPath $sourcePath -Destination $OutputDirectory -Force
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$testExe = Join-Path $OutputDirectory 'TestInitialWebFocus.exe'
$testSource = Join-Path $PSScriptRoot 'test-initial-web-focus.cs'
$hostSource = Join-Path $repoRoot 'deploy\Workspace.Desktop.cs'
$arguments = @('/nologo','/target:exe','/main:InitialWebFocusTests','/platform:x64','/codepage:65001',('/out:' + $testExe),
    ('/win32manifest:' + (Join-Path $repoRoot 'deploy\CompanyWorkspace.Standalone.manifest')),
    '/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll',
    '/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll',
    ('/reference:' + (Join-Path $SdkDirectory 'Microsoft.Web.WebView2.Core.dll')),
    ('/reference:' + (Join-Path $SdkDirectory 'Microsoft.Web.WebView2.WinForms.dll')),
    ('/resource:' + (Join-Path $repoRoot 'deploy\fonts\NotoSansKR-Regular.ttf.gz') + ',Workspace.NotoSansKR.Regular.ttf.gz'),
    ('/resource:' + (Join-Path $repoRoot 'deploy\fonts\NotoSansKR-SemiBold.ttf.gz') + ',Workspace.NotoSansKR.SemiBold.ttf.gz'),
    $hostSource, $testSource)
$compileOutput = & $compiler @arguments 2>&1
if ($LASTEXITCODE -ne 0) { throw ($compileOutput -join [Environment]::NewLine) }
$sources = [ordered]@{}
foreach ($relative in @('deploy/Workspace.Desktop.cs','scripts/test-lab/test-initial-web-focus.cs')) {
    $sources[$relative] = (Get-FileHash -LiteralPath (Join-Path $repoRoot $relative) -Algorithm SHA256).Hash
}
$build = [ordered]@{format=1; scope='native_initial_focus_guards_only'; productionHostCompiledWithoutTestRewrite=$true; sources=$sources}
[IO.File]::WriteAllText((Join-Path $OutputDirectory 'build.json'), ($build | ConvertTo-Json -Depth 5), [Text.UTF8Encoding]::new($false))
if ($CompileOnly) { return $testExe }
# Coordinate execution with other native UI tests: this fixture activates only
# its own forms but requires foreground ownership. It sends no system input.
& $testExe (Join-Path $OutputDirectory 'result.json')
if ($LASTEXITCODE -ne 0) { throw 'Initial WebView native focus guard checks failed; inspect result.json.' }
