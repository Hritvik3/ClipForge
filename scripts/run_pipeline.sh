#!/usr/bin/env bash
# Run the full pipeline: download -> clips -> Postiz.
#
# Examples:
#   ./scripts/run_pipeline.sh "https://www.youtube.com/watch?v=..." --platform tiktok --platform youtube --vertical
#   ./scripts/run_pipeline.sh "https://www.youtube.com/watch?v=..." --dry-run
#
# Extra arguments are passed straight to `python -m clipper run`.

set -euo pipefail

if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <video-url> [options passed to: python -m clipper run]" >&2
    exit 2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

exec python -m clipper run "$@"
