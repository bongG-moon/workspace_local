[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$AppFile,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$ExpectedSha256,
    [string]$OutputFile
)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
if(!$OutputFile){$OutputFile=Join-Path $repo 'build\AX-Workspace-Freeze-Check-056.exe'}
$AppFile=(Resolve-Path -LiteralPath $AppFile).Path
$OutputFile=[IO.Path]::GetFullPath($OutputFile)
if(Test-Path -LiteralPath $OutputFile){throw 'Choose a new output file.'}
function Get-FreezePayloadHash([string]$File) {
    $stream=[IO.File]::OpenRead($File)
    $sha=[Security.Cryptography.SHA256]::Create()
    try {return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','')}
    finally {$sha.Dispose();$stream.Dispose()}
}
$digest=Get-FreezePayloadHash $AppFile
if($digest -ne $ExpectedSha256 -or [Diagnostics.FileVersionInfo]::GetVersionInfo($AppFile).FileVersion -ne '0.23.56.0'){
    throw 'Expected the verified 0.23.56 standalone executable, not the setup file.'
}
# Read the exact embedded release inventory without running the app.
# Mirror the startup digest from local_app/build_identity.py.
$assembly=[Reflection.Assembly]::LoadFile($AppFile)
$manifest=$assembly.GetManifestResourceStream('WorkspacePayload.manifest.tsv')
if(!$manifest -or $manifest.Length -gt 1048576){throw 'Missing or invalid payload manifest.'}
$reader=[IO.StreamReader]::new($manifest)
$paths=[Collections.Generic.List[string]]::new()
$hashes=@{}
try {
    while($null -ne ($line=$reader.ReadLine())){
        if($line -cnotmatch '^([0-9a-f]{64})\tCompany-Workspace/(.+)$'){throw 'Invalid payload row.'}
        $path=$Matches[2]
        if($hashes.ContainsKey($path)){throw 'Duplicate payload row.'}
        $hashes[$path]=$Matches[1]
        if($path -match '^local_app/(?:web/)?[^/]+\.(py|ps1|cs|js|css|html)$' -and
            [IO.Path]::GetFileName($path) -notin @('companion.py','companion.js','harness_client.py')){$paths.Add($path)}
    }
} finally {$reader.Dispose()}
if($paths.Count -lt 1 -or $paths.Count -gt 256){throw 'Invalid payload inventory.'}
$paths.Sort([StringComparer]::Ordinal)
$framed=[Text.StringBuilder]::new()
foreach($path in $paths){[void]$framed.Append($path).Append([char]0).Append($hashes[$path]).Append("`n")}
$sha=[Security.Cryptography.SHA256]::Create()
try {$identity=[BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($framed.ToString()))).Replace('-','').Substring(0,12).ToLowerInvariant()}
finally {$sha.Dispose()}
$reference=[IO.Path]::Combine([IO.Path]::GetDirectoryName($OutputFile),('FreezeReference-'+[guid]::NewGuid().ToString('N')+'.cs'))
$code=@(
    'internal static class Reference {'
    ('internal const string Digest="'+$digest+'", Build="'+$identity+'";')
    'internal static readonly System.Collections.Generic.Dictionary<string,string> Files = new System.Collections.Generic.Dictionary<string,string> {'
    foreach($path in @('deploy/Workspace.Desktop.cs','local_app/web/app.js','local_app/web/app.css','local_app/web/index.html',
                       'local_app/web/rendering.js','local_app/web/layout.js','local_app/native_window.py',
                       'local_app/input_compatibility.py','local_app/server.py')){
        if(!$hashes.ContainsKey($path)){throw "Missing payload file $path"}
        '{ @"'+$path.Replace('/','\')+'", "'+$hashes[$path].Substring(0,12).ToUpperInvariant()+'" },'
    }
    '}; }'
)
$fw=Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319'
$inputs=@('Program.cs','LocalApp.cs','Recovery.cs','Report.cs','HistoryCheck.cs','WindowCheck.cs','Trials.cs','TrialInput.cs','DialogCheck.cs') | ForEach-Object {Join-Path $PSScriptRoot $_}
[IO.File]::WriteAllLines($reference,[string[]]$code,[Text.Encoding]::UTF8)
try {
    & "$fw\csc.exe" /nologo /langversion:5 /codepage:65001 /target:winexe /platform:x64 /optimize+ /warnaserror+ "/out:$OutputFile" "/win32icon:$repo\local_app\web\app-icon.ico" "/win32manifest:$PSScriptRoot\app.manifest" /r:System.Web.Extensions.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll "/r:$fw\WPF\UIAutomationClient.dll" "/r:$fw\WPF\UIAutomationTypes.dll" "/r:$fw\WPF\WindowsBase.dll" "/resource:$AppFile,AX-Workspace-0.23.56.exe" $reference @inputs
    if($LASTEXITCODE -ne 0){throw 'C# build failed'}
} finally {Remove-Item -LiteralPath $reference -Force}
[pscustomobject]@{Algorithm='SHA256';Path=$OutputFile;Hash=(Get-FreezePayloadHash $OutputFile);BuildIdentity=$identity}
