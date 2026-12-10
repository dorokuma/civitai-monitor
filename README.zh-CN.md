<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
  <img alt="civitai-monitor logo" src="assets/logo-light.svg" width="64" height="64">
</picture>

# civitai-monitor

**面向 Telegram 的 Civitai 创作者更新监控服务：自动拉取无损原图与高清视频，内置多级无损优先压缩，支持在 1 GB 小内存主机上长期稳定运行。**

![Python](https://img.shields.io/badge/Python-3.10%2B-18181b?style=flat-square&logo=python&logoColor=white)
![Telegram Bot](https://img.shields.io/badge/Telegram-Bot-18181b?style=flat-square&logo=telegram&logoColor=white)
![1 GB VPS](https://img.shields.io/badge/1%20GB-VPS%20Friendly-18181b?style=flat-square&logo=linux&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-18181b?style=flat-square&logo=opensourceinitiative&logoColor=white)

[功能特性](#功能特性) · [快速开始](#快速开始) · [Bot 命令](#bot-命令) · [系统与硬件要求](#系统与硬件要求) · [配置与环境变量](#配置与环境变量) · [生产环境部署](#生产环境部署)

[English](README.md) · **简体中文**

</div>

```mermaid
flowchart LR
    A["Civitai 创作者"] --> B["内置调度器 / Bot 命令"]
    B --> C["原图与高清视频下载器"]
    C --> D["多级无损优先压缩<br/>(图片 >10 MiB / 视频 >2 GiB)"]
    D --> E["Telegram 频道"]
```

## 功能特性

| 特性 | 说明 |
|---|---|
| 📸 **原图与高清原视频拉取** | 自动改写 Civitai 媒体地址，直接拉取原始分辨率图片以及 Backblaze B2 CDN 上的高清源视频，而非列表页封面缩略图。 |
| 🤖 **交互式 Telegram 管理 Bot** | 通过分页内联按钮完成订阅添加、取消关注、历史全量回填、手动增量扫描及轮询间隔调整；每位授权 Telegram 用户的订阅列表与处理进度相互隔离。 |
| 🗜 **多级无损优先媒体压缩** | 针对超过 `10 MiB` 的图片与超过 `2 GiB` 的视频，依次执行剥离元数据或流复制、高质量重编码、小幅降分辨率等多级压缩流程，确保超限作品正常投递至频道而不丢帖。 |
| 🪶 **1 GB 低内存适配与防重推** | 采用流式下载与外部 `systemd` cgroup 内存约束，支持全量回填断点续传，并通过本地 `fcntl` 文件锁（`.monitor.lock`）保证单实例互斥，防止重复下载与重复推送。 |

## 快速开始

### 1. 安装运行依赖

```bash
git clone https://github.com/dorokuma/civitai-monitor.git
cd civitai-monitor
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 视频探测与压缩依赖系统 PATH 中的 ffmpeg 与 ffprobe：
sudo apt-get install -y ffmpeg
```

### 2. 配置密钥与 `config.yaml`

```bash
cp config.yaml.example config.yaml

mkdir -p ~/.civitai-monitor
cat > ~/.civitai-monitor/.env <<'ENV'   # 由 load_env.py 在启动时自动加载
CIVITAI_BOT_TOKEN=<你的-bot-token>
ENV
chmod 600 ~/.civitai-monitor/.env

# 编辑 config.yaml，填入 chat_id、authorized_users 与 subscriptions
```

最小可用 `config.yaml` 示例：

```yaml
telegram:
  chat_id: "<你的-telegram-chat-id>"

authorized_users:
  - <你的-telegram-user-id>

subscriptions:
  '<你的-telegram-user-id>':
    - name: "<目标-civitai-用户名>"
```

> [!NOTE]
> `subscriptions` 字典的顶层键名必须为数字形式的 **Telegram 用户 ID**，而非 Civitai 用户名。可在 Telegram 中向 `@userinfobot` 发送任意消息查询自己的数字 ID。

### 3. 启动管理 Bot 与内置调度器

```bash
.venv/bin/python3 civitai-bot.py
```

> [!NOTE]
> `civitai-bot.py` 内置定时调度器，默认每 `10` 分钟自动执行一次 `monitor.py` 增量扫描（可通过 `/interval` 在线调整），无需额外部署系统 `crontab`。

## Bot 命令

| 命令 | 功能说明 |
|---|---|
| `/add <用户名\|链接\|@名>` | 添加监控目标；支持纯用户名、`@用户名` 或 `civitai.com/user/...` 主页链接，保存前自动校验目标账号是否存在。 |
| `/remove` | 打开分页按钮菜单，点选取消订阅指定创作者。 |
| `/list` | 查看当前账号名下的订阅列表。 |
| `/status` | 查看监控运行状态，包括磁盘缓存占用、已处理作品计数及当前生效配置。 |
| `/scan` | 立即触发一次增量扫描任务。 |
| `/backfill` | 打开分页按钮菜单，选择指定创作者执行全量历史作品回填。 |
| `/interval <分钟>` | 修改定时增量扫描间隔（默认 `10` 分钟，有效范围 `1` 至 `1440`）。 |
| `/mode <incremental\|full>` | 切换全局扫描模式（`incremental` 增量扫描或 `full` 全量扫描）。 |
| `/nsfw <sfw_only\|nsfw_only\|both>` | 切换全局 NSFW 内容过滤策略。 |
| `/cleanup [天数]` | 清理 `downloads/` 缓存目录中早于 `N` 天的历史媒体文件。 |
| `/stop` | 终止正在运行的定时扫描子进程并释放 `.monitor.lock`（便于立即启动回填等互斥任务）。 |
| `/help` | 查看完整命令说明。 |

每位授权 Telegram 用户仅查看和管理归属于自己用户 ID 的订阅列表与 `seen_ids` 状态；所有抓取到的媒体统一推送至 `telegram.chat_id` 指定的单个目标频道或会话。

## 系统与硬件要求

| 项目 | 规格要求 |
|---|---|
| **最低内存** | `1 GB`（单次全量历史回填的瞬时内存峰值可能接近 `1.7 GB`，1 GB 主机可正常运行，建议配置 Swap 并关注内存水位）。 |
| **推荐内存** | `2 GB` 及以上。 |
| **内存上限控制** | Python 进程内部不设硬性堆内存限制；低内存主机建议通过 `systemd` 的 `MemoryMax` 等 cgroup 参数施加静态约束。 |
| **磁盘空间** | 建议预留 `10 GB` 以上，具体占用由订阅数量及缓存淘汰策略（`download.keep_days` 与 `download.max_total_gb`）共同决定。 |
| **Python 版本** | `3.10` 及以上。 |
| **外部系统工具** | 视频元数据读取与压缩转码需安装 `ffmpeg` 与 `ffprobe`。 |

> [!TIP]
> 全量回填采用持久化检查点机制（记录于 `seen_ids/` 与 `active_backfills.json`）。若进程在低内存主机上因触发内核 OOM 而被终止，服务拉起后会自动从上次落盘进度处继续回填，不会重复推送已送达的作品。

## 配置与环境变量

启动时 `load_env.py` 会自动读取 `~/.civitai-monitor/.env`（若不存在则回退检查旧版路径 `./civitai-bot.env`），且不会覆盖进程环境中已有的同名变量。完整带注释的 YAML 字段定义请参阅 [`config.yaml.example`](config.yaml.example)。

<details open>
<summary><b>环境变量与核心配置项参考表</b></summary>

| 配置项 | 必填 | 默认值 / 作用域 | 说明 |
|---|---|---|---|
| `CIVITAI_BOT_TOKEN`（环境变量） | 是 | 环境变量 | Telegram Bot Token。优先级高于 `config.yaml`；`write_config` 写回 YAML 时会自动剔除 `bot_token` 字段，防止明文密钥落盘至代码目录。 |
| `CIVITAI_CRON_ALERT_STATE`（环境变量） | 否 | `./cron_alert_state.json` | 定时扫描异常告警去重状态文件的自定义存放路径。 |
| `telegram.chat_id`（YAML） | 是 | YAML | 接收媒体推送的目标频道、群组或私聊 ID（全体订阅者共用同一推送目标）。 |
| `authorized_users`（YAML） | 是 | YAML | 允许向管理 Bot 发送控制指令的 Telegram 数字用户 ID 列表。 |
| `subscriptions`（YAML） | 是 | YAML | 按 Telegram 数字用户 ID 隔离的创作者监控列表。 |
| `mode`（YAML） | 否 | `incremental` | 扫描模式：`incremental`（仅检查最新分页）或 `full`（遍历全部图库分页）。 |
| `nsfw`（YAML） | 否 | `both` | 内容分级过滤：`sfw_only`、`nsfw_only` 或 `both`。 |
| `video_enabled` / `max_video_size_mb`（YAML） | 否 | `true` / `1024` | 控制是否启用视频下载，并跳过体积超过 `N` MiB 的源视频。 |
| `compress.*`（YAML） | 否 | `enabled: true` | 超限媒体的多级无损优先压缩参数（`image_quality_min: 92`、`image_min_scale: 0.8`、`video_crf: 18`、`video_preset: slow`、`video_audio_bitrate: 128k`、`video_min_scale: 0.8`、`timeout_seconds: 300`）；设为 `false` 时超限媒体降级为文本链接提示。 |
| `api.base_url` / `api.images_per_page`（YAML） | 否 | `https://civitai.com/api/v1` / `100` | Civitai REST API 基础地址与单页拉取条数。 |
| `http.cookies_file`（YAML） | 仅视频必填 | `""` | 从已登录 Civitai 的浏览器会话导出的 Netscape 格式 `cookies.txt` 文件路径；下载高清源视频时必需。 |
| `download.output_dir` / `keep_days` / `max_total_gb`（YAML） | 否 | `downloads` / `7` / `10` | 本地缓存目录与清理策略：自动清理超过 `keep_days` 天的文件，或在总占用超过 `max_total_gb`（`0` 为不限）时按时间顺序淘汰最早的文件。 |
| `data.data_dir`（YAML） | 否 | `""`（仓库根目录） | 各用户 `seen_ids/` 进度状态 JSON 的存储根目录。 |
| `incremental.max_pages` / `hole_window_items`（YAML） | 否 | `50` / `500` | 增量扫描的最大翻页深度与空洞检测窗口大小。 |
| `reconciliation.*`（YAML） | 否 | `enabled: true`，`03:30` | 每日定时对账扫描参数（`max_pages_per_track: 200`，`max_consecutive_no_new_pages: 3`）。 |
| `interval.json`（运行时文件） | 否 | `{"seconds": 600}` | 由 `/interval` 命令持久化的运行时扫描周期配置。 |

</details>

### 视频认证凭据（`cookies.txt`）配置说明

Civitai CDN 仅对携带有效登录态的请求返回完整视频流。请在浏览器登录 Civitai 后，使用浏览器扩展导出 Netscape 格式的 `cookies.txt`，将其存放在版本库之外并设置 `0600` 权限，随后将 `config.yaml` 中的 `http.cookies_file` 指向该路径。会话过期后重新导出即可；未配置或凭据失效时，视频作品将自动回退为推送封面图或文本链接通知。

## 生产环境部署

### Linux（`systemd` 服务托管）

假设项目部署在 `<install-dir>`（例如 `/opt/civitai-monitor`），使用专用系统用户 `<your-user>` 运行：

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

重载配置并设置开机自启：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now civitai-bot
```

> [!WARNING]
> **单机单实例部署约束：** 扫描与推送的互斥控制依赖宿主机本地 `fcntl` 文件锁（`.monitor.lock`），服务**仅允许在单台主机上以单实例方式运行**。跨多台主机或多容器同时运行同一配置会使文件锁失效，导致重复下载与频道重复推送。

### 状态备份与迁移恢复

日常运维只需定期备份以下轻量级配置、进度与凭据文件：

- `<install-dir>/config.yaml`、`<install-dir>/interval.json`、`<install-dir>/active_backfills.json`
- `<install-dir>/seen_ids/`（各用户的已抓取与已推送作品记录，或 `data.data_dir` 指定的自定义目录）
- `~/.civitai-monitor/.env` 与外部存放的 `civitai_cookies.txt`

`downloads/` 媒体缓存、`.venv/` 虚拟环境、`.git/` 及各类工具缓存均无需纳入备份。迁移或恢复时，拷回上述状态文件，使用 `requirements.lock`（或 `requirements.txt`）重建 `.venv` 虚拟环境，核对目录属主与密钥文件 `0600` 权限后启动 `civitai-bot` 服务即可。

## 目录结构与本地测试

```text
civitai-monitor/
├── monitor.py                  # 扫描器 CLI 入口与兼容符号导出层
├── civitai-bot.py              # 管理 Bot CLI 入口、内置调度器与兼容符号导出层
├── civitai_monitor/            # 模块化扫描流水线、媒体下载与 Bot 状态/调度/指令核心包
├── bot_ui.py                   # Telegram 内联按钮分页辅助模块
├── civitai_client.py           # 带重试控制的 Civitai REST API 客户端
├── state_store.py              # 用户级 seen_ids 与 pushed_ids 状态持久化存储
├── telegram_media.py           # Telegram 媒体上传与发送调度流水线
├── media_compress.py           # 多级无损优先图片与视频压缩模块
├── config_io.py                # config.yaml 原子读写与敏感字段剥离工具
├── load_env.py                 # ~/.civitai-monitor/.env 环境变量自动加载器
├── backfill-memory-wrapper.py  # 回填子进程启动包装脚本（通过 os.execv 透传执行 monitor.py）
├── config.yaml.example         # 带完整注释的配置模板
├── requirements.txt            # 直接运行时依赖清单
├── requirements.lock           # 锁定版本的依赖清单
├── assets/                     # 暗色与亮色双主题 SVG Logo
├── tests/                      # pytest 自动化单元测试套件
└── .github/workflows/          # GitHub Actions CI 工作流（ruff 静态检查、pytest、CodeQL）

# 运行时生成文件（已在 .gitignore 中忽略）：
#   config.yaml · interval.json · active_backfills.json · cron_alert_state.json
#   civitai_cookies.txt · seen_ids/ · downloads/ · monitor.log*
```

在本地虚拟环境中运行代码检查与单元测试：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest pytest-asyncio ruff
.venv/bin/ruff check .
.venv/bin/python -m pytest tests/ -v
```

## 免责声明

> 本项目仅供**技术学习与个人自用**。所下载媒体内容的著作权归原创作者所有；使用过程中请严格遵守 Civitai [服务条款](https://civitai.com/terms-of-service)及各作品附带的授权协议。未经创作者明确授权，请勿二次分发下载内容。

## 开源许可

[MIT](LICENSE) © dorokuma
