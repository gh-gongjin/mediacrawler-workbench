# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""语音合成与音色克隆的数据结构。

引擎是本地 CosyVoice3（独立 Python 3.11 运行时 + 按需下载的 5.1GB 权重），
主进程只做任务编排与落盘，合成在 worker 子进程里完成。
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

TtsTaskStatus = Literal["queued", "processing", "completed", "failed", "canceled"]
TtsFormat = Literal["wav", "mp3"]
TtsRuntimeVariant = Literal["cpu", "cuda"]
TtsDownloadStatus = Literal["idle", "downloading", "completed", "failed"]


class TtsDownload(BaseModel):
    status: TtsDownloadStatus = "idle"
    progress: int = 0
    bytes: int = 0
    expected_bytes: int = 0
    message: str = ""
    error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None


class TtsRuntimeStatus(BaseModel):
    """独立运行时的安装状态；``ready`` 为真才允许下载权重与合成。"""

    ready: bool = False
    variant: Optional[TtsRuntimeVariant] = None
    python: str = ""
    version: str = ""
    device: str = ""
    installed_at: Optional[str] = None
    download: TtsDownload = Field(default_factory=TtsDownload)


class TtsModelsStatus(BaseModel):
    ready: bool = False
    bytes: int = 0
    expected_bytes: int = 0
    missing: List[str] = Field(default_factory=list)
    download: TtsDownload = Field(default_factory=TtsDownload)


class TtsVoiceQuality(BaseModel):
    """参考音频质检结果；``issues`` 是问题码，文案由前端翻译。"""

    score: int = 0
    level: Literal["good", "fair", "poor"] = "fair"
    duration: float = 0.0
    sample_rate: int = 0
    channels: int = 0
    peak_dbfs: float = -99.0
    clip_ratio: float = 0.0
    silence_ratio: float = 0.0
    # 没有停顿就量不出噪声底；前端遇到 None 不展示
    snr_db: Optional[float] = None
    issues: List[str] = Field(default_factory=list)


class TtsVoice(BaseModel):
    id: str
    name: str
    duration: float = 0.0
    prompt_text: str = ""
    ref_path: str = ""
    source: str = "upload"
    created_at: str = ""
    tags: List[str] = Field(default_factory=list)
    default_speed: float = 1.0
    default_instruct: str = ""
    has_original: bool = False
    quality: Optional[TtsVoiceQuality] = None


class TtsVoiceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    # 素材库内的相对路径（``data/...``）；由素材音频截取参考片段
    path: str = Field(min_length=1, max_length=1024)
    prompt_text: str = ""
    start: float = Field(default=0.0, ge=0.0)
    duration: float = Field(default=10.0, ge=3.0, le=15.0)


class TtsVoiceOptimizeRequest(BaseModel):
    start: Optional[float] = Field(default=None, ge=0.0)
    end: Optional[float] = Field(default=None, ge=0.5)
    trim_silence: bool = True
    normalize: bool = True
    denoise: bool = False


class TtsVoiceUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    prompt_text: Optional[str] = None
    tags: Optional[List[str]] = None
    default_speed: Optional[float] = Field(default=None, ge=0.5, le=2.0)
    default_instruct: Optional[str] = Field(default=None, max_length=200)


class TtsVoiceClipSuggestion(BaseModel):
    start: float
    duration: float
    score: int
    level: Literal["good", "fair", "poor"] = "fair"
    silence_ratio: float = 0.0
    snr_db: Optional[float] = None


class TtsVoiceSuggestClipsRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    duration: float = Field(default=8.0, ge=3.0, le=15.0)


class TtsVoiceSuggestClipsResponse(BaseModel):
    clips: List[TtsVoiceClipSuggestion] = Field(default_factory=list)


class TtsVoiceTranscribe(BaseModel):
    """重新识别参考音频得到的原文。"""

    text: str = ""


class TtsVoicePreviewRequest(BaseModel):
    # 空文本时后端用固定的一句样例，前端不必猜
    text: str = Field(default="", max_length=200)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    # 语气指令：引擎支持时走 instruct2，空串保持零样本克隆
    instruct: str = Field(default="", max_length=200)


