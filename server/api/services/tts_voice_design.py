# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""文本捏音色（Voice Design）：根据自然语言描述生成并塑形定制音色。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_DESIGN_SAMPLE_TEXT = (
    "你好，欢迎来到拾流声音工坊。这是一个通过文字描述定制的专属音色，"
    "你可以用它来给视频配音、朗读小说或制作有声书。"
)

VOICE_DESIGN_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "magnetic_male",
        "label": "磁性男播音",
        "description": "35岁沉稳男性播音员，嗓音低沉有磁性，吐字清晰有力，节奏从容",
        "gender": "male",
        "age": "mature",
        "pitch_shift": -1.5,
        "speed": 0.96,
        "sample_text": "夜深了，城市的灯光渐次亮起。欢迎收听今天的深度故事，我们慢慢说给你听。",
    },
    {
        "id": "gentle_female",
        "label": "温柔知性女声",
        "description": "28岁温柔知性的女性声线，声音柔和温暖，适合情感电台与有声书旁白",
        "gender": "female",
        "age": "young",
        "pitch_shift": -0.3,
        "speed": 0.95,
        "sample_text": "希望你在忙碌的一天之后，能在这里找到片刻的安静和温柔。今晚的故事，从一封旧信开始。",
    },
    {
        "id": "lively_girl",
        "label": "元气少女",
        "description": "活泼开朗的年轻女孩，声音清脆甜美，语速轻快充满朝气",
        "gender": "female",
        "age": "young",
        "pitch_shift": 1.6,
        "speed": 1.08,
        "sample_text": "哈喽大家好呀！今天终于把这期超级有趣的测评做好啦，快跟我一起看看吧！",
    },
    {
        "id": "mystery_narrator",
        "label": "悬疑解说",
        "description": "低沉冷静的男性解说员，语速偏慢，带有一丝神秘感与压迫感",
        "gender": "male",
        "age": "mature",
        "pitch_shift": -2.2,
        "speed": 0.88,
        "sample_text": "没有人知道那天晚上发生了什么。直到三年后，一份被封存的档案再次被打开。",
    },
    {
        "id": "warm_boy",
        "label": "温暖少年",
        "description": "阳光清澈的年轻男生，音色干净自然，亲和力强，适合日常口播",
        "gender": "male",
        "age": "young",
        "pitch_shift": 0.8,
        "speed": 1.02,
        "sample_text": "其实做好这件事并没有想象中那么难，掌握这三个小技巧，你也可以轻松上手。",
    },
    {
        "id": "english_narrator",
        "label": "英语旁白",
        "description": "Natural English male narrator, calm, clear articulation, documentary style",
        "gender": "male",
        "age": "mature",
        "pitch_shift": -0.8,
        "speed": 0.98,
        "sample_text": "Welcome to our studio. This custom voice was crafted purely from a short text description.",
    },
]

_MALE_KEYWORDS = ("男", "大叔", "少年", "播音员", "绅士", "male", "man", "boy", "baritone", "bass")
_FEMALE_KEYWORDS = ("女", "少女", "女孩", "御姐", "知性", "甜美", "萝莉", "姐姐", "female", "woman", "girl")
_CHILD_KEYWORDS = ("童", "小孩", "儿童", "娃娃", "奶声", "child", "kid")
_ENGLISH_KEYWORDS = ("英语", "英文", "美式", "英式", "english", "british", "american")
_DEEP_KEYWORDS = ("低沉", "磁性", "厚重", "浑厚", "沙哑", "沧桑", "沉稳", "大叔", "深沉", "deep", "low", "baritone")
_BRIGHT_KEYWORDS = ("清脆", "甜美", "少女", "萝莉", "高亢", "尖", "明亮", "元气", "活泼", "bright", "cute", "sweet")
_SLOW_KEYWORDS = ("慢", "从容", "娓娓", "舒缓", "柔和", "平静", "calm", "slow")
_FAST_KEYWORDS = ("快", "欢快", "紧凑", "激动", "活力", "元气", "热血", "energetic", "fast")


