#!/usr/bin/env bash
# Create a virtual environment and install the pipeline.
#
#   ./scripts/bootstrap.sh            # core + ClipsAI (heavy: torch, whisperx)
#   ./scripts/bootstrap.sh --no-clips # download/publish only (no clipping)
#
# ffmpeg must be installed separately and available on PATH.

set -euo pipefail

no_clips=0
for arg in "$@"; do
    case "$arg" in
        --no-clips) no_clips=1 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

if [[ ! -d .venv ]]; then
    echo "Creating .venv..."
    python3 -m venv .venv
fi

python=".venv/bin/python"
"$python" -m pip install --upgrade pip

if [[ "$no_clips" -eq 1 ]]; then
    echo "Installing core pipeline dependencies..."
    "$python" -m pip install -e .
else
    echo "Installing core + ClipsAI dependencies (this is a large download)..."
    "$python" -m pip install -e ".[clips]"
fi

echo
if command -v ffmpeg >/dev/null 2>&1; then
    echo "ffmpeg: found"
else
    echo "WARNING: ffmpeg was not found on PATH. Install it with your package manager." >&2
fi

echo
echo "Next: copy .env.example to .env and fill in POSTIZ_API_KEY."
echo "Then run: .venv/bin/python -m clipper --help"
