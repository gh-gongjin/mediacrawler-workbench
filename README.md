# MediaCrawler Workbench

> 多平台内容采集与本地素材管理工作台 · 社区版（Community Edition）

把「配置 → 采集 → 任务进度 → 素材浏览 → 媒体下载 → 本地清理」收在同一个界面里：数据、登录态和媒体文件全部留在本机。

本项目基于作者自用的 MediaCrawler v2.0.0 工作台整理而来，**已移除全部商业化模块**：没有账号体系、订阅/会员、内购、席位、配额、运营后台与云端控制面。所有功能本地可用、无使用限制。

> **免责声明**
>
> 本项目以 [非商业学习使用许可证 1.1](LICENSE) 发布，仅作为技术研究与学习工具，用于探索公开信息的采集与本地管理。**禁止任何商业用途**；请遵守目标平台的服务条款与所在地法律法规，不要用于任何违法用途，不要进行大规模采集或侵犯他人合法权益。使用者自行承担因使用本项目产生的全部责任，详见文末[完整免责声明](#免责声明)。

## 能力概览

| 组成 | 目录 | 定位 |
|------|------|------|
| 服务端 | `server/` | FastAPI 本地服务 + 各平台采集器 + 媒体下载器 + 数据落盘 |
| Web 工作台 | `webui/` | React + Vite 前端，素材库 + 内容来源 / 我的内容 / 系统三组页面 |
| Windows 桌面端 | `windows_desktop/` | Electron 宿主 + 内置 Python 引擎与前端产物，可打 NSIS 安装包与便携版 |
| 浏览器扩展 | `browser_extension/` | 把当前网页里的视频/音频投递到本机下载器 |

除自媒体采集外，还内置多条独立链路：**国内视频站**（8 站按作品名搜索、播放页链接解析与选集下载）、**RSS/Atom 订阅源**、**任意网页**（图 / 视频解析下载）、**网盘分享**（夸克 / UC）、**音乐平台**（5 平台聚合搜索与下载）、**电子书**（书架管理、OPDS/开放书库下载、阅读与 AI 伴读）以及**直播**（多平台实时观看、弹幕与录制）。

工作流与创作侧同样内置：**AI 简报**（多源聚合、流水线定时调度、语音播客、长图海报、V2 分层短视频渲染与云端数字人 API 接入）、**AI 指挥官**（`Ctrl+J` 自然语言检索与指令调度）、**自动工坊**（采集/下载/录制完成或新素材入库后按规则自动打标、归类、提字幕、摘要、抽音频、归档知识库）、**TTS 音色库**（文本捏音色、视频译制配音、多引擎与 OpenAI 兼容接口）、**OBS 联动**（弹幕/字幕/歌词叠加层与录制推流控制），以及可选的 **私密内容** 模块（隐私 PIN 锁定、插件源检索、漫画/小说阅读与 AI 汉化、手机访问）。后端同时集成 **MCP 服务**（`/mcp`）、**本地语义检索**（`sqlite-vec` + `fastembed`）与 **核心引擎控制台**（Patchright / `curl_cffi` / `N_m3u8DL-RE` / RapidOCR / Kokoro-ONNX / 人声分离 / 字幕精修），并完成 4 阶段核心性能优化（延迟调度、`event_bus`、SQLite WAL `task_store` 与前端分包瘦身）。Web 端提供 PWA manifest / 应用图标与移动端响应式导航，`Ctrl+K` 可唤起全局搜索，`Ctrl+J` 可直达 AI 指挥官。

## 支持的平台

### 国内自媒体（8）

| 平台 | 代码 | 关键词搜索 | 指定作品 | 创作者主页 | 一级评论 | 二级评论 | 媒体下载 | 登录方式 | IP 代理池 |
|------|------|:---:|:---:|:---:|:---:|:---:|:---:|------|:---:|
| 小红书 | `xhs` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 扫码 / Cookie | ✅ |
| 抖音 | `dy` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 扫码 / Cookie | ✅ |
| 快手 | `ks` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 扫码 / Cookie | ✅ |
| B 站 | `bili` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 扫码 / Cookie | ✅ |
| 微博 | `wb` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 扫码 / Cookie | ✅ |
| 贴吧 | `tieba` | ✅ | ✅ | ✅ | ✅ | ✅ | — | 扫码 / Cookie | ✅ |
| 知乎 | `zhihu` | ✅ | ✅ | ✅* | ✅ | ✅ | — | 扫码 / Cookie | ✅ |
| 头条 | `tt` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 仅 Cookie | — |

### 国外自媒体（9）

| 平台 | 代码 | 关键词搜索 | 指定作品 | 创作者主页 | 一级评论 | 二级评论 | 媒体下载 | 登录方式 |
|------|------|:---:|:---:|:---:|:---:|:---:|:---:|------|
| YouTube | `yt` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 无需登录（yt-dlp） |
| Reddit | `rdt` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | Refresh Token |
| Bluesky | `bsy` | — | ✅ | ✅ | ✅ | ✅ | ✅ | 公开接口 |
| Dev.to | `dvt` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 公开接口 |
| Mastodon | `mst` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 公开接口 |
| Instagram | `ig` | — | ✅ | ✅ | ✅ | ✅ | ✅ | Cookie（`sessionid`） |
| X（Twitter） | `x` | ✅ | ✅ | ✅ | ✅ | — | ✅ | Cookie（必须登录） |
| TikTok | `tk` | ✅ | ✅ | ✅ | ✅ | — | ✅ | Cookie / `ms_token` |
| Facebook | `fb` | ✅ | ✅ | ✅ | ✅ | — | ✅ | 仅 Cookie（需 `c_user` + `xs`） |

### 其它来源

| 来源 | 代码 | 能力 |
|------|------|------|
| RSS / Atom 订阅源 | `feed` | 按订阅源抓最新条目，无关键词检索与评论区 |
| 国内视频站 | — | 腾讯视频、优酷、爱奇艺、芒果TV、咪咕视频、搜狐视频、B站、红果短剧，按作品名搜索、链接解析 + 选集下载 |
| 任意网页链接 | — | `yt-dlp → gallery-dl → 优酷 ups → 浏览器嗅探` 四级解析链 |
| 云盘分享链接 | — | 夸克 / UC 分享页解析与订阅追踪，交给本机下载器 |
| 音乐平台 | — | QQ 音乐、汽水音乐、网易云音乐、酷狗、酷我，5 平台聚合搜索、榜单/歌单解析、换源与下载 |
| 电子书 | — | 本地书架（EPUB/PDF/TXT/MD）、OPDS / 开放书库检索与直链下载、阅读器、AI 伴读与双语对照导出 |
| 直播平台 | — | B站、斗鱼、虎牙、抖音、快手、Twitch、Kick、YouTube Live 等 20 个已接入取流平台 + 自定义 & IPTV（M3U），支持 HLS 中继观看、录制入库、弹幕与定时巡检 |

**说明**

- `*` 知乎创作者模式需在 `server/config/zhihu_config.py` 的 `ZHIHU_CREATOR_URL_LIST` 填写主页链接。
- 贴吧没有媒体字段、知乎只做内容采集，两者不提供媒体下载；RSS 条目没有评论区。
- 不启动浏览器的平台（`yt`/`rdt`/`bsy`/`dvt`/`mst`/`ig`/`x`/`tk`/`feed`）不走 IP 代理池，代理在各自 `server/config/*_config.py` 里单独配置。
- 视频站的登录发生在下载用的浏览器里：平台配置页提供「打开浏览器登录」，会话留在本机浏览器配置目录。

## Web 工作台

左侧导航是「素材库」+ 三组页面（内容来源 / 我的内容 / 系统），共 27 个入口（其中「私密内容」默认显示，可在「获取设置」中隐藏菜单）：

| 分组 | 页面 | 主要能力 |
|------|------|---------|
| — | **素材库** | 把自媒体笔记、视频站成品、网页成品、音乐与直播录屏统一收纳，按来源 / 平台 / 类型 / 批次分类，支持按最新发布时间排序与批量删除，直接打开所在文件夹；支持重复素材清理、本地目录媒体纳管、本地语义检索、MCP 接入、视频本地化配音，以及生成二创口播脚本并选音色合成 |
| 内容来源 | **发现** | 按平台拉取热榜与推荐流（含封面持久化缓存与失效兜底），挑中条目直接转入采集 |
| 内容来源 | **AI 简报** | 多源聚合（收藏创作者 / 知识库 / 采集结果 / RSS 等）、流水线编排与定时调度；自动生成结构化简报、语音播客、长图海报、社媒文案与 V2 分层 9:16 短视频（B-roll / 律动 BGM / 拟真配音），支持云端数字人 API 接入 |
| 内容来源 | **社交内容** | 国内 / 海外 / RSS 页签；选平台、登录方式与模式（搜索 / 详情 / 创作者）；设置内容与评论上限、下载媒体与浏览器窗口；开始前显示预计抓取量，运行中显示实时计数 |
| 内容来源 | **视频内容** | 按作品名搜索或粘贴播放页链接解析 8 个视频站，点开作品列出选集，逐集勾选、单集或整批下载 |
| 内容来源 | **网页内容** | 粘贴链接解析页面中的视频与图片，逐条下载；标注解析来源 |
| 内容来源 | **网盘内容** | 夸克 / UC 分享链接解析后交给本机下载器，支持批量转存、下载与订阅追踪 |
| 内容来源 | **音乐内容** | QQ 音乐、汽水音乐、网易云音乐、酷狗、酷我 5 平台聚合搜索、榜单/歌单解析、跨源切换与无损/高品质下载 |
| 内容来源 | **电子书内容** | 本地书架管理（EPUB/PDF/TXT/MD）、OPDS 与开放书库搜索下载、内置阅读器（进度/书签）、AI 摘要问答及双语对照导出 |
| 内容来源 | **私密内容**（18+） | 隐私 PIN 锁定与菜单隐藏；本地私密收藏 / 历史 / 离线缓存 / 任务与 JS 插件源管理（沙箱运行、批量检测、远程清单导入、代理配置）、以图反搜、漫画/小说阅读（CBZ/PDF 导出、AI 漫画气泡汉化），以及局域网 / 公网隧道手机访问；支持无痕模式、封面模糊、HLS 流式预取与 CDN 代理回退 |
| 内容来源 | **直播** | 关注主播房间、热门发现与分类筛选、自定义 IPTV 源，支持 HLS 实时观看（默认只看不录）、录制入库、实时弹幕与开播巡检 |
| 内容来源 | **自动工坊** | 按触发时机（社交采集完成 / 视频网页下载完成 / 直播录制完成 / 手动或扫描新入库）与素材类型、平台、标题关键词过滤编排规则；自动执行智能打标、加入合集、提取中文字幕、生成 AI 摘要、提取 MP3、归档至知识库选题池等动作链，并保留执行记录 |
| 内容来源 | **任务** | 采集与下载的运行记录、队列状态、暂停与失败重试集中管理 |
| 我的内容 | **内容结果** | 自媒体 / 视频站 / 网页三枚页签聚合浏览，详情内看评论、播放与下载 |
| 我的内容 | **收藏** | 管理收藏的创作者与已采集内容；可解析昵称、拉取作品后填入采集页，支持创作者换绑衔接新号保留历史作品（`/api/creators/favorites/rebind`）与自动标记已注销账号；支持标签屏蔽规则（标题/标签/正则，可导入词库）与加密备份归档（`.mwbak` 导出、导入合并恢复） |
| 我的内容 | **知识库** | 把素材摘录成卡片与笔记，按主题归档、检索 |
| 我的内容 | **表现诊断** | 拉取 YouTube 作品的播放、点击率与留存曲线，对比不同视频的留存节点 |
| 我的内容 | **音色库** | 本地 TTS 音色管理、试听与克隆（含内置音色），支持文本捏音色（自然语言描述生成定制音色）、视频译制配音（字幕提取→翻译→配音→保留背景音混音→入库），并提供多引擎 / OpenAI 兼容 `/v1/audio/speech` 接口，供视频生成选用 |
| 我的内容 | **视频生成** | 图文 / 音频合成视频，套用模板、字幕与配乐后导出 |
| 我的内容 | **高光燃剪** | 从长素材中自动挑高光片段，批量切片与成片 |
| 我的内容 | **图片制作** | 封面与图文卡片的版式编辑、智能抠图/修补、尺寸适配与导出 |
| 我的内容 | **发布** | YouTube、B 站等通道的草稿、上传与回读状态 |
| 系统 | **获取设置** | 下载通道并发槽位、队列容量、同站并发上限、失败重试与历史保留条数；附带**核心引擎控制台**（Patchright / `curl_cffi` / `N_m3u8DL-RE` / RapidOCR / Kokoro-ONNX / 人声分离 / 字幕精修）与系统运维（配置打包备份与恢复、数据目录占用统计、临时缓存清理与运行组件检测） |
| 系统 | **模型设置** | 字幕转写 / 总结 / 图像理解所用的本地模型与接口配置 |
| 系统 | **平台配置** | 各平台登录态集中管理，支持多账号、扫码登录、粘贴 Cookie 与状态校验 |
| 系统 | **直播设置** | 直播录制并发上限、默认清晰度、存储目录、转封装/分段与巡检间隔配置；支持直播配置导出 / WebDAV 备份恢复，以及 OBS Studio 联动（WebSocket 连接、录制 / 推流 / 回放高光控制，弹幕 / 直播字幕 / 音乐歌词透明叠加层） |
| 系统 | **发布设置** | YouTube、B 站等通道的 OAuth 授权与上传参数（使用你自己的凭据与账号） |

> 运行日志没有独立侧栏入口，在「任务」页的运行详情里查看；顶部搜索框或 `Ctrl+K` 可打开全局命令面板快速跳转页面与定位素材，点击「AI 指挥官」或按 `Ctrl+J` 可切换至自然语言指令模式。Web 端已提供 PWA manifest 与应用图标，并支持移动端抽屉式导航；手机访问私密内容时可一键开启局域网或公网 HTTPS 隧道。

### 界面预览

以下截图取自本仓库构建产物，使用空的本地数据目录，仅展示界面结构，不含任何真实账号或采集数据。

![素材库](docs/images/screenshots/01-library.png)

![社交内容采集](docs/images/screenshots/02-crawl.png)

![任务中心](docs/images/screenshots/03-tasks.png)

![视频生成](docs/images/screenshots/04-compose.png)

![获取设置](docs/images/screenshots/05-settings.png)

![电子书内容](docs/images/screenshots/06-ebooks.png)

![直播](docs/images/screenshots/07-live.png)

![自动工坊](docs/images/screenshots/08-workflows.png)

![私密内容](docs/images/screenshots/09-private-content.png)

![音色库](docs/images/screenshots/10-voices.png)

![OBS 联动](docs/images/screenshots/11-obs.png)

![AI 简报](docs/images/screenshots/12-briefing.png)

![AI 指挥官](docs/images/screenshots/13-ai-commander.png)

![核心引擎控制台](docs/images/screenshots/14-engine-console.png)

更多截图见 [`docs/images/screenshots`](docs/images/screenshots)。


## 快速开始

### 前置依赖

- **Python ≥ 3.11**，推荐用 [uv](https://docs.astral.sh/uv/getting-started/installation) 管理
- **Node.js ≥ 18**（前端构建；抖音、知乎采集的签名也依赖它）
- **Chrome 或 Edge**：默认 CDP 模式复用本机浏览器，无需另装驱动
- **FFmpeg**：仓库不附带二进制。把对应平台的 `ffmpeg` / `ffprobe` 放到 `server/bin/`（Windows 需 `.exe`），或安装到系统 PATH；B 站等高画质合流会用到它

### 安装与启动

```bash
git clone https://github.com/gh-gongjin/mediacrawler-workbench.git
cd mediacrawler-workbench
uv sync
cp .env.example .env     # 按需填写数据库 / 代理账号，纯本地采集可不填

# 终端 1：API 服务，默认 8080
uv run server/run.py --reload

# 终端 2：前端开发服务器，默认 5173，/api 代理到 8080
cd webui && npm install && npm run dev
```

访问 `http://localhost:5173/`。首次打开会做一次环境检测（`/api/env/check`），失败可点「跳过检测」。

### 构建生产资源

```bash
cd webui && npm run build     # 产物输出到 server/api/webui/
uv run server/run.py          # 只启 API，访问 http://localhost:8080
```

### Windows 桌面端

不想自己打包的话，直接到 [Releases](https://github.com/gh-gongjin/mediacrawler-workbench/releases) 下载 `MediaCrawler.Workbench-Setup-*.exe`（NSIS 安装包，约 450MB）或便携版 `MediaCrawler.Workbench-*-portable.zip`（约 560MB，解压即用）。安装包未做代码签名，首次运行 Windows 可能弹 SmartScreen 提示。

```powershell
cd windows_desktop
npm run install:deps          # 第一次
npm run webui:build           # 构建 webui → server/api/webui
npm start                     # 开发运行
npm run sidecar:build         # 组装便携引擎
npm run dist                  # 产出 NSIS 安装包 + 便携 zip 到 release/
```

详见 [`windows_desktop/README.md`](windows_desktop/README.md)。

### 浏览器扩展

在 Chrome / Edge 打开「扩展程序 → 开发者模式 → 加载已解压的扩展程序」，选择 `browser_extension/` 目录。使用时先确保本机服务已在运行，支持媒体流嗅探投递与「解析当前网页」（如 YouTube / B站等页面）直接下载。

### 可配置项

| 变量 | 作用 |
|------|------|
| `MW_HOST` / `MW_PORT` | API 监听地址与端口（默认 `0.0.0.0:8080`） |
| `MW_DATA_HOME` | 数据根目录（默认仓库根） |
| `WEBUI_PORT` / `API_PROXY_TARGET` | 前端端口与代理目标 |
| `MW_MODELS_DIR` | 本地模型目录 |

完整配置见 `.env.example` 与 `server/config/`。

## 目录结构

```text
├── server/                 # FastAPI 服务、采集器、下载器、数据落盘
├── webui/                  # React + Vite 工作台
├── windows_desktop/        # Electron 桌面端
├── browser_extension/      # 浏览器扩展
├── docs/                   # 使用与技术文档
├── tests/                  # pytest 用例
├── tools/                  # 版本号同步、版权头检查
├── data/                   # 运行时：采集数据与媒体（自动生成，不入库）
├── browser_data/           # 运行时：浏览器 profile（自动生成，不入库）
└── .runtime/               # 运行时：任务历史、平台凭据、日志（自动生成，不入库）
```

更细的模块清单见 [`docs/项目代码结构.md`](docs/项目代码结构.md) 与 [`docs/项目架构文档.md`](docs/项目架构文档.md)。

## 数据与登录态

- 数据默认落在仓库根 `data/`（`MW_DATA_HOME` 可改），媒体文件与数据库都在本机。
- 平台凭据只落在 `.runtime/platform_auth.json`，接口不回传 Cookie 原文，列表只给掩码、长度与保存时间。
- 采集时的凭据优先级：**采集页手填 Cookie > 平台配置里保存的 Cookie > 扫码登录**。

## 测试与校验

```bash
uv run pytest tests -q                              # 服务端用例
node tools/version_sync.test.mjs                    # 版本号工具用例
node tools/version_sync.mjs --check                 # 版本一致性
cd webui && npm run build                           # 前端类型检查 + 构建
cd windows_desktop && npm test                      # 桌面壳用例
```

全量 `pytest` 里有一批依赖真实浏览器、FFmpeg 与本地语音引擎的集成用例，首次运行前请按上文准备环境；CI 只跑与环境无关的单元子集，跳过清单见 `.github/workflows/ci.yml`。

## 与上游 MediaCrawler 的关系

本项目的采集框架与部分平台实现参考了开源项目 [NanmiCoder/MediaCrawler](https://github.com/NanmiCoder/MediaCrawler)。上游采用「非商业学习许可」，本项目定位同样是学习与研究用途；若你计划商用，请自行确认上游许可与各平台条款。详见 [`NOTICE.md`](NOTICE.md)。

## 贡献

欢迎提交 Issue 与 PR，请先阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)。安全相关问题请按 [`SECURITY.md`](SECURITY.md) 私下报告。

## 免责声明

<a id="disclaimer"></a>

1. 本项目仅供**技术研究与学习**，不得用于任何违反法律法规或侵犯他人权益的用途。
2. 请遵守目标平台的用户协议、robots 协议与版权规定；采集内容的版权归原作者所有。
3. 请控制采集频率与规模，不要对平台造成压力，不要绕过平台的安全与付费机制。
4. 因使用本项目产生的一切后果由使用者自行承担，作者与贡献者不承担任何责任。
5. 本项目不提供任何账号、订阅、支付或云端服务，也不收集使用者数据。

## License

[非商业学习使用许可证 1.1](LICENSE) © 2024 relakkes@gmail.com / © 2026 龚进
