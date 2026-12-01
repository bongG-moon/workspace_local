[CmdletBinding()]
param([ValidateSet('off','light','detail')][string]$Mode='light',[string]$RunDirectory)
$ErrorActionPreference='Stop'
$apps=@(Get-ChildItem -LiteralPath $PSScriptRoot -Filter 'AX-Workspace-*.exe' -File)
if($apps.Count -ne 1){throw 'Keep exactly one diagnostic application EXE beside this launcher.'}
if(-not $RunDirectory){$RunDirectory=Join-Path $env:LOCALAPPDATA ('CompanyAgent\click-r9\'+[Guid]::NewGuid().ToString('N'))}
$run=[IO.Path]::GetFullPath($RunDirectory)
if(Test-Path -LiteralPath $run){throw 'Use a new run directory. Existing application state is never reused.'}
New-Item -ItemType Directory -Path $run -ErrorAction Stop | Out-Null
$priorMode=$env:AX_CLICK_TRACE_MODE
$priorDirectory=$env:AX_CLICK_TRACE_DIR
$arguments=@('--state',('"'+(Join-Path $run 'state')+'"'),'--cache-root',('"'+(Join-Path $run 'cache')+'"'))
# User explicitly opens this diagnostic application. The launcher window stays hidden.
try {
  $env:AX_CLICK_TRACE_MODE=$Mode
  $env:AX_CLICK_TRACE_DIR=Join-Path $run 'records'
  Start-Process -FilePath $apps[0].FullName -ArgumentList $arguments -WindowStyle Hidden | Out-Null
} finally { $env:AX_CLICK_TRACE_MODE=$priorMode; $env:AX_CLICK_TRACE_DIR=$priorDirectory }
Write-Output ('Diagnostic mode: '+$Mode+'; result directory: '+$run)
