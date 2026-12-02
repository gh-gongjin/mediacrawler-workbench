# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""CosyVoice 独立运行时：安装、探测与依赖清单。

主 sidecar 在 macOS 是 Python 3.13，torch 2.3.1 没有 cp313 轮子，所以合成要
单独装一套 Python 3.11 + 依赖（CPU 约 1GB，CUDA 约 3.5GB）。运行时放在
``DATA_HOME/runtimes/cosyvoice``，跟随数据目录而不是 ``MODELS_DIR``——它是
程序不是模型。

安装过程是「下载 Python 发行版 → pip install --target → 拉官方源码」，进度按
已落盘字节 / 预期体积算，不做时间估算。
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import paths
from tools import utils
from tools.console_decode import decode_console

from . import tts_common

RUNTIME_NAME = "cosyvoice"
PYTHON_VERSION = "3.11.9"
COSYVOICE_REPO = "FunAudioLLM/CosyVoice"
COSYVOICE_REF = os.environ.get("MW_TTS_COSYVOICE_REF", "main")

# 两份依赖清单：CUDA 版把 torch 换成 cu121 轮子
CPU_PACKAGES = (
    "torch==2.3.1",
    "torchaudio==2.3.1",
)
CUDA_PACKAGES = (
    "torch==2.3.1",
    "torchaudio==2.3.1",
)
COMMON_PACKAGES = (
    "transformers==4.51.3",
    "wetext==0.0.4",
    "onnxruntime==1.18.0",
    "conformer==0.3.2",
    "diffusers==0.29.0",
    "hyperpyyaml",
    "omegaconf",
    "librosa",
    "soundfile",
    "numpy<2",
    "modelscope",
    # cosyvoice/cli/frontend.py 顶部直接 import 这两个，缺了模型加载必然失败
    "openai-whisper==20231117",
    "inflect==7.3.1",
    # flow_matching（third_party/Matcha-TTS）加载时 import hydra / lightning
    "hydra-core==1.3.2",
    "lightning==2.2.4",
    # matcha/utils 顶层直接 import 这几个，漏了报 ModuleNotFoundError；
    # flow 的 DiT 还要 x-transformers
    "gdown==5.1.0",
    "matplotlib==3.7.5",
    "rich==13.7.1",
    "wget==3.2",
    "x-transformers==2.11.24",
)
CPU_INDEX_URL = "https://download.pytorch.org/whl/cpu"
CUDA_INDEX_URL = "https://download.pytorch.org/whl/cu121"
# 普通依赖的索引候选：国内镜像优先（快），全都不行再回官方源。镜像拒绝访问时
# pip 只报「找不到满足要求的版本（from versions: none）」，看不出是源的问题——
# 实测清华源对本机索引页直接 403，写死它会让整个安装必然失败，所以逐个换源。
PIP_INDEX_URLS = (
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://mirrors.ustc.edu.cn/pypi/simple",
    "https://pypi.org/simple",
)

# 只用于进度百分比估算：torch 轮子加上面这堆依赖，CPU 版实测落盘 2.5GB 左右，
# CUDA 版再叠 cu121 的 torch 与 nvidia 运行库
EXPECTED_BYTES: Dict[str, int] = {"cpu": int(2.5 * 1024**3), "cuda": int(6.0 * 1024**3)}

MIN_CUDA_TOTAL_MB = 6000


class TtsRuntimeError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def runtime_root() -> Path:
    override = os.environ.get("MW_TTS_RUNTIME_DIR", "").strip()
    if override:
        return Path(override)
    return Path(paths.DATA_HOME) / "runtimes" / RUNTIME_NAME


def python_path(root: Optional[Path] = None) -> Path:
    base = root or runtime_root()
    if sys.platform == "win32":
        return base / "python" / "python.exe"
    return base / "python" / "bin" / "python3"


def site_packages(root: Optional[Path] = None) -> Path:
    return (root or runtime_root()) / "site-packages"


