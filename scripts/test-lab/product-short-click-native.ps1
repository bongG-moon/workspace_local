[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputDirectory,[switch]$BuildOnly)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$out=[IO.Path]::GetFullPath($OutputDirectory)
if(Test-Path -LiteralPath $out){throw 'Choose a fresh isolated output directory.'}
New-Item -ItemType Directory -Path $out | Out-Null
& (Join-Path $PSScriptRoot 'click-diagnostic-r9\build-native.ps1') -OutputDirectory $out
$sdk=Join-Path $repo 'build\desktop-host'
foreach($name in @('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll')){Copy-Item -LiteralPath (Join-Path $sdk $name) -Destination $out}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'product-short-click-native.js') -Destination $out
$source=Join-Path $PSScriptRoot 'product-short-click-native.cs'
$hostSource=Join-Path $repo 'deploy\Workspace.Desktop.cs'
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$exe=Join-Path $out 'Product.ShortClick.Native.exe'
$compilerArgs=@('/nologo','/target:winexe','/main:ProductShortClickNative','/platform:x64','/optimize+','/codepage:65001',('/out:'+$exe),('/win32manifest:'+(Join-Path $repo 'deploy\CompanyWorkspace.Standalone.manifest')),
'/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll',
('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.Core.dll')),('/reference:'+(Join-Path $sdk 'Microsoft.Web.WebView2.WinForms.dll')),
('/resource:'+(Join-Path $repo 'deploy\fonts\NotoSansKR-Regular.ttf.gz')+',Workspace.NotoSansKR.Regular.ttf.gz'),
('/resource:'+(Join-Path $repo 'deploy\fonts\NotoSansKR-SemiBold.ttf.gz')+',Workspace.NotoSansKR.SemiBold.ttf.gz'),$hostSource,$source)
& $compiler @compilerArgs
if($LASTEXITCODE -ne 0){throw 'Product input harness compilation failed.'}
$sources=[ordered]@{}
foreach($relative in @('deploy/Workspace.Desktop.cs','local_app/web/app.js','local_app/web/rendering.js','local_app/web/attachments.js','local_app/web/index.html','local_app/server.py','local_app/native_window.py','local_app/input_compatibility.py','local_app/web/input-compatibility.js','local_app/web/input-compatibility.css','scripts/test-lab/product-short-click-native.cs','scripts/test-lab/product-short-click-native.py','scripts/test-lab/product-short-click-native.js')){$sources[$relative]=(Get-FileHash -LiteralPath (Join-Path $repo $relative) -Algorithm SHA256).Hash}
$baseCommit=(& git -C $repo rev-parse HEAD).Trim()
& git -C $repo diff --quiet -- deploy/Workspace.Desktop.cs
$hostChangedFromHead=$LASTEXITCODE -eq 1
[IO.File]::WriteAllText((Join-Path $out 'product-build.json'),([ordered]@{format=1;productionHostCompiledWithoutTestRewrite=$true;productionHostChangedFromHEAD=$hostChangedFromHead;baseCommit=$baseCommit;parentTrayNotificationE2E=$false;keyboardTransitionScenario='explicit_opt_in_one_key_fresh_empty_idle_process';sources=$sources}|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
if($BuildOnly){Write-Output $exe;return}
throw 'Build complete. Launch product-short-click-native.py with --output from the coordinating test session; arm only after observing its owned window.'
