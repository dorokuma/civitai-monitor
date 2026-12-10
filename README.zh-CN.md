<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
  <img alt="civitai-monitor logo" src="assets/logo-light.svg" width="64" height="64">
</picture>

# civitai-monitor

**自动跟踪 Civitai 创作者更新，把无损原图与高清视频推送到你的 Telegram 频道。**

![Python](https://img.shields.io/badge/Python-3.10%2B-18181b?style=flat-square&logo=python&logoColor=white)
![Telegram Bot](https://img.shields.io/badge/Telegram-Bot-18181b?style=flat-square&logo=telegram&logoColor=white)
![1 GB VPS](https://img.shields.io/badge/1%20GB-VPS%20Friendly-18181b?style=flat-square&logo=linux&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-18181b?style=flat-square&logo=opensourceinitiative&logoColor=white)

[功能特性](#功能特性) · [快速开始](#快速开始) · [Bot 命令](#bot-命令) · [配置说明](#配置说明) · [部署与运维](#部署与运维)

[English](README.md) · **简体中文**

</div>

`civitai-monitor` 按设定间隔自动检查你关注的 Civitai 创作者，将新发布的原图和高清视频发送到指定 Telegram 频道、群组或私聊。日常增删关注、调整检查频率和补抓历史作品，都可以直接在 Telegram 里通过命令和分页按钮完成。

## 功能特性

- **直抓原图与高清视频**：自动获取原始分辨率大图和认证后的高清源视频，而不是网页列表里的压缩预览图。
- **Telegram 分页按钮与多用户独立列表**：通过聊天分页按钮即可取消关注或一键回填创作者历史作品；多位授权用户的关注列表各自独立（检查间隔、扫描模式与分级过滤则为全局设置）。
- **超大图片与视频自动压缩**：超过 `10 MiB` 的图片会自动压缩；配合自建本地 `telegram-bot-api` 服务并将 `max_video_size_mb` 调高至 `> 2048` 时，超过 `2 GiB` 的视频也会自动分级压缩（优先去除元数据或无损转封装，仍超限时再高质量重编码）。
- **1 GB 小内存主机稳定运行**：流式下载省内存，历史回填意外中断后重启可从上次保存的进度继续，配合本地文件锁避免重复推送。

## 快速开始

**1. 克隆仓库并安装依赖**（需要 Python 3.10+ 与 `ffmpeg`）：

```bash
git clone https://github.com/dorokuma/civitai-monitor.git
cd civitai-monitor
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
sudo apt-get install -y ffmpeg   # 提供视频检测与压缩所需的 ffmpeg 和 ffprobe
```

**2. 保存 Bot Token 并编辑 `config.yaml`**

```bash
cp config.yaml.example config.yaml
mkdir -p ~/.civitai-monitor
printf 'CIVITAI_BOT_TOKEN=<你的-bot-token>\n' > ~/.civitai-monitor/.env
chmod 600 ~/.civitai-monitor/.env
```

编辑 `config.yaml`，填入接收推送的频道或会话 ID、你的 Telegram 数字用户 ID（可向 Telegram 上的 `@userinfobot` 发消息查询；若 `telegram.chat_id` 本身是个人数字私聊 ID，`authorized_users` 可省略自动回退，频道或群组则必填），以及可选的初始关注创作者（`subscriptions` 初始可留空，启动 Bot 后再用 `/add` 添加）：

```yaml
telegram:
  chat_id: "<你的-telegram-chat-id>"

authorized_users:
  - <你的-telegram-user-id>

subscriptions:
  '<你的-telegram-user-id>':
    - name: "<civitai-用户名>"
```

**3. 启动服务**

```bash
.venv/bin/python3 civitai-bot.py
```

`civitai-bot.py` 自带定时调度，默认每 `10` 分钟自动检查一次新作品（可用 `/interval` 随时调整），无需另配 `crontab`。

## Bot 命令

| 命令 | 说明 |
|---|---|
| `/add <用户名\|链接\|@名>` | 添加关注创作者，支持纯用户名、`@用户名` 及 `civitai.com` / `civitai.red` 用户主页链接（目标创作者需至少有一条公开作品方可添加）。 |
| `/remove` | 打开分页按钮菜单，从你名下的关注列表中取消关注指定创作者。 |
| `/list` | 查看你当前关注的创作者列表。 |
| `/status` | 查看当前监控创作者人数、`downloads/` 顶层图片缓存体积与最近更新时间。 |
| `/scan` | 立即执行一次增量扫描检查最新作品。 |
| `/backfill` | 打开分页按钮菜单，选择创作者补抓全部历史作品。 |
| `/interval <分钟>` | **全局设置（影响所有订阅者）**：修改自动检查间隔（默认 `10` 分钟，范围 `1` 至 `1440`）。 |
| `/mode <incremental\|full>` | **全局设置（影响所有订阅者）**：切换扫描模式（`incremental` 增量检查近期分页，或 `full` 全量扫描）。 |
| `/nsfw <sfw_only\|nsfw_only\|both>` | **全局设置（影响所有订阅者）**：切换内容分级过滤方式（`sfw_only`、`nsfw_only` 或 `both`）。 |
| `/cleanup [天数]` | 固定清理安装目录下的 `downloads/` 中超过 `N` 天的缓存文件（不传参默认 `7` 天）。 |
| `/stop` | 停止正在运行的手动 `/scan`、定时扫描或每日对账扫描（不含 `/backfill`）。 |
| `/help` | 查看全部可用命令。 |

## 配置说明

程序启动时会自动加载 `~/.civitai-monitor/.env`（不覆盖已有的环境变量）。全部可选字段与详细注释见 [`config.yaml.example`](config.yaml.example)。

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `CIVITAI_BOT_TOKEN`（环境变量） | _必填_ | Telegram Bot Token，保存在 `~/.civitai-monitor/.env`（保存 `config.yaml` 时会自动剔除明文 Token）。 |
| `telegram.chat_id` | _必填_ | 接收作品推送的目标 Telegram 频道、群组或私聊 ID。 |
| `telegram.api_base_url` | `https://api.telegram.org` | Telegram Bot API 地址。官方 Bot API 视频上传上限为 **50 MB**；发送 `50 MB` 至 `2 GiB` 视频需指向自建本地 `telegram-bot-api` 服务。 |
| `authorized_users` | `[]` | 允许操作管理 Bot 的 Telegram 数字用户 ID 列表。当 `telegram.chat_id` 为个人数字私聊 ID 时可省略并自动回退；频道或群组必填。 |
| `subscriptions` | `{}` | 按 Telegram 用户 ID 区分的独立关注列表。初始可留空以便启动 Bot 后用 `/add` 添加（后台定时 `monitor.py` 需至少有一条订阅才会执行扫描）。 |
| `mode` / `nsfw` | `incremental` / `both` | 影响所有订阅者的全局默认扫描模式（`incremental` 增量检查近期分页，或 `full` 全量扫描）与内容分级过滤（`sfw_only`、`nsfw_only`、`both`）。 |
| `api.base_url` | `https://civitai.com/api/v1` | 仅 `SFW` 轨道（`sfw_only`）使用的 API 地址；`NSFW`（`nsfw_only`）与 `ALL`（`both`）轨道固定请求 `https://civitai.red/api/v1`。 |
| `video_enabled` / `max_video_size_mb` | `true` / `1024` | 是否下载视频。默认 `max_video_size_mb: 1024` 会在下载阶段直接跳过超过 `1024 MiB` 的源视频；只有将 `max_video_size_mb` 调高至 `> 2048`（并配合本地 Bot API）时，才会下载超过 `2 GiB` 的视频并触发自动分级压缩。 |
| `http.cookies_file` | `""` | 浏览器登录 Civitai 后导出的 Netscape 格式 `cookies.txt` 路径（下载受限高清源视频时必填）。 |
| `compress.*` | `enabled: true` | 针对超过 `10 MiB` 的图片与超过 `2 GiB` 的视频（需 `max_video_size_mb > 2048` 且配合本地 Bot API）执行自动分级压缩；关闭或压缩后仍超限时改为发送纯文本链接提示。 |
| `download.output_dir` / `keep_days` / `max_total_gb` | `downloads` / `7` / `10` | 本地缓存目录、保留天数与磁盘总容量上限（GB，`0` 为不限大小）。 |
| `reconciliation.*` | `enabled: true`，`03:30` | 每日定时对账补漏检查，防止遗漏早期分页作品。 |

**高清视频凭据（`cookies.txt`）**：Civitai 下载受限的完整高清视频需要携带登录 Cookie。请在浏览器登录 Civitai 后导出 Netscape 格式的 `cookies.txt`，存放在仓库目录外并设为 `0600` 权限，再将路径填入 `http.cookies_file`。未配置或凭据过期失效时，受限视频无法下载（永久失败时仅发送纯文本作品链接提示，无提取封面图的回退路径）。

## 部署与运维

运行环境要求 Linux（Python 3.10+、已安装 `ffmpeg`、`1 GB` 及以上内存，推荐 `2 GB` 内存，`1 GB` 主机做全量历史回填时建议开启 Swap，以及 `10 GB` 以上磁盘空间）。创建 `/etc/systemd/system/civitai-bot.service` 即可开机后台运行：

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

执行 `sudo systemctl daemon-reload && sudo systemctl enable --now civitai-bot` 启动服务。

> [!WARNING]
> 请确保在**单台主机上只运行一个实例**。防重复推送依赖本地文件锁（`.monitor.lock`），跨多台服务器或多个容器同时运行同一配置会导致频道重复收图。

- **日常备份**：建议备份 `config.yaml`、`interval.json`、`active_backfills.json`、`cron_alert_state.json`、`seen_ids/`、`~/.civitai-monitor/.env` 和外部的 `cookies.txt`（`downloads/` 与 `.venv/` 无需备份）。
- **本地检查与测试**：运行 `.venv/bin/ruff check . && .venv/bin/python -m pytest tests/ -v`。

## 免责声明

> 本项目仅供**个人学习与自用**。所下载媒体的著作权归原作者所有，使用时请遵守 Civitai [服务条款](https://civitai.com/terms-of-service)及作品授权协议，未经创作者许可请勿二次分发。

## 开源许可

[MIT](LICENSE) © dorokuma
