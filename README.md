# ClipForge

Turn long-form videos into ready-to-publish short clips.

ClipForge is a local pipeline that wires three great open-source tools together:

```text
yt-dlp  ──────────►  ClipsAI  ──────────►  Postiz
download the         transcribe, find      upload each clip,
long video           and cut the clips     create drafts/posts
```

- [yt-dlp](https://github.com/yt-dlp/yt-dlp) downloads the source video and metadata.
- [ClipsAI](https://github.com/ClipsAI/clipsai) transcribes the video, finds the best moments, and renders clips (optionally reframed to 9:16).
- [Postiz](https://github.com/gitroomhq/postiz-app) uploads each clip and creates posts/drafts for the channels you select.

It includes both a **CLI** and a **local web UI** for the same workflow.

> Name note: the project/package name in this repo is currently `clipper` (commands below use `clipper`). "ClipForge" is the recommended product name.

## Why

Publishing clips manually is repetitive: download, scrub, cut, caption, upload, schedule, repeat. ClipForge makes that a resumable pipeline you can run from the terminal or a browser.

## Features

- **End-to-end pipeline:** download → transcribe → clip → upload → post.
- **Resumable by design:** each video gets a `work/<video_id>/manifest.json` that tracks source, clips, uploads, and created posts.
- **CLI + Web UI:** use commands for automation, or the local UI for previewing clips and publishing.
- **Smart clip selection:** picks non-overlapping candidates near your target duration.
- **Vertical reframing:** optional 9:16 output with speaker/face tracking (Pyannote).
- **Postiz publishing:** publish to selected channels/platforms as draft, scheduled posts, or now.
- **Dry-run mode:** inspect the exact Postiz payload before uploading/creating posts.
- **Local control:** models and rendered files stay on your machine.

## Requirements

| Requirement | Why |
|---|---|
| Python 3.10+ | Runtime |
| `ffmpeg` on `PATH` | Clip rendering/transcoding |
| libmagic | ClipsAI dependency (`python-magic-bin` is included on Windows via extras) |
| ~10 GB disk | Models + source video + rendered clips |
| CUDA GPU (recommended) | Faster transcription/reframing (CPU works, slower) |
| Hugging Face token | Only for `--vertical` (Pyannote diarization) |
| Postiz account + API key | Only for publishing |

> ClipsAI is designed for **audio-centric, narrative videos** (podcasts, interviews, talks, sermons). Music-only videos usually won't produce useful clips.

## Install

### Windows (PowerShell)

```powershell
# Installs venv + core + ClipsAI dependencies
.\scripts\bootstrap.ps1

# Or skip the heavy ML stack (download/publish only)
.\scripts\bootstrap.ps1 -NoClips
```

Install ffmpeg if needed:

```powershell
winget install Gyan.FFmpeg
```

### macOS / Linux

```bash
./scripts/bootstrap.sh          # core + ClipsAI
./scripts/bootstrap.sh --no-clips
```

### Manual install

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate

pip install -U pip
pip install -e ".[clips]"   # full pipeline
# or: pip install -e .      # download/publish only
```

For the web UI:

```bash
pip install -e ".[ui]"
```

For vertical reframing, also accept model terms and create a token:
- https://huggingface.co/pyannote/speaker-diarization-3.0
- https://huggingface.co/settings/tokens

## Configure

```bash
cp .env.example .env
```

```dotenv
POSTIZ_API_KEY=your-key
POSTIZ_BASE_URL=https://api.postiz.com/public/v1
PYANNOTE_AUTH_TOKEN=hf_...        # only for --vertical
DEFAULT_HASHTAGS=#shorts #podcast
```

Get the Postiz API key from: **Settings → Developers → API key**.  
The key is sent as-is in the `Authorization` header (no `Bearer` prefix).

Common Postiz base URLs:

| Setup | `POSTIZ_BASE_URL` |
|---|---|
| Postiz Cloud | `https://api.postiz.com/public/v1` |
| Source-mode dev server | `http://localhost:5000/api/public/v1` |
| Bundled Docker image (default compose) | `http://localhost:4007/api/public/v1` |

## Quickstart (CLI)

```bash
# Create draft posts on TikTok + YouTube
python -m clipper run "https://www.youtube.com/watch?v=VIDEO_ID" \
  --platform tiktok --platform youtube \
  --post-type draft --vertical --max-clips 5
```

PowerShell wrapper:

```powershell
.\scripts\run_pipeline.ps1 `
  -Url "https://www.youtube.com/watch?v=VIDEO_ID" `
  -Platform tiktok,youtube `
  -PostType draft `
  -Vertical
```

`run` stops after clipping if no channel flags are provided, so you can inspect clips before publishing.

## Web UI

Launch the local UI:

```bash
pip install -e ".[ui]"
python -m clipper ui
# open http://127.0.0.1:8765
```

Options:

```bash
python -m clipper ui --host 127.0.0.1 --port 8765 --work-dir work
```

The UI supports:
- downloading a source video
- generating clips with configurable options
- previewing rendered clips and transcript excerpts
- loading Postiz channels and selecting targets
- draft/schedule/now publishing with dry-run and JSON settings overrides
- background jobs with progress bars (download/render/publish progress)

## Staged CLI usage

```bash
# 1. Download
python -m clipper download "https://www.youtube.com/watch?v=VIDEO_ID"

# 2. Transcribe + cut clips
python -m clipper clip latest --max-clips 5 --min-duration 20 --max-duration 90

# 3. Upload to Postiz and create drafts / scheduled posts
python -m clipper publish latest --platform tiktok --platform youtube --post-type draft
```

Use `latest`, a video directory (`work/VIDEO_ID`), or a video id under the work dir.

## Channel selection

List connected channels:

```bash
python -m clipper integrations
```

Then publish by platform, by integration ID, or to all:

```bash
# All channels of these platforms
python -m clipper publish latest --platform tiktok --platform instagram

# One specific channel
python -m clipper publish latest --integration-id clx123...

# Every enabled channel
python -m clipper publish latest --all
```

`--platform` is repeatable and matches Postiz provider identifiers (e.g. `x`, `linkedin`, `linkedin-page`, `instagram`, `youtube`, `tiktok`, `threads`, `bluesky`, `mastodon`, `telegram`, `reddit`, `discord`, `slack`, `pinterest`, `medium`, `devto`, etc.). If multiple accounts are connected for the same platform, all matching enabled channels are selected.

## Drafts, scheduling, and publishing now

| `--post-type` | Behavior |
|---|---|
| `draft` (default) | Creates drafts in Postiz. Nothing is published. |
| `schedule` | Schedules at `--start` + `N × --interval-hours`. |
| `now` | Publishes immediately. |

Example:

```bash
python -m clipper publish latest \
  --platform tiktok --platform youtube \
  --post-type schedule \
  --start 2026-01-05T09:00:00Z \
  --interval-hours 24
```

Notes:
- If `--start` is omitted, scheduling starts one hour from now.
- Captions are built from the clip transcript excerpt plus `DEFAULT_HASHTAGS` (or `--hashtags`).
- `--signature` appends a reusable CTA/link.
- Captions are truncated per platform limit.

Preview without uploading/creating posts:

```bash
python -m clipper publish latest --platform tiktok --dry-run
```

## Platform settings

Most platforms need no extra settings. Some require IDs that cannot be inferred (channel/board/subreddit/community etc.). The pipeline validates this before publishing and tells you what is missing.

Use a JSON settings file keyed by **platform** and/or **integration id**:

```json
{
  "tiktok": {
    "privacy_level": "SELF_ONLY",
    "content_posting_method": "DIRECT_POST"
  },
  "youtube": {
    "type": "unlisted"
  },
  "discord": {
    "channel": "123456789012345678"
  }
}
```

```bash
python -m clipper publish latest --all --settings-file scripts/postiz-settings.example.json
```

Integration-specific keys override platform-wide keys.

Common platforms that may require manual settings:

| Platform | Required fields |
|---|---|
| `discord`, `slack` | `channel` |
| `reddit`, `lemmy` | `subreddit` |
| `pinterest` | `board` |
| `youtube` | `title`, `type` |
| `tiktok` | privacy/interaction/posting method fields (defaults are applied; review before publishing) |

See [`scripts/postiz-settings.example.json`](scripts/postiz-settings.example.json).

## How it works (storage & resume)

```text
work/
└── VIDEO_ID/
    ├── manifest.json          # stage status, clips, media ids, post ids
    ├── metadata.json          # yt-dlp metadata
    ├── source.mp4             # downloaded video
    ├── transcription.json     # cached WhisperX transcription
    ├── crops.json             # cached crop segments (--vertical)
    └── clips/
        ├── clip_001.mp4
        ├── clip_001.txt       # transcript excerpt used for caption
        └── ...
```

- **Download:** resolves URL via yt-dlp and downloads the best MP4 up to `--max-height`.
- **Clip:** transcribes with WhisperX (cached), finds candidates with ClipsAI, ranks/selects non-overlapping clips, renders clips.
- **Publish:** uploads each rendered clip once, then creates one Postiz request per clip containing all pending channels. Existing uploads/posts are reused so runs can resume.

### Force / cache behavior

- `--force` on `clip`: re-transcribe and re-render.
- `--force` on `publish`: re-upload media and create new posts.
- If a rendered clip file changes on disk, publish detects the changed mtime and re-uploads it.

## Notes and limits

- **Postiz rate limits:** create-post is rate-limited (cloud is typically stricter). This pipeline makes one request per clip.
- **Uploads:** Postiz accepts video uploads; `--adjust` asks Postiz to re-encode to platform limits.
- **TikTok:** direct posting requires media reachable by Postiz (normal `/upload` flow works for cloud / properly configured self-hosted setups).
- **Captions:** this pipeline uses transcript excerpts as captions; it does not burn subtitles into video.
- **CPU mode:** works, but transcription/diarization can be slow.
- **Playlists:** the downloader currently uses the first entry and logs a warning.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `ffmpeg was not found on PATH` | Install ffmpeg and reopen terminal (`winget install Gyan.FFmpeg` on Windows). |
| `ClipsAI is not importable` | Install extras: `pip install -e ".[clips]"` (Windows may also need `python-magic-bin`). |
| `libmagic` / `failed to find libmagic` | Install libmagic (`libmagic1`/brew) or `python-magic-bin` on Windows. |
| Torch/CUDA mismatch | Install the correct PyTorch build for your system, then reinstall extras. |
| `POSTIZ_API_KEY is not set` | Set it in `.env` or export it in your shell. |
| `401` from Postiz | Check API key and `POSTIZ_BASE_URL` (self-hosted usually needs `/api/public/v1`). |
| `Missing Postiz settings for ...` | Add required fields in a `--settings-file` JSON. |
| `Postiz returned no post id` | Re-run publish; already-recorded posts are skipped unless forced. |

## Development

```bash
pip install -e ".[dev]"
pytest
```

The test suite covers manifest handling, clip selection, caption/settings building, channel selection, and publishing logic (with a fake Postiz client). It makes no network calls and does not require ClipsAI or ffmpeg.

## Project layout

```text
clipper/        # CLI + pipeline modules + web UI backend
clipper/ui/     # static frontend for the local web UI
scripts/        # bootstrap/run helpers and example settings
tests/          # pytest suite
work/           # generated per-video outputs/manifests (local)
```

## Credits

This project orchestrates these open-source projects:

- [yt-dlp](https://github.com/yt-dlp/yt-dlp) — Unlicense
- [ClipsAI](https://github.com/ClipsAI/clipsai) — MIT
- [Postiz](https://github.com/gitroomhq/postiz-app) — AGPL-3.0

Please respect platform terms of service and only clip/publish content you have the rights to use.

## License

MIT (see [`LICENSE`](LICENSE)).
