[CmdletBinding()]
param(
  [ValidateSet('off','light','detail')][string]$Mode='light',
  [string]$RunDirectory,
  [string]$BrowserExecutableFolder,
  [switch]$KeyboardBoundaryTrace,
  [ValidateRange(1,30)][int]$StartupTimeoutSeconds=30
)
$ErrorActionPreference='Stop'
if($KeyboardBoundaryTrace -and $Mode -eq 'off'){throw 'Keyboard boundary observation requires light or detail mode.'}
$apps=@(Get-ChildItem -LiteralPath $PSScriptRoot -Filter 'AX-Workspace-*.exe' -File)
if($apps.Count -ne 1){throw 'Keep exactly one diagnostic application EXE beside this launcher.'}
$runtimeFolder=$null
if($PSBoundParameters.ContainsKey('BrowserExecutableFolder')){
  if([string]::IsNullOrWhiteSpace($BrowserExecutableFolder)){throw 'Specify an existing Runtime directory.'}
  $runtimeItem=Get-Item -LiteralPath $BrowserExecutableFolder -ErrorAction Stop
  if(-not $runtimeItem.PSIsContainer){throw 'The Runtime path must be a directory.'}
  $runtimeFolder=$runtimeItem.FullName
}
if(-not $RunDirectory){$RunDirectory=Join-Path $env:LOCALAPPDATA ('CompanyAgent\click-r9\'+[Guid]::NewGuid().ToString('N'))}
$run=[IO.Path]::GetFullPath($RunDirectory)
if(Test-Path -LiteralPath $run){throw 'Use a new run directory. Existing application state is never reused.'}
New-Item -ItemType Directory -Path $run -ErrorAction Stop | Out-Null
$startupFile=Join-Path $run 'startup-runtime.json'
$resultFile=Join-Path $run 'launch-result.json'
$records=Join-Path $run 'records'
$result=[ordered]@{
  format=1;status='starting';mode=$Mode;startedUtc=[DateTime]::UtcNow.ToString('o')
  keyboardBoundaryRequested=[bool]$KeyboardBoundaryTrace
  runtimeRequested=[bool]$runtimeFolder
  requestedFolderName=$(if($runtimeFolder){Split-Path -Leaf $runtimeFolder}else{$null})
  runtime=$null;loadedFromRequestedFolder=$null;processExitCode=$null
  recordingStatus=$(if($Mode -eq 'off'){'disabled'}else{'not_confirmed'})
  clickSuccessVerified=$false;childMayStillBeRunning=$false
  meaning='Process launch and Runtime verification only. Recording completion, application readiness and click success are not verified.'
}
function Write-LaunchResult {
  $temporary=$resultFile+'.'+[Guid]::NewGuid().ToString('N')+'.tmp'
  [IO.File]::WriteAllText($temporary,($result|ConvertTo-Json -Depth 8),[Text.UTF8Encoding]::new($false))
  if([IO.File]::Exists($resultFile)){[IO.File]::Replace($temporary,$resultFile,[NullString]::Value)}else{[IO.File]::Move($temporary,$resultFile)}
}
$child=$null
try {
  Write-LaunchResult
  $info=[Diagnostics.ProcessStartInfo]::new()
  $info.FileName=$apps[0].FullName
  $info.Arguments='--state "'+(Join-Path $run 'state')+'" --cache-root "'+(Join-Path $run 'cache')+'"'
  $info.UseShellExecute=$false;$info.CreateNoWindow=$true;$info.WindowStyle=[Diagnostics.ProcessWindowStyle]::Hidden
  # Only the new child receives these values. Never mutate the launching shell.
  $info.EnvironmentVariables['AX_CLICK_TRACE_MODE']=$Mode
  # Recording test keys is explicit per run; inherited settings never enable it.
  $info.EnvironmentVariables['AX_CLICK_TRACE_KEYS']=$(if($KeyboardBoundaryTrace){'1'}else{'0'})
  $info.EnvironmentVariables['AX_CLICK_TRACE_DIR']=$records
  $info.EnvironmentVariables['AX_CLICK_TRACE_STARTUP_FILE']=$startupFile
  $info.EnvironmentVariables.Remove('AX_CLICK_TRACE_BROWSER_EXECUTABLE_FOLDER')
  $info.EnvironmentVariables['WEBVIEW2_USER_DATA_FOLDER']=Join-Path $run 'state\webview2'
  if($runtimeFolder){
    $info.EnvironmentVariables['AX_CLICK_TRACE_BROWSER_EXECUTABLE_FOLDER']=$runtimeFolder
    $info.EnvironmentVariables['WEBVIEW2_BROWSER_EXECUTABLE_FOLDER']=$runtimeFolder
  }
  $child=[Diagnostics.Process]::Start($info)
  $result['bootstrapPid']=$child.Id;$result.childMayStillBeRunning=$true
  Write-LaunchResult
  $deadline=[Diagnostics.Stopwatch]::StartNew()
  while(-not [IO.File]::Exists($startupFile)){
    if($child.HasExited -and $child.ExitCode -ne 0){throw 'The diagnostic bootstrap failed before Runtime verification.'}
    if($deadline.Elapsed.TotalSeconds -ge $StartupTimeoutSeconds){throw 'Runtime verification timed out; close the diagnostic app from its tray if it remains running.'}
    Start-Sleep -Milliseconds 100
  }
  $startup=Get-Content -LiteralPath $startupFile -Raw | ConvertFrom-Json
  $result.runtime=$startup.runtime;$result.loadedFromRequestedFolder=$startup.loadedFromRequestedFolder
  $result['hostPid']=$startup.hostPid
  if($startup.status -ne 'runtime_verified' -or [string]::IsNullOrWhiteSpace($startup.runtime) -or
      $startup.requested -isnot [bool] -or $startup.requested -ne [bool]$runtimeFolder -or
      ($runtimeFolder -and ($startup.loadedFromRequestedFolder -isnot [bool] -or $startup.loadedFromRequestedFolder -ne $true))){
    throw 'The loaded Runtime could not be verified against the requested configuration.'
  }
  if($child.HasExited -and $child.ExitCode -ne 0){throw 'The diagnostic bootstrap failed during Runtime verification.'}
  $result.status='started';Write-LaunchResult
  Write-Output ('Diagnostic '+$result.status+'; mode: '+$Mode+'; result directory: '+$run)
  Write-Output 'This result does not determine whether clicks succeeded.'
} catch {
  $result.status='failed';$result['error']=$_.Exception.Message
  if($child){
    if($child.HasExited){$result.processExitCode=$child.ExitCode}
    # The bootstrap may have spawned a host; its exit alone cannot prove tree cleanup.
    $result.childMayStillBeRunning=$true
  }
  $result['cleanup']='No process tree was force-terminated. Close this diagnostic app from its tray if still running; normal apps are untouched.'
  Write-LaunchResult
  throw
} finally {if($child){$child.Dispose()}}
