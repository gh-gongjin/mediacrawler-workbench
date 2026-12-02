# 发布方案（YouTube 自动发布）— 架构设计说明

> 交互原型：[发布交互原型.html](发布交互原型.html)（可直接双击打开；发布页 3 个页签 + 侧栏「任务队列」全局视图，都可点）
>
> 本文是原型背后的技术设计。与原型一一对应：原型里每一处交互、每一条提示，文中都有对应的实现口径。
>
> 原型已按 `webui` 真实设计规范重做（品牌「MediaCrawler Workbench」、216px NavRail、暖灰 token、`.panel` 卡片、lucide 图标），**原型即最终 UI 目标**，实现时不再二次设计。对齐清单见 §7.2。

## 一、目标与范围

把「内容」变成「平台上的作品」，补上仓库里缺失的**发布**链路。

三条采集链路（自媒体 / 视频站 / 网页）目前只到「下载完成」为止，素材落到本地后再无下文。发布模块接上这一段：选平台 → 选内容 → 填信息 → 选通道 → 发布 → 全局队列跟踪 → 定时排期。

### 1.1 四项已定方向

| 项 | 决定 | 含义 |
|---|---|---|
| **平台维度** | **平台 → 通道 两层** | YouTube 只是第一个接入的平台。平台定义「发到哪、有什么可见性、有什么专属字段」；通道定义「怎么发」。新增平台 = 加一个 `PublishPlatform` + 一个 `PublishProvider`，编排器、队列、任务表结构、页面结构全都不改 |
| 发布通道 | **YouTube 双通道** | Studio 浏览器自动化 + 官方 Data API v3，两者实现同一 `PublishProvider` 抽象 |
| 发布形态 | **手动 + 定时** | 单条手动发布与定时/批量排期共用同一队列；定时复用 `auto_tracking` 现有调度器 |
| 内容来源 | **本地成品 + TTS 合成** | A：素材库/下载的本地成品直接发；B：文字稿 → 语音合成 → 合成视频 → 发 |

### 1.2 明确不做

- **本期不落地第二个平台的通道**。哔哩哔哩 / 小红书 / 抖音 / 微信视频号 作为「规划中」平台登记在注册表里，架构与页面都已就位，通道落地后自动出现，不需要改页面。
- **不做**云端现拉后发布。发布源必须是**本地已就绪**的文件。
- **不做**视频剪辑。发布模块不碰时间线，合成只到「图 + 音 + 字幕」这一层。

---

## 二、现状盘点（已核对代码，不是推测）

| 项 | 事实 | 出处 |
|---|---|---|
| YouTube 支持 | 仅 yt-dlp 采集：搜索/详情/频道/评论/下载，**只读** | `server/media_platform/youtube/` |
| 发布链路 | **零**。全仓库 `publish/upload` 只命中通知系统 `notifications.publish` 与 TTS 音频上传 | 全仓 grep |
| YouTube 账号 | 已在账号体系内，`cookie: True / scan: False`，属 `NO_BROWSER_PLATFORMS` | `platform_auth.py:58`、`:86` |
| Google OAuth | **无**。唯一 OAuth 先例是 Reddit（httpx 手搓 + refresh_token） | `server/media_platform/reddit/client.py:100-144` |
| 可复用队列范式 | `LinkDownloadManager`：`.runtime/*.json` 持久化 + 队列 + `_queue_position` + 暂停/取消/重试 | `server/api/services/link_download.py:747` |
| 可复用路由范式 | `watermark.py` 的 inspect / start / tasks / cancel 四件套 | `server/api/routers/watermark.py` |
| 可复用设置范式 | `music/settings.py`：页面配置、即时生效、落 `.runtime/`、env 仅作初始默认 | `server/music/settings.py` |
| 素材库接口 | `GET /api/library/items` 支持 `type=video` + `local=yes` 筛出可发布成品 | `server/api/routers/library.py:1239` |
| 通知事件 | `notification_store.publish(type, category, level, title_key, ...)` | `server/api/services/notifications.py:128` |
| TTS 能力 | 运行时安装、权重下载、音色克隆、`generate`、`cancel`、取音频 —— **完整** | `server/api/services/tts.py:148`、`routers/tts.py` |
| 文字提取 | 完整，含「提取内容」三卡弹窗入口 | `server/api/services/text_extract.py:243` |

### 2.1 关键缺口：文字 → 视频 的合成环节不存在

`ts_to_mp4.py` 只是 MPEG-TS → MP4 重封装（给 yt-dlp 下的 HLS 兜底），**不是**文字合成视频。全仓库搜不到 `-loop 1` / `zoompan` / `subtitles=` / `drawtext=` 等滤镜用法。

