[CmdletBinding()]
param(
    [string]$Python = '',
    [string]$OfflineWheelDir = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ([System.Environment]::OSVersion.Platform -ne [System.PlatformID]::Win32NT) {
    throw 'Build on Windows x64 to produce the Windows executable.'
}

function Invoke-BuildStep {
    param([string]$Command, [string[]]$Arguments)
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Command ended with exit code $LASTEXITCODE."
    }
}

$project = $PSScriptRoot
$previousCache = $env:PYINSTALLER_CONFIG_DIR
Push-Location -LiteralPath $project
try {
    $architectureCheck = 'import platform, struct, sys; assert sys.version_info >= (3, 11) and struct.calcsize(''P'') == 8 and platform.machine().upper() in {''AMD64'', ''X86_64''}, ''Python 3.11+ Windows x64 required'''
    $venv = Join-Path $project '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venv -PathType Leaf)) {
        if ($Python) {
            Invoke-BuildStep $Python @('-c', $architectureCheck)
            Invoke-BuildStep $Python @('-m', 'venv', '.venv')
        } elseif (Get-Command py -ErrorAction SilentlyContinue) {
            Invoke-BuildStep 'py' @('-3', '-c', $architectureCheck)
            Invoke-BuildStep 'py' @('-3', '-m', 'venv', '.venv')
        } else {
            Invoke-BuildStep 'python' @('-c', $architectureCheck)
            Invoke-BuildStep 'python' @('-m', 'venv', '.venv')
        }
    }
    Invoke-BuildStep $venv @('-c', $architectureCheck)
    $installArgs = @('-m', 'pip', '--disable-pip-version-check', 'install', '--no-cache-dir',
                     '--only-binary=:all:', '-r', 'requirements.txt')
    if ($OfflineWheelDir) {
        $wheels = (Resolve-Path -LiteralPath $OfflineWheelDir).Path
        $installArgs += @('--no-index', '--find-links', $wheels)
    }
    Invoke-BuildStep $venv $installArgs
    Invoke-BuildStep $venv @('-m', 'pytest', '-q')

    $build = Join-Path $project 'build'
    $staging = Join-Path $build 'stage'
    $dist = Join-Path $project 'dist'
    New-Item -ItemType Directory -Force -Path $staging, $dist | Out-Null
    $stagedExe = Join-Path $staging 'FFTAnalyzer.exe'
    if (Test-Path -LiteralPath $stagedExe -PathType Leaf) {
        Remove-Item -LiteralPath $stagedExe -Force
    }
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $build 'pyinstaller-cache'
    Invoke-BuildStep $venv @('-m', 'PyInstaller', '--clean', '--noconfirm',
                            '--workpath', (Join-Path $build 'pyinstaller'),
                            '--distpath', $staging, 'FFTAnalyzer.spec')
    if (-not (Test-Path -LiteralPath $stagedExe -PathType Leaf) -or (Get-Item -LiteralPath $stagedExe).Length -le 0) {
        throw 'PyInstaller did not produce FFTAnalyzer.exe.'
    }
    $target = Join-Path $dist 'FFTAnalyzer.exe'
    Move-Item -LiteralPath $stagedExe -Destination $target -Force
    $exe = Get-Item -LiteralPath $target
    Write-Host ('{0} ({1:N2} MiB, {2:N0} bytes)' -f $exe.FullName, ($exe.Length / 1MB), $exe.Length)
    Get-FileHash -LiteralPath $target -Algorithm SHA256
} finally {
    $env:PYINSTALLER_CONFIG_DIR = $previousCache
    Pop-Location
}