class TtsVoicePreview(BaseModel):
    """试听片段：只落临时目录，不产生合成任务。"""

    voice_id: str
    text: str = ""
    duration: float = 0.0


class TtsVoiceWaveform(BaseModel):
    """参考音频的峰值柱（已归一 0–1），供界面画波形。"""

    voice_id: str
    duration: float = 0.0
    peaks: List[float] = Field(default_factory=list)


class TtsVoicePreviewProgress(BaseModel):
    """合成试听的实时进度：一句一句合成，前端轮询刷新。"""

    voice_id: str
    stage: Literal["idle", "loading", "synthesizing", "merging", "done", "failed"] = "idle"
    done: int = 0
    total: int = 0
    percent: int = 0
    error: Optional[str] = None


class TtsTask(BaseModel):
    id: str
    status: TtsTaskStatus
    stage: str = ""
    progress: int = 0
    text_preview: str = ""
    voice_id: str = ""
    voice_name: str = ""
    format: TtsFormat = "wav"
    speed: float = 1.0
    instruct: str = ""
    sentence_total: int = 0
    sentence_done: int = 0
    current_sentence: str = ""
    output_path: str = ""
    output_name: str = ""
    output_size: Optional[int] = None
    duration: float = 0.0
    source_kind: Optional[str] = None
    source_ref: Optional[str] = None
    title: str = ""
    error: Optional[str] = None
    created_at: str = ""
    finished_at: Optional[str] = None


class TtsTasksResponse(BaseModel):
    tasks: List[TtsTask] = Field(default_factory=list)


class TtsOutputAttempt(BaseModel):
    """同一个成品文件的其它尝试：失败、取消或旧版本，供「历史」展开。"""

    task_id: str
    status: TtsTaskStatus
    created_at: str = ""
    duration: float = 0.0
    size: int = 0
    error: Optional[str] = None


class TtsOutput(BaseModel):
    """某个素材已经落盘的合成成品；按输出文件去重，文件不在磁盘上就不算。"""

    task_id: str
    name: str
    path: str
    size: int = 0
    duration: float = 0.0
    format: TtsFormat = "wav"
    voice_id: str = ""
    voice_name: str = ""
    title: str = ""
    created_at: str = ""
    finished_at: Optional[str] = None
    # 同一文件合成成功的次数；历史里含失败与取消的尝试
    versions: int = 1
    history: List[TtsOutputAttempt] = Field(default_factory=list)


class TtsOutputsResponse(BaseModel):
    outputs: List[TtsOutput] = Field(default_factory=list)
    active_task: Optional[TtsTask] = None


class TtsSegment(BaseModel):
    """一句一条：合成中就能单独试听。"""

    index: int
    text: str = ""
    seconds: float = 0.0
    size: int = 0


class TtsSegmentsResponse(BaseModel):
    segments: List[TtsSegment] = Field(default_factory=list)


class TtsSegmentRegenerateRequest(BaseModel):
    """重读一句；不传文本就沿用原句。"""

    text: str = Field(default="", max_length=2000)


class TtsPronunciation(BaseModel):
    id: str
    from_text: str = Field(alias="from", serialization_alias="from")
    to: str = ""
    voice_id: str = ""
    enabled: bool = True
    created_at: str = ""

    model_config = {"populate_by_name": True}


class TtsPronunciationCreate(BaseModel):
    from_text: str = Field(alias="from", min_length=1, max_length=100)
    to: str = Field(default="", max_length=200)
    voice_id: str = Field(default="", max_length=40)
    enabled: bool = True

    model_config = {"populate_by_name": True}


class TtsPronunciationUpdate(BaseModel):
    from_text: Optional[str] = Field(default=None, alias="from", min_length=1, max_length=100)
    to: Optional[str] = Field(default=None, max_length=200)
    voice_id: Optional[str] = Field(default=None, max_length=40)
    enabled: Optional[bool] = None

    model_config = {"populate_by_name": True}


class TtsPronunciationHit(BaseModel):
    from_text: str = Field(alias="from", serialization_alias="from")
    to: str = ""
    count: int = 0

    model_config = {"populate_by_name": True}


class TtsPronunciationsResponse(BaseModel):
    entries: List[TtsPronunciation] = Field(default_factory=list)


class TtsPronunciationTestRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    voice_id: str = Field(default="", max_length=40)


class TtsPronunciationTest(BaseModel):
    """dry-run：返回替换后的文本与每条的命中次数，不产生任务。"""

    text: str = ""
    result: str = ""
    hits: List[TtsPronunciationHit] = Field(default_factory=list)


class TtsGenerateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    voice_id: str = ""
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    instruct: str = Field(default="", max_length=200)
    format: TtsFormat = "wav"
    # 从素材生成时带上来源，成品落在源文件旁；纯文本生成落到 data/tts/
    source_kind: Optional[str] = None
    source_ref: Optional[str] = None
    title: str = ""


class TtsDialogueLine(BaseModel):
    voice_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=1000)
    speed: Optional[float] = Field(default=None, ge=0.5, le=2.0)
    instruct: str = Field(default="", max_length=200)


class TtsDialogueRequest(BaseModel):
    lines: List[TtsDialogueLine] = Field(min_length=1, max_length=100)
    format: TtsFormat = "wav"
    title: str = ""


class TtsGpu(BaseModel):
    """安装引导要据此决定是否提供 CUDA 版。"""

    cuda: bool = False
    name: str = ""
    total_mb: int = 0
    free_mb: int = 0


class TtsStatusResponse(BaseModel):
    runtime: TtsRuntimeStatus
    models: TtsModelsStatus
    gpu: TtsGpu = Field(default_factory=TtsGpu)
    models_dir: str = ""
    runtimes_dir: str = ""
    voices: List[TtsVoice] = Field(default_factory=list)
    task: Optional[TtsTask] = None
    active_task: Optional[TtsTask] = None
    # 模型加载后才知道：None 表示还没探测过，False 表示这个引擎不支持语气指令
    instruct: Optional[bool] = None
    active_provider: str = "cosyvoice3"
    external_ready: bool = False
    engines: List[Dict[str, Any]] = Field(default_factory=list)
    openai_api_path: str = "/v1/audio/speech"


class TtsProviderConfigUpdate(BaseModel):
    active_provider: Optional[str] = Field(default=None, max_length=32)
    providers: Optional[Dict[str, Dict[str, Any]]] = None


class TtsProviderTestRequest(BaseModel):
    provider_id: Optional[str] = Field(default=None, max_length=32)
    config: Optional[Dict[str, Any]] = None
    text: str = Field(default="你好，这是外部语音引擎的测试试听。", max_length=200)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class TtsVoiceDesignPreviewPayload(BaseModel):
    description: str = Field(min_length=2, max_length=300)
    sample_text: str = Field(default="", max_length=200)
    gender: str = Field(default="auto", max_length=20)
    age: str = Field(default="auto", max_length=20)
    pitch_shift: Optional[float] = Field(default=None, ge=-4.0, le=4.0)
    speed: Optional[float] = Field(default=None, ge=0.75, le=1.4)


class TtsVoiceDesignSavePayload(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    description: str = Field(default="", max_length=300)
    sample_text: str = Field(default="", max_length=200)
    gender: str = Field(default="auto", max_length=20)
    age: str = Field(default="auto", max_length=20)
    pitch_shift: Optional[float] = Field(default=None, ge=-4.0, le=4.0)
    speed: Optional[float] = Field(default=None, ge=0.75, le=1.4)
    preview_id: str = Field(default="", max_length=64)


class TtsVideoDubPayload(BaseModel):
    media_path: str = Field(min_length=1, max_length=1024)
    voice_id: str = Field(min_length=1, max_length=64)
    target_lang: str = Field(default="none", max_length=16)
    keep_bgm: bool = True
    original_volume: float = Field(default=0.15, ge=0.0, le=1.0)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    title: str = Field(default="", max_length=120)
    use_llm_refine: bool = True
    separate_bgm: bool = True
    burn_subtitles: bool = True
    bilingual_subtitles: bool = True
    custom_glossary: Dict[str, str] = Field(default_factory=dict)


class TtsRuntimeInstallRequest(BaseModel):
    variant: TtsRuntimeVariant = "cpu"


class TtsVoicesResponse(BaseModel):
    voices: List[TtsVoice] = Field(default_factory=list)