③B 的「文字稿 → 语音合成 → 合成视频」链路里：
- ✅ TTS 产音频 —— 已有
- ✅ 文字稿 —— 已有（`text_extract` 产物，直接复用，不重跑识别）
- ❌ **拼成视频** —— **需新增 ffmpeg 合成器**

这是 ③B 的真实工作量所在，原型里已用警示块标出，不能当成「已有能力」顺过去。

---

## 三、总体架构

```
      ┌──────────────────────────────────────────────┐
      │  webui                                     │
      │   ├─ 发布（新建发布 / 定时发布 / 平台与通道） │
      │   └─ 任务队列（全局 · 采集+下载+发布混排）    │
      └───────────────────┬──────────────────────────┘
                          │ /api/publish/*
      ┌───────────────────▼──────────────────────────┐
      │            PublishManager                    │
      │  队列 · 任务模型 · 幂等 · 调度 · 平台注册表    │
      └───────────────────┬──────────────────────────┘
                          │ PublishPlatform → PublishProvider
        ┌─────────────────┴─────────────────┐
        │                                   │
┌───────▼──────────────┐        ┌───────────▼──────────────┐
│ PublishPlatform      │        │ PublishPlatform          │
│ YouTube              │        │ 哔哩哔哩 / 小红书 / 抖音 …  │
│ · 可见性定义          │        │ （规划中，通道未落地）      │
│ · 专属字段定义        │        └──────────────────────────┘
│ · providers() 列表    │
└───────┬──────────────┘
        │ providers()
   ┌────┴─────┐
   │          │
┌──▼───────┐ ┌▼────────────┐
│ studio   │ │ api_v3      │
│ 浏览器自动化│ │ Data API v3 │
│ 有头+屏外  │ │ resumable  │
└──┬───────┘ └┬───────────┘
   │          │
┌──▼────────┐ ┌▼──────────────────┐
│本机Chrome │ │ googleapis (httpx)│
│YouTube St.│ │ OAuth2 + refresh  │
└───────────┘ └───────────────────┘
```

### 3.1 平台与通道两层抽象

**平台（Platform）是第一维度**：一个平台定义「发到哪、有什么选项」；**通道（Provider）是第二维度**：一个平台下具体怎么发。

```python
# server/api/services/publish/base.py
class PublishPlatform(ABC):
    """一个发布平台：YouTube / 哔哩哔哩 / 小红书 …"""
    code: str                      # 'youtube'
    name: str                      # 'YouTube'
    visibility: list[Visibility]   # 平台支持的可见性（YouTube: 私有/不公开/公开）
    fields: list[FieldSpec]        # 平台专属字段（YouTube: 分类/播放列表/观众群体/允许嵌入）

    @abstractmethod
    def providers(self) -> list["PublishProvider"]:
        """平台下的发布通道：Studio 自动化 / 官方 API / …"""


class PublishProvider(ABC):
    """平台下的一种发布通道"""
    platform: str                  # 'youtube'
    code: str                      # 'studio' | 'api_v3'

    @abstractmethod
    def capabilities(self) -> Capabilities: ...
    """本通道支持什么：定时发布？封面？播放列表？断点续传？"""

    @abstractmethod
    async def ensure_ready(self) -> None: ...
    """检查登录态/授权，缺失时抛可展示给用户的 PublishError。"""

    @abstractmethod
    async def publish(self, task: PublishTask) -> PublishResult: ...
    """执行发布。"""

    @abstractmethod
    async def check_status(self, task: PublishTask) -> Optional[PublishStatus]: ...
    """读回平台上的真实状态与可见性——请求成功 ≠ 发布成功。"""

    @abstractmethod
    async def cancel(self, task: PublishTask) -> None: ...
```

**为什么必须分两层**（这是本次重做的核心）：

- YouTube 的「私有 / 不公开 / 公开」是 **YouTube 特有**的可见性模型；B站没有这套，小红书只有「公开 / 私享」。可见性选项必须由**平台**定义，不能写死在页面里。
- 「分类 / 播放列表 / 观众群体」是 YouTube 专属字段，其它平台各有各的（分区 / 合集 / 声明）。字段表单必须由**平台**驱动。
- 一个平台可能有多条通道（YouTube 有 Studio 自动化和官方 API），通道能力各不相同（定时发布、断点续传、封面、播放列表）。
- 任务表同时记 `platform` 与 `channel` 两个字段，UI 上展示成「YouTube · Studio」。

新增平台发布 = 新增一个 `PublishPlatform` 实现 + 一个 `PublishProvider` 实现，**不改**编排器、队列、任务表结构与页面结构。平台清单与通道清单由后端注册表下发，前端不写死平台。

### 3.2 为什么两个通道要统一到 `check_status`

原型里确认弹窗底部那句「不以『请求成功』当作『发布成功』」是硬要求，不是文案装饰：

