[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputDirectory, [switch]$RunSelfTest)
$ErrorActionPreference='Stop'
$out=[IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $out -Force | Out-Null
$vswhere=Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs=& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'x64 Visual C++ build tools are required; no installation is attempted.' }
$vc=(Get-ChildItem -LiteralPath (Join-Path $vs 'VC\Tools\MSVC') -Directory | Sort-Object Name -Descending | Select-Object -First 1).FullName
$kits=Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10'
$sdk=(Get-ChildItem -LiteralPath (Join-Path $kits 'Include') -Directory | Where-Object {Test-Path -LiteralPath (Join-Path $_.FullName 'um\windows.h')} | Sort-Object Name -Descending | Select-Object -First 1).Name
$compiler=Join-Path $vc 'bin\Hostx64\x64\cl.exe'
$include=@(('/I'+(Join-Path $vc 'include')))
foreach($dir in @('shared','um','ucrt')){$include+=('/I'+(Join-Path $kits ('Include\'+$sdk+'\'+$dir)))}
$libraries=@(('/LIBPATH:'+(Join-Path $vc 'lib\x64')),('/LIBPATH:'+(Join-Path $kits ('Lib\'+$sdk+'\um\x64'))),('/LIBPATH:'+(Join-Path $kits ('Lib\'+$sdk+'\ucrt\x64'))),'user32.lib')
$dll=Join-Path $out 'AxClickTrace.dll'
& $compiler '/nologo' '/LD' '/MT' '/O2' '/W4' @include (Join-Path $PSScriptRoot 'native-trace.cpp') ('/Fo'+(Join-Path $out 'native-trace.obj')) ('/Fe'+$dll) '/link' @libraries
if($LASTEXITCODE -ne 0){throw 'Diagnostic native DLL compilation failed.'}
$exe=Join-Path $out 'Trace.SelfTest.exe'
& $compiler '/nologo' '/MT' '/O2' '/W4' @include (Join-Path $PSScriptRoot 'native-selftest.cpp') ('/Fo'+(Join-Path $out 'native-selftest.obj')) ('/Fe'+$exe) '/link' @libraries
if($LASTEXITCODE -ne 0){throw 'Diagnostic self-test compilation failed.'}
if($RunSelfTest){
  $result=Join-Path $out 'native-selftest.json'
  $p=Start-Process -FilePath $exe -ArgumentList ('"'+$result+'"') -WindowStyle Hidden -PassThru
  if(-not $p.WaitForExit(60000)){Stop-Process -Id $p.Id;throw 'Native recorder self-test deadline exceeded.'}
  if($p.ExitCode -ne 0){throw ('Native recorder self-test failed: '+$result)}
  Get-Content -LiteralPath $result
}
