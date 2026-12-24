param(
    [string]$Python = 'python',
    [string]$GitRuntime
)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath($PSScriptRoot)
$buildParent = Join-Path $root 'build'
$work = Join-Path $buildParent 'desktop'
$cliWork = Join-Path $buildParent 'cli'
$dist = Join-Path $root 'dist'
$bundle = Join-Path $dist 'GitWorkbench'
$gitArgs = @()
if ($GitRuntime) {
    $runtime = Get-Item -LiteralPath $GitRuntime -Force
    $nativeGit = @('ucrt64', 'mingw64', 'clangarm64', 'mingw32') | Where-Object {
        Test-Path -LiteralPath (Join-Path $runtime.FullName "$_/bin/git.exe") -PathType Leaf
    }
    if (-not $runtime.PSIsContainer -or -not $nativeGit -or
        -not (Test-Path -LiteralPath (Join-Path $runtime.FullName 'cmd/git.exe') -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $runtime.FullName 'LICENSE.txt') -PathType Leaf) -or
        $runtime.FullName -eq $bundle -or $runtime.FullName.StartsWith("$bundle\", [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Choose a complete Git for Windows distribution outside the output bundle.'
    }
    $gitArgs = @('--add-data', "$($runtime.FullName):git-runtime")
}

foreach ($directory in @($buildParent, $work, $cliWork, $dist, $bundle)) {
    if (Test-Path -LiteralPath $directory) {
        $item = Get-Item -LiteralPath $directory -Force
        $resolved = (Resolve-Path -LiteralPath $directory).ProviderPath
        if (-not $item.PSIsContainer -or $resolved -ne $directory -or
            ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Unexpected build path: $directory"
        }
    }
}
if (Test-Path -LiteralPath $bundle) {
    $unexpected = Get-ChildItem -LiteralPath $bundle -Force | Where-Object { $_.Name -notin @('GitWorkbench.exe', 'git-workbench.exe', '_internal') }
    $links = Get-ChildItem -LiteralPath $bundle -Force -Recurse -Attributes ReparsePoint
    if ($unexpected -or $links) {
        throw 'The bundle directory contains files outside the expected build output.'
    }
}

[IO.Directory]::CreateDirectory($work) | Out-Null
[IO.Directory]::CreateDirectory($cliWork) | Out-Null
$iconFile = Join-Path $work 'git-workbench.ico'
Push-Location -LiteralPath $root
try {
    & $Python -B -m git_workbench.icons $iconFile
    if ($LASTEXITCODE -ne 0) { throw 'Could not render the desktop icon.' }
    & $Python -B -m PyInstaller --noconfirm --onedir --windowed --noupx --collect-submodules pygments.lexers --name GitWorkbench --icon $iconFile --workpath $work --specpath $work --distpath $dist --paths $root @gitArgs 'git_workbench/__main__.py'
    if ($LASTEXITCODE -ne 0) { throw 'Desktop packaging failed.' }
    & $Python -B -m PyInstaller --noconfirm --onefile --console --noupx --name git-workbench --workpath $cliWork --specpath $cliWork --distpath $bundle --paths $root 'git_workbench/cli_entry.py'
    if ($LASTEXITCODE -ne 0) { throw 'Command-line packaging failed.' }
    Get-Item -LiteralPath (Join-Path $bundle 'GitWorkbench.exe')
    Get-Item -LiteralPath (Join-Path $bundle 'git-workbench.exe')
} finally {
    Pop-Location
}
