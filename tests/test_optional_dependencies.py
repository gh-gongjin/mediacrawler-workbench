# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""重依赖不能回到无关的导入路径上。

matplotlib/wordcloud 随遗留采集词云一起移除；cv2（100MB+）只允许在滑块
识别被真正调用时导入。安装包体积和 API 启动速度都靠这条边界。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SERVER_DIR = Path(__file__).parent.parent / "server"


def _run(code: str) -> str:
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SERVER_DIR,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_writer_import_does_not_pull_removed_packages():
    loaded = _run(
        "import sys, tools.async_file_writer; "
        "print(*(m for m in ('matplotlib', 'wordcloud') if m in sys.modules))"
    )
    assert loaded == ""


def test_utils_import_does_not_pull_opencv():
    loaded = _run(
        "import sys, tools.utils; print('cv2' if 'cv2' in sys.modules else '')"
    )
    assert loaded == ""


def test_slider_still_loads_cv2_on_demand():
    shape = _run(
        "import numpy as np; from tools.slider_util import Slide; "
        "print(Slide.image_edge_detection(np.zeros((8, 8, 3), dtype=np.uint8)).shape)"
    )
    assert shape == "(8, 8)"
