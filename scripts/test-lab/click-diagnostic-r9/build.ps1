[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Stage,[string]$OutputDirectory,[string]$SdkPackage,[switch]$HostOnly)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
$stageRoot=[IO.Path]::GetFullPath($Stage)
& python -X utf8 -B (Join-Path $PSScriptRoot 'prepare.py') --destination $stageRoot --repository $repo
if($LASTEXITCODE -ne 0){throw 'Isolated source preparation failed.'}
if(-not $SdkPackage){$sdkLock=Get-Content -LiteralPath (Join-Path $repo 'deploy\WebView2.lock.json') -Raw | ConvertFrom-Json;$SdkPackage=Join-Path $repo ('build\desktop-sdk\'+$sdkLock.version+'.nupkg')}
if(-not(Test-Path -LiteralPath $SdkPackage -PathType Leaf)){throw 'Provide the existing locked WebView2 SDK package; this diagnostic build does not download it.'}
$sdkLock=Get-Content -LiteralPath (Join-Path $repo 'deploy\WebView2.lock.json') -Raw | ConvertFrom-Json
if((Get-FileHash -LiteralPath $SdkPackage -Algorithm SHA256).Hash.ToLowerInvariant() -ne $sdkLock.sha256){throw 'WebView2 SDK hash mismatch.'}
$cache=Join-Path $stageRoot 'build\desktop-sdk'
New-Item -ItemType Directory -Path $cache -Force | Out-Null
$cachedPackage=Join-Path $cache ($sdkLock.version+'.nupkg')
Copy-Item -LiteralPath $SdkPackage -Destination $cachedPackage
& (Join-Path $PSScriptRoot 'build-native.ps1') -OutputDirectory (Join-Path $stageRoot 'build\desktop-host')
& (Join-Path $stageRoot 'deploy\New-WorkspaceDesktop.ps1') -SdkPackage $cachedPackage
if($HostOnly){return}
if(-not $OutputDirectory){throw 'Specify a fresh output directory for the portable application.'}
$out=[IO.Path]::GetFullPath($OutputDirectory)
$verification=Join-Path $repo ('build\trace-verify-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
& (Join-Path $stageRoot 'deploy\New-WorkspaceStandalone.ps1') -OutputDirectory $out -VerificationDirectory $verification
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Start-ClickTrace.ps1') -Destination $out
Copy-Item -LiteralPath (Join-Path $PSScriptRoot '클릭-진단-시작.cmd') -Destination $out
Copy-Item -LiteralPath (Join-Path $PSScriptRoot '키-입력-전후-진단-시작.cmd') -Destination $out
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md') -Destination (Join-Path $out '사용안내.md')
Get-ChildItem -LiteralPath $out -File | Get-FileHash -Algorithm SHA256 | Select-Object Path,Hash
