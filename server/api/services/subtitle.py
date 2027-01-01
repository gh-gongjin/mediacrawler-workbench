# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""多语言字幕：本地 Whisper 识别语音，再输出英语、韩语或日语 SRT。

要点：
- 识别用 faster-whisper（CTranslate2）。目标英语时直接用 ``task=translate``
  一步译出英文；韩语/日语则先 ``task=transcribe`` 拿原文，再用 M2M100-418M
  （CTranslate2，MIT 许可）离线翻译，全程不依赖在线 API。
- 有可用的 CUDA 运行库（cublas 12 + cuDNN 9）时识别与翻译走 GPU，否则自动
  回退 CPU int8；是否走 GPU 由 ``MW_SUBTITLE_DEVICE=cuda|cpu|auto`` 控制。
- ``keep_source`` 为真时额外保留识别出的原文（中文素材即 ``<stem>.zh.srt``）。
- 成品写在源文件旁：``<stem>.<lang>.srt``，与 companion 读取 sidecar 字幕的
  约定一致，原视频/音频不动。
- 模型不随字幕任务隐式下载：生成前先查当前模型目录，缺模型时由前端提示用户
  下载，下载目录可在设置页或字幕弹窗里选择。Whisper small 约 500MB、M2M100
  约 450MB，统一放在所选目录的 ``whisper`` 与 ``m2m100-jf-int8`` 子目录，其它
  功能共用同一份权重；切换目录只改变引用，不搬运已有文件。国内网络默认走
  hf-mirror，已设 ``HF_ENDPOINT`` 时尊重用户配置。
- 识别与翻译都是阻塞调用，放在线程里跑，按段回报进度；任务记录落盘，服务重启
  后已写出的字幕收编为完成，没写完的标记中断。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from media_downloader.ffmpeg import ffmpeg_path, ffprobe_path
import paths
from paths import DATA_DIR, RUNTIME_DIR
from tools import utils

from ..schemas.subtitle import (
    SubtitleFileResponse,
    SubtitleStatusResponse,
    SubtitleTask,
    SubtitleTasksResponse,
)
from . import audio_scene, model_settings, notifications, sense_voice

TASKS_PATH = RUNTIME_DIR / "subtitle_tasks.json"
WHISPER_DIR = paths.MODELS_DIR / "whisper"
TRANSLATE_DIR = paths.MODELS_DIR / "m2m100-jf-int8"
SENSE_VOICE_DIR = paths.MODELS_DIR / sense_voice.SENSE_VOICE_DIR_NAME
TMP_DIR = RUNTIME_DIR / "subtitle_tmp"
RESTART_INTERRUPTED = "服务重启，生成已中断"
MAX_CONCURRENT = 1

TRANSLATE_REPO = "JustFrederik/m2m_100_418m_ct2_int8"
TRANSLATE_FILES = ("model.bin", "spm.128k.model", "shared_vocabulary.txt", "config.json")
DIRECT_TARGETS = ("en", "ko", "ja", "zh")
SOURCE_LANGS = ("zh", "en", "ko", "ja")

# 目标语言的中文名，只用于拼大模型提示词
LANG_NAMES = {"zh": "简体中文", "en": "英语", "ko": "韩语", "ja": "日语"}
# 大模型翻译按条批量发：一条一条发既慢又丢上下文，整轨发又会被输出上限截断
LLM_BATCH_SIZE = 20
LLM_TRANSLATE_SYSTEM = (
    "你是专业的影视字幕翻译。用户会给你一个 JSON 对象，其中 lines 是一段按顺序"
    "排列的字幕行，请逐行从{source}翻译成{target}，要求口语自然、术语准确、"
    "保留人名与专有名词的常用译法。只输出 JSON 对象："
    '{{"lines": ["第一行译文", "第二行译文"]}}，行数与顺序必须与输入完全一致；'
    "不要合并或拆分句子，不要输出序号、时间轴、原文或任何解释。"
)

WHISPER_TIERS = ("small", "medium", "large-v3")
WHISPER_TIER_BYTES = {
    "small": 500 * 1024 * 1024,
    "medium": 1600 * 1024 * 1024,
    "large-v3": 3200 * 1024 * 1024,
}
WHISPER_SIZE = os.environ.get("MW_WHISPER_MODEL", "").strip() or "small"
if WHISPER_SIZE not in WHISPER_TIERS:
    WHISPER_SIZE = "small"
WHISPER_EXPECTED_BYTES = WHISPER_TIER_BYTES[WHISPER_SIZE]
TRANSLATE_EXPECTED_BYTES = 470 * 1024 * 1024
DOWNLOAD_TARGETS = ("whisper", "translate", "sense_voice", "all")

_VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".ts", ".avi"}
# 纯音频同样能抽 PCM 交给 Whisper：音乐成品（mp3/flac/m4a 等）可以直接转文字
_AUDIO_SUFFIXES = {".mp3", ".m4a", ".aac", ".flac", ".ape", ".wav", ".ogg", ".opus", ".wma"}
_MEDIA_SUFFIXES = _VIDEO_SUFFIXES | _AUDIO_SUFFIXES

# VAD 主轨之外的补识别：片头战斗声/音乐里的人声会被 Silero VAD 当成噪声整段丢掉，
# 只对这些长空档关 VAD 重跑一遍，再用置信度与复读过滤把真正的幻听挡住。
GAP_FILL_MIN_SECONDS = 4.0
# 转写模式的分段置信度普遍比翻译模式高，翻译要跨语种重写整句，logprob 天然更低：
# 实测同一段中文对白 transcribe 约 -0.3~-0.8，translate 约 -1.0~-1.2，
# 用同一个阈值会把 translate 的真实台词整段挡掉（片头 0-34s 就是这样丢的）。
GAP_FILL_MAX_LOGPROB = -0.9
GAP_FILL_MAX_LOGPROB_TRANSLATE = -1.3
GAP_FILL_MAX_COMPRESSION = 2.4
# 上游 Whisper 的跳过条件是「no_speech 高 且 logprob 低」；no_speech 单独高不否决，
# 否则带伴奏的演唱（实测 no_speech 0.6~0.8、logprob 仍在 -0.9 以上）会被整段挡掉。
# 但模型对幻听也会很自信（实测 no_speech 0.95 / logprob -0.6），所以另留一个极端上限。
GAP_FILL_NO_SPEECH_CEILING = 0.9
# 空档里补出的语音总时长至少要占到空档的这个比例，否则多半是配乐里零星的幻听
GAP_FILL_MIN_SPEECH_RATIO = 0.05
# 空档整段塞给 Whisper 会把长静音摊进 avg_logprob（实测 16.9s 空档里 4.5s 真台词降到 -1.74，
# 被置信度阈值整段挡掉），也会在空档边界把一句话切两半；改成带重叠的短切片再拼回
GAP_FILL_SLICE_SECONDS = 8.0
GAP_FILL_SLICE_OVERLAP = 1.0
GAP_FILL_PAD_SECONDS = 0.75
# 文字提取只求收全内容：演唱会被 VAD 整段判成噪声，补识别再按字幕的置信度地板
# 就会把整首歌词挡掉。宽松模式只放宽置信度与切片，并把空档整段交给模型，
# 复读、压缩率与极端 no_speech 护栏仍然保留，避免把纯配乐解成循环幻听。
# 是否启用先过一遍 YAMNet 演唱判定（audio_scene），纯器乐不享受这层放宽。
PERMISSIVE_MAX_LOGPROB = -1.0
PERMISSIVE_GAP_SLICE_SECONDS = 30.0
# 识别参数向 VideoCaptioner 的实践靠拢：VAD 阈值从默认 0.5 降到 0.4，
# 片头战斗声、音乐里的轻声对白不会被整段判成噪声；词级时间戳交给后处理断句。
VAD_PARAMETERS = {
    "threshold": 0.4,
    "min_silence_duration_ms": 500,
    "speech_pad_ms": 200,
}
TRANSCRIBE_OPTIONS = {
    "beam_size": 5,
    "condition_on_previous_text": False,
    "word_timestamps": True,
    # 显式固定解码阈值，避免 faster-whisper 升级后默认值漂移改变成品
    "log_prob_threshold": -1.0,
    "no_speech_threshold": 0.6,
    "compression_ratio_threshold": 2.4,
}
# 断句与阅读速度：单条字幕按「一行读完」控制，不再用 8 秒硬截断遮长静音。
# 上限参考 VideoCaptioner（CJK 30 字 / 英文 90 字符）与 Netflix 单行规范，
# 按本产品的小窗播放尺寸收紧到 CJK 20 字 / 英文 42 字符。
MAX_CUE_SECONDS = 7.0
MIN_CUE_SECONDS = 0.8
MAX_CUE_CHARS_CJK = 20
MAX_CUE_CHARS_LATIN = 42
CPS_LIMIT_CJK = 9.0
CPS_LIMIT_LATIN = 20.0
CUE_TAIL_PADDING = 0.12
CUE_GAP_SPLIT_SECONDS = 1.2
SENTENCE_END_CHARS = "。！？!?…"
CLAUSE_END_CHARS = "，,、；;：:"


def refresh_model_paths() -> None:
    """设置页改模型目录后同步，避免继续用旧的模块级路径。"""
    global WHISPER_DIR, TRANSLATE_DIR, SENSE_VOICE_DIR
    WHISPER_DIR = paths.MODELS_DIR / "whisper"
    TRANSLATE_DIR = paths.MODELS_DIR / "m2m100-jf-int8"
    SENSE_VOICE_DIR = paths.MODELS_DIR / sense_voice.SENSE_VOICE_DIR_NAME


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


SUBTITLE_DEVICE = os.environ.get("MW_SUBTITLE_DEVICE", "").strip().lower() or "auto"
_CUDA_STATE: Optional[bool] = None
_CUDA_DLL_HANDLES: List[Any] = []


