[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Stage,
      [Parameter(Mandatory=$true)][string]$OutputDirectory, [switch]$BuildOnly)
$ErrorActionPreference='Stop'
$stageRoot=[IO.Path]::GetFullPath($Stage)
$out=[IO.Path]::GetFullPath($OutputDirectory)
if(Test-Path -LiteralPath $out){throw 'Choose a fresh startup test directory.'}
New-Item -ItemType Directory -Path $out | Out-Null
$hostSource=Join-Path $stageRoot 'deploy\Workspace.Desktop.cs'
$sdk=Join-Path $stageRoot 'build\desktop-host'
foreach($name in @('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll','dom-audit.js','trace-build.json')){
  Copy-Item -LiteralPath (Join-Path $sdk $name) -Destination $out
}
$exe=Join-Path $out 'InputTrial.StartupCheck.exe'
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$bodyWeight=if(Select-String -Quiet -LiteralPath $hostSource -SimpleMatch 'Workspace.NotoSansKR.Medium.ttf.gz'){'Medium'}else{'Regular'}
$arguments=@('/nologo','/target:winexe','/main:InputTrialStartupCheck','/platform:x64','/optimize+','/codepage:65001',('/out:'+$exe),
  ('/win32manifest:'+(Join-Path $stageRoot 'deploy\CompanyWorkspace.Standalone.manifest')),
  '/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll',
  ('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.Core.dll')),('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.WinForms.dll')),
  ('/resource:'+(Join-Path $stageRoot "deploy\fonts\NotoSansKR-$bodyWeight.ttf.gz")+",Workspace.NotoSansKR.$bodyWeight.ttf.gz"),
  ('/resource:'+(Join-Path $stageRoot 'deploy\fonts\NotoSansKR-SemiBold.ttf.gz')+',Workspace.NotoSansKR.SemiBold.ttf.gz'),
  $hostSource,(Join-Path $PSScriptRoot 'startup-check.cs'))
& $compiler @arguments
if($LASTEXITCODE -ne 0){throw 'Startup check compilation failed.'}
$meta=[ordered]@{hostSourceSha256=(Get-FileHash -LiteralPath $hostSource -Algorithm SHA256).Hash;
  harnessSha256=(Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'startup-check.cs') -Algorithm SHA256).Hash;
  traceBuildSha256=(Get-FileHash -LiteralPath (Join-Path $sdk 'trace-build.json') -Algorithm SHA256).Hash}
[IO.File]::WriteAllText((Join-Path $out 'startup-build.json'),($meta|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
if($BuildOnly){return}
$process=Start-Process -FilePath $exe -ArgumentList ('"'+$out+'"') -WorkingDirectory $out -WindowStyle Hidden -PassThru
if(-not $process.WaitForExit(240000)){Stop-Process -Id $process.Id;throw 'Startup test deadline exceeded.'}
$result=Get-Content -LiteralPath (Join-Path $out 'startup-result.json') -Raw | ConvertFrom-Json
$result | ConvertTo-Json -Depth 8
if($process.ExitCode -ne 0 -or -not $result.passed){throw 'Startup test failed.'}