def source_dir(root: Optional[Path] = None) -> Path:
    override = os.environ.get("MW_TTS_COSYVOICE_DIR", "").strip()
    return Path(override) if override else (root or runtime_root()) / "cosyvoice"


def state_path(root: Optional[Path] = None) -> Path:
    return (root or runtime_root()) / "state.json"


def _read_state(root: Optional[Path] = None) -> Dict[str, Any]:
    try:
        with open(state_path(root), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _dir_bytes(folder: Path) -> int:
    total = 0
    for current, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += (Path(current) / name).stat().st_size
            except OSError:
                continue
    return total


_SIZE_CACHE: Dict[str, int] = {}
_SIZE_WARMING: set[str] = set()
_SIZE_LOCK = threading.Lock()


def _remember_size(root: Path, size: int) -> None:
    with _SIZE_LOCK:
        _SIZE_CACHE[str(root)] = size


def _size_of(root: Path, state: Dict[str, Any]) -> int:
    """已安装体积只用来展示，请求线程里绝不扫目录。

    运行时目录有近 5 万个文件，全量 stat 一次实测 4.3 秒；``/api/tts/status``
    是打开弹窗的第一帧，不能让用户盯着「正在读取引擎状态」等目录扫完。体积在
    安装时随进度一起算好并落进 state.json，请求只读缓存；老安装没有记录时先
    返回 0，再起后台线程补算，不阻塞。
    """
    key = str(root)
    with _SIZE_LOCK:
        cached = _SIZE_CACHE.get(key)
    if cached is not None:
        return cached
    recorded = state.get("size_bytes")
    if isinstance(recorded, int) and recorded > 0:
        _remember_size(root, recorded)
        return recorded
    _warm_size(root)
    return 0


def _warm_size(root: Path) -> None:
    key = str(root)
    with _SIZE_LOCK:
        if key in _SIZE_WARMING:
            return
        _SIZE_WARMING.add(key)

    def work() -> None:
        try:
            _remember_size(root, _dir_bytes(root) if root.exists() else 0)
        finally:
            with _SIZE_LOCK:
                _SIZE_WARMING.discard(key)

    threading.Thread(target=work, name="tts-runtime-size", daemon=True).start()


_DEVICE_CACHE: Dict[str, Any] = {}
_DEVICE_CACHE_AT = 0.0
_DEVICE_TTL = 30.0


def probe_device() -> Dict[str, Any]:
    """显卡型号与显存；没有 nvidia-smi 就当没有可用 CUDA。30 秒缓存，别每次轮询都起进程。"""
    global _DEVICE_CACHE_AT
    cached = _DEVICE_CACHE.get("info")
    if cached is not None and (time.time() - _DEVICE_CACHE_AT) < _DEVICE_TTL:
        return dict(cached)
    info = _probe_device_uncached()
    _DEVICE_CACHE["info"] = info
    _DEVICE_CACHE_AT = time.time()
    return dict(info)


def _probe_device_uncached() -> Dict[str, Any]:
    info: Dict[str, Any] = {"cuda": False, "name": "", "total_mb": 0, "free_mb": 0}
    executable = shutil.which("nvidia-smi")
    if not executable:
        return info
    try:
        proc = subprocess.run(
            [
                executable,
                "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return info
    line = (proc.stdout or "").strip().splitlines()
    if proc.returncode != 0 or not line:
        return info
    parts = [part.strip() for part in line[0].split(",")]
    if len(parts) < 3:
        return info
    try:
        info["total_mb"] = int(float(parts[1]))
        info["free_mb"] = int(float(parts[2]))
    except ValueError:
        return info
    info["name"] = parts[0]
    info["cuda"] = info["total_mb"] > 0
    return info


def device_label(variant: Optional[str]) -> str:
    if variant == "cuda":
        gpu = probe_device()
        name = gpu["name"].replace("NVIDIA GeForce ", "") or "CUDA"
        return f"CUDA · {name} · fp32"
    return "CPU · fp32"


def is_ready(root: Optional[Path] = None) -> bool:
    base = root or runtime_root()
    if not python_path(base).is_file():
        return False
    if not (site_packages(base) / "torch").exists():
        return False
    return source_dir(base).is_dir()


def _remove_torch_packages(root: Optional[Path] = None) -> None:
    """切换 CPU/CUDA 前清掉旧轮子：两个变体版本号相同，pip 会判定已满足而跳过。"""
    target = site_packages(root)
    patterns = [
        "torch-*.dist-info",
        "torchaudio-*.dist-info",
        "nvidia",
        "nvidia-*.dist-info",
        "torch",
        "torchaudio",
    ]
    for pattern in patterns:
        for item in target.glob(pattern):
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                with contextlib.suppress(OSError):
                    item.unlink()


def status(root: Optional[Path] = None) -> Dict[str, Any]:
    base = root or runtime_root()
    state = _read_state(base)
    ready = is_ready(base)
    variant = state.get("variant") if ready else None
    return {
        "ready": ready,
        "variant": variant,
        "python": str(python_path(base)) if ready else "",
        "version": str(state.get("version") or ""),
        "device": device_label(variant) if ready else "",
        "installed_at": state.get("installed_at"),
        "download": tts_common.idle_download(
            bytes=_size_of(base, state),
            expected=EXPECTED_BYTES.get(str(variant or "cpu"), EXPECTED_BYTES["cpu"]),
        ),
    }


# --------------------------------------------------------------------- 下载


def _download(url: str, target: Path, log: Callable[[str], None]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    log(f"下载 {url}")
    with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as handle:
        while True:
            chunk = response.read(1024 * 256)
            if not chunk:
                break
            handle.write(chunk)
    os.replace(part, target)


def _python_archive_urls() -> list[str]:
    override = os.environ.get("MW_TTS_PYTHON_ARCHIVE", "").strip()
    if override:
        return [override]
    machine = platform.machine().lower()
    if sys.platform == "win32":
        arch = "amd64" if machine in ("amd64", "x86_64") else "win32"
        return [
            f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-{arch}.zip"
        ]
    arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
    return [
        "https://github.com/astral-sh/python-build-standalone/releases/latest/download/"
        f"cpython-{PYTHON_VERSION}-{arch}-apple-darwin-install_only.tar.gz"
    ]


def _install_python(root: Path, log: Callable[[str], None]) -> Path:
    """把 Python 3.11 解到 ``root/python``，返回解释器路径。"""
    target = python_path(root)
    if target.is_file():
        return target
    archive_dir = root / "python-download"
    archive_dir.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    for url in _python_archive_urls():
        suffix = ".zip" if url.endswith(".zip") else ".tar.gz"
        archive = archive_dir / f"python-{PYTHON_VERSION}{suffix}"
        try:
            if not archive.is_file():
                _download(url, archive, log)
            destination = root / "python"
            if destination.exists():
                shutil.rmtree(destination, ignore_errors=True)
            if suffix == ".zip":
                with zipfile.ZipFile(archive) as bundle:
                    bundle.extractall(destination)
            else:
                with tarfile.open(archive, "r:gz") as bundle:
                    bundle.extractall(root)
                extracted = root / "python"
                if not extracted.exists():  # install_only 包里带一层 python/ 目录
                    for child in root.iterdir():
                        if child.is_dir() and (child / "bin" / "python3").is_file():
                            child.rename(extracted)
                            break
            if target.is_file():
                _bootstrap_pip(root, log)
                return target
        except Exception as exc:  # noqa: BLE001 - 换下一个镜像源继续试
            errors.append(f"{url}: {exc}")
            log(f"Python 下载失败：{exc}")
    raise TtsRuntimeError(
        "语音运行时下载失败",
        "\n".join(errors) or "没有可用的 Python 发行版下载源",
        status_code=502,
    )


def _ensure_embeddable_paths(root: Path) -> None:
    """Windows 嵌入式发行版有 ``._pth`` 时会忽略 PYTHONPATH，必须把目标目录写进去。"""
    major_minor = "".join(PYTHON_VERSION.split(".")[:2])
    pth = root / "python" / f"python{major_minor}._pth"
    if not pth.is_file():
        return
    content = pth.read_text(encoding="utf-8", errors="ignore")
    lines = [line.strip() for line in content.splitlines()]
    extra = [
        str(site_packages(root)),
        str(source_dir(root)),
        # 子模块只在加载模型时才被 import，漏进 ._pth 会报 No module named 'matcha'
        str(source_dir(root) / "third_party" / "Matcha-TTS"),
        *(["import site"] if "import site" not in lines else []),
    ]
    missing = [item for item in extra if item not in lines]
    if missing:
        pth.write_text(content.rstrip() + "\n" + "\n".join(missing) + "\n", encoding="utf-8")


_PROXY_ENV_KEYS = {
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
}


def _pip_environments(root: Path) -> list[Dict[str, str]]:
    """pip 子进程环境：临时下载放进运行时目录，并优先直连。

    pip 会把所有轮子先下到 ``TEMP`` 再统一安装，按运行时目录算进度的旧写法在
    整个下载阶段都是 0；把临时目录挪进 ``root/tmp`` 后下载字节才算得进去。本机
    开着系统代理时 pip 会继承 ``HTTPS_PROXY`` 走本地代理（实测同一个 torch 轮子
    直连约 8.8MB/s、走代理约 1MB/s），所以先直连、失败再回退到代理环境。
    """
    temp = root / "tmp"
    temp.mkdir(parents=True, exist_ok=True)
    base = dict(os.environ)
    for key in ("TMP", "TEMP", "TMPDIR"):
        base[key] = str(temp)
    base["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    # --target 安装时 pip 看不到 target 里已装的包，会把 torch 等依赖再下一份最新版，
    # 只写个不匹配的 dist-info 留在原地（实测出现 torch 2.15.0 + 实际 2.3.1），
    # 之后 transformers 按错版本判定启用 flex_attention 直接导入失败。放进 PYTHONPATH
    # 让解析器先看到已装版本。
    base["PYTHONPATH"] = os.pathsep.join(
        [item for item in (str(site_packages(root)), base.get("PYTHONPATH", "")) if item]
    )
    direct = {key: value for key, value in base.items() if key not in _PROXY_ENV_KEYS}
    if direct == base:
        return [base]
    return [direct, base]


def pip_index_urls() -> list[str]:
    """索引候选；``MW_TTS_PIP_INDEX`` 设了就只用它（私有 / 内网源按用户意图执行）。"""
    override = os.environ.get("MW_TTS_PIP_INDEX", "").strip()
    return [override] if override else list(PIP_INDEX_URLS)


def _output_tail(proc: subprocess.CompletedProcess, limit: int = 800) -> str:
    text = (proc.stderr or proc.stdout or "").strip()
    return text[-limit:]


def _run_pip(
    command: list[str], root: Path, log: Callable[[str], None]
) -> subprocess.CompletedProcess:
    """先直连、失败再走继承来的代理；临时文件始终落在运行时目录里。"""
    environments = _pip_environments(root)
    proc: Optional[subprocess.CompletedProcess] = None
    for index, env in enumerate(environments):
        proc = subprocess.run(command, capture_output=True, text=True, check=False, env=env)
        if proc.returncode == 0:
            return proc
        if index == 0 and len(environments) > 1:
            log("直连下载失败，改用系统代理重试")
    assert proc is not None
    return proc


def _bootstrap_pip(root: Path, log: Callable[[str], None]) -> None:
    """Windows embeddable 不带 pip，用官方 get-pip 引导；其余发行版自带。"""
    python = python_path(root)
    if sys.platform == "win32":
        _ensure_embeddable_paths(root)
    probe = subprocess.run(
        [str(python), "-m", "pip", "--version"], capture_output=True, text=True, check=False
    )
    if probe.returncode == 0:
        return
    get_pip = root / "python-download" / "get-pip.py"
    _download("https://bootstrap.pypa.io/get-pip.py", get_pip, log)
    proc = _run_pip([str(python), str(get_pip), "--no-warn-script-location"], root, log)
    if proc.returncode != 0:
        raise TtsRuntimeError(
            "pip 引导失败",
            (proc.stderr or proc.stdout or "")[-2000:],
            status_code=502,
        )


def _install_packages(
    root: Path, variant: str, log: Callable[[str], None]
) -> None:
    python = python_path(root)
    target = site_packages(root)
    target.mkdir(parents=True, exist_ok=True)
    torch_index = CUDA_INDEX_URL if variant == "cuda" else CPU_INDEX_URL
    # torch 单独从官方轮子索引装，避免在 Linux 上被 PyPI 的默认 CUDA 轮子顶掉
    command = [
        str(python),
        "-m",
        "pip",
        "install",
        "--no-warn-script-location",
        "--target",
        str(target),
        "--index-url",
        torch_index,
        *((CUDA_PACKAGES if variant == "cuda" else CPU_PACKAGES)),
    ]
    log("pip " + " ".join(command[4:]))
    proc = _run_pip(command, root, log)
    if proc.returncode != 0:
        raise TtsRuntimeError(
            "语音依赖安装失败", _output_tail(proc, 3000), status_code=502
        )
    # 镜像被拒 / 缺包时换下一个源重试；每个源各留一段输出，全灭时报错才看得出是源的问题
    indexes = pip_index_urls()
    failures: list[str] = []
    # openai-whisper 只发 sdist，setup.py 还依赖 pkg_resources；setuptools 81 起已移除，
    # 装新版会让构建阶段直接 ModuleNotFoundError，所以先落一份老版构建工具
    tools = [
        str(python),
        "-m",
        "pip",
        "install",
        "--no-warn-script-location",
        "--upgrade",
        "--target",
        str(target),
        "setuptools<81",
        "wheel",
    ]
    for position, index_url in enumerate(indexes):
        command = [*tools, "--index-url", index_url]
        log("pip " + " ".join(command[4:]))
        proc = _run_pip(command, root, log)
        if proc.returncode == 0:
            break
        failures.append(f"[构建工具 {index_url}]\n{_output_tail(proc)}")
        if position + 1 < len(indexes):
            log(f"{index_url} 不可用，改用 {indexes[position + 1]}")
    else:
        raise TtsRuntimeError(
            "语音依赖安装失败", "\n\n".join(failures)[-4000:], status_code=502
        )
    for position, index_url in enumerate(indexes):
        command = [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-warn-script-location",
            # 构建工具已按上面的版本落到 target（._pth 可导入），隔离环境反而会拉新版 setuptools
            "--no-build-isolation",
            "--target",
            str(target),
            "--index-url",
            index_url,
            *COMMON_PACKAGES,
        ]
        log("pip " + " ".join(command[4:]))
        proc = _run_pip(command, root, log)
        if proc.returncode == 0:
            return
        failures.append(f"[{index_url}]\n{_output_tail(proc)}")
        if position + 1 < len(indexes):
            log(f"{index_url} 不可用，改用 {indexes[position + 1]}")
    raise TtsRuntimeError(
        "语音依赖安装失败", "\n\n".join(failures)[-4000:], status_code=502
    )


def _install_source(root: Path, log: Callable[[str], None]) -> None:
    """官方源码直接拉进运行时目录（Apache-2.0），不 pip 安装。

    ``third_party/Matcha-TTS`` 是 git 子模块，``flow_matching`` 要靠它提供的
    ``matcha`` 包；浅克隆默认不带子模块，漏了会在加载模型时报
    ``ModuleNotFoundError: No module named 'matcha'``。
    """
    target = source_dir(root)
    git = shutil.which("git")
    if target.is_dir() and (target / "cosyvoice").is_dir():
        _init_submodules(git, target, log)
        return
    if target.is_dir():
        return
    if not git:
        raise TtsRuntimeError(
            "缺少 git，无法获取 CosyVoice 源码",
            "可设置 MW_TTS_COSYVOICE_DIR 指向已下载的官方仓库目录",
            status_code=409,
        )
    log(f"拉取 {COSYVOICE_REPO}@{COSYVOICE_REF}")
    proc = subprocess.run(
        [git, "clone", "--depth", "1", "--branch", COSYVOICE_REF,
         "--recurse-submodules", "--shallow-submodules",
         f"https://github.com/{COSYVOICE_REPO}.git", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise TtsRuntimeError(
            "CosyVoice 源码拉取失败",
            (proc.stderr or proc.stdout or "")[-2000:],
            status_code=502,
        )


def _init_submodules(git: Optional[str], target: Path, log: Callable[[str], None]) -> None:
    if (target / "third_party" / "Matcha-TTS" / "matcha").is_dir():
        return
    if not git:
        raise TtsRuntimeError(
            "CosyVoice 子模块缺失",
            "third_party/Matcha-TTS 未拉取，且本机没有 git 可补拉",
            status_code=409,
        )
    log("补齐 CosyVoice 子模块 third_party/Matcha-TTS")
    proc = subprocess.run(
        [git, "-C", str(target), "submodule", "update", "--init", "--recursive", "--depth", "1"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise TtsRuntimeError(
            "CosyVoice 子模块拉取失败",
            (proc.stderr or proc.stdout or "")[-2000:],
            status_code=502,
        )


def _python_version(python: Path) -> str:
    try:
        proc = subprocess.run(
            [str(python), "-c", "import sys; print(sys.version.split()[0])"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        return (proc.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _dedupe_dist_info(target: Path) -> None:
    """清掉 ``pip --target`` 留下的重复元数据。

    ``--target`` 遇到已存在的文件不会覆盖，但会把依赖最新版的 dist-info 照样写进去。
    实测装完依赖后 torch 元数据变成 2.15.0、实际文件还是 2.3.1，transformers 按元数据
    认为支持 flex_attention，导入 qwen2 直接崩。文件是第一次装进去的，所以同名的多个
    dist-info 保留时间最早的那份。
    """
    groups: Dict[str, list[Path]] = {}
    for item in target.glob("*.dist-info"):
        name = ""
        meta = item / "METADATA"
        try:
            for line in meta.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("Name: "):
                    name = line[6:].strip().lower().replace("_", "-")
                    break
        except OSError:
            continue
        if name:
            groups.setdefault(name, []).append(item)
    for items in groups.values():
        if len(items) < 2:
            continue
        items.sort(key=lambda path: path.stat().st_mtime)
        for extra in items[1:]:
            shutil.rmtree(extra, ignore_errors=True)


def _verify_imports(root: Path, log: Callable[[str], None]) -> None:
    """装完先真导入一次：wheel 齐了但 DLL 搜不到时 ``is_ready`` 照样判就绪，
    要等到合成时 worker 才崩，用户只会看到一句看不懂的 shm.dll 报错。"""
    log("验证运行时依赖可导入")
    proc = subprocess.run(
        [
            str(python_path(root)),
            "-c",
            # 连官方源码一起导入：frontend.py 还依赖 whisper/inflect；matcha 来自
            # third_party/Matcha-TTS 子模块，浅克隆漏拉时只有加载模型才会炸
            "import torch, torchaudio, transformers, matcha\n"
            "from cosyvoice.cli.cosyvoice import CosyVoice3\n",
        ],
        capture_output=True,
        check=False,
        env=python_env(root),
        timeout=300,
    )
    if proc.returncode != 0:
        # 按字节读再解码：Windows 上 Python 的报错文本是 GBK，text 模式会打死读取线程
        detail = decode_console(proc.stderr or proc.stdout)[-2000:]
        raise TtsRuntimeError("语音依赖导入失败", detail, status_code=500)


def install(
    variant: str = "cpu",
    on_progress: Optional[Callable[[int, int], None]] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """同步安装；调用方放进线程跑。返回安装后的状态。"""
    if variant not in ("cpu", "cuda"):
        raise TtsRuntimeError("未知的运行时版本", variant, status_code=400)
    if variant == "cuda":
        gpu = probe_device()
        if not gpu["cuda"]:
            raise TtsRuntimeError(
                "没有检测到可用显卡", "请改用 CPU 版运行时", status_code=409
            )
        if gpu["total_mb"] < MIN_CUDA_TOTAL_MB:
            raise TtsRuntimeError(
                "显存不足，建议安装 CPU 版",
                f"检测到 {gpu['total_mb']} MB，CUDA 版至少需要 {MIN_CUDA_TOTAL_MB} MB",
                status_code=409,
            )
    root = runtime_root()
    root.mkdir(parents=True, exist_ok=True)
    log = log or (lambda message: utils.logger.info(f"[TtsRuntime] {message}"))
    previous = str(_read_state(root).get("variant") or "") if is_ready(root) else ""
    if is_ready(root) and previous != variant:
        log(f"切换运行时：{previous or '未知'} → {variant}，移除已安装的 torch 轮子")
        _remove_torch_packages(root)
    expected = EXPECTED_BYTES[variant]
    stop = threading.Event()

    def watch() -> None:
        while not stop.wait(0.8):
            size = _dir_bytes(root)
            # 顺手把体积记进缓存：status 只读缓存，装完不必再为展示扫一遍目录
            _remember_size(root, size)
            if on_progress is not None:
                on_progress(min(99, int(size / max(1, expected) * 100)), expected)

    watcher = threading.Thread(target=watch, name="tts-runtime-progress", daemon=True)
    watcher.start()
    try:
        _install_python(root, log)
        _install_source(root, log)
        _install_packages(root, variant, log)
        _dedupe_dist_info(site_packages(root))
        _verify_imports(root, log)
    finally:
        stop.set()
        watcher.join(timeout=2)
        shutil.rmtree(root / "tmp", ignore_errors=True)

    if not is_ready(root):
        raise TtsRuntimeError(
            "运行时安装后仍不可用", "请查看 .runtime/logs 下的安装日志", status_code=500
        )
    size = _dir_bytes(root)
    _remember_size(root, size)
    state = {
        "variant": variant,
        "python": str(python_path(root)),
        "version": _python_version(python_path(root)),
        "installed_at": tts_common.now(),
        "size_bytes": size,
        "platform": platform.platform(),
    }
    state_path(root).parent.mkdir(parents=True, exist_ok=True)
    state_path(root).write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    if on_progress is not None:
        on_progress(100, expected)
    return status(root)


def _dll_dirs(root: Path) -> list[Path]:
    """Windows 上 mkl / intel-openmp 的 DLL 落在 ``site-packages/Library/bin``，
    不在 ``torch/lib`` 里；不把这个目录放进 PATH，``import torch`` 会因为
    ``torch_cpu.dll`` 找不到 ``mkl_intel_thread.1.dll`` 报「shm.dll 加载失败」。"""
    return [site_packages(root) / "Library" / "bin"]


def python_env(root: Optional[Path] = None) -> Dict[str, str]:
    """worker 子进程环境：site-packages、官方源码与 Matcha 子模块都进 PYTHONPATH。"""
    base = root or runtime_root()
    env = dict(os.environ)
    parts = [
        str(site_packages(base)),
        str(source_dir(base)),
        # flow_matching 依赖子模块里的 matcha 包；官方 README 要求把该目录加进 PYTHONPATH
        str(source_dir(base) / "third_party" / "Matcha-TTS"),
    ]
    existing = env.get("PYTHONPATH", "")
    if existing:
        parts.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    dll_dirs = [item for item in _dll_dirs(base) if item.is_dir()]
    if dll_dirs:
        env["PATH"] = os.pathsep.join([str(item) for item in dll_dirs] + [env.get("PATH", "")])
    env["PYTHONUNBUFFERED"] = "1"
    # 协议是 UTF-8 行分隔 JSON；不在子进程侧固定编码，Windows 会用 cp936 写出中文
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    # 运行时目录里的 python 被挪动过时，避免误加载宿主的 site
    env["PYTHONNOUSERSITE"] = "1"
    return env