- API 通道：未审核项目上传的视频会被**强制私有**，即便请求的是公开。必须读回 `status.privacyStatus` 才能告诉用户真实结果。
- Studio 通道：上传完成 ≠ 发布完成，Studio 的「保存草稿 / 发布」是两个动作，必须确认最终落到哪个可见性。

因此任务表里 `requested_visibility` 与 `actual_visibility` 是**两个字段**，UI 同时展示。两者不一致时（强制私有）给黄色警示条而不是报错。这条对所有平台通用 —— 各平台「读回」的字段名不同，由 provider 自己实现。

### 3.3 目录与文件

```
server/api/services/publish/
  __init__.py
  base.py              # PublishPlatform + PublishProvider 抽象 + Capabilities + PublishError
  types.py             # PublishTask / PublishResult / PublishStatus
  manager.py           # PublishManager：队列、任务、幂等、调度接入
  registry.py          # 平台与通道注册表（后端下发，前端不写死平台）
  settings.py          # 页面配置、即时生效（仿 music/settings.py）
  compose.py           # 【新增】ffmpeg 文字 → 视频合成器（③B 缺口）
server/api/services/publish/platforms/
  __init__.py
  youtube.py           # YoutubePlatform：可见性定义 + 专属字段 + providers()
  bilibili.py          # 【规划中】B站平台定义（本期只登记，不提供通道）
  xiaohongshu.py       # 【规划中】小红书平台定义
  douyin.py            # 【规划中】抖音平台定义
server/api/services/publish/channels/
  __init__.py
  youtube_studio.py    # 浏览器自动化通道
  youtube_api.py       # Data API v3 通道
server/api/routers/publish.py
server/api/schemas/publish.py
webui/src/lib/nav.ts                 # AppTab 新增 'publish'（15 → 16）
webui/src/components/layout/NavRail.tsx   # 「内容中心」组内新增「发布」条目
webui/src/components/publish/
  PublishPage.tsx      # 3 个页签：新建发布 / 定时发布 / 平台与通道
  PlatformPicker.tsx   # 平台选择（多选，数据驱动）
  PlatformConfig.tsx   # 平台专属字段 + 可见性（按平台渲染）
  ChannelCard.tsx      # 通道选择卡 + 能力标签
  ScheduleList.tsx     # 定时计划
  ConfirmDialog.tsx    # 发布确认
webui/src/components/tasks/PublishTaskRows.tsx  # 发布任务行，并入全局任务队列
webui/src/hooks/usePublish.ts
webui/src/i18n/locales/{zh-CN,en-US,ko-KR}/publish.json
tests/test_publish_manager.py
tests/test_publish_platform_registry.py
tests/test_publish_provider_studio.py
tests/test_publish_provider_api.py
tests/test_publish_compose.py
tests/test_publish_browser_headful.py   # 见 §5
```

> **注意**：发布页**没有**自己的「任务队列」页签。发布任务并入全局「任务队列」菜单，与采集 / 下载任务混排，按类型筛选。理由：队列本来就是全局的，采集、下载、发布共用一套排队、暂停、取消、重试机制，页面里再摆一套会造成两处真相。

---

## 四、任务模型与队列

### 4.1 任务状态

```
queued → preparing → uploading → verifying → succeeded
                  ↘ failed ↘ canceled
                          ↘ scheduled（定时未到点）
```

`scheduled` 与 `queued` 分开：定时任务在到点前不占用队列槽位。

### 4.2 任务表

落在 `.runtime/publish_tasks.json`，与 `link_download.json`、`subtitle_tasks.json` 同目录同口径（`paths.RUNTIME_DIR`）。

关键字段：

| 字段 | 用途 |
|---|---|
| `id` | 任务 ID |
| `platform` | 目标平台码，如 `youtube`（**第一维度**） |
| `channel` | 平台下的通道码，如 `studio` / `api_v3`（**第二维度**） |
| `source_kind` / `source_ref` | 内容来源（`material` / `download` / `tts`） |
| `file_path` | 实际要发的文件绝对路径 |
| `file_hash` | **幂等键**，见 §4.4 |
| `title` / `description` / `tags` | 通用元信息 |
| `platform_fields` | 平台专属字段（YouTube 的 `category_id` / `playlist_id` 等），**按平台定义存** |
| `requested_visibility` | 用户请求的可见性 |
| `actual_visibility` | **平台读回的真实可见性** |
| `platform_item_id` | 平台侧的作品 ID（YouTube 视频 ID / B站 aid / 小红书 note_id） |
| `platform_url` | 作品链接 |
| `scheduled_at` | 定时时间，NULL 表示立即 |
| `status` / `progress` / `error` | 状态与进度 |
| `retry_count` | 重试次数 |

