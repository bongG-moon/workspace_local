[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [string]$ProductRoot = (Join-Path $PSScriptRoot '..\..')
)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$product=(Resolve-Path -LiteralPath $ProductRoot).Path
$out=[IO.Path]::GetFullPath($OutputDirectory)
if(Test-Path -LiteralPath $out){throw 'Choose a fresh isolated output directory.'}
$productFiles=@('deploy/Workspace.Desktop.cs','deploy/CompanyWorkspace.Standalone.manifest',
    'local_app/web/app.js','local_app/web/rendering.js','local_app/web/attachments.js',
    'local_app/web/workflow.js','local_app/server.py','local_app/native_window.py','local_app/tray.py')
foreach($name in $productFiles){if(!(Test-Path -LiteralPath (Join-Path $product $name) -PathType Leaf)){throw "Product root is missing $name"}}
$sdkNames=@('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll')
$sdk=Join-Path $product 'desktop'
if(!(Test-Path -LiteralPath $sdk -PathType Container)){
    if($product -ne $repo){throw 'Alternate product root must include its bundled desktop SDK; unverified repository SDK fallback is not allowed.'}
    $sdk=Join-Path $product 'build\desktop-host'
}
foreach($name in $sdkNames){if(!(Test-Path -LiteralPath (Join-Path $sdk $name) -PathType Leaf)){throw "Chosen product SDK is missing $name"}}
New-Item -ItemType Directory -Path $out | Out-Null
$sdkHashes=[ordered]@{}
foreach($name in $sdkNames){
    $source=Join-Path $sdk $name
    Copy-Item -LiteralPath $source -Destination $out
    $sdkHashes[$name]=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
    if((Get-FileHash -LiteralPath (Join-Path $out $name) -Algorithm SHA256).Hash -ne $sdkHashes[$name]){throw "SDK copy hash mismatch: $name"}
}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'freeze-stream-observer.js') -Destination $out
$resources=[ordered]@{}
$resourceArgs=@()
$assembly=$null
# The chosen product can be an older bundle that embeds the 400 face.
$hostSource=Join-Path $product 'deploy/Workspace.Desktop.cs'
$bodyWeight=if(Select-String -Quiet -LiteralPath $hostSource -SimpleMatch 'Workspace.NotoSansKR.Medium.ttf.gz'){'Medium'}else{'Regular'}
foreach($weight in @($bodyWeight,'SemiBold')){
    $resourceName="Workspace.NotoSansKR.$weight.ttf.gz"
    $resource=Join-Path $product "deploy\fonts\NotoSansKR-$weight.ttf.gz"
    $resourceSource=$resource
    if(!(Test-Path -LiteralPath $resource -PathType Leaf)){
        $bundledHost=Join-Path $product 'desktop\Workspace.Desktop.exe'
        if(!(Test-Path -LiteralPath $bundledHost -PathType Leaf)){throw 'Chosen product root has neither font sources nor a bundled host containing them.'}
        if($null -eq $assembly){$assembly=[Reflection.Assembly]::LoadFile($bundledHost)}
        $stream=$assembly.GetManifestResourceStream($resourceName)
        if($null -eq $stream){throw "Chosen bundled host is missing $resourceName"}
        $resource=Join-Path $out "NotoSansKR-$weight.ttf.gz"
        $destination=[IO.File]::Create($resource)
        try{$stream.CopyTo($destination)}finally{$destination.Dispose();$stream.Dispose()}
        $resourceSource=$bundledHost+'#'+$resourceName
    }
    $resources[$resourceName]=[ordered]@{source=$resourceSource;sha256=(Get-FileHash -LiteralPath $resource -Algorithm SHA256).Hash}
    $resourceArgs+=('/resource:'+$resource+','+$resourceName)
}
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$exe=Join-Path $out 'Freeze.Stream.Host.exe'
$compilerArgs=@('/nologo','/target:winexe','/main:FreezeStreamHost','/platform:x64','/optimize+','/codepage:65001',('/out:'+$exe),('/win32manifest:'+(Join-Path $product 'deploy\CompanyWorkspace.Standalone.manifest')),
'/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll',
('/reference:'+(Join-Path $out 'Microsoft.Web.WebView2.Core.dll')),('/reference:'+(Join-Path $out 'Microsoft.Web.WebView2.WinForms.dll')))
$compilerArgs+=$resourceArgs
$compilerArgs+=@((Join-Path $product 'deploy\Workspace.Desktop.cs'),(Join-Path $PSScriptRoot 'freeze-stream-host.cs'))
& $compiler @compilerArgs
if($LASTEXITCODE -ne 0){throw 'Freeze stream host compilation failed.'}
$hashes=[ordered]@{}
foreach($name in $productFiles){$hashes[$name]=(Get-FileHash -LiteralPath (Join-Path $product $name) -Algorithm SHA256).Hash}
$fixtureHashes=[ordered]@{}
foreach($name in @('freeze-stream-host.cs','freeze-stream-observer.js')){$fixtureHashes[$name]=(Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $name) -Algorithm SHA256).Hash}
$baseCommit=$null
if(Test-Path -LiteralPath (Join-Path $product '.git')){$baseCommit=(& git -C $product rev-parse HEAD).Trim()}
[IO.File]::WriteAllText((Join-Path $out 'build-evidence.json'),([ordered]@{
    productRoot=$product;baseCommit=$baseCommit;sources=$hashes;fixtureSources=$fixtureHashes;
    sdkRoot=$sdk;sdkSha256=$sdkHashes;resources=$resources;
    productionHostSourceUnchanged=$true;observerOnly=$true;injectsNativeInput=$false
}|ConvertTo-Json -Depth 6),[Text.UTF8Encoding]::new($false))
Write-Output $exe
