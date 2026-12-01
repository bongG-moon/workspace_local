[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputDirectory,
      [ValidateSet('sendinput','posted')][string]$Mode='sendinput',
      [bool]$AllowHostInputProcessing=$false,[ValidateRange(1,30)][int]$PerInterval=20,
      [ValidateRange(0,1000)][int]$HostStallMs=0,[switch]$BuildOnly)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$out=[IO.Path]::GetFullPath($OutputDirectory)
if(Test-Path -LiteralPath $out){throw 'Choose a new output directory and profile for each A/B run.'}
New-Item -ItemType Directory -Path $out | Out-Null
& (Join-Path $PSScriptRoot 'click-diagnostic-r9\build-native.ps1') -OutputDirectory $out
$sdk=Join-Path $repo 'build\desktop-host'
foreach($name in @('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll')){Copy-Item -LiteralPath (Join-Path $sdk $name) -Destination $out}
$source=Join-Path $PSScriptRoot 'short-click-host-ab.cs'
$meta=[ordered]@{sourceSha256=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash;nativeTraceSha256=(Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'click-diagnostic-r9\native-trace.cpp') -Algorithm SHA256).Hash;productHostIncluded=$false;mode=$Mode;allowHostInputProcessing=$AllowHostInputProcessing;hostStallMs=$HostStallMs;note='Independent fixed page comparison. SendInput waits for own foreground and an explicit start.signal. Posted mode bypasses real OS input routing.'}
[IO.File]::WriteAllText((Join-Path $out 'ab-build.json'),($meta|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$exe=Join-Path $out 'ShortClick.HostAB.exe'
$compilerArgs=@('/nologo','/target:winexe','/platform:x64','/optimize+','/codepage:65001',('/out:'+$exe),('/win32manifest:'+(Join-Path $repo 'deploy\CompanyWorkspace.Standalone.manifest')),
'/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll',
('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.Core.dll')),('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.WinForms.dll')),$source)
& $compiler @compilerArgs
if($LASTEXITCODE -ne 0){throw 'Native input comparison harness compilation failed.'}
$launch=@('"'+$out+'"',$Mode,$AllowHostInputProcessing.ToString().ToLowerInvariant(),$PerInterval,$HostStallMs)
[IO.File]::WriteAllText((Join-Path $out 'launch-arguments.txt'),($launch -join ' '),[Text.UTF8Encoding]::new($false))
$runConfig=[ordered]@{output=$out;mode=$Mode;allowHostInputProcessing=$AllowHostInputProcessing;perInterval=$PerInterval;hostStallMs=$HostStallMs}
[IO.File]::WriteAllText((Join-Path $out 'ab-run.json'),($runConfig|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
if($BuildOnly){Write-Output $exe;return}
$process=Start-Process -FilePath $exe -ArgumentList $launch -WorkingDirectory $out -WindowStyle Hidden -PassThru
if(-not $process.WaitForExit(450000)){Stop-Process -Id $process.Id;throw 'Owned comparison harness deadline exceeded.'}
$result=Get-Content -LiteralPath (Join-Path $out 'short-click-result.json') -Raw | ConvertFrom-Json
$result | Select-Object passed,complete,error,mode,allowHostInputProcessing,hostStallMs,attempted,successful,runtime | ConvertTo-Json
if($process.ExitCode -ne 0){throw 'Native input comparison reported a failure or unavailable desktop.'}