> 字段名刻意做成**平台无关**（`platform_item_id` 而不是 `youtube_video_id`）：只有 provider 自己知道要把平台的 ID 映射成什么。

### 4.3 队列

- **单并发**。YouTube 对同一频道的并发上传会限流，且 Studio 自动化本质上一次只能开一个上传页。
- 手动发布与定时发布**共用同一队列**。定时任务到点后进入同一队列排队，不会另起通道。
- **发布任务并入全局任务队列**，不另建一套发布队列 UI。全局「任务队列」页按类型（采集 / 下载 / 发布）筛选，发布任务行展示「平台 · 通道」。暂停 / 取消 / 重试沿用 `link_download` 的做法。
- **一次发布到多个平台 = 拆成多条任务**。选了 N 个平台就生成 N 条发布任务，各自用自己的通道与可见性，共享同一个全局队列。这样某个平台失败不会影响其它平台，也便于按平台重试。

### 4.4 幂等

**发布前算文件哈希**（SHA-256 前若干字节即可），与任务表比对：

- 同 `file_hash` + 同 `platform` + 同 `channel` 且已 `succeeded` → 拒绝重复发布，提示「该文件已发布过（作品 ID: xxx）」
- 上次 `failed` → 允许重试，但复用同一任务记录，不新建

理由：Studio 通道**不能断点续传**，大文件失败只能整体重传。若没有哈希幂等，一次网络抖动就会重传一遍 2GB 视频，且可能已经在平台上留下一条重复作品。

### 4.5 定时

复用 `auto_tracking` 的调度器（`server/api/services/auto_tracking.py`），不另造定时机制。

- 检查间隔沿用现有 10 分钟
- 服务未运行时到点的计划**顺延**到下次启动，不丢
- 到点时若内容源文件不存在（云端素材未下载）→ **跳过并提示**，不在云端现拉
- 计划含多个平台时，为每个平台各生成一条任务；某个平台通道未接入 → 该平台这条**跳过并在计划列表里标注**，其余平台照常发布

原型「定时发布」页签已把这几条写在「调度说明」卡里。

---

## 五、YouTube 的两个通道的实现要点

> 本期只落地 YouTube 的两个通道（Studio 浏览器自动化 / 官方 Data API v3）。平台抽象（§3.1）已经就位，哔哩哔哩 / 小红书 / 抖音 / 视频号 作为「规划中」平台登记在注册表里，通道落地后自动出现在页面上，不需要改页面。

### 5.1 Studio 浏览器自动化（`channels/youtube_studio.py`）

复用仓库现成的 CDP + Playwright + 有头浏览器体系。

**⚠️ 必须遵守 AGENTS.md 第 4 条铁律**：有头 + 窗口在屏幕外，且**启动参数只写一份常量**。

抖音那边的教训（`douyin_resolver.py:156-166`）是：`headless=True` 时抖音直接下发验证码中间页，一条请求都不发。发布侧同理——YouTube Studio 对无头浏览器更敏感。

落地要求：

1. 发布侧**另立**一份常量，例如：

```python
# server/api/services/publish/channels/youtube_studio.py
_YOUTUBE_PUBLISH_HEADFUL_ARGS = (
    "--window-position=-32000,-32000",
    "--window-size=1280,900",
    "--disable-blink-features=AutomationControlled",
)
```

   **不与** `_DOUYIN_HEADFUL_ARGS` 合并，也**不复制字面量**——两者的窗口尺寸与用途都不同。

2. **不用** `BrowserLauncher.launch_browser(headless=False)`：它在有头分支会追加 `--start-maximized`，窗口会真的弹到屏幕上（`browser_launcher.py:150-153`）。发布侧要用 `launch_persistent_context(headless=False, args=[...])` 直接控。

3. 登录态：从 `platform_auth.get_cookies("yt", account_id)` 取，注入到 persistent context。与抖音的 `_ensure_login_cookies` 同一套路——**注入失败只记 warning，不许把发布带崩**。

4. 机械守卫测试（新增 `tests/test_publish_browser_headful.py`）：
   - `headless=True` 不出现在发布相关代码里
   - 启动参数只定义一处
   - 窗口位置参数存在（`-32000,-32000`）
   - 与抖音那份常量不是同一对象

**已知局限（必须如实告知用户）**：
- 大文件不能断点续传，失败整体重传
- YouTube Studio UI 改版可能需要跟进
- 可能撞验证码，需要人工过一次

### 5.2 官方 Data API v3（`channels/youtube_api.py`）

**不引入 `google-api-python-client`**。仓库已有 Reddit 手搓 OAuth 的先例（`reddit/client.py`），用 httpx 直连 `googleapis.com` 更符合既有风格，也少一个依赖（打包时 sidecar 导出更干净）。