def _cuda_runtime_dirs() -> List[str]:
    """CTranslate2 在 Windows 上要用的 CUDA 运行库目录。

    pip 装的 nvidia-cublas-cu12 / nvidia-cudnn-cu12 会把 DLL 放在
    ``site-packages/nvidia/*/bin``，这些目录不在 PATH 上；装了 CUDA Toolkit
    的机器则在 ``CUDA_PATH\\bin`` 与 toolkit 的 ``v12.x\\bin``。全部收进来，
    一个都找不到时由调用方回退 CPU。
    """
    if os.name != "nt":
        return []
    folders: List[Path] = []
    try:
        import sysconfig

        purelib = sysconfig.get_paths().get("purelib")
        if purelib:
            folders.extend(
                Path(purelib) / "nvidia" / name / "bin" for name in ("cublas", "cudnn")
            )
    except (KeyError, OSError):
        pass
    cuda_home = os.environ.get("CUDA_PATH", "").strip()
    if cuda_home:
        folders.append(Path(cuda_home) / "bin")
    toolkit = Path("C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA")
    with contextlib.suppress(OSError):
        folders.extend(item / "bin" for item in sorted(toolkit.glob("v12*")))
    resolved: List[str] = []
    seen = set()
    for folder in folders:
        text = str(folder)
        if text.lower() in seen or not folder.is_dir():
            continue
        seen.add(text.lower())
        resolved.append(text)
    return resolved


def cuda_ready() -> bool:
    """按 CTranslate2 前向的真实需求判断能否用 GPU。

    有 NVIDIA 驱动不代表能跑：CTranslate2 4.x 还要 cublas64_12.dll 与
    cuDNN 9，缺任何一个都会在建模型成功、真正推理时报
    ``Library cublas64_12.dll is not found``。所以这里把 DLL 逐个加载确认。
    """
    global _CUDA_STATE
    if _CUDA_STATE is not None:
        return _CUDA_STATE
    if SUBTITLE_DEVICE == "cpu":
        _CUDA_STATE = False
        return False
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() <= 0:
            _CUDA_STATE = False
            return False
    except Exception:  # noqa: BLE001 - 没有 GPU 或组件缺失都按 CPU 处理
        _CUDA_STATE = False
        return False
    if os.name != "nt":
        _CUDA_STATE = True
        return True
    dirs = _cuda_runtime_dirs()
    if dirs:
        os.environ["PATH"] = os.pathsep.join(dirs + [os.environ.get("PATH", "")])
        for folder in dirs:
            with contextlib.suppress(OSError):
                os.add_dll_directory(folder)
    import ctypes

    for name in ("cublas64_12.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll"):
        try:
            _CUDA_DLL_HANDLES.append(ctypes.WinDLL(name))
        except OSError:
            utils.logger.info(f"[Subtitle] 未找到 {name}，语音识别仍用 CPU")
            _CUDA_STATE = False
            return False
    _CUDA_STATE = True
    return True


