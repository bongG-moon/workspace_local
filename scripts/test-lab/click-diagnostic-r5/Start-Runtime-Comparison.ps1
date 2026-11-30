[CmdletBinding(SupportsShouldProcess = $true)]
param([string]$RuntimeFolder, [string]$DiagnosticExecutable)
$ErrorActionPreference = 'Stop'
if (-not $DiagnosticExecutable) {
    $DiagnosticExecutable = Join-Path $PSScriptRoot 'AX-Workspace-Click-Diagnostic-0.23.49-r5.exe'
}
$diagnostic = (Resolve-Path -LiteralPath $DiagnosticExecutable).Path
if ([IO.Path]::GetFileName($diagnostic) -ne 'AX-Workspace-Click-Diagnostic-0.23.49-r5.exe') {
    throw 'Choose the r5 click diagnostic executable from this package.'
}
if (-not $RuntimeFolder) {
    Add-Type -AssemblyName System.Windows.Forms
    $picker = New-Object System.Windows.Forms.FolderBrowserDialog
    $picker.Description = '비교할 WebView2 엔진 폴더를 선택하세요. msedgewebview2.exe가 들어 있는 폴더입니다.'
    $picker.ShowNewFolderButton = $false
    try {
        if ($picker.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $RuntimeFolder = $picker.SelectedPath
    } finally { $picker.Dispose() }
}
$runtime = (Resolve-Path -LiteralPath $RuntimeFolder).Path
$runtimeExe = Join-Path $runtime 'msedgewebview2.exe'
if (-not (Test-Path -LiteralPath $runtimeExe -PathType Leaf)) {
    throw 'The selected folder does not contain msedgewebview2.exe.'
}
$version = [Diagnostics.FileVersionInfo]::GetVersionInfo($runtimeExe).ProductVersion
$profile = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) ('CompanyAgent\ax-click-diagnostic\runtime-comparison\' + [Guid]::NewGuid().ToString('N'))
if (-not $PSCmdlet.ShouldProcess(('WebView2 ' + $version), '선택한 엔진과 별도 임시 프로필로 클릭 진단 실행')) { return }
$start = New-Object Diagnostics.ProcessStartInfo
$start.FileName = $diagnostic
$start.WorkingDirectory = [IO.Path]::GetDirectoryName($diagnostic)
$start.UseShellExecute = $false
$start.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
# Child-process environment only. Do not install/downgrade the shared runtime,
# change registry or user settings, or reuse a profile across runtime versions.
$start.EnvironmentVariables['WEBVIEW2_BROWSER_EXECUTABLE_FOLDER'] = $runtime
$start.EnvironmentVariables['WEBVIEW2_USER_DATA_FOLDER'] = $profile
$start.EnvironmentVariables['AX_CLICK_DIAGNOSTIC_RUNTIME_COMPARISON'] = '1'
$process = [Diagnostics.Process]::Start($start)
if ($null -eq $process) { throw 'The diagnostic process could not be started.' }
$process.Dispose()
Write-Output ('비교 진단을 실행했습니다. 선택한 엔진: ' + $version)
Write-Output '결과 JSON의 실제 runtime 값을 확인하세요. 기존 앱과 공용 엔진 설정은 바뀌지 않습니다.'
