[CmdletBinding()]
param([string]$Python)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
if (!$Python) { $Python = Join-Path $projectRoot '.venv\Scripts\python.exe' }
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$iconPath = Join-Path $projectRoot 'deploy\windows\pread.ico'
Push-Location $projectRoot
try {
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $projectRoot 'build\pyinstaller-cache'
    $options = @(
        '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed',
        '--name', 'Pread', '--icon', $iconPath, '--paths', $projectRoot,
        '--specpath', 'build', '--collect-data', 'pread', '--collect-data', 'tzdata',
        'deploy/windows/reader_entry.py'
    )
    & $pythonPath @options
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
    Get-Item -LiteralPath (Join-Path $projectRoot 'dist\Pread\Pread.exe')
} finally {
    Pop-Location
}
