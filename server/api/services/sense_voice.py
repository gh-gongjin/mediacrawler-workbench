# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""SenseVoice-Small 识别引擎：给转写轨产出带标点、带时间戳的词流。

为什么换引擎：Whisper-small 的中文素材几乎不吐标点（实测一首歌与一段口播
的原始分段里标点数都是 0），断句只能靠停顿与字数硬切；粤语还会输出繁体并
把「月儿高高挂」解成「月而高五高卦」。SenseVoice-Small 原生输出标点与简体，
官方中文 CER 7.81%（Whisper 约 20%），实测同一首歌 49 字繁体无标点 →
56 字简体 8 个标点且歌词正确，同一段 152s 口播 873 字无标点 → 954 字 69 标点。

切窗策略是实测出来的，不能照搬 VAD 分段：
- Silero VAD 会把演唱整段判成非语音（那首歌 23.7s 里只认了 7.6s），按 VAD
  分段解码只剩 22 字，还会把「想念你的心」劈成两条；整段解码才有 54 字。
- 反过来，口播按 VAD 分段比整段解码更全更快（954 字 / 7.2s vs 884 字 / 13.2s）。
- 演唱对窗长极敏感：60s 的《七里香》用 30s 窗只出 18 字，12s 窗 56 字；
  再短到 8s 会把「落花的友谊」解成「落话的友谊」，15s 又会丢掉「月儿高高挂」
  的「挂」，12s 是这两类错误的实测交点。
所以按 VAD 语音覆盖率分流：口播在静音中点切窗、贪心合并到 30s；演唱与
配乐改用 12s 等长固定窗——此时 VAD 认出的「静音」常落在演唱中间，照着切
会把歌词劈开，零语音时更是根本没有切点。两种方式都覆盖整条音频，既不漏掉
VAD 不认的演唱，也不把口播句子切断。

纯器乐不会幻听：30s 弦乐整段解码只输出一个「。」，所以这条链路不需要
Whisper 那套空档补识别置信度过滤，也不需要演唱判定闸门。