流程：

1. **OAuth 2.0**：`scope=https://www.googleapis.com/auth/youtube.upload`，refresh_token 落 `.runtime/`（与 `platform_auth.json` 同级同敏感度）
2. **开 resumable 会话**：
   ```
   POST https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status
   → 从 Location 头拿会话 URL
   ```
3. **分块 PUT** 字节（5MB/块），断了能续
4. **读回** `status.privacyStatus` 与 `id`

**配额口径（已核对官方文档，注意版本差异）**：

- 当前官方文档：`videos.insert` 属独立的 **Video Uploads 配额桶**，**100 次/天，1 unit/次**
- 老资料里的「1600 units/天」**已过期**（2025-12 降成本、2026-06 拆独立桶）
- 另有 `thumbnails.set` 50 units、`playlistItems.insert` 50 units

**两个必须硬性处理的坑**：

1. **未审核项目强制私有**：2020-07-28 之后创建的 API 项目，上传的视频被强制 private，即便请求公开。→ **必须读回 `status.privacyStatus`**，请求 public 但读回 private 时，UI 给黄色警示「YouTube 已将视频强制设为私有（API 项目未通过审核）」，**不能静默显示成功**。

2. **>15 分钟视频**要求上传账号完成手机验证。→ 任务提交前检查时长，超 15 分钟且账号未验证时，提前报错并给出「去 YouTube Studio 完成手机验证」的指引。

**通道能力差异（`capabilities()` 返回）**：

| 能力 | Studio | API |
|---|:---:|:---:|
| 定时发布（publishAt） | ✗ | ✓ |
| 自定义封面 | ✗ | ✓ |
| 加入播放列表 | ✗ | ✓ |
| 断点续传 | ✗ | ✓ |
| 零配置 | ✓ | ✗（需 Cloud 项目 + OAuth） |

原型里 API 通道未授权时的处理：**通道卡置灰不可选**，点击提示「尚未就绪」，并给出「去授权」按钮直达 OAuth 配置 —— 而不是让用户选完通道才在确认弹窗里被拦。前端的判断依据来自后端下发的通道 `ready` 状态（`capabilities()` 的一部分）。

---

## 六、③B 的合成环节（`compose.py`）

**这是本期唯一的全新 ffmpeg 能力**，其余全是接线。

### 6.1 链路

```
文字稿（text_extract 产物 / 手动粘贴）
  → tts_manager.generate(text, voice_id) → WAV
  → compose.py 合成 → MP4（1920×1080 或 1080×1920）
  → 进入发布队列
```

### 6.2 ffmpeg 合成

| 画面模式 | 滤镜 |
|---|---|
| 静态图轮播 | `-loop 1 -framerate 30 -i img.png` + `zoompan` 缓推 |
| 纯色底 + 字幕 | `color=` 底 + `subtitles=` 烧录 |
| 复用源视频画面 | `-i source.mp4` + 替换音轨 `-map 0:v -map 1:a` |

字幕烧录需要 `libass`（`subtitles=` 滤镜）。**这是个坑**：`server/bin` 里自带的 macOS ffmpeg 与 Windows 构建脚本带进的 `.exe` 是否带 `libass` 需要实测。若不带，字幕只能走「不烧录，上传 SRT 字幕轨」——这条路 API 通道支持（`captions.insert`），Studio 通道不支持。

→ **实施第一步就要先跑 `ffmpeg -filters | grep subtitles` 确认**，别等到合成时才发现。

### 6.3 复用与任务联动

- TTS 产出的 WAV 已有 `tts_manager` 任务记录，合成器引用它，不重复合成
- 合成产出 `<stem>.mp4` 与源文件同目录（沿用 `audio_extract` / `tts` 的同目录命名口径）
- 合成任务与发布任务**分离**：合成失败不产生发布任务；合成成功后发布任务才入队

---

## 七、前端

### 7.1 页面结构

**「发布」页 —— 3 个页签**

| 页签 | 内容 |
|---|---|
| **新建发布** | 步骤条（1 选平台 → 2 选内容 → 3 填信息 → 4 通道与平台设置）。① 平台卡（多选，数据驱动，未接入平台置灰标「规划中」）② 内容源分段控件（本地成品 / 文字稿→语音合成）+ 文件多选 ③ 通用信息（标题 / 简介 / 标签 / 封面）④ 每个平台一张卡：平台专属字段 + 通道选择卡（带能力标签）+ 可见性。右侧实时摘要（平台 / 内容 / 通道 / 可见性 / 预计耗时）+「发布」「定时…」 |
| **定时发布** | 计划列表（标题 / 平台 / 通道 / 发布时间 / 重复 / 状态）+「+ 新建计划」+ 调度说明卡（复用哪个调度器、检查间隔、顺延策略、去重策略）+ 多平台排期说明 |
| **平台与通道** | 已接入的平台（平台 → 通道 → 账号三层：通道码 / 账号 / 浏览器 / 窗口位置 / 并发 / 今日配额）+ 规划中的平台 + `PublishPlatform` / `PublishProvider` 抽象代码卡 |

