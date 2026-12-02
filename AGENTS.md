# MediaCrawler Workbench — 工程约定

本文件给参与开发的 AI Agent 与人类贡献者共用。社区版只做**本地运行**：没有账号、订阅、
席位、支付或云端控制面，任何 PR 都不应重新引入这类依赖。

## 1. 桌面安装包一律不含模型权重

Whisper 与 M2M100 权重（约 950MB）不进任何安装包，由用户首次在字幕窗口按提示下载到数据目录：

- Windows：`windows_desktop/scripts/build_sidecar.ps1` 组装 sidecar 时排除并复检权重，残留即中止打包。
- 禁止把 `models/`、`model.bin`、`*.safetensors`、`ggml-*.bin` 等内容放进 `server/`、sidecar 或安装包资源目录；
  模型下载目录仍由 `paths.MODELS_DIR`（设置页 / `MW_MODELS_DIR`）决定。

## 2. 平台取数浏览器必须「有头 + 窗口在屏幕外」，禁止改成 headless

任何「先起浏览器、再拿平台数据」的路径（`server/api/services/*_resolver.py`、`server/media_platform/*/core.py`）
都只能用**有头**浏览器并把窗口挪到屏幕外；跨路径共用的启动参数**只写一份常量**，禁止复制字面量。

- 抖音已实测：`headless=True` 时页面标题就是**「验证码中间页」**，`/aweme/v1/web/discover/search/`
  **一条请求都不会发出**，表现成「收藏创作者解析失败 / 可能触发了安全验证」。唯一允许的写法是
  [`server/api/services/douyin_resolver.py`](server/api/services/douyin_resolver.py) 的模块级常量
  `_DOUYIN_HEADFUL_ARGS` + `launch_persistent_context(headless=False, ...)`（窗口 `-32000,-32000`，
  用户看不见）。也**不要**换成 `BrowserLauncher.launch_browser(headless=False)` —— 它在有头分支追加
  `--start-maximized`，窗口会真的弹到屏幕上。
- **报错文案不许猜原因**：超时或空结果时先读现场（`page.title()`、目标请求条数、HTTP 状态、payload
  风控标记），再决定说「被判成自动化」还是「触发安全验证」。把前者写成后者会把人带向风控 / 登录 / 代理三个错误方向。
- 登录态判定只看 `context.cookies()` 的 cookie **名**（与 `LOGIN_COOKIE_NAMES` 精确比对）；
  `document.cookie.includes('sessionid')` 在**未登录**时也会返回 true（命中的是 `csrf_session_id`
  之类的取值）。`localStorage.HasUserLogin` 是页面 JS 事后写的，`domcontentloaded` 之后立刻读会误判成未登录——
  必须先看 cookie，没有才 `wait_for_function` 等最多 6 秒并重新取 cookie 再下结论。
- **取数 profile 必须跟随默认账号**：`_profile_dir()` 用 `platform_auth.default_account_id("dy")`，
  不许直接 `profile_dir("dy")`。扫码登录写的是账号目录 `cdp_dy__<id>_user_data_dir`，无账号的旧目录
  常常一个人都没登录过；不跟随就会出现「明明登录了，收藏创作者/读作品列表还让你扫码登录」。
- **「被拦」有两个触发源，文案两个都要交代**：无感验证框架挂住搜索时，先用
  `platform_auth.sid_guard_expired(cookies)` 看登录凭证是否过期 —— 过期就是「失效会话」（cookie 还在、
  服务端已不认），**重新扫码一次即恢复**；未过期才是频控。顺序固定为「先扫码、再重试」。
- **登录 cookie 必须注入，且只写一处**：统一走 `douyin_resolver._ensure_login_cookies(context)`；
  `open_douyin_client()` 与 `open_douyin_search_browser()` 都调它，搜索页要在**开页之前**调。
- **唯一例外：人机验证交给人**。平台要求真人完成滑块/验证码时，统一走
  [`server/media_platform/douyin/human_verify.py`](server/media_platform/douyin/human_verify.py)：
  检测到验证后用 CDP `Browser.setWindowBounds` **最大化**窗口并 `page.bring_to_front()`，然后
  **原地每秒轮询等待、禁止重新导航**，验证消失后把窗口收回 `-32000,-32000` 再继续采集。
  不要写死 left/top/width/height：CDP 的绝对尺寸会被系统 DPI 放大。
- **抖音取数路径（含采集主流程）都禁止 `viewport=` 模拟**（有头一律 `no_viewport=True`），
  否则跨域 OOPIF 的指针事件会停在 `<iframe>` 元素上、进不了验证页。
- 机械守卫见 `tests/test_douyin_search_browser_headful.py`、`tests/test_douyin_account_profile.py`、
  `tests/test_cdp_browser.py`、`tests/test_douyin_human_verify.py`；细则见
  [`docs/平台取数与浏览器启动规范.md`](docs/平台取数与浏览器启动规范.md)。

## 3. 代码与提交

- `server/` 是 Python 导入根：包内模块之间用顶层包名互相导入（`from config import ...`），不要写 `server.` 前缀。
- 新增 Python 文件保留仓库统一的版权头：`Copyright (c) 2026 龚进` + 非商业学习许可声明。
- 版本号只从 `package.json` 真源改：`node tools/version_sync.mjs 1.1.1`，不要手改各落点。
- 提交前至少跑：`node tools/version_sync.mjs --check`、`node tools/version_sync.test.mjs`、
  `cd webui && npm run build`、`pytest tests -q`（或相关子集）。
- 依赖锁文件（`uv.lock` / `package-lock.json`）必须与清单同步提交，不要只改清单。
