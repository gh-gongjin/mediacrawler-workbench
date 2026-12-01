# MediaCrawler 取流（浏览器扩展）

把当前网页里的视频/音频交给本机的MediaCrawler Workbench 下载通道。适合嵌在播放器里、页面没有直链按钮的站点（新闻站、课程站、社交平台网页版等）。

## 安装（Chrome / Edge）

1. 打开 `chrome://extensions`（Edge 为 `edge://extensions`），打开右上角「开发者模式」。
2. 点「加载已解压的扩展程序」，选择本目录 `browser_extension/`。
3. 工具栏出现「MediaCrawler 取流」，可固定到工具栏。

> 扩展未上架应用商店，升级时替换目录内容后，在扩展页点一次「重新加载」。

## 使用

1. 在本机启动MediaCrawler Workbench（桌面端或 `server/api` 后端）。
2. 打开目标网页，**先把视频播一会儿**——浏览器只在真正请求媒体时才产生记录。
3. 点扩展图标，看到候选列表（名称、类型、大小、来源域名），按需勾选。
4. 点「送到MediaCrawler Workbench」。任务直接进入下载页，进度、暂停、重试都在MediaCrawler Workbench 里操作。
5. 「打开下载目录」在系统文件管理器里定位下载文件夹。

## 本机服务端口

桌面端默认 `8080`；用开发脚本起后端时常见 `8091`。扩展依次探测：

```
8080 → 8091 → 8081 → 18080
```

命中 `GET /api/extension/ping` 后缓存。换了端口重启服务后，在弹窗里点「刷新」会重新探测。

## 安全边界

- 后端只接受扩展来源（`chrome-extension://` / `moz-extension://` / `safari-web-extension://` 或空 Origin）且 `Content-Type: application/json` 的请求，普通网页无法借扩展之后投递任务。
- 扩展只读当前标签页的媒体 URL、页面标题与 UA，以及**这些媒体所属域名**的 cookie（交给后端下载时带上登录态）。不读取其他站点 cookie，不注入页面脚本。
- 所有数据只发往 `127.0.0.1`。

## 限制

- HLS（`.m3u8`）与 DASH（`.mpd`）清单、以及它们的分片（`.ts`/`.m4s`）会被跳过：本机下载通道不做流拼接，投递清单只会得到一堆碎片。
- 小于 100KB 的媒体不记录（多半是预览图/广告占位）；每条最多保留 80 条候选。
- 候选在标签页导航或关闭时清空。
- 需要登录的站点，下载时用的是扩展拿到的 cookie；若站点用 HttpOnly + 短时效签名，可能仍需在MediaCrawler Workbench 的「网页下载 → 打开浏览器登录」里补登录态。