**「任务队列」页（全局，非发布页内）**

发布任务**不在发布页里**，而是并入侧栏「采集」组下已有的「任务队列」菜单：

- 页头：标题「任务队列」+ 副标「采集、下载与发布任务统一在这里跟踪」
- 分类筛选：全部 / 采集 / 下载 / 发布
- 表格列：任务 / 类型 / 平台·通道 / 状态 / 进度 / 目标 / 操作
- 发布行与采集、下载行混排，共用暂停队列、取消、重试

> **为什么发布页不再有自己的任务队列页签**：队列是全局资源，采集、下载、发布共用一套排队与暂停机制。发布页再摆一套会造成两处真相，用户会问「我看到的进度和任务队列里对不上」。

发布页页头：标题「发布」+ 副标「把本地成品发布到各平台频道，支持手动发布与定时排期」+ 右侧「刷新」「打开成品文件夹」。

### 7.2 与真实 webui 的对齐（硬约束）

原型不是另画一套，是照 `webui` 现有实现 1:1 复刻的。实现时按下表对齐，**不允许另起视觉语言**：

| 维度 | 真实实现 | 出处 |
|---|---|---|
| 品牌 | MediaCrawler Workbench，副标「全网内容采集与本地素材库」 | `webui/src/i18n/locales/zh-CN/common.json` |
| 顶栏 | `BrandBar` 高 58px，墨色方块 logo + SVG，标题 21px bold，副标 11.5px，右侧状态点 / 配额 chip / ThemeToggle(104px) / LanguageSwitch(82px) / 圆形头像 | `webui/src/components/layout/BrandBar.tsx` |
| 侧栏 | `NavRail` 宽 216px，分组标题 12px，条目 13px，激活态 `bg-ink/[0.07] font-semibold` + 左侧 2px `bg-ink` 竖条，lucide 图标 14px（h-3.5 w-3.5），右对齐等宽角标 | `webui/src/components/layout/NavRail.tsx` |
| 配色 | 暖灰底 `--app-bg: 245 245 242`、`--app-surface: 255 255 255`、`--app-ink: 28 28 26`、`--app-info: 58 95 138`、`--app-good: 55 118 78`、`--app-warn: 146 102 30`、`--app-bad: 167 66 58`；暗色 `.dark` 变体另有一套值 | `webui/src/index.css:9-28`、`:56-75` |
| 卡片 | 既有类 `.panel` / `.panel-header` / `.field-label` / `.field-hint` / `.num`，直接用 | `webui/src/index.css:140-157` |
| 按钮 | `components/ui/button.tsx` 的 cva 变体：`default`（墨底白字）/ `outline` / `secondary` / `ghost` / `destructive`，尺寸 h-9 / h-8 / h-10 | `webui/src/components/ui/button.tsx` |
| 图标 | lucide-react（`Images` `Film` `Search` `Upload` `ListChecks` …），线宽 2、圆头圆角 | `webui/src/components/layout/NavRail.tsx` |

`webui/src/components/ui/` 下已有 `card` / `badge` / `dialog` / `tabs` / `select` / `switch` / `input` / `pagination` / `scroll-area` / `label`，直接用，不新造轮子。

### 7.3 平台数据由后端下发（重要）

平台与通道清单**不写死在前端**：

- `GET /api/publish/platforms` 返回平台注册表：平台码 / 名称 / 图标 / 状态（可发布 / 规划中）/ 可见性定义 / 专属字段定义 / 通道列表（通道码 / 名称 / 能力标签 / 就绪状态 / 账号信息 / 配额）
- 前端按返回结果渲染平台卡、字段表单、通道卡、可见性下拉。接入新平台后**刷新页面就出现**，不改前端
- 平台名不写 i18n 硬编码也可以（平台是专有名词），但 UI 上的固定文案（「可发布」「规划中」「去授权」「通道码」等）走 i18n

### 7.4 导航接入

- `webui/src/lib/nav.ts`：`AppTab` 联合类型新增 `'publish'`，并加入 `APP_TABS`（现 15 个，改为 16 个）。
- `NavRail.tsx`：**不新增一级分组**。原「内容」组改名 **「内容中心」**，「发布」作为该组内的条目，排在「收藏」之后。
  - 组内顺序：采集结果 → 收藏 → **发布**（激活态）
  - 图标 lucide `Upload`，角标显示队列中的发布任务数
