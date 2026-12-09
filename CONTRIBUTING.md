# Contributing

Thanks for your interest in improving ClipForge.

## Local setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate

pip install -U pip
pip install -e ".[dev]"
# Optional:
# pip install -e ".[clips]"   # clipping/transcription stack
# pip install -e ".[ui]"      # local web UI
```

## Running tests

```bash
pytest
```

Tests are designed to run without network access and without the heavy ClipsAI/ffmpeg stack.

## Development notes

- Keep changes small and consistent with the existing pipeline structure.
- Prefer adding/adjusting tests when changing clip selection, manifest behavior, publishing, or settings logic.
- Do not commit secrets (`.env`) or generated work artifacts (`work/`, rendered clips).
- If you change CLI flags or user-facing behavior, update `README.md`.

## Reporting issues

When reporting a bug, include:
- OS and Python version
- the command you ran
- the full error output
- whether you were using CLI or web UI
- relevant manifest snippet (with secrets removed) if publishing/downloading state is involved