权重约 228MB（int8 ONNX，Apache-2.0），不随任务隐式下载，由用户在模型
下载入口显式拉取到模型目录的 ``sense-voice/``；模型不在就整条链路退回
Whisper。推理走 sherpa-onnx（纯 ONNX，不引入 torch），VAD 复用识别链路
已有的 Silero 模型与参数，不额外下载。
"""

from __future__ import annotations

import math
import os
import threading
import wave
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

import paths
from tools import utils

SENSE_VOICE_DIR_NAME = "sense-voice"
SENSE_VOICE_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
MODEL_FILE = "model.int8.onnx"
TOKENS_FILE = "tokens.txt"
SENSE_VOICE_FILES = (MODEL_FILE, TOKENS_FILE)
# 压缩包 155MB，解出 model.int8.onnx 落盘 239,233,841 字节，进度按落盘算
SENSE_VOICE_EXPECTED_BYTES = 230 * 1024 * 1024

SAMPLE_RATE = 16000
# 模型只训练了这五种语言；词表里另有 <|fr|>/<|de|> 等标记，首窗命中它们
# 就说明素材超出能力范围，整条退回 Whisper，而不是硬解成乱码
SUPPORTED_LANGUAGES = frozenset({"zh", "yue", "en", "ja", "ko"})
# 粤语输出的也是简体汉字，断句与下游翻译按中文走
LANGUAGE_ALIASES = {"yue": "zh"}
SPEECHLESS_TAGS = frozenset({"", "nospeech", "silence"})

# 口播窗长上限；语音覆盖率低于 SPARSE_COVERAGE 时改用短窗（演唱 / 配乐多）
WINDOW_SECONDS = 30.0
SPARSE_WINDOW_SECONDS = 12.0
SPARSE_COVERAGE = 0.6
# 短于这个长度的窗口不解码：模型会吐出一个孤零零的标点
MIN_WINDOW_SECONDS = 0.1
NUM_THREADS = min(8, os.cpu_count() or 4)

Word = Tuple[float, float, str]

_SESSION_LOCK = threading.Lock()
_recognizer: Optional[Any] = None
_recognizer_key = ""


def model_dir() -> Path:
    """跟着设置页的模型目录走；切换目录后下次识别即生效。"""
    return paths.MODELS_DIR / SENSE_VOICE_DIR_NAME


def files_ready(folder: Optional[Path] = None) -> bool:
    target = folder or model_dir()
    return all((target / name).is_file() for name in SENSE_VOICE_FILES)


def runtime_ready() -> bool:
    """推理组件在不在；只查导入，不加载权重，状态接口可以随时调。

    权重齐了但组件没装时 ``available()`` 会静默退回 Whisper，界面却照旧显示
    「多语种」——状态接口要把这层单独暴露出来。
    """
    try:
        import sherpa_onnx  # noqa: F401
    except Exception:  # noqa: BLE001 - 缺包与 DLL 加载失败都算不可用
        return False
    return True


def download(folder: Optional[Path] = None) -> Path:
    """显式下载权重；失败抛异常，由下载 worker 把原因带回前端。"""
    target = folder or model_dir()
    # huggingface_hub 在导入时读 HF_ENDPOINT，必须先设好默认镜像再导包
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    from huggingface_hub import hf_hub_download

    target.mkdir(parents=True, exist_ok=True)
    for name in SENSE_VOICE_FILES:
        if (target / name).is_file():
            continue
        hf_hub_download(repo_id=SENSE_VOICE_REPO, filename=name, local_dir=str(target))
    utils.logger.info(f"[SenseVoice] 识别模型已就绪: {target}")
    return target


def release() -> None:
    """模型目录变更后丢掉已加载的权重。"""
    global _recognizer, _recognizer_key
    with _SESSION_LOCK:
        _recognizer = None
        _recognizer_key = ""


def _runtime(folder: Path) -> Optional[Any]:
    global _recognizer, _recognizer_key
    key = str(folder / MODEL_FILE)
    with _SESSION_LOCK:
        if _recognizer is not None and _recognizer_key == key:
            return _recognizer
        try:
            import sherpa_onnx
        except ImportError as exc:
            utils.logger.warning(f"[SenseVoice] 缺少推理组件 sherpa-onnx: {exc}")
            return None
        try:
            _recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=key,
                tokens=str(folder / TOKENS_FILE),
                num_threads=NUM_THREADS,
                # 原生标点 + 数字规整，正是换这个引擎的目的
                use_itn=True,
                provider="cpu",
                # 留空让模型自己判语种：实测强制 zh/yue 都不如自动
                language="",
            )
            _recognizer_key = key
            return _recognizer
        except Exception as exc:  # noqa: BLE001 - 加载失败退回 Whisper
            utils.logger.warning(f"[SenseVoice] 识别模型加载失败: {exc}")
            return None


def available() -> bool:
    """权重与推理组件都就绪才接管转写轨；不触发任何下载。"""
    return files_ready() and _runtime(model_dir()) is not None


def _read_wav(wav_path: Path) -> np.ndarray:
    """只接受识别链路产出的 16k 单声道 PCM16，其它格式交给调用方降级。"""
    with wave.open(str(wav_path), "rb") as handle:
        if (
            handle.getnchannels() != 1
            or handle.getframerate() != SAMPLE_RATE
            or handle.getsampwidth() != 2
        ):
            raise wave.Error("只支持 16k 单声道 PCM16")
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def normalize_language(tag: str) -> str:
    """``<|zh|>`` → ``zh``；``<|zh/en|>`` 取主语种。"""
    text = (tag or "").strip().lower()
    if text.startswith("<|") and text.endswith("|>"):
        text = text[2:-2]
    if "/" in text:
        text = text.split("/", 1)[0]
    return text


def _windows(
    audio: np.ndarray, duration: float, vad_parameters: Dict[str, Any]
) -> List[Tuple[float, float]]:
    """按语音覆盖率选切窗方式，窗口覆盖整条音频。

    口播（覆盖率高）在静音中点切、贪心合并，句子不会被切断；演唱与配乐
    （覆盖率低）改用等长固定窗——此时 VAD 认出的「静音」往往落在演唱中间，
    照着切会把歌词劈开，而且零语音时根本没有切点可用。
    """
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    segments = get_speech_timestamps(
        audio, VadOptions(**vad_parameters), sampling_rate=SAMPLE_RATE
    )
    speech = sum(item["end"] - item["start"] for item in segments) / SAMPLE_RATE
    coverage = speech / duration if duration > 0 else 0.0
    if coverage < SPARSE_COVERAGE:
        windows = [
            (low, min(low + SPARSE_WINDOW_SECONDS, duration))
            for low in _steps(duration, SPARSE_WINDOW_SECONDS)
        ]
    else:
        bounds = [
            (segments[index]["end"] + segments[index + 1]["start"]) / 2 / SAMPLE_RATE
            for index in range(len(segments) - 1)
        ]
        edges = [0.0] + bounds + [duration]
        windows = []
        for low, high in zip(edges, edges[1:]):
            if high - low > WINDOW_SECONDS:
                # 两个切点之间就没有静音可借，只能等分硬切
                step = (high - low) / math.ceil((high - low) / WINDOW_SECONDS)
                windows.extend(
                    (low + offset * step, min(low + (offset + 1) * step, high))
                    for offset in range(math.ceil((high - low) / step))
                )
            elif windows and high - windows[-1][0] <= WINDOW_SECONDS:
                windows[-1] = (windows[-1][0], high)
            else:
                windows.append((low, high))
    utils.logger.info(
        f"[SenseVoice] VAD 覆盖率={coverage:.2f} 窗口数={len(windows)}"
    )
    return windows


def _steps(duration: float, size: float) -> List[float]:
    return [index * size for index in range(math.ceil(duration / size))]


def _decode_window(
    recognizer: Any, audio: np.ndarray, low: float, high: float
) -> Tuple[str, List[Word]]:
    chunk = audio[int(low * SAMPLE_RATE):int(high * SAMPLE_RATE)]
    if len(chunk) < int(MIN_WINDOW_SECONDS * SAMPLE_RATE):
        return "", []
    stream = recognizer.create_stream()
    stream.accept_waveform(SAMPLE_RATE, chunk)
    recognizer.decode_stream(stream)
    result = stream.result
    tokens = list(result.tokens)
    # 静音窗会吐出一个孤零零的句号（实测 30s 弦乐只输出「.。」），
    # 整窗没有一个字就不算内容，否则纯器乐会被当成识别成功
    if not any(char.isalnum() for token in tokens for char in token):
        return "", []
    stamps = list(result.timestamps)
    words: List[Word] = []
    for index, token in enumerate(tokens):
        if not token.strip():
            continue
        start = low + (stamps[index] if index < len(stamps) else 0.0)
        # 最后一个 token 没有下一个起点可借，收在窗口末尾
        end = low + (stamps[index + 1] if index + 1 < len(stamps) else high - low)
        words.append((start, max(end, start + 0.02), token))
    return normalize_language(getattr(result, "lang", "")), words


def _dominant_language(languages: List[str]) -> str:
    if not languages:
        return ""
    counts: Dict[str, int] = {}
    for language in languages:
        counts[language] = counts.get(language, 0) + 1
    return max(counts.items(), key=lambda item: item[1])[0]


def transcribe_words(
    wav_path: Path,
    *,
    vad_parameters: Dict[str, Any],
    check_cancel: Optional[Callable[[], None]] = None,
    on_progress: Optional[Callable[[float], None]] = None,
) -> Optional[Tuple[str, List[Word]]]:
    """产出与 Whisper 链路同构的词流，交给既有断句逻辑。

    返回 ``None`` 表示这条素材不该由本引擎处理（权重/组件缺失、音频格式
    不对、首窗检测到不支持的语种），调用方退回 Whisper。返回空词流表示
    确实没有语音内容，由调用方按「没有识别到任何语音内容」处理。
    """
    folder = model_dir()
    if not files_ready(folder):
        return None
    recognizer = _runtime(folder)
    if recognizer is None:
        return None
    try:
        audio = _read_wav(Path(wav_path))
    except (OSError, wave.Error, ValueError) as exc:
        utils.logger.warning(f"[SenseVoice] 音频读取失败，退回原识别链路: {exc}")
        return None
    duration = len(audio) / SAMPLE_RATE
    if duration <= 0:
        return None
    windows = _windows(audio, duration, vad_parameters)
    words: List[Word] = []
    languages: List[str] = []
    for index, (low, high) in enumerate(windows):
        if check_cancel:
            check_cancel()
        language, got = _decode_window(recognizer, audio, low, high)
        # 首窗就判出能力范围外的语种时整条退回，别把整片解成乱码
        if index == 0 and language not in SUPPORTED_LANGUAGES and language not in SPEECHLESS_TAGS:
            utils.logger.info(f"[SenseVoice] 语种 {language} 超出支持范围，退回原识别链路")
            return None
        if language not in SPEECHLESS_TAGS:
            languages.append(language)
        words.extend(got)
        if on_progress and duration > 0:
            on_progress(min(1.0, high / duration))
    detected = _dominant_language(languages)
    return LANGUAGE_ALIASES.get(detected, detected), words