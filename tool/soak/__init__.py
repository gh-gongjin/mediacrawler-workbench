# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""长跑 / 并发验收工具（docs/10 §31）。

与 ``tool/probes`` 分开放是**刻意的**：
- 探针要可复现，不许依赖运行时设置（``check_live_deps.py`` 把守）；
- 验收要和生产同口径，必须读 ``live_settings`` 的阈值、复用生产的录制参数与合并逻辑。
两者混在一起，就会逼着守卫放宽——那等于把「探针不依赖运行时」这条不变量废掉。
"""
