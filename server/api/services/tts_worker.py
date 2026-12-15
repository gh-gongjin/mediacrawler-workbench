# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""在独立 Python 3.11 运行时里跑的合成 worker。

不能 import 主工程任何模块（两边解释器与依赖都不同）。协议是行分隔 JSON：

主 → worker   {"cmd":"load","model_dir":"...","device":"cuda"}
worker → 主   {"type":"ready","load_seconds":12.3,"device":"cuda","sample_rate":24000}
主 → worker   {"cmd":"synthesize","id":"...","text":"...","prompt_text":"...",
               "prompt_wav":"...","out":"...","speed":1.0}
worker → 主   {"type":"done","id":"...","seconds":8.4}
主 → worker   {"cmd":"cancel","id":"..."}（逐句之间检查）
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from typing import Any, Dict, Optional

# CosyVoice3 的 llm 硬断言提示文本里必须带 <|endofprompt|>，官方示例的写法就是
# 「You are a helpful assistant.<|endofprompt|>」+ 参考音频原文；少这段前缀时
# LLM 线程直接 assert 掉，输出 0 个 token，下游 HiFiGAN 会报卷积核大于输入尺寸
COSYVOICE3_PROMPT_PREFIX = "You are a helpful assistant.<|endofprompt|>"


def _cosyvoice3_prompt_text(text: str) -> str:
    clean = (text or "").strip()
    if "<|endofprompt|>" in clean:
        return clean
    return COSYVOICE3_PROMPT_PREFIX + clean


# instruct2 的指令文本走的是 zero_shot 的 prompt_text 槽位，同样要带 <|endofprompt|>；
# 官方 instruct_list 的写法是前缀 + 指令 + <|endofprompt|>，作用在句尾而不是句首
COSYVOICE3_INSTRUCT_PREFIX = "You are a helpful assistant. "


def _cosyvoice3_instruct_text(text: str) -> str:
    clean = (text or "").strip()
    if "<|endofprompt|>" in clean:
        return clean
    if clean.startswith(COSYVOICE3_INSTRUCT_PREFIX.strip()):
        return clean + "<|endofprompt|>"
    return COSYVOICE3_INSTRUCT_PREFIX + clean + "<|endofprompt|>"


