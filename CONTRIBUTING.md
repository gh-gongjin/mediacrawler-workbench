# 贡献指南

感谢你愿意参与 MediaCrawler Workbench。这个项目是**纯本地、无商业化**的社区版，提交前请确认改动不会重新引入账号、订阅、支付、配额或云端控制面。

## 开发环境

```bash
# 后端（Python ≥ 3.11）
uv sync
cp .env.example .env

# 前端（Node ≥ 18）
cd webui && npm ci

# Windows 桌面端
cd windows_desktop && npm run install:deps
```

常用命令：

```bash
uv run server/run.py --reload           # API，默认 8080
cd webui && npm run dev                 # 前端，默认 5173
uv run pytest tests -q                  # 后端用例
cd webui && npm run build               # 类型检查 + 生产构建
cd windows_desktop && npm test          # 桌面壳用例
node tools/version_sync.mjs --check     # 版本号一致性
```

## 提交规范

- 一个 PR 只做一件事，附带必要的说明与截图（涉及界面时）。
- Python 文件保留仓库统一版权头：`Copyright (c) 2026 龚进` + 非商业学习许可声明。
- 版本号只改真源：`node tools/version_sync.mjs <版本>`，不要手改各落点。
- 依赖变更要同时更新 `uv.lock` / `package-lock.json`。
- 不要在代码、文档、测试数据里提交真实账号 Cookie、令牌、手机号、邮箱或本地采集数据。

## 代码风格

- Python：4 空格缩进，类型标注优先，模块内导入使用顶层包名（`from config import ...`），不要写 `server.` 前缀。
- TypeScript / React：沿用现有 ESLint 与 Tailwind 约定，组件保持小而有边界。
- 中文文案统一走 `webui/src/i18n/locales/`，不要在组件里硬编码中文（日志与调试信息除外）。

## 测试要求

- 修 bug 请补一条能复现的测试；改解析逻辑请补对应平台的解析用例。
- 提交前至少跑：`pytest tests -q`、`cd webui && npm run build`、`node tools/version_sync.test.mjs`。
- 与浏览器取数相关的改动，请同时跑 `tests/test_cdp_browser.py`、`tests/test_douyin_search_browser_headful.py` 等守卫用例。

## 提交 PR

1. Fork 仓库并从 `main` 拉分支。
2. 完成改动与自测，写清楚动机、行为变化和验证方式。
3. 提交 PR，说明关联 Issue；界面改动请附前后截图。
4. 维护者可能会要求拆分 PR 或补充测试。

## 行为准则

参与本项目即表示你同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。涉及安全漏洞请勿公开提交 Issue，按 [SECURITY.md](SECURITY.md) 私密报告。
