# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""应用版本号（运行时唯一的读取口）。

这份常量由 `node tools/version_sync.mjs <版本号>` 与各清单一起写入，
值必须与仓库根 package.json 的 version 完全一致，不要手改单处。
放在 server/ 内部而不是读仓库根的 package.json，是因为 Windows sidecar
打包只复制 server/ 目录，根目录的清单在便携包里并不存在。

`/api/health` 的 app_version 字段、WebUI 顶栏显示都从这里取。
"""

APP_VERSION = "1.1.0"

__all__ = ["APP_VERSION"]
