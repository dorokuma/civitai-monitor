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

`civitai-monitor` checks your subscribed Civitai creators on a schedule and sends newly posted original images and HD videos to a target Telegram channel, group, or chat. You manage subscriptions and historical archive downloads directly in Telegram through button menus.

## Features

- **Full-resolution images and HD videos**: Fetches original source images and authenticated HD video files rather than low-resolution gallery thumbnails.
- **Telegram inline button management**: Subscribe, unsubscribe, adjust check intervals, and backfill a creator's entire archive from paginated Telegram buttons, with separate watch lists per authorized user.
- **Automatic compression for oversized media**: Compresses images over `10 MiB` and videos over `2 GiB` (stripping metadata or copying streams first, then re-encoding only when required) so large posts still deliver to Telegram.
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

Fill in `config.yaml` with your destination channel or chat ID, your numeric Telegram user ID (send any message to `@userinfobot` on Telegram to look it up), and initial creators:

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
| `/add <name\|url\|@name>` | Follow a creator by username, `@name`, or `civitai.com/user/...` profile link (verifies the user exists before saving). |
| `/remove` | Open a paginated button menu to unfollow a creator. |
| `/list` | Show your current creator subscriptions. |
| `/status` | Show cache disk usage, processed post counts, and active settings. |
| `/scan` | Run an incremental update check right now. |
| `/backfill` | Open a paginated button menu to download a creator's full past gallery. |
| `/interval <min>` | Set the automatic check interval in minutes (default `10`, range `1` to `1440`). |
| `/mode <incremental\|full>` | Switch scan scope between `incremental` (newest posts) and `full` (complete gallery). |
| `/nsfw <sfw_only\|nsfw_only\|both>` | Filter posts by content rating. |
| `/cleanup [days]` | Remove cached files in `downloads/` older than `N` days. |
| `/stop` | Stop a running scheduled scan so you can start a manual task immediately. |
| `/help` | List all available bot commands. |

## Configuration

At startup, `~/.civitai-monitor/.env` is loaded automatically (without overriding existing environment variables). See [`config.yaml.example`](config.yaml.example) for every available YAML option.

| Setting | Default | Description |
|---|---|---|
| `CIVITAI_BOT_TOKEN` (env) | _required_ | Telegram Bot API token stored in `~/.civitai-monitor/.env` (automatically stripped from `config.yaml` on save). |
| `telegram.chat_id` | _required_ | Target Telegram channel, group, or private chat ID receiving downloaded works. |
| `authorized_users` / `subscriptions` | _required_ | Allowed Telegram numeric user IDs and each user's subscribed Civitai creators. |
| `mode` / `nsfw` | `incremental` / `both` | Default scan mode (`incremental` or `full`) and rating filter (`sfw_only`, `nsfw_only`, `both`). |
| `video_enabled` / `max_video_size_mb` | `true` / `1024` | Enable video downloads and skip source videos larger than `N` MiB. |
| `http.cookies_file` | `""` | Path to a Netscape-format `cookies.txt` exported from a signed-in Civitai browser session (required for HD videos). |
| `compress.*` | `enabled: true` | Compression rules for >`10 MiB` images and >`2 GiB` videos; when disabled, oversized posts send a link notice instead. |
| `download.output_dir` / `keep_days` / `max_total_gb` | `downloads` / `7` / `10` | Local download cache folder, retention days, and total disk cap in GB (`0` disables size cap). |
| `reconciliation.*` | `enabled: true`, `03:30` | Daily sweep to catch any missed historical pages. |

**HD video cookies (`cookies.txt`)**: Civitai requires a logged-in session cookie to download full video files. Export `cookies.txt` in Netscape format from your browser, save it outside the repository with `chmod 600`, and point `http.cookies_file` to it; without valid cookies, video posts fall back to cover images or links.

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
ExecStart=<install-dir>/.venv/bin/python3 <install-dir>/civitai-bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Enable the service with `sudo systemctl daemon-reload && sudo systemctl enable --now civitai-bot`.

> [!WARNING]
> Run only **one instance on a single host**. Duplicate-push protection relies on a local file lock (`.monitor.lock`), so running multiple copies across containers or servers will cause duplicate Telegram posts.

- **Backups**: Back up `config.yaml`, `interval.json`, `active_backfills.json`, `seen_ids/`, `~/.civitai-monitor/.env`, and your `cookies.txt` file (`downloads/` and `.venv/` do not need backups).
- **Development checks**: Run `.venv/bin/ruff check . && .venv/bin/python -m pytest tests/ -v`.

## Disclaimer

> For **personal and educational use** only. Downloaded works remain the copyright of their original creators. Follow Civitai's [Terms of Service](https://civitai.com/terms-of-service) and each work's license, and do not redistribute content without the creator's permission.

## License

[MIT](LICENSE) © dorokuma
