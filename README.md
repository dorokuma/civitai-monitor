<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
  <img alt="civitai-monitor logo" src="assets/logo-light.svg" width="64" height="64">
</picture>

# civitai-monitor

**Monitor Civitai creators and push original-resolution images and HD videos to Telegram, with lossless-first media compression and bounded low-memory execution.**

![Python](https://img.shields.io/badge/Python-3.10%2B-18181b?style=flat-square&logo=python&logoColor=white)
![Telegram Bot](https://img.shields.io/badge/Telegram-Bot-18181b?style=flat-square&logo=telegram&logoColor=white)
![1 GB VPS](https://img.shields.io/badge/1%20GB-VPS%20Friendly-18181b?style=flat-square&logo=linux&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-18181b?style=flat-square&logo=opensourceinitiative&logoColor=white)

[Features](#features) · [Quick Start](#quick-start) · [Bot Commands](#bot-commands) · [System Requirements](#system-requirements) · [Configuration](#configuration-and-environment-variables) · [Deployment](#production-deployment)

**English** · [简体中文](README.zh-CN.md)

</div>

```mermaid
flowchart LR
    A["Civitai Creators"] --> B["Built-in Scheduler / Bot Commands"]
    B --> C["Original Image &amp; HD Video Downloader"]
    C --> D["Lossless-First Media Compressor<br/>(>10 MiB img / >2 GiB vid)"]
    D --> E["Telegram Channel"]
```

## Features

| Capability | Details |
|---|---|
| 📸 **Original images &amp; HD video** | Rewrites Civitai media URLs to fetch full-resolution source images and authenticated HD video streams from the Backblaze B2 CDN rather than preview thumbnails. |
| 🤖 **Interactive Telegram admin bot** | Manage creator subscriptions, gallery backfills, manual incremental scans, and polling intervals through paginated inline buttons. Each authorized Telegram user maintains an isolated watch list. |
| 🗜 **Lossless-first media compression** | Images over `10 MiB` and videos over `2 GiB` pass through staged lossless-first compression (metadata stripping or stream copy, high-quality re-encoding, and bounded downscaling) so oversized posts still reach the target channel. |
| 🪶 **1 GB VPS &amp; crash-resilient operation** | Designed for small Linux hosts using streaming downloads, external `systemd` cgroup memory limits, checkpointed resumable backfills, and local `fcntl` file locking (`.monitor.lock`) to prevent duplicate deliveries. |

## Quick Start

### 1. Install Dependencies

```bash
git clone https://github.com/dorokuma/civitai-monitor.git
cd civitai-monitor
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Video inspection and compression require ffmpeg and ffprobe on PATH:
sudo apt-get install -y ffmpeg
```

### 2. Configure Secrets and `config.yaml`

```bash
cp config.yaml.example config.yaml

mkdir -p ~/.civitai-monitor
cat > ~/.civitai-monitor/.env <<'ENV'   # auto-loaded by load_env.py
CIVITAI_BOT_TOKEN=<your-bot-token>
ENV
chmod 600 ~/.civitai-monitor/.env

# Edit config.yaml and set chat_id, authorized_users, and subscriptions
```

Minimal `config.yaml`:

```yaml
telegram:
  chat_id: "<your-telegram-chat-id>"

authorized_users:
  - <your-telegram-user-id>

subscriptions:
  '<your-telegram-user-id>':
    - name: "<target-civitai-username>"
```

> [!NOTE]
> Keys under `subscriptions` must be numeric **Telegram user IDs**, not Civitai usernames. Send a message to `@userinfobot` on Telegram to look up your numeric user ID.

### 3. Start the Bot and Built-in Scheduler

```bash
.venv/bin/python3 civitai-bot.py
```

> [!NOTE]
> `civitai-bot.py` includes an internal scheduler that executes incremental `monitor.py` scans on a configurable interval (default `10` minutes, adjustable at runtime via `/interval`). No external `crontab` entry is required.

## Bot Commands

| Command | Description |
|---|---|
| `/add <name\|url\|@name>` | Subscribe to a creator. Accepts a plain username, `@name`, or `civitai.com/user/...` profile URL, and verifies that the account exists before saving. |
| `/remove` | Open a paginated inline button menu to unsubscribe from a creator. |
| `/list` | Display your active subscription list. |
| `/status` | Display disk cache usage, processed item counts, and active configuration settings. |
| `/scan` | Trigger an immediate incremental scan. |
| `/backfill` | Open a paginated inline button menu to backfill a creator's full historical gallery. |
| `/interval <min>` | Set the scheduled scan interval in minutes (default `10`, valid range `1` to `1440`). |
| `/mode <incremental\|full>` | Switch the global scan mode between `incremental` and `full`. |
| `/nsfw <sfw_only\|nsfw_only\|both>` | Switch the global NSFW filter policy. |
| `/cleanup [days]` | Delete cached files in `downloads/` older than `N` days. |
| `/stop` | Terminate an in-flight scheduled scan and release `.monitor.lock` (for example, before starting a manual backfill). |
| `/help` | List available bot commands. |

Each authorized Telegram user views and edits only their own subscription list and `seen_ids` progress, while all downloaded media is delivered to the configured `telegram.chat_id` target.

## System Requirements

| Resource | Requirement |
|---|---|
| **Minimum RAM** | `1 GB` (full gallery backfills can peak near `1.7 GB`; monitor swap and OOM activity on 1 GB hosts). |
| **Recommended RAM** | `2 GB` or higher. |
| **Memory confinement** | No internal Python heap cap; apply `systemd` cgroup directives (such as `MemoryMax`) on constrained hosts. |
| **Disk space** | `10 GB+` recommended, bounded by subscription volume and cache retention (`download.keep_days` and `download.max_total_gb`). |
| **Python** | `3.10` or newer. |
| **External binaries** | `ffmpeg` and `ffprobe` on `PATH` for video metadata inspection and compression. |

> [!TIP]
> If the kernel OOM killer terminates a full backfill process on a low-memory host, persisted checkpoints in `seen_ids/` and `active_backfills.json` allow the backfill to resume automatically from the last recorded position on restart.

## Configuration and Environment Variables

`load_env.py` automatically loads environment variables from `~/.civitai-monitor/.env` (falling back to legacy `./civitai-bot.env` if present) without overriding existing process environment variables. See [`config.yaml.example`](config.yaml.example) for the complete annotated YAML configuration template.

<details open>
<summary><b>Environment Variables and Configuration Schema Reference</b></summary>

| Setting | Required | Default / Scope | Description |
|---|---|---|---|
| `CIVITAI_BOT_TOKEN` (env) | Yes | Environment | Telegram Bot API token. Takes precedence over `telegram.bot_token`; `write_config` strips `bot_token` whenever saving `config.yaml` to prevent plaintext token persistence in the repo. |
| `CIVITAI_CRON_ALERT_STATE` (env) | No | `./cron_alert_state.json` | Optional file path override for persisted scheduled-scan alert deduplication state. |
| `telegram.chat_id` (yaml) | Yes | YAML | Destination channel, group, or private chat ID receiving pushed media across all subscribers. |
| `authorized_users` (yaml) | Yes | YAML | List of numeric Telegram user IDs permitted to control the admin bot. |
| `subscriptions` (yaml) | Yes | YAML | Per-user creator watch lists keyed by numeric Telegram user ID. |
| `mode` (yaml) | No | `incremental` | Scan mode: `incremental` (latest pages) or `full` (complete gallery traversal). |
| `nsfw` (yaml) | No | `both` | Content filter: `sfw_only`, `nsfw_only`, or `both`. |
| `video_enabled` / `max_video_size_mb` (yaml) | No | `true` / `1024` | Enable video downloads and skip source videos exceeding `N` MiB. |
| `compress.*` (yaml) | No | `enabled: true` | Staged lossless-first compression (`image_quality_min: 92`, `image_min_scale: 0.8`, `video_crf: 18`, `video_preset: slow`, `video_audio_bitrate: 128k`, `video_min_scale: 0.8`, `timeout_seconds: 300`). When disabled, oversized media falls back to a text link notice. |
| `api.base_url` / `api.images_per_page` (yaml) | No | `https://civitai.com/api/v1` / `100` | Civitai REST API endpoint and page size. |
| `http.cookies_file` (yaml) | Video only | `""` | Path to a Netscape-format `cookies.txt` exported from a signed-in Civitai browser session; required by the CDN for authenticated HD video downloads. |
| `download.output_dir` / `keep_days` / `max_total_gb` (yaml) | No | `downloads` / `7` / `10` | Local download cache path and pruning policy (deletes files older than `keep_days` or oldest files when total size exceeds `max_total_gb`, where `0` disables the size cap). |
| `data.data_dir` (yaml) | No | `""` (repo root) | Base directory storing per-user `seen_ids/` state JSON files. |
| `incremental.max_pages` / `hole_window_items` (yaml) | No | `50` / `500` | Page traversal cap and gap-detection window for incremental scans. |
| `reconciliation.*` (yaml) | No | `enabled: true`, `03:30` | Daily reconciliation sweep settings (`max_pages_per_track: 200`, `max_consecutive_no_new_pages: 3`). |
| `interval.json` (runtime file) | No | `{"seconds": 600}` | Runtime polling interval persisted by the `/interval` bot command. |

</details>

### Authenticated Video Cookies (`cookies.txt`)

Civitai's CDN requires an authenticated browser session cookie to serve full video files. Export `cookies.txt` in Netscape format from a logged-in Civitai session using a browser extension, store it outside version control with `0600` permissions, and set `http.cookies_file` in `config.yaml`. Refresh the file when the session expires; without valid cookies, video posts degrade to cover images or text notifications.

## Production Deployment

### Linux (`systemd`)

Deploy the repository to `<install-dir>` (for example, `/opt/civitai-monitor`) under a dedicated service account `<your-user>`:

```ini
# /etc/systemd/system/civitai-bot.service
[Unit]
Description=Civitai Monitor Bot
After=network.target

[Service]
Type=simple
User=<your-user>
WorkingDirectory=<install-dir>
ExecStart=<install-dir>/.venv/bin/python3 <install-dir>/civitai-bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Enable and start the service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now civitai-bot
```

> [!WARNING]
> **Single-instance deployment requirement:** Scan and delivery mutual exclusion relies on a local POSIX advisory file lock (`.monitor.lock` via `fcntl`). Run `civitai-bot.py` on **a single host as a single process instance**. Running multiple instances across containers or hosts bypasses the lock and produces duplicate downloads and Telegram deliveries.

### Backup and Recovery

Back up the following lightweight state and secret files on a regular schedule:

- `<install-dir>/config.yaml`, `<install-dir>/interval.json`, and `<install-dir>/active_backfills.json`
- `<install-dir>/seen_ids/` (per-user seen and pushed item ledgers, or the custom path configured in `data.data_dir`)
- `~/.civitai-monitor/.env` and your external `civitai_cookies.txt` file

Transient directories (`downloads/`, `.venv/`, `.git/`, and Python caches) do not require backup. To restore on a new host, restore the state files above, recreate `.venv`, install dependencies from `requirements.lock` (or `requirements.txt`), verify file ownership and `0600` secret permissions, and start `civitai-bot.service`.

## Project Structure and Testing

```text
civitai-monitor/
├── monitor.py                  # Scanner CLI entrypoint and compatibility exports
├── civitai-bot.py              # Admin bot CLI entrypoint, built-in scheduler, and compatibility exports
├── civitai_monitor/            # Core scanner pipeline, media downloader, and bot state/cron/command modules
├── bot_ui.py                   # Inline keyboard pagination helpers
├── civitai_client.py           # Civitai REST API client with retry handling
├── state_store.py              # Per-user seen_ids and pushed_ids persistence store
├── telegram_media.py           # Telegram upload and media dispatch pipeline
├── media_compress.py           # Multi-stage lossless-first image and video compression
├── config_io.py                # Atomic config.yaml reader and token-scrubbing writer
├── load_env.py                 # Automatic ~/.civitai-monitor/.env loader
├── backfill-memory-wrapper.py  # Backfill launcher wrapper (os.execv passthrough to monitor.py)
├── config.yaml.example         # Annotated configuration template
├── requirements.txt            # Direct runtime dependencies
├── requirements.lock           # Pinned dependency lockfile
├── assets/                     # Light and dark SVG logos
├── tests/                      # Automated pytest test suite
└── .github/workflows/          # GitHub Actions CI (ruff lint, pytest, CodeQL)

# Git-ignored runtime files:
#   config.yaml, interval.json, active_backfills.json, cron_alert_state.json
#   civitai_cookies.txt, seen_ids/, downloads/, monitor.log*
```

Run the test suite and linter locally inside a virtual environment:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest pytest-asyncio ruff
.venv/bin/ruff check .
.venv/bin/python -m pytest tests/ -v
```

## Disclaimer

> Provided strictly for **personal and educational use**. All downloaded media remains the intellectual property of its respective creators. Comply with Civitai's [Terms of Service](https://civitai.com/terms-of-service) and the license attached to each work, and do not redistribute downloaded content without explicit creator permission.

## License

[MIT](LICENSE) © dorokuma
