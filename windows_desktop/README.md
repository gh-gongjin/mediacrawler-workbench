# MediaCrawler Workbench · Windows 桌面端

Electron 宿主 + 内置 Python 引擎（FastAPI）+ 内置前端构建产物。双击启动后，宿主在
`127.0.0.1:17800-17899` 里探测可用端口起本地引擎，窗口加载同源页面，关闭窗口时连同引擎进程树一起退出。
引擎运行模式声明为 `windows_sidecar`（与 macOS 的 `macos_sidecar` 并列，互不覆盖）。

## 目录

```
windows_desktop/
├── electron/main.js      宿主主进程：选端口、拉起引擎、健康检查、退出清理
├── electron/splash.html  启动页 / 启动失败提示
├── build/icon.png        应用图标（512×512）
├── scripts/
│   ├── install_deps.ps1    安装 Electron 依赖（国内镜像）
│   ├── build_sidecar.ps1   组装 sidecar（便携 Python + 依赖 + 服务端 + 前端 + ffmpeg）
│   └── build-dist.js       调用 electron-builder，产物复制回 release/
├── sidecar/              构建产物（未入库）
└── release/              安装包产物（未入库）
```

## 开发运行

前置：已配置仓库 `.venv`，且前端已构建（`vite` 输出到 `server/api/webui`）。

```powershell
cd windows_desktop
npm run install:deps     # 第一次
npm run webui:build      # 构建 webui → server/api/webui
npm start                # 启动窗口 + 本地引擎
```

开发模式直接用仓库 `.venv` 与服务端代码，前端产物取 `server/api/webui`，数据落在仓库根，
Chromium 缓存与日志落在 `%APPDATA%\MediaCrawler Workbench Dev`（与安装版隔离）。
F12 / Ctrl+Shift+I 可开发者工具。

## 打包

```powershell
cd windows_desktop
npm run sidecar:build    # 组装 sidecar（可加 -SkipWebui / -SkipDeps / -SkipFfmpeg）
npm run dist             # 产出 NSIS 安装包 + 便携 zip 到 release/
```

`-SkipDeps` 复用 `sidecar/python/`，只重建 `server/` 与 `webui_dist/`；若 python 目录不存在会直接报错，
不会产出一个缺依赖的空壳。

单独产出：`npm run dist:nsis`（安装包）、`npm run dist:zip`（便携版）。

`build-dist.js` 之所以先把产物写到系统临时目录再复制回 `release/`：electron-builder 在
Windows 上需要整体重命名解包目录，如果 IDE 的索引进程正在读取其中的文件，重命名会失败
（`EPERM/EBUSY`）。临时目录构建 + 只复制安装包可以绕开。构建工具包（7zip、nsis、
winCodeSign）会下载到 `%LOCALAPPDATA%\electron-builder\Cache`，默认走 npmmirror 镜像。


sidecar 内容：

- `python/`：便携 CPython（从当前 `.venv` 的基础解释器复制，依赖用 `uv export --no-dev` 从 `uv.lock` 安装，可整体移动）
- `server/`：服务端代码 + `bin/ffmpeg.exe`、`bin/ffprobe.exe`
- `webui_dist/`：前端生产构建

依赖安装用 `--no-compile`，并剔除第三方包自带的 `tests/`、`__pycache__` 和 patchright 重复的
driver（项目只用 scrapling 的 curl_cffi Fetcher），实测 site-packages 从 856MB 降到 553MB。

ffmpeg 固定 9.0.2（gyan.dev essentials 包）。压缩包缓存在
`windows_desktop/.cache/ffmpeg-9.0.2-essentials_build.zip`，解压产物在
`windows_desktop/.cache/ffmpeg-9.0.2-essentials/`；网络慢时可手动下载压缩包放到上述路径，
构建脚本会直接复用且不再删除。缓存版本不符会直接报错，需要删掉缓存重下。
可用 `-FfmpegVersion` 覆盖版本号。

当前产物未做代码签名，SmartScreen 会提示“未知发布者”；正式分发前需要 OV/EV 证书或
Azure Trusted Signing，签名参数加到 `package.json` 的 `build.win`（`certificateFile` /
`certificatePassword` 或 `azureSignOptions`）。

## 测试

```powershell
npm test                 # node:test，覆盖端口探测与候选排序
.venv\Scripts\python.exe -m pytest tests/test_windows_desktop_shell.py -q   # 壳契约
```

图标由 `npm run icon:build` 从 `build/icon.svg` 渲染（需要仓库 `.venv` 的 Playwright）。

## 运行期约定

| 项 | 位置 |
|---|---|
| 数据目录（安装版） | `%APPDATA%\MediaCrawler Workbench\data`（可用 `MW_DATA_HOME` 覆盖） |
| 引擎日志 | `%APPDATA%\MediaCrawler Workbench\logs\engine.log` |
| 监听地址 | 仅 `127.0.0.1`，端口从 17800-17899 里探测；引擎自己退出（通常是被抢端口）时自动换下一个候选 |
| 退出 | 关闭窗口即结束引擎；`taskkill /T` 清理 playwright 等子进程 |

## 当前范围（v1）

- 纯本地：无账号、无订阅、无云端依赖，全部能力由本机引擎提供
- 浏览器自动化复用本机 Chrome/Edge，不额外内置 Chromium
- 不做自动更新，新版本重新分发安装包
