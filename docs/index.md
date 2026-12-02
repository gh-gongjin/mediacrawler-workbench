# Media Workbench使用方法

## 项目文档

完整索引见 [docs/README.md](README.md)。

- [项目架构文档](项目架构文档.md) - 系统架构、模块设计、WebUI/API 与数据流向（含 Mermaid 图表）
- [项目代码结构](项目代码结构.md) - 当前目录与模块清单
- [多端兼容说明](多端兼容说明.md) - 数据目录、端口与前端 API 地址的可配置项
- [CDP 模式使用指南](CDP模式使用指南.md) - 浏览器连接与远程调试
- [数据存储指南](data_storage_guide.md) - 各保存格式与数据库初始化
- [Excel 导出指南](excel_export_guide.md) - Excel 多工作表规则
- [常见问题](常见问题.md) - 登录、风控、环境与媒体相关问答

## 推荐入口：WebUI 可视化工作台

日常采集建议直接使用 WebUI，命令行更适合脚本化和调试。

### 启动后端 API（默认 8080 端口）

```shell
uv run server/run.py --reload
```

### 开发模式（前端热更新）

```shell
# 终端 2
cd webui
npm install
npm run dev        # 5173 端口，/api 代理到 8080
```

访问 `http://localhost:5173/`。首次打开会先展示使用须知，随后进行环境检测（`/api/env/check`），检测失败可跳过。

### 生产模式（由 API 直接托管静态资源）

```shell
cd webui
npm install
npm run build      # 产物输出到 server/api/webui/
```

之后只需启动 API 服务，访问 `http://localhost:8080`。

### 页面结构

左侧导航分 5 组（采集 / 内容 / 任务 / 系统 / 账号），顶部是独立的「素材库」入口，共 12 个页面：

| 分组 | 页面 | 用途 |
|------|------|------|
| — | 素材库 | 把自媒体笔记、视频站成品与网页成品统一收纳，按来源 / 平台 / 类型 / 批次分类，直接打开所在文件夹 |
| 采集 | 自媒体采集 | 页内「国内平台 / 国外平台 / RSS 源」三枚页签切换；选择平台、登录方式、模式（搜索 / 详情 / 创作者），填写关键词 / ID / 创作者；设置每个关键词或创作者的内容上限、每条内容的评论上限、下载媒体和浏览器窗口；开始前显示预计抓取量，运行中显示实时计数，可从「最近运行」载入配置 |
| 采集 | 视频站采集 | 按作品名搜索腾讯视频、优酷、爱奇艺、芒果TV、咪咕视频、搜狐视频、B站、红果短剧，点开作品列出选集，逐集勾选、单集或整批下载；会员集单独标注 |
| 采集 | 网页采集 | 粘贴链接解析页面中的视频与图片，逐条下载；解析来源标注（直链 / 图集解析 / 嗅探） |
| 内容 | 采集结果 | 「自媒体 / 视频站 / 网页」三枚页签聚合：自媒体按平台分组浏览笔记（组内按时间倒序），详情内查看评论、收藏 / 取消收藏、放大查看图片、播放或下载本地视频，删除单条或整批级联清理评论与本地媒体；视频站 / 网页为下载库，分组（最多 3 层）、拖拽归组、内嵌播放、进度面板分页 |
| 内容 | 收藏 | 收藏创作者与本地已采集内容；可按平台筛选，创作者收藏可拖拽调整顺序；抖音创作者支持昵称解析和作品拉取多选，可按方向续采；已采集作品可删除本地数据（连带评论与本地媒体） |
| 任务 | 任务中心 | 查看全部 / 采集中 / 采集完成 / 采集失败的任务；平台挡下（需补登录或换网络）与程序出错分色；详情模式没采到的目标会在详情里逐条列出原因；采集中显示进度百分比（「采集全部」档以平台公开作品数为分母）；下载队列的运行状态、暂停与被拒记录也在这里管理；仅失败任务可重试；移除只删任务记录，不删数据 |
| 任务 | 运行日志 | 实时查看采集进程输出，按级别过滤、自动滚动、清空与恢复 |
| 系统 | 采集设置 | 下载通道并发槽位、队列容量、同站并发上限、失败重试与历史保留条数，保存即对新任务生效 |
| 系统 | 平台配置 | 各平台登录态集中管理，可保存多个账号并在采集时选用或轮换；支持扫码登录、粘贴 Cookie、掩码查看与状态校验；视频站提供「打开浏览器登录」与登录态校验 |

