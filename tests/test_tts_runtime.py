# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""语音合成运行时与权重的纯逻辑：白名单、设备探测、独立解释器环境。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from api.services import tts_runtime
from api.services import tts_models

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"


def test_required_files_are_the_inference_whitelist():
    names = {name for name, _size in tts_models.REQUIRED_FILES}

    assert names == {
        "cosyvoice3.yaml",
        "campplus.onnx",
        "speech_tokenizer_v3.onnx",
        "llm.pt",
        "flow.pt",
        "hift.pt",
        "CosyVoice-BlankEN/model.safetensors",
        "CosyVoice-BlankEN/config.json",
    }
    assert tts_models.EXPECTED_BYTES == sum(size for _name, size in tts_models.REQUIRED_FILES)
    assert tts_models.MODEL_DIR_NAME == "cosyvoice3-0.5b"


def test_missing_files_and_ready_follow_whitelist(tmp_path):
    assert tts_models.is_ready(tmp_path) is False
    assert "llm.pt" in tts_models.missing_files(tmp_path)

    for name, _size in tts_models.REQUIRED_FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x00")

    assert tts_models.missing_files(tmp_path) == []
    assert tts_models.is_ready(tmp_path) is True
    status = tts_models.status(tmp_path)
    assert status["ready"] is True
    assert status["bytes"] == len(tts_models.REQUIRED_FILES)


def test_probe_device_without_nvidia_smi(monkeypatch):
    monkeypatch.setattr(tts_runtime.shutil, "which", lambda name: None)
    monkeypatch.setattr(tts_runtime, "_DEVICE_CACHE", {})

    assert tts_runtime.probe_device() == {
        "cuda": False,
        "name": "",
        "total_mb": 0,
        "free_mb": 0,
    }


def test_probe_device_is_cached(monkeypatch):
    calls = []

    def fake_probe():
        calls.append(1)
        return {"cuda": False, "name": "", "total_mb": 0, "free_mb": 0}

    monkeypatch.setattr(tts_runtime, "_probe_device_uncached", fake_probe)
    monkeypatch.setattr(tts_runtime, "_DEVICE_CACHE", {})
    monkeypatch.setattr(tts_runtime, "_DEVICE_CACHE_AT", 0.0)

    tts_runtime.probe_device()
    tts_runtime.probe_device()

    assert calls == [1]


