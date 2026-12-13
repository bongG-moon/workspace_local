[CmdletBinding()]
param([switch]$Check)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
. (Join-Path $repoRoot 'deploy/Workspace.Version.ps1')
$version = Sync-WorkspaceVersion -RepoRoot $repoRoot -Check:$Check
if ($Check) { Write-Output ('Workspace version metadata verified: ' + $version) }
else {
    Write-Output ('Workspace version metadata synchronized: ' + $version + '. Review the diff before building.')
    $command = 'python -X utf8 -B scripts/write-workspace-release-notes.py --version ' + $version
    if (-not (Test-Path -LiteralPath (Join-Path $repoRoot "docs/RELEASE_NOTES_$version.md"))) {
        Write-Output ('Create a user-facing draft: ' + $command + ' --init')
    }
    Write-Output ('After reviewing docs/RELEASE_NOTES_' + $version + '.md, run: ' + $command)
}
