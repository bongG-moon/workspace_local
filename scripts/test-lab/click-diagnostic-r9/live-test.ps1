[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputDirectory,[switch]$BuildOnly,[switch]$MemoryOnly,[switch]$WaitForStartFile)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
$out=[IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $out -Force | Out-Null
& (Join-Path $PSScriptRoot 'build-native.ps1') -OutputDirectory $out
$sdk=Join-Path $repo 'build\desktop-host'
foreach($name in @('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll')){Copy-Item -LiteralPath (Join-Path $sdk $name) -Destination $out}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'dom-audit.js') -Destination $out
$hostSource=Join-Path $repo 'deploy\Workspace.Desktop.cs'
$meta=[ordered]@{edition='click-diagnostic-9-live';hostSourceSha256=(Get-FileHash -LiteralPath $hostSource -Algorithm SHA256).Hash;traceSourceSha256=(Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'ClickTraceSession.cs') -Algorithm SHA256).Hash}
[IO.File]::WriteAllText((Join-Path $out 'trace-build.json'),($meta|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$exe=Join-Path $out 'ClickTrace.Live.exe'
$args=@('/nologo','/target:winexe','/main:TraceNativeLive','/platform:x64','/optimize+','/codepage:65001',('/out:'+$exe),('/win32manifest:'+(Join-Path $repo 'deploy\CompanyWorkspace.Standalone.manifest')),
'/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll',
('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.Core.dll')),('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.WinForms.dll')),
('/resource:'+(Join-Path $repo 'deploy\fonts\NotoSansKR-Regular.ttf.gz')+',Workspace.NotoSansKR.Regular.ttf.gz'),('/resource:'+(Join-Path $repo 'deploy\fonts\NotoSansKR-SemiBold.ttf.gz')+',Workspace.NotoSansKR.SemiBold.ttf.gz'),
$hostSource,(Join-Path $PSScriptRoot 'ClickTraceSession.cs'),(Join-Path $PSScriptRoot 'live-test.cs'))
& $compiler @args
if($LASTEXITCODE -ne 0){throw 'Live harness compilation failed.'}
if($BuildOnly){return}
$argument='"'+$out+'"'
if($MemoryOnly){$argument+=' memory'}
elseif($WaitForStartFile){$argument+=' armed'}
$p=Start-Process -FilePath $exe -ArgumentList $argument -WorkingDirectory $out -WindowStyle Hidden -PassThru
if(-not $p.WaitForExit(410000)){Stop-Process -Id $p.Id;throw 'Live harness deadline exceeded.'}
$result=Get-Content -LiteralPath (Join-Path $out 'live-result.json') -Raw | ConvertFrom-Json
$result | Select-Object passed,complete,error,succeeded,memoryOnly,scope | ConvertTo-Json
if($p.ExitCode -ne 0){throw 'Live harness reported a failure.'}
