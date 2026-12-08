param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath($PSScriptRoot)
$buildParent = Join-Path $root 'build'
$work = Join-Path $buildParent 'desktop'
$dist = Join-Path $root 'dist'
$bundle = Join-Path $dist 'GitWorkbench'

foreach ($directory in @($buildParent, $work, $dist, $bundle)) {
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
    $unexpected = Get-ChildItem -LiteralPath $bundle -Force | Where-Object { $_.Name -notin @('GitWorkbench.exe', '_internal') }
    $links = Get-ChildItem -LiteralPath $bundle -Force -Recurse -Attributes ReparsePoint
    if ($unexpected -or $links) {
        throw 'The bundle directory contains files outside the expected build output.'
    }
}

[IO.Directory]::CreateDirectory($work) | Out-Null
$iconFile = Join-Path $work 'git-workbench.ico'
Push-Location -LiteralPath $root
try {
    & $Python -B -m git_workbench.icons $iconFile
    if ($LASTEXITCODE -ne 0) { throw 'Could not render the desktop icon.' }
    & $Python -B -m PyInstaller --noconfirm --onedir --windowed --noupx --collect-submodules pygments.lexers --name GitWorkbench --icon $iconFile --workpath $work --specpath $work --distpath $dist --paths $root 'git_workbench/__main__.py'
    if ($LASTEXITCODE -ne 0) { throw 'Desktop packaging failed.' }
    Get-Item -LiteralPath (Join-Path $bundle 'GitWorkbench.exe')
} finally {
    Pop-Location
}