def parse_voice_description(
    description: str,
    gender: str = "auto",
    age: str = "auto",
    pitch_shift: Optional[float] = None,
    speed: Optional[float] = None,
) -> Dict[str, Any]:
    """把自然语言音色描述解析为基底选择、音高/语速/EQ 参数与语气指令。"""
    raw = (description or "").strip()
    lowered = raw.lower()

    resolved_lang = "en" if any(k in lowered for k in _ENGLISH_KEYWORDS) else "zh"

    resolved_gender = (gender or "auto").strip().lower()
    if resolved_gender not in ("male", "female", "child"):
        if any(k in lowered for k in _CHILD_KEYWORDS):
            resolved_gender = "child"
        elif any(k in lowered for k in _MALE_KEYWORDS) and not any(k in lowered for k in _FEMALE_KEYWORDS):
            resolved_gender = "male"
        elif any(k in lowered for k in _FEMALE_KEYWORDS):
            resolved_gender = "female"
        else:
            resolved_gender = "female"

    resolved_age = (age or "auto").strip().lower()
    if resolved_age not in ("child", "young", "mature", "elder"):
        if resolved_gender == "child" or any(k in lowered for k in _CHILD_KEYWORDS):
            resolved_age = "child"
        elif any(k in lowered for k in ("老", "长者", "沧桑", "elder", "old")):
            resolved_age = "elder"
        elif any(k in lowered for k in ("成熟", "稳重", "大叔", "御姐", "35", "40", "mature")):
            resolved_age = "mature"
        else:
            resolved_age = "young"

    if pitch_shift is None:
        inferred_pitch = 0.0
        if any(k in lowered for k in _DEEP_KEYWORDS):
            inferred_pitch -= 1.5
        if any(k in lowered for k in _BRIGHT_KEYWORDS):
            inferred_pitch += 1.5
        if resolved_age == "elder":
            inferred_pitch -= 0.8
        resolved_pitch = round(max(-4.0, min(4.0, inferred_pitch)), 1)
    else:
        resolved_pitch = round(max(-4.0, min(4.0, float(pitch_shift))), 1)

    if speed is None:
        inferred_speed = 1.0
        if any(k in lowered for k in _SLOW_KEYWORDS):
            inferred_speed = 0.9
        elif any(k in lowered for k in _FAST_KEYWORDS):
            inferred_speed = 1.1
        resolved_speed = round(max(0.75, min(1.4, inferred_speed)), 2)
    else:
        resolved_speed = round(max(0.75, min(1.4, float(speed))), 2)

    if any(k in lowered for k in ("低沉", "磁性", "温暖", "浑厚", "柔和", "warm", "deep")):
        eq_preset = "warm"
    elif any(k in lowered for k in ("清脆", "明亮", "甜美", "元气", "bright", "crisp")):
        eq_preset = "bright"
    else:
        eq_preset = "neutral"

    instruct = f"请用{raw}的语气和音色朗读" if raw else ""

    return {
        "lang": resolved_lang,
        "gender": resolved_gender,
        "age": resolved_age,
        "pitch_shift": resolved_pitch,
        "speed": resolved_speed,
        "eq_preset": eq_preset,
        "instruct": instruct[:180],
    }


def select_base_voice_id(voices: List[Any], profile: Dict[str, Any]) -> str:
    """按解析出的特征挑选最接近的内置基底音色。"""
    ids = {str(getattr(v, "id", "")): v for v in voices if getattr(v, "id", "")}
    if not ids:
        return ""

    lang = profile.get("lang", "zh")
    gender = profile.get("gender", "female")
    age = profile.get("age", "young")
    eq_preset = profile.get("eq_preset", "neutral")

    candidates: List[str] = []
    if lang == "en":
        candidates.extend(["vc_builtin_andrew"])
    if gender == "child":
        candidates.extend(["vc_builtin_yunxia", "vc_builtin_xiaoyi"])
    elif gender == "male":
        if age in ("mature", "elder") or eq_preset == "warm":
            candidates.extend(["vc_builtin_yunyang", "vc_builtin_yunjian", "vc_builtin_yunxi"])
        else:
            candidates.extend(["vc_builtin_yunxi", "vc_builtin_yunjian", "vc_builtin_yunyang"])
    else:
        if eq_preset == "bright" or age == "young":
            candidates.extend(["vc_builtin_xiaoyi", "vc_builtin_xiaoxiao", "vc_builtin_xiaobei"])
        else:
            candidates.extend(["vc_builtin_xiaoxiao", "vc_builtin_xiaobei", "vc_builtin_xiaoyi"])

    for cid in candidates:
        if cid in ids:
            return cid
    return next(iter(ids.keys()))


def apply_acoustic_shaping(
    src_wav: Path,
    dst_wav: Path,
    pitch_semitones: float = 0.0,
    eq_preset: str = "neutral",
    ffmpeg_bin: str = "ffmpeg",
) -> None:
    """用 FFmpeg 对合成参考音频做温和的变调不变速与 EQ 塑形，输出 16kHz 单声道 WAV。"""
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    filters: List[str] = []
    clamped_pitch = max(-4.0, min(4.0, float(pitch_semitones or 0.0)))
    if abs(clamped_pitch) >= 0.1:
        factor = 2.0 ** (clamped_pitch / 12.0)
        atempo = 1.0 / factor
        filters.append(f"asetrate=16000*{factor:.5f}")
        filters.append("aresample=16000")
        filters.append(f"atempo={atempo:.5f}")
    if eq_preset == "warm":
        filters.append("equalizer=f=180:width_type=o:width=1.2:g=2")
    elif eq_preset == "bright":
        filters.append("equalizer=f=4200:width_type=o:width=1.2:g=2")

    base_cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(src_wav),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
    ]
    if filters:
        cmd = [*base_cmd, "-af", ",".join(filters), str(dst_wav)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and dst_wav.is_file() and dst_wav.stat().st_size > 44:
            return

    proc_fallback = subprocess.run([*base_cmd, str(dst_wav)], capture_output=True, text=True, check=False)
    if proc_fallback.returncode != 0 or not dst_wav.is_file():
        shutil.copy2(src_wav, dst_wav)