WebUI 默认：保存格式 JSONL、浏览器窗口「显示窗口」、下载媒体开启；内容 / 评论上限留空时按配置默认（15 条 / 10 条）。各保存格式（含数据库）都有实时计数；数据库格式写入的记录不在「采集结果」页展示。

### 仅 WebUI 提供的能力

- 任务历史与重试、按批次查看数据和删除
- 创作者收藏 / 内容收藏、按平台筛选收藏、拖拽调整收藏顺序、抖音昵称解析与作品多选、作品视图的抖音公开作品数、已采集作品删除
- 实时进度百分比与停止中状态（「采集全部」档以平台公开作品数为分母）
- 本地视频在线播放与下载
- 视频站采集与选集下载、链接解析下载、RSS 源采集、素材库统一浏览
- 平台配置页的扫码登录、Cookie 保存与登录态校验，以及视频站的浏览器登录入口与登录态回显
- 中 / 英双语与亮 / 暗双主题

## 命令行使用

### 平台代号

国内自媒体：

| 平台 | 代号 | 平台 | 代号 |
|------|------|------|------|
| 小红书 | `xhs` | 微博 | `wb` |
| 抖音 | `dy` | 贴吧 | `tieba` |
| 快手 | `ks` | 知乎 | `zhihu` |
| B站 | `bili` | 头条 | `tt` |

国外自媒体：

| 平台 | 代号 | 平台 | 代号 |
|------|------|------|------|
| YouTube | `yt` | Mastodon | `mst` |
| Reddit | `rdt` | Instagram | `ig` |
| Bluesky | `bsy` | X（Twitter） | `x` |
| Dev.to | `dvt` | TikTok | `tk` |
| Facebook | `fb` | — | — |

RSS / Atom 订阅源：`feed`。视频站与网页链接下载没有平台代号，直接在 WebUI 里操作。

### 环境准备

