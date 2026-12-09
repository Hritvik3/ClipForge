# Create a virtual environment and install the pipeline.
#
#   .\scripts\bootstrap.ps1            # core + ClipsAI (heavy: torch, whisperx)
#   .\scripts\bootstrap.ps1 -NoClips   # download/publish only (no clipping)
#
# ffmpeg must be installed separately and available on PATH.

[CmdletBinding()]
param(
    [switch]$NoClips
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root

try {
    if (-not (Test-Path ".venv")) {
        Write-Host "Creating .venv..."
        python -m venv .venv
    }

    $python = Join-Path $root ".venv\Scripts\python.exe"
    & $python -m pip install --upgrade pip

    if ($NoClips) {
        Write-Host "Installing core pipeline dependencies..."
        & $python -m pip install -e .
    }
    else {
        Write-Host "Installing core + ClipsAI dependencies (this is a large download)..."
        & $python -m pip install -e ".[clips]"
    }

    Write-Host ""
    if (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
        Write-Host "ffmpeg: found"
    }
    else {
        Write-Warning "ffmpeg was not found on PATH. Install it with: winget install Gyan.FFmpeg"
    }

    Write-Host ""
    Write-Host "Next: copy .env.example to .env and fill in POSTIZ_API_KEY."
    Write-Host "Then run: .\.venv\Scripts\python.exe -m clipper --help"
}
finally {
    Pop-Location
}
