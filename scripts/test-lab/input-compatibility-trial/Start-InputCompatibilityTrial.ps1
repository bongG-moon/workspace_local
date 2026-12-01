[CmdletBinding()]
param([Parameter(Mandatory=$true)][ValidateSet('baseline','explicit-false','compatibility')][string]$Mode,
      [ValidateSet('light','detail')][string]$TraceMode='light', [string]$RunDirectory)
$ErrorActionPreference='Stop'
$manifestPath=Join-Path $PSScriptRoot 'trial-package.json'
$manifest=Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if($manifest.edition -ne 'input-compatibility-trial-2'){throw 'This launcher requires the matching experimental package.'}
$name=[string]$manifest.executable.name
if([IO.Path]::GetFileName($name) -ne $name -or -not $name.EndsWith('.exe')){throw 'Invalid trial executable name.'}
$application=Join-Path $PSScriptRoot $name
if((Get-FileHash -LiteralPath $application -Algorithm SHA256).Hash.ToLowerInvariant() -ne $manifest.executable.sha256){throw 'The trial application checksum does not match. Extract the complete ZIP again.'}
if(-not $RunDirectory){
  $letter=if($Mode -eq 'compatibility'){'B'}elseif($Mode -eq 'explicit-false'){'C'}else{'A'}
  $RunDirectory=Join-Path $env:LOCALAPPDATA ('CompanyAgent\input-trial\'+(Get-Date -Format 'yyMMdd-HHmmss')+'-'+$letter+'-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
}
$run=[IO.Path]::GetFullPath($RunDirectory)
if(Test-Path -LiteralPath $run){throw 'Choose a new run directory. Existing trial or production state is never reused.'}
New-Item -ItemType Directory -Path $run -ErrorAction Stop | Out-Null
$records=Join-Path $run 'records'
New-Item -ItemType Directory -Path $records -ErrorAction Stop | Out-Null
$requested=$Mode -eq 'compatibility'
$variant=if($Mode -eq 'compatibility'){'explicit-true'}elseif($Mode -eq 'explicit-false'){'explicit-false'}else{'unset'}
$option=if($Mode -eq 'baseline'){$null}else{$requested}
$utf8=New-Object Text.UTF8Encoding($false)
$launch=[ordered]@{edition=$manifest.edition; mode=$Mode; controllerVariant=$variant; controllerOptionRequested=$option; hostInputProcessingRequested=$requested;
  actualRoutingEvidence='records/input-trial-*.jsonl start.hostInputProcessing';
  traceMode=$TraceMode; startedUtc=[DateTime]::UtcNow.ToString('o');
  launcherOsVersion=[Environment]::OSVersion.Version.ToString();
  executableSha256=$manifest.executable.sha256; baseCommit=$manifest.baseCommit;
  provenanceSha256=$manifest.provenanceSha256; windows10FixVerified=$false}
$launchPath=Join-Path $run 'launch.json'
[IO.File]::WriteAllText($launchPath,($launch | ConvertTo-Json -Depth 5),$utf8)
$priorCompatibility=$env:AX_WORKSPACE_INPUT_COMPATIBILITY
$priorVariant=$env:AX_CLICK_INPUT_VARIANT
$priorTraceMode=$env:AX_CLICK_TRACE_MODE
$priorTraceDirectory=$env:AX_CLICK_TRACE_DIR
try {
  # Explicitly select every mode; inherited values must not alter the comparison.
  $env:AX_WORKSPACE_INPUT_COMPATIBILITY=if($requested){'1'}else{'0'}
  $env:AX_CLICK_INPUT_VARIANT=$variant
  $env:AX_CLICK_TRACE_MODE=$TraceMode
  $env:AX_CLICK_TRACE_DIR=$records
  $arguments=@('--state',('"'+(Join-Path $run 'state')+'"'),'--cache-root',('"'+(Join-Path $run 'cache')+'"'))
  $process=Start-Process -FilePath $application -ArgumentList $arguments -WindowStyle Hidden -PassThru
  $launch.bootstrapPid=$process.Id
  [IO.File]::WriteAllText($launchPath,($launch | ConvertTo-Json -Depth 5),$utf8)
} catch {
  $launch.launchFailed=$true
  [IO.File]::WriteAllText($launchPath,($launch | ConvertTo-Json -Depth 5),$utf8)
  throw
} finally {
  $env:AX_WORKSPACE_INPUT_COMPATIBILITY=$priorCompatibility
  $env:AX_CLICK_INPUT_VARIANT=$priorVariant
  $env:AX_CLICK_TRACE_MODE=$priorTraceMode
  $env:AX_CLICK_TRACE_DIR=$priorTraceDirectory
}
Write-Output ('Trial mode: '+$Mode+' / observation: '+$TraceMode)
Write-Output ('Results: '+$run)
Write-Output 'F8 marks a missed click. F9 stops recording. Recording stops after 5 minutes.'
Write-Output 'Close this trial from its tray menu before starting the other mode.'