def test_python_env_points_at_runtime_packages(monkeypatch, tmp_path):
    monkeypatch.setenv("MW_TTS_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("MW_TTS_COSYVOICE_DIR", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)

    env = tts_runtime.python_env()

    assert str(tmp_path / "site-packages") in env["PYTHONPATH"]
    assert str(tmp_path / "cosyvoice") in env["PYTHONPATH"]
    assert env["PYTHONNOUSERSITE"] == "1"
    assert env["PYTHONUNBUFFERED"] == "1"


def test_embeddable_pth_gets_absolute_runtime_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("MW_TTS_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("MW_TTS_COSYVOICE_DIR", raising=False)
    pth = tmp_path / "python" / "python311._pth"
    pth.parent.mkdir(parents=True)
    pth.write_text("python311.zip\n.\n#import site\n", encoding="utf-8")

    tts_runtime._ensure_embeddable_paths(tmp_path)
    first = pth.read_text(encoding="utf-8")

    assert str(tmp_path / "site-packages") in first
    assert str(tmp_path / "cosyvoice") in first
    assert str(tmp_path / "cosyvoice" / "third_party" / "Matcha-TTS") in first
    assert "import site" in first

    tts_runtime._ensure_embeddable_paths(tmp_path)
    assert pth.read_text(encoding="utf-8") == first


def test_common_packages_cover_modules_the_frontend_imports_directly():
    """cosyvoice/cli/frontend.py 顶部直接 import whisper/inflect，
    Matcha 的 flow_matching 又 import hydra/lightning，少一个模型就加载不起来。"""
    names = {spec.split("==")[0].lower() for spec in tts_runtime.COMMON_PACKAGES}

    assert {
        "openai-whisper",
        "inflect",
        "hydra-core",
        "lightning",
        "gdown",
        "matplotlib",
        "rich",
        "wget",
        "x-transformers",
    } <= names


def test_python_env_forces_utf8_protocol_encoding(monkeypatch, tmp_path):
    """Windows 子进程默认 cp936 写中文，主进程按 UTF-8 解码会把读线程炸掉。"""
    monkeypatch.setenv("MW_TTS_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("MW_TTS_COSYVOICE_DIR", raising=False)

    env = tts_runtime.python_env()

    assert env["PYTHONIOENCODING"] == "utf-8"


def test_dedupe_dist_info_keeps_the_first_installed_metadata(tmp_path):
    """pip --target 不覆盖文件却会写新版 dist-info，torch 元数据升到 2.15 后
    transformers 会误判支持 flex_attention。"""
    old = tmp_path / "torch-2.3.1.dist-info"
    new = tmp_path / "torch-2.15.0.dist-info"
    for item, version in ((old, "2.3.1"), (new, "2.15.0")):
        item.mkdir()
        (item / "METADATA").write_text(f"Name: torch\nVersion: {version}\n", encoding="utf-8")
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))

    tts_runtime._dedupe_dist_info(tmp_path)

    assert old.is_dir()
    assert not new.exists()


def test_switch_runtime_removes_only_torch(tmp_path):
    """切换只清 torch 相关包；numpy/transformers 等通用依赖保留，避免重下。"""
    site = tts_runtime.site_packages(tmp_path)
    for name in (
        "torch",
        "torchaudio",
        "torch-2.3.1.dist-info",
        "torchaudio-2.3.1.dist-info",
        "nvidia",
        "numpy",
        "transformers",
    ):
        (site / name).mkdir(parents=True)

    tts_runtime._remove_torch_packages(tmp_path)

    assert {item.name for item in site.iterdir()} == {"numpy", "transformers"}


def test_install_switching_variant_reinstalls_torch(monkeypatch, tmp_path):
    """已装 CPU 时再装 CUDA：不重下 Python/源码，只按新源重装 torch 并更新 state。"""
    monkeypatch.setenv("MW_TTS_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("MW_TTS_COSYVOICE_DIR", raising=False)
    python = tts_runtime.python_path(tmp_path)
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    tts_runtime.source_dir(tmp_path).mkdir()
    site = tts_runtime.site_packages(tmp_path)
    (site / "torch").mkdir(parents=True)
    (site / "torch" / "built-for.txt").write_text("cpu", encoding="utf-8")
    tts_runtime.state_path(tmp_path).write_text('{"variant": "cpu"}', encoding="utf-8")

    installed: list[str] = []

    def fake_packages(root, variant, log):
        installed.append(variant)
        (site / "torch").mkdir(parents=True, exist_ok=True)
        (site / "torch" / "built-for.txt").write_text(variant, encoding="utf-8")

    monkeypatch.setattr(tts_runtime, "_install_python", lambda root, log: python)
    monkeypatch.setattr(tts_runtime, "_install_source", lambda root, log: None)
    monkeypatch.setattr(tts_runtime, "_install_packages", fake_packages)
    monkeypatch.setattr(tts_runtime, "_verify_imports", lambda root, log: None)
    monkeypatch.setattr(
        tts_runtime,
        "probe_device",
        lambda: {
            "cuda": True,
            "name": "NVIDIA GeForce GTX 1660",
            "total_mb": 6144,
            "free_mb": 4096,
        },
    )

    state = tts_runtime.install("cuda")

    assert installed == ["cuda"]
    assert (site / "torch" / "built-for.txt").read_text(encoding="utf-8") == "cuda"
    assert state["variant"] == "cuda"


def test_engine_module_does_not_import_torch():
    """主进程只编排子进程；torch 必须留在独立运行时里。"""
    code = (
        "import sys; sys.path.insert(0, r'%s'); "
        "import api.services.tts_engine; "
        "print('torch' in sys.modules or 'torchaudio' in sys.modules)"
    ) % SERVER_DIR
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False"


def test_python_env_puts_mkl_dlls_on_path(monkeypatch, tmp_path):
    """torch_cpu.dll 依赖 mkl_intel_thread.1.dll，它在 Library/bin 里，
    不放进 PATH 时 import torch 会报 shm.dll 加载失败。"""
    dll_dir = tmp_path / "site-packages" / "Library" / "bin"
    dll_dir.mkdir(parents=True)
    monkeypatch.setenv("MW_TTS_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("MW_TTS_COSYVOICE_DIR", raising=False)

    env = tts_runtime.python_env()

    assert env["PATH"].split(os.pathsep)[0] == str(dll_dir)


def test_python_env_leaves_path_alone_without_mkl_dlls(monkeypatch, tmp_path):
    monkeypatch.setenv("MW_TTS_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("MW_TTS_COSYVOICE_DIR", raising=False)
    monkeypatch.setenv("PATH", "C:\\existing")

    env = tts_runtime.python_env()

    assert env["PATH"] == "C:\\existing"


def test_verify_imports_reports_dll_failure(monkeypatch, tmp_path):
    seen = {}

    def fake_run(command, **kwargs):
        seen["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(
            command, 1, b"", b"OSError: [WinError 126] \xd5\xd2\xb2\xbb\xb5\xbd shm.dll"
        )

    monkeypatch.setattr(tts_runtime.subprocess, "run", fake_run)

    with pytest.raises(tts_runtime.TtsRuntimeError) as caught:
        tts_runtime._verify_imports(tmp_path, lambda _message: None)

    assert caught.value.message == "语音依赖导入失败"
    assert "shm.dll" in caught.value.detail
    assert "PYTHONPATH" in seen["env"]


def test_pip_downloads_land_in_runtime_dir_and_prefer_direct(monkeypatch, tmp_path):
    """pip 的临时下载必须落在运行时时目录里，否则按落盘字节算的进度整段下载都是 0。"""
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7897")
    environments = tts_runtime._pip_environments(tmp_path)

    assert len(environments) == 2
    direct, proxied = environments
    for key in ("TMP", "TEMP", "TMPDIR"):
        assert direct[key] == str(tmp_path / "tmp")
    assert "HTTPS_PROXY" not in direct
    assert proxied["HTTPS_PROXY"] == "http://127.0.0.1:7897"


def test_run_pip_falls_back_from_direct_to_system_proxy(monkeypatch, tmp_path):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7897")
    seen = []

    def fake_run(command, **kwargs):
        seen.append(kwargs.get("env", {}).get("HTTPS_PROXY"))
        return subprocess.CompletedProcess(command, 1 if len(seen) == 1 else 0, "", "")

    monkeypatch.setattr(tts_runtime.subprocess, "run", fake_run)

    proc = tts_runtime._run_pip(["python", "-m", "pip", "--version"], tmp_path, lambda _: None)

    assert seen == [None, "http://127.0.0.1:7897"]
    assert proc.returncode == 0


def test_pip_index_urls_are_a_mirror_chain_and_override_replaces_it(monkeypatch):
    monkeypatch.delenv("MW_TTS_PIP_INDEX", raising=False)
    default = tts_runtime.pip_index_urls()

    assert "https://pypi.org/simple" in default
    assert len(default) > 1

    monkeypatch.setenv("MW_TTS_PIP_INDEX", "https://mirror.example/simple")

    assert tts_runtime.pip_index_urls() == ["https://mirror.example/simple"]


def _install_with_index_failures(monkeypatch, tmp_path, blocked):
    calls = []

    def fake_run_pip(command, root, log):
        index = command[command.index("--index-url") + 1]
        calls.append(index)
        failed = index in blocked
        return subprocess.CompletedProcess(
            command,
            1 if failed else 0,
            "",
            f"ERROR: No matching distribution found ({index})" if failed else "",
        )

    monkeypatch.setattr(tts_runtime, "_run_pip", fake_run_pip)
    return calls


def test_install_packages_switches_index_when_mirror_denies_access(monkeypatch, tmp_path):
    """清华源对本机直接 403，pip 只报 versions: none；必须换下一个镜像装完。"""
    monkeypatch.delenv("MW_TTS_PIP_INDEX", raising=False)
    calls = _install_with_index_failures(
        monkeypatch, tmp_path, {"https://pypi.tuna.tsinghua.edu.cn/simple"}
    )

    tts_runtime._install_packages(tmp_path, "cpu", lambda _message: None)

    assert calls[0] == tts_runtime.CPU_INDEX_URL
    assert calls[1] == "https://pypi.tuna.tsinghua.edu.cn/simple"
    assert calls[-1] == "https://mirrors.aliyun.com/pypi/simple"


def test_install_packages_reports_every_index_when_all_fail(monkeypatch, tmp_path):
    monkeypatch.delenv("MW_TTS_PIP_INDEX", raising=False)
    indexes = tts_runtime.pip_index_urls()
    _install_with_index_failures(monkeypatch, tmp_path, set(indexes))

    with pytest.raises(tts_runtime.TtsRuntimeError) as caught:
        tts_runtime._install_packages(tmp_path, "cpu", lambda _message: None)

    for index in indexes:
        assert index in caught.value.detail


def test_status_reads_recorded_size_without_walking(monkeypatch, tmp_path):
    """体积在安装时算好写进 state.json：打开弹窗不能等 5 万个文件扫完（实测 4.3 秒）。"""
    calls = []

    def fake_dir_bytes(folder):
        calls.append(folder)
        return 12345

    monkeypatch.setattr(tts_runtime, "_dir_bytes", fake_dir_bytes)
    monkeypatch.setattr(tts_runtime, "_SIZE_CACHE", {})
    tts_runtime.state_path(tmp_path).write_text(
        json.dumps({"size_bytes": 777}), encoding="utf-8"
    )

    assert tts_runtime.status(tmp_path)["download"]["bytes"] == 777
    assert tts_runtime.status(tmp_path)["download"]["bytes"] == 777
    assert calls == []


def test_status_without_recorded_size_returns_at_once_and_warms(monkeypatch, tmp_path):
    """老安装没有体积记录时先返回 0、后台补算；请求线程不许被 stat 卡住。"""
    entered = threading.Event()
    release = threading.Event()

    def slow_dir_bytes(folder):
        entered.set()
        release.wait(timeout=5)
        return 4321

    monkeypatch.setattr(tts_runtime, "_dir_bytes", slow_dir_bytes)
    monkeypatch.setattr(tts_runtime, "_SIZE_CACHE", {})
    monkeypatch.setattr(tts_runtime, "_SIZE_WARMING", set())

    started = time.time()
    assert tts_runtime.status(tmp_path)["download"]["bytes"] == 0
    assert time.time() - started < 1
    assert entered.wait(timeout=5)
    release.set()
    for _ in range(100):
        if tts_runtime.status(tmp_path)["download"]["bytes"] == 4321:
            break
        time.sleep(0.05)
    assert tts_runtime.status(tmp_path)["download"]["bytes"] == 4321


def test_models_download_reports_each_file(monkeypatch, tmp_path):
    """进度条要能显示当前文件：镜像回源 2GB 大文件时首字节很久才到。"""
    import types

    def fake_hf_hub_download(repo_id, filename, local_dir):
        target = Path(local_dir) / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
        return str(target)

    module = types.ModuleType("huggingface_hub")
    module.hf_hub_download = fake_hf_hub_download
    monkeypatch.setitem(sys.modules, "huggingface_hub", module)

    seen = []
    tts_models.download(folder=tmp_path, log=lambda _message: None, on_file=seen.append)

    required = [name for name, _size in tts_models.REQUIRED_FILES]
    assert seen[: len(required)] == required
    assert set(tts_models.OPTIONAL_FILES) <= set(seen)
    assert tts_models.is_ready(tmp_path)


def _fake_hf(monkeypatch, behavior):
    import types

    calls = []

    def fake_hf_hub_download(repo_id, filename, local_dir):
        calls.append(filename)
        if behavior(filename, len(calls)) is False:
            raise TimeoutError("The read operation timed out")
        target = Path(local_dir) / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
        return str(target)

    module = types.ModuleType("huggingface_hub")
    module.hf_hub_download = fake_hf_hub_download
    monkeypatch.setitem(sys.modules, "huggingface_hub", module)
    monkeypatch.setattr(tts_models.time, "sleep", lambda _seconds: None)
    return calls


def test_models_download_retries_timed_out_file(monkeypatch, tmp_path):
    """Xet 关掉后走普通 HTTP：读超时的那一轮不该让整个下载直接失败。"""
    calls = _fake_hf(
        monkeypatch,
        lambda name, _count: False if name == "cosyvoice3.yaml" and _count == 1 else True,
    )

    tts_models.download(folder=tmp_path, log=lambda _message: None)

    assert calls.count("cosyvoice3.yaml") == 2
    assert tts_models.is_ready(tmp_path)


def test_models_download_reports_file_after_all_retries(monkeypatch, tmp_path):
    calls = _fake_hf(monkeypatch, lambda _name, _count: False)

    with pytest.raises(tts_models.TtsModelError) as caught:
        tts_models.download(folder=tmp_path, log=lambda _message: None)

    assert calls == ["cosyvoice3.yaml"] * tts_models.DOWNLOAD_ATTEMPTS
    assert "cosyvoice3.yaml" in caught.value.detail


def test_download_disables_xet_before_huggingface_hub_is_imported():
    """Xet CAS 客户端没有超时，镜像上会无声卡死；模块导入阶段就必须关掉。"""
    assert os.environ.get("HF_HUB_DISABLE_XET") == "1"
    assert os.environ.get("HF_ENDPOINT")