def _emit(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _ensure_optional_stubs() -> None:
    """精简运行时不含训练期才用的 pyarrow/pyworld，但 cosyvoice3.yaml 导入 processor.py 会触发顶层 import。"""
    import importlib
    import types

    for mod_name in ("pyarrow", "pyarrow.parquet", "pyworld"):
        try:
            importlib.import_module(mod_name)
        except ImportError:
            stub = types.ModuleType(mod_name)
            sys.modules.setdefault(mod_name, stub)
            if "." in mod_name:
                parent_name, child_name = mod_name.rsplit(".", 1)
                parent = sys.modules.get(parent_name)
                if parent is not None:
                    setattr(parent, child_name, stub)


class Worker:
    def __init__(self) -> None:
        self.model = None
        self.sample_rate = 24000
        self.device = "cpu"
        self.model_dir = ""
        self.canceled: set[str] = set()
        self._spk_cache: Dict[tuple[str, float, str], str] = {}

    # ------------------------------------------------------------------ 命令

    def handle(self, message: Dict[str, Any]) -> None:
        command = str(message.get("cmd") or "")
        if command == "load":
            self.load(message)
        elif command == "synthesize":
            self.synthesize(message)
        elif command == "cancel":
            self.canceled.add(str(message.get("id") or ""))
        elif command == "ping":
            _emit({"type": "pong"})
        elif command == "shutdown":
            raise SystemExit(0)
        else:
            _emit({"type": "error", "message": f"未知命令: {command}"})

    def load(self, message: Dict[str, Any]) -> None:
        started = time.time()
        self.model_dir = str(message.get("model_dir") or "")
        self.device = str(message.get("device") or "cpu")
        try:
            import torch

            _ensure_optional_stubs()
            from cosyvoice.cli.cosyvoice import CosyVoice3

            if self.device == "cuda" and not torch.cuda.is_available():
                _emit({"type": "warning", "message": "CUDA 不可用，回退 CPU"})
                self.device = "cpu"
            # CosyVoice3 在部分显卡（如 Turing/GTX 16 系）上 fp16 易溢出为 NaN 导致全静音；默认使用 fp32
            use_fp16 = self.device == "cuda" and os.environ.get("MW_TTS_FP16") == "1"
            try:
                self.model = CosyVoice3(self.model_dir, fp16=use_fp16)
            except Exception as fp16_exc:  # noqa: BLE001
                if not use_fp16:
                    raise
                _emit({"type": "warning", "message": f"FP16 加载失败，回退 FP32: {fp16_exc}"})
                self.model = CosyVoice3(self.model_dir, fp16=False)
            self._spk_cache.clear()
            self.sample_rate = int(getattr(self.model, "sample_rate", 24000) or 24000)
            _emit(
                {
                    "type": "ready",
                    "load_seconds": round(time.time() - started, 1),
                    "device": self.device,
                    "sample_rate": self.sample_rate,
                    # 语气指令只有 CosyVoice2 系（含 3）才有 instruct2；探测不到就让界面禁用
                    "instruct": hasattr(self.model, "inference_instruct2"),
                }
            )
        except Exception as exc:  # noqa: BLE001 - 失败原因原样回给主进程
            _emit(
                {
                    "type": "error",
                    "message": f"模型加载失败: {exc}",
                    "traceback": traceback.format_exc()[-4000:],
                }
            )

    def synthesize(self, message: Dict[str, Any]) -> None:
        task_id = str(message.get("id") or "")
        started = time.time()
        if self.model is None:
            _emit({"type": "error", "id": task_id, "message": "模型尚未加载"})
            return
        if task_id in self.canceled:
            self.canceled.discard(task_id)
            _emit({"type": "canceled", "id": task_id})
            return
        try:
            import torch
            import torchaudio

            text = str(message.get("text") or "")
            prompt_text = _cosyvoice3_prompt_text(str(message.get("prompt_text") or ""))
            prompt_wav = str(message.get("prompt_wav") or "")
            out = str(message.get("out") or "")
            speed = float(message.get("speed") or 1.0)
            instruct = str(message.get("instruct") or "").strip()
            with torch.no_grad():
                if instruct and hasattr(self.model, "inference_instruct2"):
                    # instruct2 只要参考音频，不再吃参考文本
                    chunks = list(
                        self.model.inference_instruct2(
                            text,
                            _cosyvoice3_instruct_text(instruct),
                            prompt_wav,
                            stream=False,
                            speed=speed,
                        )
                    )
                else:
                    if instruct:
                        _emit(
                            {
                                "type": "warning",
                                "message": "当前引擎不支持语气指令，已按零样本克隆合成",
                            }
                        )
                    chunks = self._infer_zero_shot(text, prompt_text, prompt_wav, speed)
            if task_id in self.canceled or not chunks:
                self.canceled.discard(task_id)
                _emit({"type": "canceled", "id": task_id})
                return
            audio = torch.cat([chunk["tts_speech"] for chunk in chunks], dim=1)
            if not torch.isfinite(audio).all() or float(audio.abs().max().item()) < 1e-5:
                _emit(
                    {
                        "type": "error",
                        "id": task_id,
                        "message": "合成输出异常（数值溢出或纯静音），请重试",
                    }
                )
                return
            os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
            # 默认会存成 float32 WAV（format=3），主进程用标准 wave 模块拼接时
            # 只会按 PCM 整数写头，接出来就是噪声，必须显式存 16 位整数
            torchaudio.save(
                out, audio, self.sample_rate, bits_per_sample=16, encoding="PCM_S"
            )
            _emit(
                {
                    "type": "done",
                    "id": task_id,
                    "seconds": round(audio.shape[-1] / max(1, self.sample_rate), 3),
                    "elapsed": round(time.time() - started, 2),
                }
            )
        except Exception as exc:  # noqa: BLE001
            _emit(
                {
                    "type": "error",
                    "id": task_id,
                    "message": f"合成失败: {exc}",
                    "traceback": traceback.format_exc()[-4000:],
                }
            )

    def _infer_zero_shot(
        self, text: str, prompt_text: str, prompt_wav: str, speed: float
    ) -> list[Any]:
        if hasattr(self.model, "add_zero_shot_spk") and prompt_wav:
            try:
                mtime = os.path.getmtime(prompt_wav)
            except OSError:
                mtime = 0.0
            key = (prompt_wav, mtime, prompt_text)
            spk_id = self._spk_cache.get(key)
            if spk_id is None:
                spk_id = f"spk_{abs(hash(key)) & 0xFFFFFFFF:08x}"
                try:
                    self.model.add_zero_shot_spk(prompt_text, prompt_wav, spk_id)
                    self._spk_cache[key] = spk_id
                except Exception:  # noqa: BLE001
                    spk_id = None
            if spk_id is not None:
                try:
                    return list(
                        self.model.inference_zero_shot(
                            text,
                            prompt_text,
                            prompt_wav,
                            zero_shot_spk_id=spk_id,
                            stream=False,
                            speed=speed,
                        )
                    )
                except TypeError:
                    pass
        return list(
            self.model.inference_zero_shot(
                text,
                prompt_text,
                prompt_wav,
                stream=False,
                speed=speed,
            )
        )

    # ------------------------------------------------------------------ 主循环

    def run(self) -> None:
        # Windows 管道默认按本地代码页（cp936）编码，主进程按 UTF-8 解码会直接炸掉读线程
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
        _emit({"type": "hello", "pid": os.getpid()})
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                _emit({"type": "error", "message": "命令不是合法 JSON"})
                continue
            try:
                self.handle(message)
            except SystemExit:
                raise
            except Exception as exc:  # noqa: BLE001
                _emit(
                    {
                        "type": "error",
                        "id": message.get("id"),
                        "message": str(exc),
                        "traceback": traceback.format_exc()[-4000:],
                    }
                )


def main(argv: Optional[list[str]] = None) -> int:
    Worker().run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
