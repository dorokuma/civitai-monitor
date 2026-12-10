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

`civitai-monitor` 按设定间隔自动检查你关注的 Civitai 创作者，将新发布的原图和高清视频发送到指定 Telegram 频道、群组或私聊。日常增删关注、调整检查频率和补抓历史作品，都可以在 Telegram 里点按分页按钮完成。

## 功能特性

- **直抓原图与高清视频**：自动获取原始分辨率大图和高清源视频，而不是网页列表里的压缩预览图。
- **Telegram 分页按钮管理**：通过聊天按钮即可添加或取消关注、修改检查间隔、一键回填创作者历史作品；多位授权用户的关注列表各自独立。
- **超大图片与视频自动压缩**：超过 `10 MiB` 的图片和超过 `2 GiB` 的视频会自动分级压缩（优先去除元数据或无损转封装，仍超限时再高质量重编码），避免因体积超限漏发作品。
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

编辑 `config.yaml`，填入接收推送的频道或会话 ID、你的 Telegram 数字用户 ID（可向 Telegram 上的 `@userinfobot` 发消息查询）以及初始关注的创作者：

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
| `/add <用户名\|链接\|@名>` | 添加关注创作者，支持纯用户名、`@用户名` 或 `civitai.com/user/...` 主页链接（保存前自动验证账号存在）。 |
| `/remove` | 打开分页按钮菜单，点击取消关注指定创作者。 |
| `/list` | 查看你当前关注的创作者列表。 |
| `/status` | 查看缓存占用、已处理作品数与当前配置。 |
| `/scan` | 立即检查一次最新作品。 |
| `/backfill` | 打开分页按钮菜单，选择创作者补抓全部历史作品。 |
| `/interval <分钟>` | 修改自动检查间隔（默认 `10` 分钟，范围 `1` 至 `1440`）。 |
| `/mode <incremental\|full>` | 切换扫描范围（`incremental` 只看最新作品，`full` 遍历全部作品）。 |
| `/nsfw <sfw_only\|nsfw_only\|both>` | 切换内容分级过滤方式。 |
| `/cleanup [天数]` | 清理 `downloads/` 目录中超过 `N` 天的缓存文件。 |
| `/stop` | 停止正在运行的定时扫描，方便立即启动手动回填等任务。 |
| `/help` | 查看全部可用命令。 |

## 配置说明

程序启动时会自动加载 `~/.civitai-monitor/.env`（不覆盖已有的环境变量）。全部可选字段与详细注释见 [`config.yaml.example`](config.yaml.example)。

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `CIVITAI_BOT_TOKEN`（环境变量） | _必填_ | Telegram Bot Token，保存在 `~/.civitai-monitor/.env`（保存 `config.yaml` 时会自动剔除明文 Token）。 |
| `telegram.chat_id` | _必填_ | 接收作品推送的目标 Telegram 频道、群组或私聊 ID。 |
| `authorized_users` / `subscriptions` | _必填_ | 允许操作管理 Bot 的 Telegram 数字用户 ID 列表，以及各用户名下的关注清单。 |
| `mode` / `nsfw` | `incremental` / `both` | 默认扫描模式与内容分级过滤（`sfw_only`、`nsfw_only`、`both`）。 |
| `video_enabled` / `max_video_size_mb` | `true` / `1024` | 是否下载视频，并跳过超过 `N` MiB 的超大源视频。 |
| `http.cookies_file` | `""` | 浏览器登录 Civitai 后导出的 Netscape 格式 `cookies.txt` 路径（下载高清源视频时必填）。 |
| `compress.*` | `enabled: true` | 针对 >`10 MiB` 图片与 >`2 GiB` 视频的自动压缩配置；关闭后超限作品改为发送链接提示。 |
| `download.output_dir` / `keep_days` / `max_total_gb` | `downloads` / `7` / `10` | 本地缓存目录、保留天数与磁盘总容量上限（GB，`0` 为不限大小）。 |
| `reconciliation.*` | `enabled: true`，`03:30` | 每日定时补漏检查，防止遗漏早期分页作品。 |

**高清视频凭据（`cookies.txt`）**：Civitai 下载完整高清视频需要携带登录 Cookie。请在浏览器登录 Civitai 后用插件导出 Netscape 格式的 `cookies.txt`，存放在仓库目录外并设为 `0600` 权限，再将路径填入 `http.cookies_file`；未配置或过期时，视频作品会自动退回发送封面图或链接。

## 部署与运维

推荐运行环境为 Linux（Python 3.10+、已安装 `ffmpeg`、`1 GB` 及以上内存、`10 GB` 以上磁盘；`1 GB` 主机做全量历史回填时建议开启 Swap）。创建 `/etc/systemd/system/civitai-bot.service` 即可开机后台运行：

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

执行 `sudo systemctl daemon-reload && sudo systemctl enable --now civitai-bot` 启动服务。

> [!WARNING]
> 请确保在**单台主机上只运行一个实例**。防重复推送依赖本地文件锁（`.monitor.lock`），跨多台服务器或多个容器同时运行同一配置会导致频道重复收图。

- **日常备份**：只需备份 `config.yaml`、`interval.json`、`active_backfills.json`、`seen_ids/`、`~/.civitai-monitor/.env` 和外部的 `cookies.txt`（`downloads/` 与 `.venv/` 无需备份）。
- **本地检查与测试**：运行 `.venv/bin/ruff check . && .venv/bin/python -m pytest tests/ -v`。

## 免责声明

> 本项目仅供**个人学习与自用**。所下载媒体的著作权归原作者所有，使用时请遵守 Civitai [服务条款](https://civitai.com/terms-of-service)及作品授权协议，未经创作者许可请勿二次分发。

## 开源许可

[MIT](LICENSE) © dorokuma