- 侧栏「任务队列」条目保持原位（采集组下），角标随发布任务数增加而变化
- i18n（三语都要改）：
  - `nav.groupContent` **改已有 key 的值**（不新增 key）：`内容` → `内容中心`（zh-CN）／`콘텐츠` → `콘텐츠 센터`（ko-KR）／`Content` → `Content Center`（en-US）
    - 影响面：`nav.groupContent` 只被 `NavRail` 的分组标题使用，改值即全局生效，符合预期
  - 新增 `nav.publish`：`发布` / `발행` / `Publish`
- 路由 hash：`#/publish`（`tabHash` / `readTabFromHash` 自动处理）。

### 7.5 i18n

三语各一份 `publish.json`，字段按页签分域：`publish.tab.*` / `publish.platform.*` / `publish.source.*` / `publish.channel.*` / `publish.schedule.*` / `publish.confirm.*`。参照 `music.json` / `library.json` 的分域组织。

### 7.6 与其他页面的联动

- **素材库**：卡片操作区加「发布」，带出该素材到发布页（默认平台 = 素材来源平台，如抖音素材可默认给「抖音」）
- **任务队列**：发布任务并入现有任务记录体系（`crawler_runs.json` 那套），或独立分类后由前端合并渲染
- **通知**：发布完成/失败发 `publish.completed` / `publish.failed`

---

## 八、风险与边界（实施时必须如实呈现给用户）

### 8.1 reused content 政策

从其他平台采集来的内容做「搬运发布」，技术上能通，但会被 YouTube 判为 reused content：
- 限制变现
- 要求版权申诉
- 严重时频道功能受限

**自有内容发布无此问题。** → 默认可见性设为 **private** 并明确提示，让用户自己在 YouTube Studio 改公开；选 public 时额外给一次警示。原型已实现这两处交互。

### 8.2 账号与授权

- Studio 通道：登录态来自 `platform_auth` 的 yt 账号，失效时提示「去平台配置重新登录」
- API 通道：需要用户自建 Google Cloud 项目、启用 YouTube Data API v3、创建 OAuth 客户端、同意授权。**这是消费级桌面产品的重门槛**，所以 Studio 通道是推荐路径，API 通道是给愿意配置的高级用户

### 8.3 合规

发布能力要遵守各平台服务条款与 YouTube API 服务条款。代码里不做规避检测的功能，浏览器自动化仅用于用户自己频道的自有内容上传。

---

## 九、实施顺序建议

| 阶段 | 内容 | 可验收标志 |
|---|---|---|
| **P0** | 平台与通道两层抽象：`base.py`（`PublishPlatform` + `PublishProvider`）+ `types.py` + `registry.py` 注册表 | `GET /api/publish/platforms` 能返回 YouTube 平台 + 两个通道 + 规划中平台清单；前端按返回渲染 |
| **P1** | `settings.py` + `manager.py` 骨架 + 任务表（含 `platform` / `channel` / `platform_fields` 字段） | 任务能入队、落盘、重启后恢复 |
| **P2** | YouTube 的 Studio 浏览器自动化通道（只发 private，不定时） | 真实上传一个 10 秒测试视频成功，**全局任务队列**里读到真实作品 ID 与可见性 |
| **P3** | 前端接上（发布页 3 页签 + 全局任务队列里的发布行 + `nav.ts` 新 tab + NavRail「内容中心」组） | 原型逐项一致，真实数据驱动；发布任务在全局队列里按类型筛选得到 |
| **P4** | 定时发布（接 `auto_tracking` 调度器） | 排一个 2 分钟后的计划，到点自动发；多平台计划按平台拆分任务 |
| **P5** | YouTube 的官方 Data API v3 通道 | OAuth 走通，私密上传成功，读回 `privacyStatus` 强制私有的警示生效 |
| **P6** | `compose.py` 合成器（③B） | 文字稿 → TTS → MP4 → 发布全链路跑通 |
| **P7** | 第二个平台（哔哩哔哩优先） | **只加 `bilibili.py` 平台定义 + 一个浏览器自动化通道**，前端零改动即可出现新平台 |

**先做 P0** 的理由：平台维度是这版设计的核心。平台抽象先立住，后面每个平台都是「填模板」，而不是「改架构」。

**先做 P2** 的理由：尽早验证「浏览器自动化能不能真的把视频传上去」这个最大不确定性。万一 Studio UI 拦截或需要额外验证，P1/P3 的架构要调整；越晚验证返工越大。

P6 放最后：③B 是增量能力，不阻塞主链路（③A 本身已完整可用）。

### 9.1 原型实测结论（已通过浏览器验证）

原型不是画完就完，已在浏览器里逐项点过：

