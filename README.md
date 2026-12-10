<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
  <img alt="civitai-monitor logo" src="assets/logo-light.svg" width="64" height="64">
</picture>

# civitai-monitor

**Follow Civitai creators automatically and push full-resolution images and HD videos straight to your Telegram channel.**

![Python](https://img.shields.io/badge/Python-3.10%2B-18181b?style=flat-square&logo=python&logoColor=white)
![Telegram Bot](https://img.shields.io/badge/Telegram-Bot-18181b?style=flat-square&logo=telegram&logoColor=white)
![1 GB VPS](https://img.shields.io/badge/1%20GB-VPS%20Friendly-18181b?style=flat-square&logo=linux&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-18181b?style=flat-square&logo=opensourceinitiative&logoColor=white)

[Features](#features) · [Quick Start](#quick-start) · [Bot Commands](#bot-commands) · [Configuration](#configuration) · [Deployment](#deployment)

**English** · [简体中文](README.zh-CN.md)

</div>

`civitai-monitor` checks your subscribed Civitai creators on a schedule and sends newly posted original images and HD videos to a target Telegram channel, group, or chat. You manage subscriptions and historical archive downloads directly in Telegram through commands and button menus.

## Features

- **Full-resolution images and HD videos**: Fetches original source images and authenticated HD video files rather than low-resolution gallery thumbnails.
- **Telegram button menus and multi-user lists**: Unfollow creators or backfill a creator's entire archive from paginated Telegram buttons, with independent watch lists per authorized user (while scan interval, mode, and rating filter apply globally).
- **Automatic compression for oversized media**: Compresses images over `10 MiB` automatically, and runs tiered compression on videos over `2 GiB` when `max_video_size_mb` is set above `2048` with a self-hosted local `telegram-bot-api` server (stripping metadata or copying streams first, then re-encoding only when required).
- **Runs steadily on 1 GB RAM hosts**: Streams downloads with low memory usage, resumes interrupted backfills from saved checkpoints, and uses a local file lock so posts are never sent twice.

## Quick Start

**1. Clone and install dependencies** (requires Python 3.10+ and `ffmpeg`):

```bash
git clone https://github.com/dorokuma/civitai-monitor.git
cd civitai-monitor
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
sudo apt-get install -y ffmpeg   # provides ffmpeg and ffprobe for video checks and compression
```

**2. Save your Bot Token and edit `config.yaml`**

```bash
cp config.yaml.example config.yaml
mkdir -p ~/.civitai-monitor
printf 'CIVITAI_BOT_TOKEN=<your-bot-token>\n' > ~/.civitai-monitor/.env
chmod 600 ~/.civitai-monitor/.env
```

Fill in `config.yaml` with your destination channel or chat ID, your numeric Telegram user ID (send any message to `@userinfobot` on Telegram to look it up; `authorized_users` can be omitted when `telegram.chat_id` is your personal numeric private chat ID, and is required for channels or groups), and optional initial creators (`subscriptions` can also start empty and be populated later via `/add`):

```yaml
telegram:
  chat_id: "<your-telegram-chat-id>"

authorized_users:
  - <your-telegram-user-id>

subscriptions:
  '<your-telegram-user-id>':
    - name: "<civitai-username>"
```

**3. Start the bot**

```bash
.venv/bin/python3 civitai-bot.py
```

`civitai-bot.py` runs an internal scheduler that checks for updates every `10` minutes by default (adjustable live via `/interval`), so no separate `crontab` job is needed.

## Bot Commands

| Command | What it does |
|---|---|
| `/add <name\|url\|@name>` | Follow a creator by username, `@name`, or `civitai.com` / `civitai.red` user profile link (the creator must have at least one public post). |
| `/remove` | Open a paginated button menu to unfollow a creator from your personal list. |
| `/list` | Show your personal creator subscriptions. |
| `/status` | Show your watched creator count, top-level image cache size in `downloads/`, and latest update time. |
| `/scan` | Run an incremental update check right now. |
| `/backfill` | Open a paginated button menu to download a creator's full past gallery. |
| `/interval <min>` | **Global setting (affects all subscribers)**: set the automatic check interval in minutes (default `10`, range `1` to `1440`). |
| `/mode <incremental\|full>` | **Global setting (affects all subscribers)**: switch scan mode between `incremental` (check recent pages) and `full` (full gallery scan). |
| `/nsfw <sfw_only\|nsfw_only\|both>` | **Global setting (affects all subscribers)**: switch content rating filter (`sfw_only`, `nsfw_only`, or `both`). |
| `/cleanup [days]` | Clean cached files older than `N` days (defaults to `7` when omitted) in `downloads/` under the install directory. |
| `/stop` | Stop a running manual `/scan`, scheduled scan, or daily reconciliation scan (does not stop `/backfill`). |
| `/help` | List all available bot commands. |

## Configuration

At startup, `~/.civitai-monitor/.env` is loaded automatically (without overriding existing environment variables). See [`config.yaml.example`](config.yaml.example) for every available YAML option.

| Setting | Default | Description |
|---|---|---|
| `CIVITAI_BOT_TOKEN` (env) | _required_ | Telegram Bot API token stored in `~/.civitai-monitor/.env` (automatically stripped from `config.yaml` on save). |
| `telegram.chat_id` | _required_ | Target Telegram channel, group, or private chat ID receiving downloaded works. |
| `telegram.api_base_url` | `https://api.telegram.org` | Telegram Bot API base URL. The official Bot API caps video uploads at **50 MB**; point this to a self-hosted local `telegram-bot-api` server to send `50 MB` to `2 GiB` videos. |
| `authorized_users` | `[]` | Allowed numeric Telegram user IDs. Optional with automatic fallback when `telegram.chat_id` is a personal numeric private chat ID; required when posting to a channel or group. |
| `subscriptions` | `{}` | Per-user creator watch lists keyed by Telegram user ID. Can be left empty initially to add creators via `/add` after starting the bot (scheduled `monitor.py` runs require at least one subscription). |
| `mode` / `nsfw` | `incremental` / `both` | Global scan mode (`incremental` checks recent pages, `full` scans the full gallery) and global rating filter (`sfw_only`, `nsfw_only`, `both`), affecting all subscribers. |
| `api.base_url` | `https://civitai.com/api/v1` | API base URL used only by the `SFW` track (`sfw_only`). Both `NSFW` (`nsfw_only`) and `ALL` (`both`) tracks always request `https://civitai.red/api/v1`. |
| `video_enabled` / `max_video_size_mb` | `true` / `1024` | Enable video downloads and skip source videos over `1024 MiB` during download by default. Only raising `max_video_size_mb` to `> 2048` (with a local Bot API server) downloads `> 2 GiB` videos and triggers tiered video compression. |
| `http.cookies_file` | `""` | Path to a Netscape-format `cookies.txt` exported from a signed-in Civitai browser session (required for restricted HD videos). |
| `compress.*` | `enabled: true` | Automatic tiered compression for images over `10 MiB` and videos over `2 GiB` (requires `max_video_size_mb > 2048` and a local Bot API server); sends a plain-text link notice when disabled or still oversized. |
| `download.output_dir` / `keep_days` / `max_total_gb` | `downloads` / `7` / `10` | Local download cache folder, retention days, and total disk cap in GB (`0` disables size cap). |
| `reconciliation.*` | `enabled: true`, `03:30` | Daily sweep to catch any missed historical pages. |

**HD video cookies (`cookies.txt`)**: Civitai requires a signed-in session cookie to download restricted full video files. Export `cookies.txt` in Netscape format from your browser, save it outside the repository with `chmod 600`, and point `http.cookies_file` to it. When cookies are unconfigured or expired, restricted videos cannot be downloaded (permanent failures send only a plain-text post link notice, with no cover-image fallback).

## Deployment

Runs on Linux with Python 3.10+, `ffmpeg`, `1 GB+` RAM (`2 GB` recommended; configure Swap on `1 GB` hosts for large gallery backfills), and `10 GB+` disk space. Create `/etc/systemd/system/civitai-bot.service` to keep the bot running in the background:

```ini
[Unit]
Description=Civitai Monitor Bot
After=network.target

[Service]
Type=simple
User=<your-user>
WorkingDirectory=<install-dir>
EnvironmentFile=/home/<your-user>/.civitai-monitor/.env
ExecStart=<install-dir>/.venv/bin/python3 <install-dir>/civitai-bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Enable the service with `sudo systemctl daemon-reload && sudo systemctl enable --now civitai-bot`.

> [!WARNING]
> Run only **one instance on a single host**. Duplicate-push protection relies on a local file lock (`.monitor.lock`), so running multiple copies across containers or servers will cause duplicate Telegram posts.

- **Backups**: Recommended files to back up include `config.yaml`, `interval.json`, `active_backfills.json`, `cron_alert_state.json`, `seen_ids/`, `~/.civitai-monitor/.env`, and your external `cookies.txt` file (`downloads/` and `.venv/` do not need backups).
- **Development checks**: Run `.venv/bin/ruff check . && .venv/bin/python -m pytest tests/ -v`.

## Disclaimer

> For **personal and educational use** only. Downloaded works remain the copyright of their original creators. Follow Civitai's [Terms of Service](https://civitai.com/terms-of-service) and each work's license, and do not redistribute content without the creator's permission.

## License

[MIT](LICENSE) © dorokuma
