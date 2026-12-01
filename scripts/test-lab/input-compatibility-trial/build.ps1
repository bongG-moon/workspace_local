[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Stage,
      [Parameter(Mandatory=$true)][string]$OutputDirectory, [string]$SdkPackage)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
$stageRoot=[IO.Path]::GetFullPath($Stage)
$out=[IO.Path]::GetFullPath($OutputDirectory)
if(Test-Path -LiteralPath $out){throw 'Choose a fresh output directory. No package is overwritten.'}
$sdkLock=Get-Content -LiteralPath (Join-Path $repo 'deploy\WebView2.lock.json') -Raw | ConvertFrom-Json
if(-not $SdkPackage){$SdkPackage=Join-Path $repo ('build\desktop-sdk\'+$sdkLock.version+'.nupkg')}
if(-not(Test-Path -LiteralPath $SdkPackage -PathType Leaf)){throw 'The existing locked WebView2 SDK package is required; this build does not download it.'}
if((Get-FileHash -LiteralPath $SdkPackage -Algorithm SHA256).Hash.ToLowerInvariant() -ne $sdkLock.sha256){throw 'WebView2 SDK hash mismatch.'}
& python -X utf8 -B (Join-Path $PSScriptRoot 'prepare.py') --destination $stageRoot --repository $repo
if($LASTEXITCODE -ne 0){throw 'Isolated trial source preparation failed.'}
$cache=Join-Path $stageRoot 'build\desktop-sdk'
New-Item -ItemType Directory -Path $cache -Force | Out-Null
$cachedPackage=Join-Path $cache ($sdkLock.version+'.nupkg')
Copy-Item -LiteralPath $SdkPackage -Destination $cachedPackage
& (Join-Path $PSScriptRoot '..\click-diagnostic-r9\build-native.ps1') -OutputDirectory (Join-Path $stageRoot 'build\desktop-host')
& (Join-Path $stageRoot 'deploy\New-WorkspaceDesktop.ps1') -SdkPackage $cachedPackage
# Keep extraction paths short enough for Windows 10/.NET Framework MAX_PATH.
$verification=Join-Path $repo ('build\itv-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
& (Join-Path $stageRoot 'deploy\New-WorkspaceStandalone.ps1') -OutputDirectory $out -VerificationDirectory $verification
& python -X utf8 -B (Join-Path $PSScriptRoot 'package.py') --stage $stageRoot --directory $out
if($LASTEXITCODE -ne 0){throw 'Trial packaging or byte verification failed.'}