| 项 | 实测结果 |
|---|---|
| 导航结构 | 与 `NavRail` 一致：素材库 1885 / 发现 / 自媒体采集 13 平台 / 视频站采集 8 站 / 网页采集 0 / 音乐采集 5 平台 / **任务队列 503** / 采集结果 1881 / 收藏 21 / 平台配置 7；「内容」组已改名「内容中心」，组内「收藏」之后是激活态「发布」及角标 5 |
| 发布页签 | **3 个**：新建发布 / 定时发布 3 / 平台与通道。**没有**自己的任务队列页签 |
| 全局任务队列 | 点侧栏「任务队列」切到独立视图，标题「任务队列」+ 副标「采集、下载与发布任务统一在这里跟踪」；分类筛选 全部 503 / 采集 218 / 下载 282 / **发布 5**，点「发布」筛出 5 条发布任务，与角标数字一致 |
| 表格列 | 任务 / 类型 / 平台·通道 / 状态 / 进度 / 目标 / 操作；发布行与采集、下载行混排（如「抖音 · @某某科技 的作品合集 / 采集 / 抖音 · 浏览器 / 运行中 45%」） |
| 平台选择 | 平台卡数据驱动：YouTube（可发布 · 已接入 2 个通道）可选，哔哩哔哩 / 小红书 / 抖音 / 微信视频号置灰标「规划中」；点 YouTube 取消勾选时提示「至少保留一个平台」 |
| 平台专属字段 | 选中 YouTube 后自动出现 分类 / 播放列表 / 观众群体 / 允许嵌入 四个**平台专属**字段 |
| 通道卡 | Studio（推荐）带能力标签：定时发布/断点续传/自定义封面/播放列表 **划掉**、零配置 高亮；API v3 反之 |
| 未就绪通道 | API v3 未授权时置灰，点击提示「尚未就绪」，并给「去授权」按钮；B站计划标「部分平台待接入」 |
| 内容源切换 | 「本地成品 ⇄ 文字稿 → 语音合成」分段控件切换正常，两个面板互斥显隐 |
| 可见性 | 选 public 时提示条切换为黄色「公开需谨慎：搬运内容可能被 YouTube 判为 reused content…」，private / unlisted 为蓝色说明 |
| 确认弹窗 | 目标平台 / 内容（2 个视频 · 310 MB，**由选中文件动态算出**）/ 发布通道 / 可见性 / 标题 五行齐全 + 读回提示；「确认发布」按钮可点 |
| 定时发布页签 | 3 条计划（含一条 YouTube + 哔哩哔哩 的多平台计划，标「部分平台待接入」）+ 调度说明卡（auto_tracking scheduler / 10 分钟 / 服务重启后补发 / 文件哈希+发布记录去重）+ 多平台排期说明 |
| 平台与通道页签 | YouTube → Studio（已就绪 / studio / @yourchannel / 本机 Chrome（CDP）/ 屏幕外 -32000,-32000 / 并发 1）+ API v3（未授权 / api_v3 / youtube.upload / 今日配额 — / 100 次）+ 规划中平台区 + `PublishPlatform` / `PublishProvider` 抽象代码卡 |
| 主题切换 | 点主题 chip 后 `<html>` 获得 `dark` 类，主题标签由「浅色」变「深色」，暗色 token 生效 |
| 页签互斥 | 切到任一页签，其余两个 `display: none`，无同时可见 |
| 窄屏鲁棒性 | 表格在窄视口下改为横向滚动（不再把中文挤成竖排），步骤条与顶栏不再折行 |

**实现时的一个坑（原型阶段实测发现）**：通过 `innerHTML` 注入的动态元素，内联 `onclick` 属性在这个浏览器的自动化点击下不会触发；改用 `data-*` 属性 + 事件委托后正常。原型已按事件委托实现，React 实现本身也走合成事件，不受影响。

---

## 十、待确认事项

1. **字幕烧录**：`server/bin` 的 ffmpeg 是否带 `libass`？实施前需实测决定字幕方案。
2. **默认可见性**：本方案默认 private。若产品上倾向「默认公开」，需同时处理 8.1 的 reused content 提示。
3. **API 通道的 Cloud 项目**：是让用户自建（零代码门槛、需授权），还是由运营侧统一建项目再分发？后者涉及凭据下发与多用户配额归属。
4. **与「素材库」的联动范围**：本次只做「素材库卡片 → 发布页」，还是也要做「发布完成后回写素材库状态」？
5. **平台推进顺序**：哔哩哔哩 / 小红书 / 抖音 / 视频号，先做哪个？（P7 阶段需要定）
6. **多平台同时发是否要默认开启**：当前设计支持一次多选，但默认只勾一个已接入平台。若目标用户群以矩阵号运营为主，可能需要改成「记住上次选择」。
