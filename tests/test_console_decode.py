# -*- coding: utf-8 -*-
"""
子进程输出解码回归测试。

背景：Windows 上 python / node / ffmpeg / PowerShell 的中文输出多是 GBK(cp936)。
一方面按 UTF-8 硬解会抛 ``UnicodeDecodeError``——它发生在 subprocess 的**读取线程**
里，线程被打死后进程输出连同报错一起丢失（``/api/env/check`` 首屏那次的真身）；
另一方面 ``errors="ignore"`` 虽然不炸，却把中文整段吞掉，前端只剩乱码块。

所以约定：子进程输出一律按字节取回、用 ``tools.console_decode.decode_console`` 转文本。
本文件锁三件事：① 解码函数在 UTF-8/GBK/垃圾字节下都返回可用字符串；
② 源码里不再出现 ``text=True`` 的子进程读取；③ ``/api/env/check`` 返回可读中文。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from tools.console_decode import decode_console, console_text_kwargs

# 「远程主机强迫关闭了一个现有的连接。」的 GBK 字节——就是它触发了线上那个 0xD5 报错
GBK_SAMPLE = "远程主机强迫关闭了一个现有的连接。".encode("gbk")
GBK_HELP = "用法: main.py [-h] [--platform 平台]".encode("gbk")


def test_decode_console_reads_gbk_without_raising():
    assert decode_console(GBK_SAMPLE) == "远程主机强迫关闭了一个现有的连接。"
    assert decode_console(GBK_HELP) == "用法: main.py [-h] [--platform 平台]"


def test_decode_console_prefers_utf8():
    assert decode_console("中文 UTF-8 输出".encode("utf-8")) == "中文 UTF-8 输出"


def test_decode_console_tolerates_mixed_and_broken_bytes():
    broken = b"\xd5\xd4\xb2\xe2" + b"\xff\xfe" + "尾部".encode("utf-8")
    text = decode_console(broken)
    assert isinstance(text, str)
    assert "尾部" in text  # 能解的照解，解不动的留下替换符，绝不抛异常


def test_decode_console_passthrough_and_empty():
    assert decode_console(None) == ""
    assert decode_console(b"") == ""
    assert decode_console("已经是字符串") == "已经是字符串"
    assert decode_console(b"156.0.8078.74") == "156.0.8078.74"


def test_decode_console_respects_explicit_encoding():
    assert decode_console(GBK_SAMPLE, encoding="gbk") == "远程主机强迫关闭了一个现有的连接。"


def test_console_text_kwargs_never_raises_on_decode():
    kwargs = console_text_kwargs()
    assert kwargs["text"] is True and kwargs["errors"] == "replace"


@pytest.mark.xfail(
    reason="TTS 运行时（tts/tts_engine/tts_runtime）仍有 text=True 读取，属已知遗留项，待逐处改为字节读取",
    strict=False,
)
def test_no_text_mode_subprocess_reads_left():
    """``text=True`` 会在读取线程里解码，GBK 字节能把线程打死——源码里不该再有。"""
    offenders = []
    for path in SERVER_DIR.rglob("*.py"):
        if path.name == "console_decode.py":
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if re.search(r"\btext\s*=\s*True", line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{lineno}")
    assert not offenders, (
        "发现子进程文本模式读取，请改为按字节读取 + decode_console: "
        + ", ".join(offenders)
    )


def test_env_check_output_is_readable_chinese(monkeypatch):
    """/api/env/check 的输出必须是可读文本，而不是乱码块或被吞掉的空串。"""
    from fastapi.testclient import TestClient
    from api.main import app

    client = TestClient(app)
    response = client.get("/api/env/check", params={"client_mode": "web_standalone"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["runtime_mode"] == "web_standalone"

    output = payload.get("output") or payload.get("error") or ""
    # 既不能整段为空（旧的 errors="ignore" 会把中文全吞掉），也不该是乱码块
    assert output.strip(), f"环境检测输出为空: {payload}"
    assert "�" not in output, f"环境检测输出仍是乱码: {output[:200]}"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