1. 安装 [uv](https://docs.astral.sh/uv/getting-started/installation)，并用 `uv --version` 验证。
2. Python 版本建议使用 **3.11**（当前依赖基于该版本构建）。
3. 安装 Node.js（抖音、知乎、B站等平台需要），版本需 `>= 18.0.0`。
4. 仅在使用标准 Playwright 模式时需要安装浏览器驱动；默认的 CDP 模式直接使用本机 Chrome/Edge。
5. 需要 B 站最高画质或 DASH 合流时安装 [ffmpeg](https://ffmpeg.org/)；YouTube 视频下载依赖 yt-dlp（已包含在依赖中）。

### 同步依赖

```shell
# 进入项目根目录
cd media-workbench

# 使用 uv 保证 Python 版本和依赖一致性
uv sync
```

### 运行示例

```shell
# 评论默认开启（每条内容最多 10 条一级评论）；内容上限默认每个关键词 / 创作者 15 条
# 其他功能开关可在 server/config/base_config.py 查看，均有中文注释

# 关键词搜索
uv run server/main.py --platform xhs --lt qrcode --type search

# 指定帖子 / 视频（可传 ID 或完整 URL）
uv run server/main.py --platform xhs --lt qrcode --type detail --specified_id <ID或URL>

# 创作者主页
uv run server/main.py --platform xhs --lt qrcode --type creator --creator_id <主页URL或ID>

# YouTube 不需要登录，也不启动浏览器
uv run server/main.py --platform yt --type detail --specified_id "https://www.youtube.com/watch?v=..."

# 使用 SQLite / MySQL 存储
uv run server/main.py --platform xhs --lt qrcode --type search --save_data_option sqlite
uv run server/main.py --platform xhs --lt qrcode --type search --save_data_option db

# 其他参数
uv run server/main.py --help
```

常用覆盖参数：

```shell
uv run server/main.py --platform dy --lt qrcode --type search \
  --keywords "关键词1,关键词2" \
  --crawler_max_notes_count 20 \
  --max_comments_count_singlenotes 5 \
  --get_media true \
  --headless false
```

## 备选：Python 原生 venv（不推荐）
> 如果爬取抖音或知乎，需要提前安装 Node.js，版本 `>= 16`。
```shell
# 进入项目根目录
cd media-workbench

# 创建虚拟环境（示例 Python 版本：3.11，requirements 基于该版本）
python -m venv venv

# macOS & Linux 激活虚拟环境
source venv/bin/activate

# Windows 激活虚拟环境
venv\Scripts\activate
```
```shell
# 安装依赖与驱动
pip install -r requirements.txt
playwright install
```
```shell
# 运行爬虫程序（venv 环境）
python server/main.py --platform xhs --lt qrcode --type search
python server/main.py --platform xhs --lt qrcode --type detail
python server/main.py --platform xhs --lt qrcode --type search --save_data_option sqlite
python server/main.py --platform xhs --lt qrcode --type search --save_data_option db
python server/main.py --help
```

## 💾 数据存储

### 保存格式

| 格式 | 参数 | 说明 |
|------|------|------|
| JSONL | `--save_data_option jsonl` | 默认格式，每行一条 JSON，追加写入 |
| CSV | `--save_data_option csv` | 位于 `data/` 目录下 |
| JSON | `--save_data_option json` | 位于 `data/` 目录下 |
| Excel | `--save_data_option excel` | 内容与评论分工作表输出 |
| SQLite | `--save_data_option sqlite` | 轻量级数据库，适合个人使用 |
| MySQL | `--save_data_option db` | 需提前创建数据库（`db` 为兼容历史保留） |
| PostgreSQL | `--save_data_option postgres` | 适合生产环境 |
| MongoDB | `--save_data_option mongodb` | 文档型数据库 |

关系型数据库需要先初始化表结构（MongoDB 无需初始化）：

```shell
uv run server/main.py --init_db sqlite    # 或 mysql / postgres
```

文件默认落在 `data/` 目录，可在 `server/config/base_config.py` 用 `SAVE_DATA_PATH` 改到其他位置。

> WebUI 的「数据」页按批次浏览文件格式（JSONL / CSV / JSON / Excel）的数据；数据库格式同样有实时计数，但写入数据库的记录不在「数据」页展示。

### 媒体文件

命令行默认关闭媒体下载（`ENABLE_GET_MEDIA = False`），WebUI 的「下载媒体」开关默认开启。

```shell
uv run server/main.py --platform xhs --type detail --specified_id <ID或URL> --get_media true
```

开启后媒体按内容聚合存放：

```
{SAVE_DATA_PATH 或 data}/{platform}/media/{内容ID}/
├── cover.jpg     # 封面
├── video.mp4     # 视频（B 站 DASH 合流产物）
└── 001.jpg       # 图文帖的图片
```

- 支持平台：除贴吧与知乎外全部支持（这两家的数据结构里没有媒体字段）；RSS 条目下载订阅源里的附件
- B 站安装 [ffmpeg](https://ffmpeg.org/) 后可走 DASH 取最高画质；未安装时降级为 mp4 直链（产物名为 `video-durl.mp4`）
- YouTube 由 yt-dlp 下载到 `data/youtube/media/{视频ID}/`（`video.mp4` + `cover.jpg`），默认最高 1080P
- 已存在的文件会跳过；下载失败只记录日志，不中断采集
- WebUI 数据页可直接在线播放或下载本地视频，支持 HTTP Range 拖动进度

## 平台差异与注意事项

- **YouTube**：不启动浏览器、不需要登录态，由 yt-dlp 直接完成搜索、详情、频道与评论；`--lt` 和浏览器窗口设置对它无效。代理取 `server/config/youtube_config.py` 的 `YT_PROXY`，留空时自动尝试环境变量（`HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY`）与 Windows 系统代理，不走 IP 代理池。
- **知乎创作者模式**：命令行 `--creator_id` 与 WebUI 的创作者输入都不生效，需要在 `server/config/zhihu_config.py` 的 `ZHIHU_CREATOR_URL_LIST` 中填写主页链接。
- **贴吧 / 知乎**：采集结果没有媒体字段，不提供媒体下载。
- **CDP 模式**：默认 `ENABLE_CDP_MODE = True` 且 `CDP_CONNECT_EXISTING = False`，程序会检测本机 Chrome/Edge 并启动一个新的可复用实例。想复用日常浏览器的登录态，才把 `CDP_CONNECT_EXISTING` 改为 `True`，并先在 Chrome（版本 >= 144）的 `chrome://inspect/#remote-debugging` 勾选允许远程调试。
- **评论**：一级评论默认开启，每条内容最多 10 条；二级评论默认关闭，可在 `server/config/base_config.py` 或 WebUI 中调整。

## 免责声明
> **免责声明：**
> 
> 大家请以学习为目的使用本仓库，爬虫违法违规的案件：https://github.com/HiddenStrawberry/Crawler_Illegal_Cases_In_China  <br>
>
>本项目以 [非商业学习使用许可证 1.1](../LICENSE) 发布，仅允许学习、研究及非商业用途，**禁止商业使用与二次销售**。任何人或组织不得将本仓库的内容用于违法用途或侵犯他人合法权益，不得用于对其他平台进行大规模爬虫或其他违法活动。对于因使用本仓库内容而引起的任何法律责任，本仓库不承担任何责任。使用本仓库的内容即表示您同意本免责声明的所有条款和条件。
