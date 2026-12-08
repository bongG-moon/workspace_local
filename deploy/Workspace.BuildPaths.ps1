# Windows PowerShell 5.1 and the .NET Framework build tools still have MAX_PATH
# limits. Leave room for nested payload verification without changing Windows.
function Assert-WorkspaceBuildDirectoryPath([string]$Path) {
    $current = [IO.Path]::GetFullPath($Path)
    while ($current) {
        if ([IO.File]::Exists($current)) { throw 'A build directory path refers to a file.' }
        if ([IO.Directory]::Exists($current)) {
            $attributes = [IO.File]::GetAttributes($current)
            if (($attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw 'Build directories must not pass through a symbolic link or junction.'
            }
        }
        $parent = [IO.Directory]::GetParent($current)
        if ($null -eq $parent) { break }
        $current = $parent.FullName
    }
}

function New-WorkspaceBuildStage {
    param(
        [Parameter(Mandatory=$true)][string]$RepoRoot,
        [Parameter(Mandatory=$true)]
        [ValidateSet('bundle','standalone','release','installer','online-installer','verify')][string]$Kind
    )
    $repo = [IO.Path]::GetFullPath($RepoRoot)
    Assert-WorkspaceBuildDirectoryPath $repo
    $root = Join-Path $repo 'build'
    # Reports and reusable SDK files keep their existing repository location,
    # even when only scratch files need the shorter temporary directory.
    Assert-WorkspaceBuildDirectoryPath $root
    [IO.Directory]::CreateDirectory($root) | Out-Null
    Assert-WorkspaceBuildDirectoryPath $root
    $stage = Join-Path $root ($Kind + '-' + [Guid]::NewGuid().ToString('N'))
    if ($stage.Length -gt 90) {
        $root = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
        $stage = Join-Path $root ('axw-' + [Guid]::NewGuid().ToString('N'))
    }
    if ($stage.Length -gt 90) {
        throw 'The build and temporary folder paths are too long. Use a shorter source folder or a shorter temporary folder for this build process.'
    }
    Assert-WorkspaceBuildDirectoryPath $root
    [IO.Directory]::CreateDirectory($root) | Out-Null
    Assert-WorkspaceBuildDirectoryPath $root
    if (Test-Path -LiteralPath $stage) { throw 'The new build directory already exists; refusing to reuse it.' }
    [IO.Directory]::CreateDirectory($stage) | Out-Null
    Assert-WorkspaceBuildDirectoryPath $stage
    # Keep each independent stage for inspection, like the existing builders.
    # Never recursively remove a caller's source, output, or shared temp root.
    return $stage
}
