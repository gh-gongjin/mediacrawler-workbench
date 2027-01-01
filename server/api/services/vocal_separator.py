# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""人声 / 伴奏分离服务（UVR MDX-NET ONNX 优先，FFmpeg DSP 平滑回退）。

- 当安装了 ``audio-separator`` 且 ``paths.MODELS_DIR / "uvr-onnx"`` 下存在模型时，
  优先调用纯 ONNX MDX-NET 分离；
- 否则回退到零额外依赖的 **FFmpeg 立体声 DSP 分离**：
  - 伴奏（accompaniment）：中置人声相消 ``pan=stereo|c0=c0-c1|c1=c1-c0``
  - 人声（vocals）：中置通道提取 + 200Hz–3600Hz 语音频带带通滤波
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import paths
from media_downloader.ffmpeg import ffmpeg_path


def onnx_separator_available() -> bool:
    try:
        import audio_separator  # noqa: F401

        return True
    except Exception:
        return False


def _ensure_within_roots(target: Path, allowed_roots: Tuple[Path, ...]) -> Path:
    resolved = target.expanduser().resolve(strict=False)
    for root in allowed_roots:
        root_resolved = root.expanduser().resolve(strict=False)
        try:
            resolved.relative_to(root_resolved)
            return resolved
        except ValueError:
            continue
    raise PermissionError(f"路径超出允许范围: {target}")


def _run_ffmpeg(args: list[str]) -> None:
    proc = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=300,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="ignore")[-400:]
        raise RuntimeError(f"FFmpeg 分离失败 (code={proc.returncode}): {err}")


def separate_audio(
    input_path: Path | str,
    *,
    output_dir: Optional[Path | str] = None,
    mode: str = "both",
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Dict[str, Any]:
    """分离人声与伴奏，返回生成的文件路径与使用的引擎名。"""
    src = Path(input_path)
    if allowed_roots is not None:
        src = _ensure_within_roots(src, allowed_roots)
    else:
        src = src.expanduser().resolve(strict=False)
    if not src.is_file():
        raise FileNotFoundError(f"音视频文件不存在: {src}")

    out_dir = Path(output_dir).expanduser().resolve(strict=False) if output_dir else src.parent
    if allowed_roots is not None:
        out_dir = _ensure_within_roots(out_dir, allowed_roots)
    out_dir.mkdir(parents=True, exist_ok=True)

    want_vocals = mode in ("both", "vocals")
    want_accomp = mode in ("both", "accompaniment")
    if not want_vocals and not want_accomp:
        raise ValueError("mode 必须是 both / vocals / accompaniment")

    model_dir = paths.MODELS_DIR / "uvr-onnx"
    if onnx_separator_available() and model_dir.is_dir() and any(model_dir.glob("*.onnx")):
        try:
            from audio_separator.separator import Separator  # type: ignore[import-untyped]

            sep = Separator(output_dir=str(out_dir), model_file_dir=str(model_dir))
            model_file = next(model_dir.glob("*.onnx")).name
            sep.load_model(model_filename=model_file)
            outputs = sep.separate(str(src))
            vocals_p = next((str(out_dir / f) for f in outputs if "vocal" in f.lower()), None)
            accomp_p = next(
                (str(out_dir / f) for f in outputs if "instrument" in f.lower() or "no_vocal" in f.lower()),
                None,
            )
            return {
                "engine": "onnx",
                "vocals_path": vocals_p if want_vocals else None,
                "accompaniment_path": accomp_p if want_accomp else None,
            }
        except Exception:  # noqa: BLE001 - ONNX 分离失败自动回退 FFmpeg DSP
            pass

    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("未找到可用的 ffmpeg 可执行文件，无法执行人声/伴奏分离")

    vocals_path = out_dir / f"{src.stem}.vocals.wav"
    accomp_path = out_dir / f"{src.stem}.accompaniment.wav"

    if want_accomp:
        _run_ffmpeg(
            [
                ffmpeg,
                "-y",
                "-i",
                str(src),
                "-vn",
                "-af",
                "pan=stereo|c0=c0-c1|c1=c1-c0",
                "-c:a",
                "pcm_s16le",
                str(accomp_path),
            ]
        )

    if want_vocals:
        _run_ffmpeg(
            [
                ffmpeg,
                "-y",
                "-i",
                str(src),
                "-vn",
                "-af",
                "pan=mono|c0=0.5*c0+0.5*c1,highpass=f=200,lowpass=f=3600",
                "-c:a",
                "pcm_s16le",
                str(vocals_path),
            ]
        )

    return {
        "engine": "ffmpeg_dsp",
        "vocals_path": str(vocals_path) if want_vocals else None,
        "accompaniment_path": str(accomp_path) if want_accomp else None,
    }
