[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputDirectory,[ValidateRange(1,100)][int]$PerInterval=100,[switch]$BuildOnly)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$out=[IO.Path]::GetFullPath($OutputDirectory)
if(Test-Path -LiteralPath $out){throw 'Use a new isolated output directory.'}
New-Item -ItemType Directory -Path $out | Out-Null
$sdk=Join-Path $repo 'build\desktop-host'
foreach($name in @('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll')){Copy-Item -LiteralPath (Join-Path $sdk $name) -Destination $out}
$source=Join-Path $PSScriptRoot 'click-interval-webview.cs'
$meta=[ordered]@{sourceSha256=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash;productHostSourceSha256=(Get-FileHash -LiteralPath (Join-Path $repo 'deploy\Workspace.Desktop.cs') -Algorithm SHA256).Hash;productHostIncluded=$false;note='Fixed page hosted by independent WinForms WebView2 harness; product host hash is context only.'}
[IO.File]::WriteAllText((Join-Path $out 'matrix-build.json'),($meta|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$exe=Join-Path $out 'ClickInterval.WebView.exe'
$compilerArgs=@('/nologo','/target:winexe','/platform:x64','/optimize+','/codepage:65001',('/out:'+$exe),('/win32manifest:'+(Join-Path $repo 'deploy\CompanyWorkspace.Standalone.manifest')),
'/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll',
('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.Core.dll')),('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.WinForms.dll')),$source)
& $compiler @compilerArgs
if($LASTEXITCODE -ne 0){throw 'WebView interval harness compilation failed.'}
if($BuildOnly){return}
$process=Start-Process -FilePath $exe -ArgumentList @('"'+$out+'"',$PerInterval) -WorkingDirectory $out -WindowStyle Hidden -PassThru
if(-not $process.WaitForExit(720000)){Stop-Process -Id $process.Id;throw 'Owned interval harness deadline exceeded.'}
$result=Get-Content -LiteralPath (Join-Path $out 'webview-matrix.json') -Raw | ConvertFrom-Json
$result | Select-Object passed,complete,error,completedClicks,successfulClicks,runtime,intervals | ConvertTo-Json -Depth 6
if($process.ExitCode -ne 0){throw 'WebView interval harness reported a failure.'}