def _dir_bytes(folder: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(folder):
            for name in files:
                with contextlib.suppress(OSError):
                    total += (Path(root) / name).stat().st_size
    except OSError:
        pass
    return total


def _whisper_tier_dir(size: str) -> Path:
    return WHISPER_DIR / f"models--Systran--faster-whisper-{size}"


def _whisper_tier_bytes(size: str) -> int:
    folder = _whisper_tier_dir(size)
    if folder.is_dir():
        return _dir_bytes(folder)
    # 兼容早期把权重直接平铺在 whisper/ 下的目录
    return _dir_bytes(WHISPER_DIR) if size == WHISPER_SIZE else 0


def _target_expected_bytes(folder: Path, size: str) -> int:
    if folder == WHISPER_DIR:
        return WHISPER_TIER_BYTES[size]
    if folder == SENSE_VOICE_DIR:
        return sense_voice.SENSE_VOICE_EXPECTED_BYTES
    return TRANSLATE_EXPECTED_BYTES


def _target_bytes(folder: Path, size: str) -> int:
    if folder == WHISPER_DIR:
        return _whisper_tier_bytes(size)
    return _dir_bytes(folder)


def srt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def format_srt(segments: List[Tuple[float, float, str]]) -> str:
    blocks = []
    for start, end, text in segments:
        text = text.strip()
        if not text:
            continue
        blocks.append(
            f"{len(blocks) + 1}\n{srt_timestamp(start)} --> {srt_timestamp(end)}\n{text}\n"
        )
    return "\n".join(blocks)


def subtitle_path(video: Path, lang: str) -> Path:
    return video.with_suffix(f".{lang}.srt")


def parse_llm_translation(reply: str, expected: int) -> Optional[List[str]]:
    """把大模型回复解析成等长的译文列表；格式不对或条数不符就返回 None。

    模型偶尔会裹一层 ```json 代码块、把 lines 塞进别的键，或者自作主张合并句子。
    这类回复一旦写进 SRT 就是整轨错位，宁可判失败让调用方回退，也不硬凑。
    """
    text = str(reply or "").strip()
    if not text:
        return None
    # 去掉 markdown 代码围栏（模型常见的手滑）
    fence = re.match(r"^```[a-zA-Z]*\s*(.*?)\s*```$", text, flags=re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if isinstance(data, dict):
        # 只认 lines，别把 {"translations": [...], "note": "..."} 这类当成结果
        data = data.get("lines")
    if not isinstance(data, list) or len(data) != expected:
        return None
    lines: List[str] = []
    for item in data:
        if not isinstance(item, str):
            return None
        lines.append(item.strip())
    return lines


class SubtitleError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class SubtitleCanceled(Exception):
    """调用方主动取消（排队/识别途中），由外层任务记成 canceled。"""


# 老名字保留给已有调用点与测试
_Canceled = SubtitleCanceled


class SubtitleManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, asyncio.Task] = {}
        self._procs: Dict[str, asyncio.subprocess.Process] = {}
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT)
        self._model: Any = None
        self._model_size: Optional[str] = None
        self._asr_device: Optional[str] = None
        self._translator: Any = None
        self._sp: Any = None
        self.model_ready = False
        self._whisper_ready: Optional[bool] = None
        self._whisper_tiers_ready: Dict[str, bool] = {}
        self._model_download: Dict[str, Any] = {
            "status": "idle",
            "target": "all",
            "progress": 0,
            "bytes": 0,
            "expected_bytes": 0,
            "error": None,
            "finished_at": None,
        }
        self.translate_model_ready = self._translate_files_ready()
        self._load()

    def has_active_tasks(self) -> bool:
        return any(
            task.get("status") in ("queued", "processing") for task in self._tasks.values()
        )

    def is_downloading(self) -> bool:
        return self._model_download.get("status") == "downloading"

    @staticmethod
    def _probe_whisper_files(size: Optional[str] = None) -> bool:
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        try:
            from faster_whisper.utils import download_model
        except ImportError:
            return False
        try:
            download_model(size or WHISPER_SIZE, cache_dir=str(WHISPER_DIR), local_files_only=True)
        except Exception:
            return False
        return True

    def _whisper_files_ready(self, size: Optional[str] = None) -> bool:
        tier = size or WHISPER_SIZE
        if tier == WHISPER_SIZE and self._whisper_ready is not None:
            return bool(self._whisper_ready)
        cache = getattr(self, "_whisper_tiers_ready", None)
        if cache is None:
            cache = self._whisper_tiers_ready = {}
        if tier not in cache:
            cache[tier] = self._probe_whisper_files(tier)
        return cache[tier]

    def apply_models_dir(self) -> None:
        """模型目录变更后刷新路径并释放已加载的旧权重。"""
        refresh_model_paths()
        self._model = None
        self._model_size = None
        self._translator = None
        self._sp = None
        self._whisper_ready = None
        self._whisper_tiers_ready = {}
        self.model_ready = False
        self.translate_model_ready = self._translate_files_ready()
        sense_voice.release()

    def _device_plan(self) -> Tuple[str, str]:
        """识别用哪套设备：探测一次并记住，GPU 加载失败时改回 CPU。"""
        device = getattr(self, "_asr_device", None)
        if device is None:
            device = "cuda" if cuda_ready() else "cpu"
            self._asr_device = device
        return device, ("float16" if device == "cuda" else "int8")

    def model_status(self) -> Dict[str, Any]:
        return {
            "models_dir": str(paths.MODELS_DIR),
            "device": self._device_plan()[0],
            "whisper": {
                "ready": self._whisper_files_ready(),
                "bytes": _whisper_tier_bytes(WHISPER_SIZE),
                "expected_bytes": WHISPER_EXPECTED_BYTES,
                "size": WHISPER_SIZE,
            },
            "whisper_tiers": [
                {
                    "size": size,
                    "ready": self._whisper_files_ready(size),
                    "bytes": _whisper_tier_bytes(size),
                    "expected_bytes": WHISPER_TIER_BYTES[size],
                }
                for size in WHISPER_TIERS
            ],
            "translate": {
                "ready": self._translate_files_ready(),
                "bytes": _dir_bytes(TRANSLATE_DIR),
                "expected_bytes": TRANSLATE_EXPECTED_BYTES,
            },
            "sense_voice": {
                "ready": sense_voice.files_ready(),
                "runtime": sense_voice.runtime_ready(),
                "bytes": _dir_bytes(SENSE_VOICE_DIR),
                "expected_bytes": sense_voice.SENSE_VOICE_EXPECTED_BYTES,
            },
            "download": dict(self._model_download),
        }

    def start_model_download(self, target: str = "all", model: Optional[str] = None) -> Dict[str, Any]:
        # 允许逗号分隔的精确子集（如 "sense_voice,whisper"）：前端按缺哪几个下哪几个，
        # 用 all 会把用不上的模型也拉下来
        wanted = {part.strip() for part in str(target).split(",") if part.strip()}
        if not wanted or not wanted <= set(DOWNLOAD_TARGETS):
            raise SubtitleError("不支持的下载目标", status_code=400)
        size = model or WHISPER_SIZE
        if size not in WHISPER_TIERS:
            raise SubtitleError("不支持的语音模型档位", status_code=400)
        if self._model_download.get("status") == "downloading":
            raise SubtitleError("模型正在下载，请稍候", status_code=409)
        dirs: List[Path] = []
        if wanted & {"whisper", "all"} and not self._whisper_files_ready(size):
            dirs.append(WHISPER_DIR)
        if wanted & {"translate", "all"} and not self._translate_files_ready():
            dirs.append(TRANSLATE_DIR)
        if wanted & {"sense_voice", "all"} and not sense_voice.files_ready():
            dirs.append(SENSE_VOICE_DIR)
        if not dirs:
            return self.model_status()
        expected = sum(_target_expected_bytes(folder, size) for folder in dirs)
        self._model_download = {
            "status": "downloading",
            "target": target,
            "model": size,
            "progress": 0,
            "bytes": 0,
            "expected_bytes": expected,
            "error": None,
            "finished_at": None,
        }
        # 先取一份启动瞬间的状态再拉起线程，避免瞬间完成的下载让响应变成 completed
        snapshot = self.model_status()
        worker = threading.Thread(
            target=self._download_worker, args=(target, dirs), daemon=True
        )
        worker.start()
        return snapshot

    def _monitor_download(self, dirs: List[Path], stop: threading.Event) -> None:
        size = str(self._model_download.get("model") or WHISPER_SIZE)
        expected = sum(_target_expected_bytes(folder, size) for folder in dirs)
        state = self._model_download
        while not stop.wait(0.8):
            total = sum(_target_bytes(folder, size) for folder in dirs)
            state["bytes"] = total
            state["progress"] = min(99, int(total / expected * 100)) if expected else 0

    def _download_worker(self, target: str, dirs: List[Path]) -> None:
        state = self._model_download
        stop = threading.Event()
        monitor = threading.Thread(
            target=self._monitor_download, args=(dirs, stop), daemon=True
        )
        monitor.start()
        try:
            if WHISPER_DIR in dirs:
                self._download_whisper()
            if TRANSLATE_DIR in dirs:
                self._download_translate_files()
            if SENSE_VOICE_DIR in dirs:
                sense_voice.download(SENSE_VOICE_DIR)
            self._whisper_ready = None
            self._whisper_tiers_ready = {}
            self.translate_model_ready = self._translate_files_ready()
            size = str(self._model_download.get("model") or WHISPER_SIZE)
            state.update(
                status="completed",
                progress=100,
                bytes=sum(_target_bytes(folder, size) for folder in dirs),
                error=None,
                finished_at=_now(),
            )
            utils.logger.info("[Subtitle] 模型下载完成: %s", target)
        except Exception as exc:  # noqa: BLE001 - 下载失败要把原因带回前端
            message = getattr(exc, "message", "") or str(exc) or "模型下载失败"
            state.update(status="failed", error=message, finished_at=_now())
            utils.logger.warning(f"[Subtitle] 模型下载失败 {target}: {exc}")
        finally:
            stop.set()
            monitor.join(timeout=2)

    def _download_whisper(self) -> None:
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        try:
            from faster_whisper.utils import download_model
        except ImportError as exc:
            raise SubtitleError(
                "缺少语音识别组件 faster-whisper，请先安装依赖",
                status_code=500,
            ) from exc
        size = str(self._model_download.get("model") or WHISPER_SIZE)
        if size not in WHISPER_TIERS:
            size = WHISPER_SIZE
        try:
            download_model(size, cache_dir=str(WHISPER_DIR))
        except Exception as exc:  # noqa: BLE001
            raise SubtitleError(
                "语音模型下载失败，请检查网络后重试",
                str(exc)[-500:],
                status_code=500,
            ) from exc

    def _download_translate_files(self) -> None:
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        try:
            from huggingface_hub import hf_hub_download
        except ImportError as exc:
            raise SubtitleError(
                "缺少模型下载组件 huggingface_hub，请先安装依赖",
                status_code=500,
            ) from exc
        TRANSLATE_DIR.mkdir(parents=True, exist_ok=True)
        for name in TRANSLATE_FILES:
            if (TRANSLATE_DIR / name).is_file():
                continue
            try:
                hf_hub_download(
                    repo_id=TRANSLATE_REPO,
                    filename=name,
                    local_dir=str(TRANSLATE_DIR),
                )
            except Exception as exc:  # noqa: BLE001 - 下载失败要给可读原因
                raise SubtitleError(
                    "翻译模型下载失败，请检查网络后重试",
                    str(exc)[-500:],
                    status_code=500,
                ) from exc

    # ------------------------------------------------------------------ 存储

    def _load(self) -> None:
        try:
            with open(TASKS_PATH, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, list):
            return
        for item in data:
            if not isinstance(item, dict) or not str(item.get("id") or "").strip():
                continue
            item.pop("_cancel", None)
            if "target" not in item:
                legacy = str(item.pop("mode", "") or "")
                item["target"] = "en" if legacy in ("", "en", "bilingual") else legacy
                item["keep_source"] = legacy == "bilingual"
            item["keep_source"] = bool(item.get("keep_source"))
            if item["target"] not in DIRECT_TARGETS:
                item["target"] = "en"
            if item.get("status") in ("processing", "queued"):
                source = Path(str(item.get("source_path") or ""))
                target_file = subtitle_path(source, item["target"])
                # 目标文件在就算跑完；保留原文时把已写出的任意一种原文也收编进来
                source_files = [
                    subtitle_path(source, lang)
                    for lang in SOURCE_LANGS
                    if lang != item["target"] and subtitle_path(source, lang).is_file()
                ] if item["keep_source"] else []
                if source.is_file() and target_file.is_file():
                    item["status"] = "completed"
                    item["progress"] = 100
                    item["outputs"] = [path.name for path in source_files] + [target_file.name]
                    item["error"] = None
                else:
                    item["status"] = "failed"
                    item["error"] = RESTART_INTERRUPTED
                item["stage"] = ""
                item["finished_at"] = item.get("finished_at") or _now()
            self._tasks[str(item["id"])] = item

    def _persist(self) -> None:
        payload = [
            {k: v for k, v in task.items() if k != "_cancel"}
            for task in self._tasks.values()
        ]
        TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(TASKS_PATH, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)

    def _public(self, task: Dict[str, Any]) -> SubtitleTask:
        return SubtitleTask(
            id=task["id"],
            source_ref=task.get("source_ref") or "",
            title=task.get("title") or "",
            filename=task.get("filename") or "",
            target=task.get("target") or "en",
            keep_source=bool(task.get("keep_source")),
            fast=bool(task.get("fast")),
            high_quality=bool(task.get("high_quality")),
            model=task.get("model") or WHISPER_SIZE,
            status=task.get("status") or "queued",
            stage=task.get("stage") or "",
            progress=int(task.get("progress") or 0),
            duration=float(task.get("duration") or 0),
            outputs=list(task.get("outputs") or []),
            error=task.get("error"),
            created_at=task.get("created_at") or _now(),
            finished_at=task.get("finished_at"),
        )

    def list_tasks(self, source_ref: Optional[str] = None) -> SubtitleTasksResponse:
        tasks = sorted(
            self._tasks.values(),
            key=lambda item: str(item.get("created_at") or ""),
            reverse=True,
        )
        if source_ref:
            tasks = [item for item in tasks if item.get("source_ref") == source_ref]
        return SubtitleTasksResponse(tasks=[self._public(item) for item in tasks])

    def get_task(self, task_id: str) -> SubtitleTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise SubtitleError("字幕任务不存在", status_code=404)
        return self._public(task)

    def _current_task(self, source_ref: str) -> Optional[Dict[str, Any]]:
        candidates = [
            task for task in self._tasks.values()
            if task.get("source_ref") == source_ref
            and task.get("status") in ("queued", "processing")
        ]
        if candidates:
            return max(candidates, key=lambda item: str(item.get("created_at") or ""))
        done = [
            task for task in self._tasks.values()
            if task.get("source_ref") == source_ref and task.get("status") == "completed"
        ]
        if done:
            return max(done, key=lambda item: str(item.get("created_at") or ""))
        return None

    # ------------------------------------------------------------------ 来源

    def _media_path(self, ref: str) -> Path:
        raw = str(ref or "").strip()
        parts = Path(raw).parts
        if (
            not raw
            or raw.startswith(("/", "\\"))
            or Path(raw).is_absolute()
            or Path(raw).drive
            or ".." in parts
        ):
            raise SubtitleError("文件路径不合法", status_code=403)
        if parts and parts[0] == "data":
            raw = Path(*parts[1:]).as_posix()
        path = (DATA_DIR / raw).resolve()
        try:
            path.relative_to(DATA_DIR.resolve())
        except ValueError as exc:
            raise SubtitleError("文件路径不合法", status_code=403) from exc
        if not path.is_file():
            raise SubtitleError("文件已被移动或删除", status_code=404)
        if path.suffix.lower() not in _MEDIA_SUFFIXES:
            raise SubtitleError("只支持给音视频文件生成字幕", status_code=400)
        return path

    def existing_langs(self, ref: str) -> List[str]:
        """源文件旁已有的字幕语种，只做文件存在性检查，不探测媒体。"""
        try:
            path = self._media_path(ref)
        except SubtitleError:
            return []
        return [
            lang for lang in ("zh", "en", "ko", "ja") if subtitle_path(path, lang).is_file()
        ]

    @staticmethod
    def _title(path: Path) -> str:
        stem = path.stem
        parent = path.parent.name
        if parent and stem.lower() in ("video", "video-durl"):
            return parent
        return stem

    def _probe(self, path: Path) -> Dict[str, Any]:
        probe = ffprobe_path()
        if not probe:
            return {}
        cmd = [
            probe, "-v", "error",
            "-show_entries", "stream=codec_type:format=duration",
            "-of", "json", str(path),
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=30, creationflags=_flags())
            data = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            return {}
        try:
            duration = float((data.get("format") or {}).get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0.0
        return {
            "duration": round(duration, 3),
            "has_audio": any(
                stream.get("codec_type") == "audio" for stream in data.get("streams") or []
            ),
        }

    def status(self, ref: str) -> SubtitleStatusResponse:
        path = self._media_path(ref)
        info = self._probe(path)
        existing = self._current_task(ref)
        return SubtitleStatusResponse(
            path=ref,
            duration=float(info.get("duration") or 0),
            has_en=subtitle_path(path, "en").is_file(),
            has_zh=subtitle_path(path, "zh").is_file(),
            has_ko=subtitle_path(path, "ko").is_file(),
            has_ja=subtitle_path(path, "ja").is_file(),
            models_dir=str(paths.MODELS_DIR),
            model_ready=self._whisper_files_ready() or sense_voice.files_ready(),
            translate_model_ready=self._translate_files_ready(),
            task=self._public(existing) if existing else None,
        )

    def read_file(self, ref: str, lang: str) -> SubtitleFileResponse:
        path = subtitle_path(self._media_path(ref), lang)
        if not path.is_file():
            raise SubtitleError("字幕文件不存在，请先生成", status_code=404)
        try:
            content = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise SubtitleError("字幕文件读取失败", str(exc), status_code=500) from exc
        return SubtitleFileResponse(path=ref, lang=lang, content=content)  # type: ignore[arg-type]

    def download_path(self, ref: str, lang: str) -> Path:
        path = subtitle_path(self._media_path(ref), lang)
        if not path.is_file():
            raise SubtitleError("字幕文件不存在，请先生成", status_code=404)
        return path

    def resolve_video(self, ref: str) -> Path:
        """把数据目录内的音视频相对路径解析成绝对路径（口径与字幕一致）。"""
        return self._media_path(ref)

    def probe_path(self, path: Path) -> Dict[str, Any]:
        """探测任意本地媒体的时长与是否有音轨，供文字提取等旁路复用。"""
        return self._probe(path)

    async def transcribe_cues(
        self,
        ref: str,
        on_progress: Optional[Callable[[str, int], None]] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
    ) -> Tuple[str, List[Tuple[float, float, str]], float]:
        """只做语音识别、不写字幕，给 AI 摘要等下游功能复用同一套识别链路。

        与字幕任务共用同一个并发槽位与模型实例，避免两条链路同时识别把显存/CPU
        打满；模型缺失时明确让用户先下载，绝不隐式拉取权重。
        """
        return await self.transcribe_path(
            self._media_path(ref), on_progress, should_cancel
        )

    async def transcribe_path(
        self,
        path: Path,
        on_progress: Optional[Callable[[str, int], None]] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
        permissive: bool = False,
        prose: bool = False,
    ) -> Tuple[str, List[Tuple[float, float, str]], float]:
        """按绝对路径做同一套识别；链接下载的成品不在数据目录相对路径口径内。

        ``permissive`` 给文字提取用：确认音频里有人声演唱时，放宽空档补识别的
        置信度地板并整段解码，尽量收全歌词；纯器乐或判定不可用则保持严格阈值，
        字幕仍用更严的置信度地板。``prose`` 同样给文字提取用，断句只按标点与
        自然停顿，不套字幕的一行字数上限。
        """
        # 两套引擎任一就绪即可识别；SenseVoice 在时不必先下载 Whisper
        sense_voice_ready = await asyncio.to_thread(sense_voice.available)
        if not sense_voice_ready and not await asyncio.to_thread(
            self._whisper_files_ready, WHISPER_SIZE
        ):
            raise SubtitleError(
                "语音识别模型未下载，请先在字幕窗口下载模型",
                detail="whisper",
                status_code=409,
            )
        if not ffmpeg_path():
            raise SubtitleError("缺少音视频处理组件，无法提取音轨", status_code=500)
        info = await asyncio.to_thread(self._probe, path)
        if info and not info.get("has_audio"):
            raise SubtitleError("这个文件没有音轨，无法语音识别", status_code=400)
        task: Dict[str, Any] = {
            "id": f"asr_{uuid.uuid4().hex[:10]}",
            "source_path": str(path),
            "duration": float(info.get("duration") or 0),
            "progress": 0,
        }
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        wav = TMP_DIR / f"{task['id']}.wav"
        try:
            async with self._semaphore:
                if should_cancel and should_cancel():
                    raise _Canceled()
                await self._extract_audio(task, wav)
                if on_progress:
                    on_progress("extracting", 5)
                if should_cancel and should_cancel():
                    raise _Canceled()
                if not sense_voice_ready:
                    await asyncio.to_thread(self._load_model, WHISPER_SIZE)
                if on_progress:
                    on_progress("transcribing", 10)
                if should_cancel and should_cancel():
                    raise _Canceled()
                future = asyncio.create_task(
                    asyncio.to_thread(
                        self._whisper_pass,
                        task,
                        wav,
                        "transcribe",
                        "transcribing",
                        10,
                        95,
                        permissive=permissive,
                        prose=prose,
                    )
                )
                while not future.done():
                    await asyncio.sleep(0.8)
                    if on_progress:
                        on_progress(
                            "transcribing",
                            max(10, min(95, int(task.get("progress") or 10))),
                        )
                language, cues = await future
        finally:
            with contextlib.suppress(OSError):
                wav.unlink()
        if not cues:
            raise SubtitleError("没有识别到任何语音内容", status_code=400)
        return language, cues, float(task.get("duration") or 0)

    # ------------------------------------------------------------------ 启动

    async def generate(
        self,
        ref: str,
        target: str,
        keep_source: bool = False,
        model: Optional[str] = None,
        fast: bool = False,
        high_quality: bool = False,
    ) -> SubtitleTask:
        path = self._media_path(ref)
        if target not in DIRECT_TARGETS:
            raise SubtitleError("不支持的字幕语言", status_code=400)
        size = model or WHISPER_SIZE
        if size not in WHISPER_TIERS:
            raise SubtitleError("不支持的语音模型档位", status_code=400)
        fast = bool(fast)
        if fast and target != "en":
            raise SubtitleError("快速模式只支持英语字幕", status_code=400)
        # 英文轨由 Whisper 直接译出，没有「换翻译引擎」这回事；其余目标才谈得上选引擎
        high_quality = bool(high_quality) and target != "en"
        # 快速模式就是「只出英文」：没有原文轨，保留原文无从谈起
        keep_source = bool(keep_source) and not fast
        running = [
            task for task in self._tasks.values()
            if task.get("source_ref") == ref
            and task.get("status") in ("queued", "processing")
            and task.get("target") == target
            and bool(task.get("keep_source")) == keep_source
            and str(task.get("model") or WHISPER_SIZE) == size
            and bool(task.get("fast")) == fast
            and bool(task.get("high_quality")) == high_quality
        ]
        if running:
            return self._public(running[0])
        # 转写轨可以由 SenseVoice 单独承担；英文轨的整句翻译仍必须用 Whisper，
        # 所以 target=en 时不受这条豁免保护
        whisper_ready = await asyncio.to_thread(self._whisper_files_ready, size)
        if not whisper_ready and (
            target == "en" or not await asyncio.to_thread(sense_voice.available)
        ):
            raise SubtitleError(
                "语音识别模型未下载，请先在字幕窗口下载模型",
                detail="whisper",
                status_code=409,
            )
        if high_quality:
            # 走大模型就不需要本地翻译模型；但配置没备好要当场说清楚，
            # 不能等识别跑完二十多分钟才在翻译阶段失败
            try:
                model_settings.resolve_settings()
            except model_settings.ModelSettingsError as exc:
                raise SubtitleError(
                    "大模型翻译未配置，请先在「设置 · 模型服务」里填好服务商与密钥",
                    exc.message,
                    status_code=409,
                ) from exc
        elif target != "en" and not self._translate_files_ready():
            raise SubtitleError(
                "翻译模型未下载，请先在字幕窗口下载模型",
                detail="translate",
                status_code=409,
            )
        if not ffmpeg_path():
            raise SubtitleError("缺少音视频处理组件，无法提取音轨", status_code=500)
        info = await asyncio.to_thread(self._probe, path)
        if info and not info.get("has_audio"):
            raise SubtitleError("这个文件没有音轨，无法语音识别", status_code=400)
        task_id = f"st_{uuid.uuid4().hex[:10]}"
        task: Dict[str, Any] = {
            "id": task_id,
            "source_ref": ref,
            "source_path": str(path),
            "title": self._title(path),
            "filename": path.name,
            "target": target,
            "keep_source": keep_source,
            "fast": fast,
            "high_quality": high_quality,
            "model": size,
            "status": "queued",
            "stage": "",
            "progress": 0,
            "duration": float(info.get("duration") or 0),
            "outputs": [],
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id))
        return self._public(task)

    async def cancel(self, task_id: str) -> SubtitleTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise SubtitleError("字幕任务不存在", status_code=404)
        if task.get("status") not in ("queued", "processing"):
            return self._public(task)
        task["_cancel"] = True
        proc = self._procs.get(task_id)
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        runner = self._runners.get(task_id)
        if runner is not None and not runner.done():
            # 识别线程不能被强杀，只能等它跑到下一段时自查取消标记；
            # 排队中的任务没有线程在跑，直接取消协程即可。
            if task.get("status") == "queued":
                runner.cancel()
        return self._public(task)

    # ------------------------------------------------------------------ 执行

    async def _run(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        async with self._semaphore:
            if task.pop("_cancel", False):
                task["status"] = "canceled"
                task["error"] = "已取消生成"
                task["finished_at"] = _now()
                self._persist()
                return
            task["status"] = "processing"
            self._persist()
            wav = TMP_DIR / f"{task_id}.wav"
            try:
                await self._extract_audio(task, wav)
                self._check_cancel(task)
                task["stage"] = "loading_model"
                task["progress"] = 3
                self._persist()
                # SenseVoice 就绪时转写轨不用 Whisper，只有英文翻译轨才按需加载；
                # 这里先加载会让「只下了 SenseVoice」的用户被挡在门外
                if not await asyncio.to_thread(sense_voice.available):
                    await asyncio.to_thread(self._load_model, task.get("model"))
                self._check_cancel(task)
                segments = await asyncio.to_thread(self._recognize, task, wav)
                self._check_cancel(task)
                task["stage"] = "writing"
                task["progress"] = 97
                self._persist()
                outputs = self._write_outputs(task, segments)
                task["outputs"] = outputs
                task["progress"] = 100
                task["stage"] = ""
                task["status"] = "completed"
                task["finished_at"] = _now()
                self._persist()
                notifications.emit(
                    type="subtitle.completed",
                    category="download",
                    level="good",
                    title_key="notification.subtitleCompleted.title",
                    title_params={
                        "title": str(task.get("title") or ""),
                        "platform": "local",
                    },
                    body_key="notification.subtitleCompleted.body",
                    body_params={"title": str(task.get("title") or "")},
                    dedupe_key=f"subtitle:{task_id}:completed",
                    action={"kind": "library", "ref": str(task.get("source_ref") or "")},
                    origin="manual",
                    toast=True,
                )
            except (_Canceled, asyncio.CancelledError):
                task["status"] = "canceled"
                task["error"] = "已取消生成"
                task["stage"] = ""
                task["finished_at"] = _now()
                self._persist()
            except Exception as exc:  # noqa: BLE001
                utils.logger.warning(f"[Subtitle] 生成失败 {task_id}: {exc}")
                task["status"] = "failed"
                task["error"] = getattr(exc, "message", "") or str(exc) or "生成失败"
                task["stage"] = ""
                task["finished_at"] = _now()
                self._persist()
                notifications.emit(
                    type="subtitle.failed",
                    category="download",
                    level="bad",
                    title_key="notification.subtitleFailed.title",
                    title_params={
                        "title": str(task.get("title") or ""),
                        "platform": "local",
                    },
                    body_key="notification.subtitleFailed.body",
                    body_params={},
                    detail=str(exc) or "",
                    dedupe_key=f"subtitle:{task_id}:failed",
                    action={"kind": "library", "ref": str(task.get("source_ref") or "")},
                    origin="manual",
                    toast=True,
                )
            finally:
                with contextlib.suppress(OSError):
                    wav.unlink()
                self._procs.pop(task_id, None)
                self._runners.pop(task_id, None)

    @staticmethod
    def _check_cancel(task: Dict[str, Any]) -> None:
        if task.get("_cancel"):
            raise _Canceled()

    async def _extract_audio(self, task: Dict[str, Any], wav: Path) -> None:
        task["stage"] = "extracting"
        task["progress"] = 1
        self._persist()
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        cmd = [
            ffmpeg_path() or "ffmpeg",
            "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-i", str(task["source_path"]),
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(wav),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=_flags(),
            )
        except OSError as exc:
            raise SubtitleError("音轨提取失败", str(exc), status_code=500) from exc
        self._procs[str(task["id"])] = proc
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=600)
        except asyncio.TimeoutError as exc:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            raise SubtitleError("音轨提取超时", status_code=500) from exc
        self._check_cancel(task)
        if proc.returncode != 0 or not wav.is_file() or wav.stat().st_size <= 44:
            raise SubtitleError(
                "音轨提取失败",
                stderr.decode("utf-8", "ignore")[-500:],
                status_code=500,
            )

    def _load_model(self, size: Optional[str] = None) -> None:
        size = size if size in WHISPER_TIERS else WHISPER_SIZE
        if self._model is not None and getattr(self, "_model_size", None) == size:
            return
        # huggingface_hub 在导入时读 HF_ENDPOINT，必须先设好默认镜像再导包
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise SubtitleError(
                "缺少语音识别组件 faster-whisper，请先安装依赖",
                status_code=500,
            ) from exc
        if not self._whisper_files_ready(size):
            raise SubtitleError(
                "语音识别模型未下载，请先下载模型",
                detail="whisper",
                status_code=409,
            )
        def build(device: str, compute_type: str) -> Any:
            return WhisperModel(
                size,
                device=device,
                compute_type=compute_type,
                cpu_threads=min(8, os.cpu_count() or 4),
                download_root=str(WHISPER_DIR),
                local_files_only=True,
            )

        device, compute_type = self._device_plan()
        try:
            try:
                self._model = build(device, compute_type)
            except Exception as exc:  # noqa: BLE001 - GPU 不可用就回退 CPU
                if device != "cuda":
                    raise
                utils.logger.warning(f"[Subtitle] GPU 识别不可用，回退 CPU: {exc}")
                self._asr_device = "cpu"
                device, compute_type = "cpu", "int8"
                self._model = build(device, compute_type)
            self._model_size = size
        except Exception as exc:  # noqa: BLE001 - 模型加载失败要给可读原因
            self._model = None
            self._model_size = None
            raise SubtitleError(
                "语音模型加载失败，请重新下载模型后再试",
                str(exc)[-500:],
                status_code=500,
            ) from exc
        self.model_ready = True
        utils.logger.info(f"[Subtitle] Whisper 模型就绪: {size} ({device}/{compute_type})")

    @staticmethod
    def _strip_lang_tokens(tokens: List[str]) -> List[str]:
        return [
            token for token in tokens
            if not (token.startswith("__") and token.endswith("__"))
        ]

    @staticmethod
    def _translate_files_ready() -> bool:
        return all((TRANSLATE_DIR / name).is_file() for name in TRANSLATE_FILES)

    def _load_translator(self) -> None:
        if self._translator is not None:
            return
        try:
            from ctranslate2 import Translator
            from sentencepiece import SentencePieceProcessor
        except ImportError as exc:
            raise SubtitleError(
                "缺少文本翻译组件 ctranslate2/sentencepiece，请先安装依赖",
                status_code=500,
            ) from exc
        if not self._translate_files_ready():
            raise SubtitleError(
                "翻译模型未下载，请先下载模型",
                detail="translate",
                status_code=409,
            )
        def build(device: str, compute_type: str) -> Any:
            return Translator(
                str(TRANSLATE_DIR),
                device=device,
                compute_type=compute_type,
                inter_threads=1,
                intra_threads=min(4, os.cpu_count() or 2),
            )

        device = self._device_plan()[0]
        compute_type = "int8_float16" if device == "cuda" else "int8"
        try:
            try:
                self._translator = build(device, compute_type)
            except Exception as exc:  # noqa: BLE001 - GPU 不可用就回退 CPU
                if device != "cuda":
                    raise
                utils.logger.warning(f"[Subtitle] GPU 翻译不可用，回退 CPU: {exc}")
                self._asr_device = "cpu"
                device, compute_type = "cpu", "int8"
                self._translator = build(device, compute_type)
            self._sp = SentencePieceProcessor(
                model_file=str(TRANSLATE_DIR / "spm.128k.model")
            )
        except Exception as exc:  # noqa: BLE001
            raise SubtitleError(
                "翻译模型加载失败，请删除 models/m2m100-jf-int8 后重试",
                str(exc)[-500:],
                status_code=500,
            ) from exc
        self.translate_model_ready = True
        utils.logger.info(f"[Subtitle] M2M100 翻译模型就绪 ({device}/{compute_type})")

    @staticmethod
    def _normalize_text(text: str) -> str:
        return re.sub(r"[\W_]+", "", text, flags=re.UNICODE).lower()

    @staticmethod
    def _has_speech_content(text: str) -> bool:
        """只有标点/符号的行不算字幕内容。

        识别器会在句末把一条单独的「。」切成一个 segment，翻译模型收到后
        会输出「and .」这类垃圾条；在断句阶段就丢掉，源轨与各翻译轨一起受益。
        """
        return bool(SubtitleManager._normalize_text(text))

    @staticmethod
    def _collapse_repeats(text: str) -> str:
        """把整段由同一短语反复拼成的文本压成一次，例如「放放放」→「放」。"""
        compact = text.strip()
        length = len(compact)
        for unit in range(1, length // 2 + 1):
            if length % unit:
                continue
            count = length // unit
            # 单字重复两次（「哈哈」）是正常语气词，只压三遍以上的整段复读；
            # 多字短语重复两遍则基本是幻听循环。
            if (count >= 3 or (count == 2 and unit >= 3)) and (
                compact == compact[:unit] * count
            ):
                return compact[:unit]
        return compact

    @classmethod
    def _is_repeat_loop(cls, text: str) -> bool:
        stripped = text.strip()
        return bool(stripped) and cls._collapse_repeats(stripped) != stripped

    @staticmethod
    def _accept_segment(segment: Any, max_logprob: float) -> bool:
        """空档补识别的放行规则：极端无语音概率、异常压缩率和低置信度才丢弃。

        no_speech 单独高不构成否决，与上游 Whisper 的「高且低置信度」保持一致。
        """
        if float(getattr(segment, "no_speech_prob", 0.0) or 0.0) >= GAP_FILL_NO_SPEECH_CEILING:
            return False
        if float(getattr(segment, "compression_ratio", 0.0) or 0.0) > GAP_FILL_MAX_COMPRESSION:
            return False
        return float(getattr(segment, "avg_logprob", 0.0) or 0.0) >= max_logprob

    def _collect_segments(
        self,
        segments: Any,
        offset: float = 0.0,
        max_logprob: float = GAP_FILL_MAX_LOGPROB,
    ) -> List[Tuple[float, float, str]]:
        collected: List[Tuple[float, float, str]] = []
        for segment in segments:
            text = self._collapse_repeats(str(segment.text or "").strip())
            if not text or not self._accept_segment(segment, max_logprob):
                continue
            start = float(segment.start) + offset
            end = float(segment.end) + offset
            if collected and self._normalize_text(collected[-1][2]) == self._normalize_text(text):
                collected[-1] = (collected[-1][0], max(collected[-1][1], end), collected[-1][2])
                continue
            collected.append((start, end, text))
        return collected

    @staticmethod
    def _segment_words(segment: Any) -> List[Tuple[float, float, str]]:
        """取词级时间戳；模型没给词时退回 segment 边界，保证老路径仍可用。"""
        words = getattr(segment, "words", None)
        extracted: List[Tuple[float, float, str]] = []
        if words:
            for word in words:
                text = str(getattr(word, "word", "") or "")
                if not text.strip():
                    continue
                start = float(getattr(word, "start", None) or segment.start)
                end = float(getattr(word, "end", None) or start)
                if end <= start:
                    end = start + 0.05
                extracted.append((start, end, text))
        if extracted:
            return extracted
        text = str(segment.text or "")
        if not text.strip():
            return []
        start = float(segment.start)
        end = float(segment.end)
        return [(start, max(end, start + 0.05), text)]

    def _collect_words(
        self,
        segments: Any,
        offset: float = 0.0,
        max_logprob: float = GAP_FILL_MAX_LOGPROB,
    ) -> List[Tuple[float, float, str]]:
        """空档补识别用：先按置信度/复读过滤整段，再拆成词级时间戳。"""
        words: List[Tuple[float, float, str]] = []
        last_norm = ""
        repeat_run = 0
        for segment in segments:
            raw = str(segment.text or "").strip()
            if not raw or not self._accept_segment(segment, max_logprob):
                continue
            # 整段就是同一短语复读，属于典型幻听，整段丢弃而不是改字
            if self._is_repeat_loop(raw):
                continue
            norm = self._normalize_text(raw)
            repeat_run = repeat_run + 1 if norm and norm == last_norm else 0
            # 同一整句连续解码第三次出现基本都是循环幻听（实测空档切片复读同一句话），保留前两次
            if repeat_run >= 2:
                continue
            last_norm = norm
            for start, end, text in self._segment_words(segment):
                words.append((start + offset, end + offset, text))
        return words

    @staticmethod
    def _drop_overlapped(
        words: List[Tuple[float, float, str]],
        existing: List[Tuple[float, float, str]],
    ) -> List[Tuple[float, float, str]]:
        """补识别的词有一半以上压在已覆盖语音上就丢掉，避免两次解码交错成乱句。"""
        kept: List[Tuple[float, float, str]] = []
        for start, end, text in words:
            duration = max(0.05, end - start)
            if any(
                min(end, other_end) - max(start, other_start) >= duration * 0.5
                for other_start, other_end, _other in existing
            ):
                continue
            kept.append((start, end, text))
        return kept

    @staticmethod
    def _dedupe_words(
        words: List[Tuple[float, float, str]]
    ) -> List[Tuple[float, float, str]]:
        """主轨与空档补识别的词流按时间合并，重叠的同一词只留一次。"""
        kept: List[Tuple[float, float, str]] = []
        for start, end, text in sorted(words, key=lambda item: (item[0], item[1])):
            norm = SubtitleManager._normalize_text(text)
            duplicate = False
            # 同词可能前移/后移一两个词位，只和最近几个词比对，避免 O(n²)
            for index in range(len(kept) - 1, max(-1, len(kept) - 4), -1):
                prev_start, prev_end, prev_text = kept[index]
                if norm and norm == SubtitleManager._normalize_text(prev_text) and (
                    abs(start - prev_start) < 0.3
                ):
                    kept[index] = (
                        min(prev_start, start),
                        max(prev_end, end),
                        prev_text,
                    )
                    duplicate = True
                    break
                overlapped = min(end, prev_end) - max(start, prev_start)
                if overlapped > 0.25 and abs(start - prev_start) < 0.3:
                    if end - start > prev_end - prev_start:
                        kept[index] = (start, end, text)
                    duplicate = True
                    break
            if not duplicate:
                kept.append((start, end, text))
        return kept

    @staticmethod
    def _is_cjk(language: str) -> bool:
        return (language or "").lower() in ("zh", "ja", "ko")

    @staticmethod
    def _latin_tokens_keep_spaces(words: List[Tuple[float, float, str]]) -> bool:
        """Whisper 的 Latin token 自带前导空格；占多数说明可以直接拼回原文。"""
        tokens = [word[2] for word in words if word[2].strip()]
        if not tokens:
            return False
        spaced = sum(1 for token in tokens if token[:1].isspace())
        return spaced * 2 >= len(tokens)

    @staticmethod
    def _join_word_texts(
        words: List[Tuple[float, float, str]],
        cjk: bool,
        spaced_tokens: bool | None = None,
    ) -> str:
        pieces = [word[2] for word in words if word[2].strip()]
        if cjk:
            return "".join(piece.strip() for piece in pieces)
        # token 自带前导空格时直接拼回，避免把 Erguang、Don't 拆成 Er gu ang、Don 't；
        # 拼接模式必须由整条词流决定——只看半句时续接 token 可能占多数，会把词劈开
        if spaced_tokens is None:
            spaced_tokens = SubtitleManager._latin_tokens_keep_spaces(words)
        if spaced_tokens:
            text = "".join(pieces)
        else:
            text = " ".join(piece.strip() for piece in pieces)
        text = re.sub(r"\s+", " ", text).strip()
        return re.sub(r"\s+([,.;:!?…)])", r"\1", text)

    def _words_to_cues(
        self,
        words: List[Tuple[float, float, str]],
        language: str,
        duration: float = 0.0,
        prose: bool = False,
    ) -> List[Tuple[float, float, str]]:
        """把词级时间戳重新断成一行一条字幕。

        Whisper 的 segment 边界在长静音处不可靠，直接出字幕会拖出几十秒的长条；
        按句末标点、分句标点、字数上限、阅读速度重排后，结束时间由最后一个词决定。

        ``prose`` 给文字提取用：字数与时长上限是为小窗播放的一行可读服务的，
        套到散文上会把「明月」劈成「…的明 / 月。」，所以只按标点和自然停顿断句，
        超长句交给下游按软标点折行。
        """
        if not words:
            return []
        cjk = self._is_cjk(language)
        max_chars = MAX_CUE_CHARS_CJK if cjk else MAX_CUE_CHARS_LATIN
        cps_limit = CPS_LIMIT_CJK if cjk else CPS_LIMIT_LATIN
        groups: List[List[Tuple[float, float, str]]] = []
        current: List[Tuple[float, float, str]] = []
        spaced_tokens = not cjk and self._latin_tokens_keep_spaces(words)
        for word in words:
            # 不带前导空格的 Latin token 是同一个词被拆开的片段（Erguang → Er gu ang），
            # 在这里切分会把单词劈开，必须等出现带空格的完整 token 再切
            glued = spaced_tokens and bool(current) and bool(word[2].strip()) and not word[2][
                :1
            ].isspace()
            if current and not glued and word[0] - current[-1][1] >= CUE_GAP_SPLIT_SECONDS:
                groups.append(current)
                current = []
            if current and not glued:
                candidate = self._join_word_texts(current + [word], cjk, spaced_tokens)
                span = word[1] - current[0][0]
                if not prose and (len(candidate) > max_chars or span > MAX_CUE_SECONDS):
                    groups.append(current)
                    current = []
            current.append(word)
            text = self._join_word_texts(current, cjk, spaced_tokens)
            tail = word[2].rstrip()
            if tail and tail[-1] in SENTENCE_END_CHARS:
                groups.append(current)
                current = []
            elif tail and tail[-1] in CLAUSE_END_CHARS and len(text) >= max(6, max_chars // 2):
                groups.append(current)
                current = []
        if current:
            groups.append(current)

        cues: List[List[float | str]] = []
        for group in groups:
            text = re.sub(
                r"\s+", " ", self._join_word_texts(group, cjk, spaced_tokens)
            ).strip()
            text = self._collapse_repeats(text)
            if not self._has_speech_content(text):
                continue
            start = group[0][0]
            end = max(item[1] for item in group)
            # 散文的条可能远超一行字幕的时长，按实际词尾收，否则下游会把
            # 被截短的 end 当成自然停顿，凭空多分段
            span_cap = float("inf") if prose else MAX_CUE_SECONDS
            end = min(end + CUE_TAIL_PADDING, start + span_cap)
            readable = max(MIN_CUE_SECONDS, min(len(text) / cps_limit, span_cap))
            end = max(end, min(start + readable, start + span_cap))
            if duration > 0:
                end = min(end, duration)
            cues.append([start, end, text])

        for index in range(len(cues) - 1):
            limit = cues[index + 1][0] - 0.02
            if cues[index][1] > limit:
                cues[index][1] = max(cues[index][0] + 0.2, limit)
        return [
            (float(start), float(end), str(text))
            for start, end, text in cues
            if float(end) > float(start)
        ]

    @staticmethod
    def _gap_windows(
        cues: List[Tuple[float, float, str]], duration: float
    ) -> List[Tuple[float, float]]:
        """主轨没覆盖到的长空档；VAD 会把这些整段判成非语音。"""
        windows: List[Tuple[float, float]] = []
        previous = 0.0
        for start, end, _text in cues:
            if start - previous >= GAP_FILL_MIN_SECONDS:
                windows.append((previous, start))
            previous = max(previous, end)
        if duration > 0 and duration - previous >= GAP_FILL_MIN_SECONDS:
            windows.append((previous, duration))
        return windows

    @staticmethod
    def _enough_speech(
        cues: List[Tuple[float, float, str]], start: float, end: float
    ) -> bool:
        """空档内补出的语音总量太小就当作配乐里的幻听丢弃。"""
        spoken = sum(
            max(0.0, min(end, cue_end) - max(start, cue_start))
            for cue_start, cue_end, _ in cues
        )
        return spoken >= max(1.0, (end - start) * GAP_FILL_MIN_SPEECH_RATIO)

    def _transcribe_gap(
        self,
        task: Dict[str, Any],
        wav: Path,
        whisper_task: str,
        start: float,
        end: float,
        language: str | None = None,
        max_logprob: float | None = None,
    ) -> List[Tuple[float, float, str]]:
        """只对空档关 VAD 重跑，置信度不够的分段直接丢掉，避免整段幻听进字幕。

        切片只有几秒，自动语种识别会把音效/音乐判成 en、th，识别结果整段跑偏；
        主轨已用整片判出源语言，这里显式带上，保证补识别与主轨同一语种。
        """
        self._check_cancel(task)
        slice_path = TMP_DIR / f"{task['id']}-gap-{uuid.uuid4().hex[:8]}.wav"
        command = [
            ffmpeg_path() or "ffmpeg",
            "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-ss", f"{start:.3f}",
            "-t", f"{max(0.1, end - start):.3f}",
            "-i", str(wav),
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(slice_path),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=120,
                creationflags=_flags(),
            )
            if result.returncode != 0 or not slice_path.is_file() or slice_path.stat().st_size <= 44:
                utils.logger.warning(
                    f"[Subtitle] 空档音轨切分失败 {start:.1f}-{end:.1f}s"
                )
                return []
            segments, _info = self._model.transcribe(
                str(slice_path),
                task=whisper_task,
                language=language or None,
                vad_filter=False,
                **TRANSCRIBE_OPTIONS,
            )
            limit = max_logprob
            if limit is None:
                limit = (
                    GAP_FILL_MAX_LOGPROB_TRANSLATE
                    if whisper_task == "translate"
                    else GAP_FILL_MAX_LOGPROB
                )
            collected = self._collect_words(
                segments,
                offset=start,
                max_logprob=limit,
            )
            collected = [
                (max(start, word_start), min(end, word_end), text)
                for word_start, word_end, text in collected
                if word_end > start and word_start < end
            ]
            if not self._enough_speech(collected, start, end):
                return []
            return collected
        except (OSError, subprocess.SubprocessError) as exc:
            utils.logger.warning(f"[Subtitle] 空档补识别失败 {start:.1f}-{end:.1f}s: {exc}")
            return []
        finally:
            with contextlib.suppress(OSError):
                slice_path.unlink()

    def _whisper_words(
        self,
        task: Dict[str, Any],
        wav: Path,
        whisper_task: str,
        stage: str,
        start_pct: int,
        end_pct: int,
        fill_gaps: bool = True,
        exclude_windows: List[Tuple[float, float, str]] | None = None,
        permissive: bool = False,
        beam_size: Optional[int] = None,
    ) -> Tuple[str, List[Tuple[float, float, str]]]:
        self._check_cancel(task)
        task["stage"] = stage
        task["progress"] = start_pct
        self._persist()
        duration = float(task.get("duration") or 0)
        # 转写轨优先交给 SenseVoice：原生标点与简体，中文准确率也更高。
        # 翻译轨仍走 Whisper（SenseVoice 不做翻译），权重缺失或语种超出
        # 支持范围时返回 None，原样落回下面的 Whisper 链路。
        if whisper_task == "transcribe" and sense_voice.available():
            def report(ratio: float) -> None:
                progress = start_pct + int(ratio * (end_pct - start_pct))
                if progress != task.get("progress"):
                    task["progress"] = min(end_pct, progress)
                    self._persist()

            recognized = sense_voice.transcribe_words(
                wav,
                vad_parameters=VAD_PARAMETERS,
                check_cancel=lambda: self._check_cancel(task),
                on_progress=report,
            )
            if recognized is not None:
                language, words = recognized
                task["progress"] = end_pct
                self._persist()
                # 单遍识别没有重叠词流，不能再过 _dedupe_words：它会把
                # 「5000」这类连续重复的数字 token 当成重复合并掉
                return language, words
        # 给空档补识别留最后一小段进度，避免主轨跑完后进度条长时间钉在同一个数；
        # 快速模式不做补扫，主轨直接跑到终点
        primary_end = end_pct - 8 if fill_gaps and end_pct - start_pct > 12 else end_pct
        # SenseVoice 接管转写轨时 Whisper 是按需加载的：翻译轨才用得上，
        # 语种超出支持范围退回来时也要能补加载
        if self._model is None:
            task["stage"] = "loading_model"
            self._persist()
            self._load_model(task.get("model"))
            task["stage"] = stage
            self._persist()
        options = dict(TRANSCRIBE_OPTIONS)
        if beam_size:
            options["beam_size"] = int(beam_size)
        segments, info = self._model.transcribe(
            str(wav),
            task=whisper_task,
            vad_filter=True,
            vad_parameters=VAD_PARAMETERS,
            **options,
        )
        language = str(getattr(info, "language", "") or "").lower()
        words: List[Tuple[float, float, str]] = []
        for segment in segments:
            self._check_cancel(task)
            words.extend(self._segment_words(segment))
            if duration > 0:
                ratio = min(1.0, float(segment.end) / duration)
                progress = start_pct + int(ratio * (primary_end - start_pct))
                if progress != task.get("progress"):
                    task["progress"] = progress
                    self._persist()

        # 词级覆盖范围才是真实语音位置；segment.end 会被长静音拖到下一句起点
        gaps = self._gap_windows(words, duration) if fill_gaps else []
        primary_words = list(words)
        filled_words: List[Tuple[float, float, str]] = []
        # 文字提取的宽松模式只针对转写：翻译轨仍按跨语种的阈值走
        loose = permissive and whisper_task != "translate"
        # 纯器乐整段放宽会把伴奏解成循环歌词；只有确认有人声演唱才用宽松阈值，
        # 判定不可用（模型缺失/下载失败）时 ``None``，仍按原宽松逻辑走
        if loose and audio_scene.has_singing(wav) is False:
            utils.logger.info("[Subtitle] 未检测到演唱，空档补识别保持严格阈值")
            loose = False
        if loose:
            gap_logprob = PERMISSIVE_MAX_LOGPROB
            gap_slice_seconds = PERMISSIVE_GAP_SLICE_SECONDS
            # 主轨已覆盖空档边界前的语音，再向里带 padding 会把同一句解两遍
            gap_pad_seconds = 0.0
        else:
            gap_logprob = (
                GAP_FILL_MAX_LOGPROB_TRANSLATE
                if whisper_task == "translate"
                else GAP_FILL_MAX_LOGPROB
            )
            gap_slice_seconds = GAP_FILL_SLICE_SECONDS
            gap_pad_seconds = GAP_FILL_PAD_SECONDS
        for index, (gap_start, gap_end) in enumerate(gaps):
            for win_start, win_end in self._gap_slices(
                gap_start,
                gap_end,
                duration,
                slice_seconds=gap_slice_seconds,
                pad_seconds=gap_pad_seconds,
            ):
                filled = self._transcribe_gap(
                    task,
                    wav,
                    whisper_task,
                    win_start,
                    win_end,
                    language=language or None,
                    max_logprob=gap_logprob,
                )
                # 切片带 padding 与重叠，边界处会和主轨 / 相邻切片重复解码同一段语音；
                # 两个版本用词不同时 _dedupe_words 合不掉，会在一条字幕里交错成乱句
                filled = self._drop_overlapped(filled, primary_words + filled_words)
                if exclude_windows:
                    # 已由源字幕覆盖的区域交给逐窗补译，这里的整段补识别只保留空档里的句子
                    filled = [
                        word
                        for word in filled
                        if not any(
                            window_start
                            <= (word[0] + word[1]) / 2
                            < window_end
                            for window_start, window_end, _text in exclude_windows
                        )
                    ]
                if filled:
                    filled_words.extend(filled)
                    words.extend(filled)
            if primary_end < end_pct:
                progress = primary_end + int((index + 1) / len(gaps) * (end_pct - primary_end))
                task["progress"] = min(end_pct, progress)
                self._persist()
        if not fill_gaps:
            # 没有补扫可跑：末段常被 VAD 截在最后一个词，进度要在这里补到终点
            task["progress"] = end_pct
            self._persist()
        return language, self._dedupe_words(words)

    def _whisper_pass(
        self,
        task: Dict[str, Any],
        wav: Path,
        whisper_task: str,
        stage: str,
        start_pct: int,
        end_pct: int,
        fill_gaps: bool = True,
        exclude_windows: List[Tuple[float, float, str]] | None = None,
        permissive: bool = False,
        prose: bool = False,
        beam_size: Optional[int] = None,
    ) -> Tuple[str, List[Tuple[float, float, str]]]:
        language, words = self._whisper_words(
            task,
            wav,
            whisper_task,
            stage,
            start_pct,
            end_pct,
            fill_gaps=fill_gaps,
            exclude_windows=exclude_windows,
            permissive=permissive,
            beam_size=beam_size,
        )
        # translate 任务输出的是英文，断句要按英文而不是识别出的源语种
        cue_language = "en" if whisper_task == "translate" else language
        return language, self._words_to_cues(
            words, cue_language, float(task.get("duration") or 0), prose=prose
        )

    @staticmethod
    def _gap_slices(
        start: float,
        end: float,
        duration: float,
        slice_seconds: float = GAP_FILL_SLICE_SECONDS,
        pad_seconds: float = GAP_FILL_PAD_SECONDS,
    ) -> List[Tuple[float, float]]:
        """长空档切成带重叠的短片：整段解码会被静音拉低置信度，也会在边界切断台词。"""
        low = max(0.0, start - pad_seconds)
        high = end + pad_seconds
        if duration > 0:
            high = min(duration, high)
        if high - low <= 0.05:
            return []
        windows: List[Tuple[float, float]] = []
        stride = slice_seconds - GAP_FILL_SLICE_OVERLAP
        cursor = low
        while True:
            windows.append((cursor, min(high, cursor + slice_seconds)))
            if cursor + slice_seconds >= high:
                break
            cursor += stride
        return windows

    @staticmethod
    def _snap_english_cues(
        source_cues: List[Tuple[float, float, str]],
        english_cues: List[Tuple[float, float, str]],
    ) -> Tuple[List[List[Tuple[float, float, str]]], List[Tuple[float, float, str]]]:
        """英文整句归到重叠最多的源字幕窗口；完全落在空档里的句子保留原时间。

        翻译轨与转写轨是两次独立解码，时间戳整体会漂移一到两秒；按词的中点归组会把
        上一句的词混进下一句。以整句为单位吸附，句子内部顺序不会被拆散。
        """
        buckets: List[List[Tuple[float, float, str]]] = [[] for _ in source_cues]
        orphans: List[Tuple[float, float, str]] = []
        for start, end, text in english_cues:
            best = -1
            best_overlap = 0.0
            for index, (source_start, source_end, _source_text) in enumerate(source_cues):
                overlap = min(end, source_end) - max(start, source_start)
                if overlap > best_overlap:
                    best_overlap = overlap
                    best = index
            if best < 0:
                orphans.append((start, end, text))
                continue
            buckets[best].append((start, end, text))
        return buckets, orphans

    @staticmethod
    def _tile_window(
        start: float,
        end: float,
        items: List[Tuple[float, float, str]],
    ) -> List[Tuple[float, float, str]]:
        """同一源窗口内的英文句子按各自原时长占比铺满窗口，起止严格落在窗口内。"""
        span = end - start
        durations = [max(0.1, item_end - item_start) for item_start, item_end, _text in items]
        total = sum(durations)
        cues: List[Tuple[float, float, str]] = []
        cursor = start
        for index, ((_item_start, _item_end, text), duration) in enumerate(zip(items, durations)):
            if index == len(items) - 1:
                cue_end = end
            else:
                cue_end = min(end, cursor + span * (duration / total))
                cue_end = max(cue_end, min(end, cursor + 0.2))
            cues.append((cursor, cue_end, text))
            cursor = cue_end
        return cues

    def _align_english_cues(
        self,
        task: Dict[str, Any],
        wav: Path,
        source_cues: List[Tuple[float, float, str]],
        english_cues: List[Tuple[float, float, str]],
        source_lang: str,
    ) -> List[Tuple[float, float, str]]:
        """英文时间轴直接继承源字幕窗口，避免两轨各切各的导致双语错位。"""
        buckets, cues = self._snap_english_cues(source_cues, english_cues)
        missing: List[Tuple[int, float, float]] = []
        for index, ((start, end, _text), bucket) in enumerate(zip(source_cues, buckets)):
            if bucket:
                cues.extend(self._tile_window(start, end, bucket))
            else:
                missing.append((index, start, end))

        for index, start, end in missing:
            self._check_cancel(task)
            previous_end = source_cues[index - 1][1] if index > 0 else 0.0
            next_start = source_cues[index + 1][0] if index + 1 < len(source_cues) else end
            low = max(previous_end, start - GAP_FILL_PAD_SECONDS)
            high = min(next_start, end + GAP_FILL_PAD_SECONDS)
            if high - low < 0.2:
                low, high = start, end
            filled = self._transcribe_gap(
                task, wav, "translate", low, high, language=source_lang or None
            )
            clipped = [
                (max(start, word_start), min(end, word_end), text)
                for word_start, word_end, text in filled
                if word_end > start and word_start < end
            ]
            # 缺失窗口里可能压着好几句：先按英文字符上限与标点切条，再铺进窗口，
            # 不能把整窗词流拼成一条超长字幕
            filled_cues = self._words_to_cues(clipped, "en") if clipped else []
            if filled_cues:
                cues.extend(self._tile_window(start, end, filled_cues))
        return sorted(
            (cue for cue in cues if cue[1] > cue[0]),
            key=lambda item: item[0],
        )

    def _translate_cues(
        self,
        task: Dict[str, Any],
        cues: List[Tuple[float, float, str]],
        source_lang: str,
        target_lang: str,
        start_pct: int,
        end_pct: int,
    ) -> List[Tuple[float, float, str]]:
        task["stage"] = "translating"
        task["progress"] = start_pct
        self._persist()
        translator = self._translator
        sp = self._sp
        total = len(cues)
        batch_size = 16
        outputs: List[Tuple[float, float, str]] = []
        for offset in range(0, total, batch_size):
            self._check_cancel(task)
            chunk = cues[offset:offset + batch_size]
            tokens = [
                [f"__{source_lang}__"] + sp.encode(text, out_type=str)
                for _start, _end, text in chunk
            ]
            results = translator.translate_batch(
                tokens,
                target_prefix=[[f"__{target_lang}__"]] * len(tokens),
                beam_size=4,
                # 识别错字会让 M2M100 退化成整句重复同一词，禁掉 3-gram 复读
                no_repeat_ngram_size=3,
            )
            for (start, end, _text), result in zip(chunk, results):
                text = sp.decode(self._strip_lang_tokens(result.hypotheses[0])).strip()
                if text:
                    outputs.append((start, end, text))
            progress = start_pct + int((offset + len(chunk)) / total * (end_pct - start_pct))
            task["progress"] = min(end_pct, progress)
            self._persist()
        return outputs

    def _ask_llm_translation(
        self,
        config: Dict[str, str],
        system: str,
        lines: List[str],
    ) -> Optional[List[str]]:
        """把一批字幕交给大模型翻译；格式不对重试一次，仍不行返回 None。"""
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps({"lines": lines}, ensure_ascii=False)},
        ]
        for attempt in range(2):
            try:
                # 这里在识别线程里跑（没有事件循环），asyncio.run 可用；
                # 每批一次调用，顺带把 httpx 客户端也随批回收
                reply = asyncio.run(
                    model_settings.chat(config, messages, temperature=0.2)
                )
            except model_settings.ModelSettingsError as exc:
                utils.logger.warning(
                    f"[Subtitle] 大模型翻译失败（第 {attempt + 1} 次）：{exc.message}"
                )
                continue
            except Exception as exc:  # noqa: BLE001 - 网络类异常同样按可重试处理
                utils.logger.warning(
                    f"[Subtitle] 大模型翻译异常（第 {attempt + 1} 次）：{exc}"
                )
                continue
            parsed = parse_llm_translation(reply, len(lines))
            if parsed is not None:
                return parsed
            utils.logger.warning("[Subtitle] 大模型返回的译文条数与输入不符，重试")
        return None

    def _translate_cues_llm(
        self,
        task: Dict[str, Any],
        cues: List[Tuple[float, float, str]],
        source_lang: str,
        target_lang: str,
        start_pct: int,
        end_pct: int,
    ) -> List[Tuple[float, float, str]]:
        """用设置页配置的大模型逐批翻译字幕；时间轴仍沿用源轨的切分。

        首批就失败说明配置或额度有问题，当场报错而不是静默降级成机翻——
        用户是主动勾了「高质量」的，给他一份 M2M100 的译文等于骗人。
        跑到一半失败则把剩下的整段交回离线模型，长视频不至于全废。
        """
        task["stage"] = "translating"
        task["progress"] = start_pct
        self._persist()
        try:
            config = model_settings.resolve_settings()
        except model_settings.ModelSettingsError as exc:
            raise SubtitleError(
                "大模型翻译未配置，请先在「设置 · 模型服务」里填好服务商与密钥",
                exc.message,
                status_code=409,
            ) from exc
        system = LLM_TRANSLATE_SYSTEM.format(
            source=LANG_NAMES.get(source_lang, source_lang),
            target=LANG_NAMES.get(target_lang, target_lang),
        )
        glossary: Dict[str, str] = {}
        try:
            from . import engine_settings, subtitle_refine

            if engine_settings.get_settings().get("subtitle_refine_mode") in ("auto", "netflix_3step"):
                full_text = "\n".join(text for _s, _e, text in cues if text)

                def _ask_glossary_raw(cfg: Any, sys_prompt: str, user_text: str) -> Optional[str]:
                    res = model_settings.chat_complete(
                        cfg,
                        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_text}],
                    )
                    return str(res) if res is not None else None

                glossary = subtitle_refine.extract_glossary(
                    _ask_glossary_raw,
                    config,
                    full_text,
                    source_lang=LANG_NAMES.get(source_lang, source_lang),
                    target_lang=LANG_NAMES.get(target_lang, target_lang),
                )
        except Exception:  # noqa: BLE001 - 术语表提取失败不影响正常翻译
            glossary = {}
        total = len(cues)
        outputs: List[Tuple[float, float, str]] = []
        for offset in range(0, total, LLM_BATCH_SIZE):
            self._check_cancel(task)
            chunk = cues[offset:offset + LLM_BATCH_SIZE]
            translated = self._ask_llm_translation(
                config, system, [text for _start, _end, text in chunk]
            )
            if translated is None:
                if offset == 0:
                    raise SubtitleError(
                        "大模型翻译失败，请检查「设置 · 模型服务」的配置或额度后重试",
                        status_code=502,
                    )
                utils.logger.warning(
                    f"[Subtitle] 大模型在第 {offset} 条起失败，剩余 {total - offset} 条改用离线模型"
                )
                self._load_translator()
                outputs.extend(
                    self._translate_cues(
                        task,
                        cues[offset:],
                        source_lang,
                        target_lang,
                        int(task.get("progress") or start_pct),
                        end_pct,
                    )
                )
                return outputs
            try:
                from . import engine_settings, subtitle_refine

                if engine_settings.get_settings().get("subtitle_refine_mode") in ("auto", "netflix_3step"):
                    translated = subtitle_refine.refine_batch_three_step(
                        self._ask_llm_translation,
                        config,
                        [text for _start, _end, text in chunk],
                        translated,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        glossary=glossary,
                    )
            except Exception:  # noqa: BLE001 - 精修失败不影响正常初稿翻译
                pass
            for (start, end, _text), text in zip(chunk, translated):
                if text:
                    outputs.append((start, end, text))
            progress = start_pct + int((offset + len(chunk)) / total * (end_pct - start_pct))
            task["progress"] = min(end_pct, progress)
            self._persist()
        return outputs

    def _recognize(
        self, task: Dict[str, Any], wav: Path
    ) -> Dict[str, List[Tuple[float, float, str]]]:
        target = str(task.get("target") or "en")
        keep_source = bool(task.get("keep_source"))
        duration = float(task.get("duration") or 0)
        result: Dict[str, List[Tuple[float, float, str]]] = {}
        if target == "en" and bool(task.get("fast")):
            # 只出英文时不必先拿中文轨：一遍整片 translate + 贪心解码 + 跳过空档补扫，
            # 速度约为常规链路的 2~3 倍；代价是断句与时间轴略粗、长空档里的人声可能漏
            _, english_cues = self._whisper_pass(
                task,
                wav,
                "translate",
                "translating",
                5,
                97,
                fill_gaps=False,
                beam_size=1,
            )
            if not english_cues:
                raise SubtitleError("没有识别到任何语音内容", status_code=400)
            result["en"] = english_cues
            return result
        transcribe_end = 45 if target == "en" else 55
        source_lang, source_cues = self._whisper_pass(
            task, wav, "transcribe", "transcribing", 5, transcribe_end
        )
        if not source_cues:
            raise SubtitleError("没有识别到任何语音内容", status_code=400)
        if keep_source and source_lang in SOURCE_LANGS and source_lang != target:
            result[source_lang] = source_cues

        if target == "en":
            if source_lang == "en":
                result["en"] = source_cues
                return result
            # 英文不再独立切时间轴：翻译轨的整句按重叠吸附到源字幕窗口，避免双语错位。
            # 空档补识别只保留源字幕窗口外的句子（做成英文独有行），窗口内交给逐窗补译，
            # 否则整段补识别会和主轨交错出「I'll can take't it go」这种乱句
            _, english_cues = self._whisper_pass(
                task,
                wav,
                "translate",
                "translating",
                50,
                97,
                exclude_windows=source_cues,
            )
            english = self._align_english_cues(
                task, wav, source_cues, english_cues, source_lang
            )
            if not english:
                english = english_cues
            result["en"] = english
            return result

        # 视频本身就说目标语言（中文素材要中文字幕）：识别结果就是成品。
        # 再翻一遍等于「自己译自己」，只会得到「的字得」这种崩坏的句子。
        if source_lang == target:
            result[target] = source_cues
            return result

        task["stage"] = "loading_translate"
        task["progress"] = transcribe_end
        self._persist()
        self._check_cancel(task)
        if not source_lang:
            raise SubtitleError("无法识别素材语音的语种，暂时无法翻译", status_code=400)
        if bool(task.get("high_quality")):
            result[target] = self._translate_cues_llm(
                task, source_cues, source_lang, target, transcribe_end + 5, 97
            )
            return result
        self._load_translator()
        self._check_cancel(task)
        result[target] = self._translate_cues(
            task, source_cues, source_lang, target, transcribe_end + 5, 97
        )
        return result

    def _write_outputs(
        self, task: Dict[str, Any], segments: Dict[str, List[Tuple[float, float, str]]]
    ) -> List[str]:
        source = Path(str(task["source_path"]))
        if not source.is_file():
            raise SubtitleError("原文件已被移动或删除", status_code=404)
        outputs: List[str] = []
        for lang, cues in segments.items():
            if not cues:
                continue
            target = subtitle_path(source, lang)
            part = target.with_suffix(".part")
            part.write_text(format_srt(cues), encoding="utf-8")
            part.replace(target)
            outputs.append(target.name)
        if not outputs:
            raise SubtitleError("没有识别到任何语音内容", status_code=400)
        return outputs

    async def shutdown(self) -> None:
        for task_id, runner in list(self._runners.items()):
            task = self._tasks.get(task_id)
            if task is not None:
                task["_cancel"] = True
            if not runner.done():
                runner.cancel()
            proc = self._procs.get(task_id)
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
        self._persist()


subtitle_manager = SubtitleManager()