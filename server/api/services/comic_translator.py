# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI Comic Bubble Translator & Typesetter.

Pipeline:
1. Vision LLM detects speech bubbles / narration boxes (normalized [ymin, xmin, ymax, xmax] in 0..1000)
   and translates them in context to the target language.
2. OpenCV cleanly erases original text (smooth background fill for uniform bubbles,
   Telea inpainting for complex/screentone backgrounds).
3. Pillow renders crisp CJK vertical (right-to-left) or horizontal centered manga text
   with auto-fit font sizing and optional contrasting stroke.
4. Supports disk caching per page and background full-book batch translation that saves
   a new offline comic entry ready for reading and CBZ/PDF export.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urljoin, urlparse, urlsplit

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import paths
from tools.httpx_util import make_async_client

from . import gallery_archive, model_settings, net_guard, source_runtime

CONFIG_FILENAME = "comic_translate_config.json"
_CONFIG_LOCK = threading.RLock()
_JOBS_LOCK = threading.RLock()
_JOBS: Dict[str, Dict[str, Any]] = {}
_JOB_TASKS: Dict[str, asyncio.Task[Any]] = {}

DEFAULT_CONFIG: Dict[str, Any] = {
    "use_custom_vision": False,
    "provider": "gemini",
    "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
    "model": "gemini-2.5-flash",
    "api_key": "",
    "target_lang": "zh-CN",
    "layout_mode": "auto",  # auto | vertical | horizontal
    "style": "natural",  # natural | faithful | literary
}

LANG_LABELS = {
    "zh-CN": "简体中文",
    "zh-TW": "繁體中文",
    "en": "English",
}

STYLE_PROMPTS = {
    "natural": "Use natural, expressive manga fansub dialogue that reads smoothly and fits character tone.",
    "faithful": "Translate faithfully and accurately, preserving original nuance and terminology.",
    "literary": "Polish the translation with vivid, literary phrasing while keeping dialogue concise enough for speech bubbles.",
}

VERTICAL_PUNCT_MAP = str.maketrans({
    "「": "﹁",
    "」": "﹂",
    "『": "﹃",
    "』": "﹄",
    "（": "︵",
    "）": "︶",
    "(": "︵",
    ")": "︶",
    "【": "︻",
    "】": "︼",
    "《": "︽",
    "》": "︾",
    "〈": "︿",
    "〉": "﹀",
    "—": "︱",
    "─": "︱",
    "…": "︙",
    "~": "≀",
    "～": "≀",
})


class ComicTranslateError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _config_path() -> Path:
    return paths.RUNTIME_DIR / CONFIG_FILENAME


def _translated_cache_dir() -> Path:
    d = gallery_archive._private_galleries_dir() / "_translated"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load_translate_config_raw() -> Dict[str, Any]:
    with _CONFIG_LOCK:
        try:
            with open(_config_path(), "r", encoding="utf-8") as f:
                stored = json.load(f)
        except (OSError, json.JSONDecodeError):
            stored = {}
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(stored, dict):
        for k in DEFAULT_CONFIG:
            if k in stored:
                cfg[k] = stored[k]
    cfg["use_custom_vision"] = bool(cfg.get("use_custom_vision"))
    return cfg


def get_translate_config() -> Dict[str, Any]:
    """Return the translate config with the API key redacted.

    The stored key is never sent back to clients; ``api_key_configured`` lets
    the UI show whether a custom key is saved, and an empty ``api_key`` on save
    keeps the existing value.
    """
    cfg = _load_translate_config_raw()
    raw_key = str(cfg.get("api_key") or "")
    cfg["api_key"] = ""
    cfg["api_key_configured"] = bool(raw_key.strip())
    global_cfg = model_settings.get_settings()
    cfg["global_model"] = global_cfg.get("model", "")
    cfg["global_provider"] = global_cfg.get("provider", "")
    cfg["global_configured"] = bool(global_cfg.get("configured"))
    return cfg


def save_translate_config(payload: Dict[str, Any]) -> Dict[str, Any]:
    with _CONFIG_LOCK:
        cur = _load_translate_config_raw()
        updated = {k: cur[k] for k in DEFAULT_CONFIG}
        if "use_custom_vision" in payload:
            updated["use_custom_vision"] = bool(payload["use_custom_vision"])
        for k in ("provider", "base_url", "model", "api_key", "target_lang", "layout_mode", "style"):
            if k in payload and payload[k] is not None:
                value = str(payload[k]).strip()
                if k == "api_key" and not value:
                    # Empty value means "keep the currently stored key".
                    continue
                updated[k] = value
        if updated["target_lang"] not in LANG_LABELS:
            updated["target_lang"] = "zh-CN"
        if updated["layout_mode"] not in ("auto", "vertical", "horizontal"):
            updated["layout_mode"] = "auto"
        if updated["style"] not in STYLE_PROMPTS:
            updated["style"] = "natural"
        updated["base_url"] = updated["base_url"].rstrip("/")
        path = _config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(updated, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    return get_translate_config()


def resolve_vision_settings(override: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    cfg = _load_translate_config_raw()
    if override:
        for k in ("provider", "base_url", "model", "api_key"):
            if override.get(k):
                cfg[k] = str(override[k]).strip()
                cfg["use_custom_vision"] = True

    if cfg.get("use_custom_vision") and cfg.get("base_url") and cfg.get("model"):
        api_key = str(cfg.get("api_key") or "").strip()
        if not api_key and model_settings.requires_api_key(cfg["base_url"]):
            global_cfg = model_settings.get_settings()
            api_key = str(global_cfg.get("api_key") or "").strip()
        if model_settings.requires_api_key(cfg["base_url"]) and not api_key:
            raise ComicTranslateError("请在「AI 汉化设置」中填写视觉模型的 API Key", status_code=409)
        return {
            "provider": str(cfg.get("provider") or "custom").lower(),
            "base_url": str(cfg["base_url"]).rstrip("/"),
            "model": str(cfg["model"]),
            "api_key": api_key,
        }

    try:
        return model_settings.resolve_settings()
    except model_settings.ModelSettingsError as exc:
        raise ComicTranslateError(exc.message, status_code=exc.status_code) from exc


def _resolve_local_file(rel_path: str) -> Optional[Path]:
    clean = str(rel_path or "").strip().lstrip("/")
    if not clean:
        return None
    base = paths.DATA_DIR.resolve()
    allowed_roots = (
        gallery_archive._private_galleries_dir().resolve(),
        gallery_archive._private_media_dir().resolve(),
    )
    target = (base / clean).resolve()
    if target.is_file() and any(root in target.parents for root in allowed_roots):
        return target
    return None


async def _load_source_image_bytes(
    *,
    image_path: str = "",
    image_url: str = "",
    image_b64: str = "",
    source_id: str = "",
) -> Tuple[bytes, str]:
    """Return (raw_image_bytes, source_fingerprint)."""
    if image_b64:
        b64_clean = image_b64.split(",", 1)[-1].strip()
        try:
            raw = base64.b64decode(b64_clean)
        except Exception as exc:
            raise ComicTranslateError("上传的图片 Base64 编码无效", status_code=400) from exc
        return raw, hashlib.sha256(raw).hexdigest()[:24]

    if image_path:
        p = _resolve_local_file(image_path)
        if not p:
            raise ComicTranslateError("指定的本地漫画图片不存在", status_code=404)
        raw = p.read_bytes()
        return raw, hashlib.sha256(raw).hexdigest()[:24]

    url = str(image_url or "").strip()
    if not url:
        raise ComicTranslateError("缺少待汉化的图片地址或路径", status_code=400)

    # Local offline file URL: /api/gallery/file?path=...
    if "/api/gallery/file" in url:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        rel = unquote((qs.get("path") or [""])[0])
        p = _resolve_local_file(rel)
        if not p:
            raise ComicTranslateError("本地漫画图片不存在", status_code=404)
        raw = p.read_bytes()
        return raw, hashlib.sha256(raw).hexdigest()[:24]

    # Proxied source image URL: /api/sources/<sid>/image?url=...
    m_proxy = re.search(r"/api/sources/([^/]+)/image\?", url)
    if m_proxy:
        if not source_id:
            source_id = unquote(m_proxy.group(1))
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        url = unquote((qs.get("url") or [""])[0])

    if not url.startswith(("http://", "https://")):
        raise ComicTranslateError("不支持的图片地址格式", status_code=400)

    headers: Dict[str, str] = {"User-Agent": source_runtime._DEFAULT_UA}
    proxy_url: Optional[str] = None
    image_decrypt: Any = None
    allowed_domains: List[str] = []
    if source_id:
        proxy_url = source_runtime.effective_proxy_url(source_id)
        try:
            allowed_domains = await source_runtime.get_plugin_allowed_domains(source_id)
        except Exception:
            allowed_domains = []
        if allowed_domains and not source_runtime._url_matches_domains(url, allowed_domains):
            raise ComicTranslateError("图片地址不在该插件声明允许访问的域名内，已拦截", status_code=400)
        headers = await source_runtime.build_plugin_request_headers(source_id, target_url=url)
        try:
            manifest = await source_runtime.invoke_plugin(source_id, "__manifest__", timeout_sec=5.0)
            if isinstance(manifest, dict):
                image_decrypt = manifest.get("imageDecrypt")
        except Exception:
            pass
    else:
        proxy_url = source_runtime.effective_global_proxy_url()

    try:
        async with make_async_client(timeout=30.0, proxy_url=proxy_url) as client:
            current_url = url
            current_headers = dict(headers)
            resp = None
            for _hop in range(6):
                try:
                    net_guard.validate_external_url(current_url)
                except net_guard.UnsafeNetworkTarget as exc:
                    raise ComicTranslateError(f"图片地址不安全：{exc}", status_code=400) from exc
                if allowed_domains and not source_runtime._url_matches_domains(current_url, allowed_domains):
                    raise ComicTranslateError("图片重定向到了插件未声明的域名，已拦截", status_code=400)
                resp = await client.get(current_url, headers=current_headers, follow_redirects=False)
                location = resp.headers.get("location") if resp.status_code in (301, 302, 303, 307, 308) else None
                if not location:
                    break
                next_url = urljoin(current_url, location.strip())
                if (urlsplit(next_url).hostname or "").lower() != (urlsplit(current_url).hostname or "").lower():
                    for key in list(current_headers.keys()):
                        if key.lower() in ("cookie", "authorization", "proxy-authorization"):
                            current_headers.pop(key, None)
                current_url = next_url
            else:
                raise ComicTranslateError("图片地址重定向次数过多", status_code=400)
            if resp is None:
                raise ComicTranslateError("拉取原图失败", status_code=502)
            if resp.status_code >= 400:
                raise ComicTranslateError(f"拉取原图失败（HTTP {resp.status_code}）", status_code=502)
            raw = resp.content
    except ComicTranslateError:
        raise
    except Exception as exc:
        raise ComicTranslateError(f"下载原图失败：{exc}", status_code=502) from exc

    if image_decrypt:
        try:
            raw, _ = source_runtime.decrypt_image_bytes(raw, image_decrypt)
        except Exception:
            pass

    if not raw:
        raise ComicTranslateError("拉取到的原图为空", status_code=502)
    return raw, hashlib.sha256(raw).hexdigest()[:24]


def _prepare_vision_jpeg_b64(img: Image.Image, max_side: int = 1600) -> str:
    rgb = img.convert("RGB")
    w, h = rgb.size
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        rgb = rgb.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=88, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _build_vision_prompt(target_lang: str, style: str) -> str:
    lang_name = LANG_LABELS.get(target_lang, "简体中文")
    style_hint = STYLE_PROMPTS.get(style, STYLE_PROMPTS["natural"])
    return (
        "You are a professional manga/comic typesetter and translator.\n"
        f"Detect ALL readable dialogue bubbles, narration boxes, and clear text blocks on this comic page, "
        f"and translate each into {lang_name}.\n"
        f"{style_hint}\n"
        "Return STRICT JSON ONLY (no markdown, no explanation) with this exact schema:\n"
        '{"regions":[{"box":[ymin,xmin,ymax,xmax],"source_text":"...","translated_text":"...",'
        '"orientation":"vertical|horizontal","bg_type":"white|dark|complex","text_color":"#141414"}]}'
        "\nRules:\n"
        "- box coordinates MUST be integers in 0..1000 normalized to image height (ymin, ymax) and width (xmin, xmax).\n"
        "- Keep each box tightly enclosing the text inside the bubble (do not cover bubble tails or artwork outside).\n"
        "- Skip tiny background sound effects unless clearly readable and meaningful.\n"
        "- Set orientation to 'vertical' for tall Japanese/Chinese manga bubbles, 'horizontal' for wide boxes or English text.\n"
        "- Set bg_type to 'white' for light/white bubbles, 'dark' for black/dark bubbles, 'complex' for textured/artwork backgrounds.\n"
        "- If there is no text on the page, return {\"regions\":[]}."
    )


def _extract_json_payload(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        return {"regions": []}
    # Strip markdown fences
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {"regions": []}
    return parsed if isinstance(parsed, dict) else {"regions": []}


def _normalize_regions(raw_regions: Any, img_w: int, img_h: int) -> List[Dict[str, Any]]:
    if not isinstance(raw_regions, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw_regions:
        if not isinstance(item, dict):
            continue
        translated = str(item.get("translated_text") or "").strip()
        if not translated:
            continue
        box = item.get("box")
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        try:
            ymin, xmin, ymax, xmax = [float(v) for v in box]
        except (TypeError, ValueError):
            continue
        # Clamp to 0..1000
        ymin = max(0.0, min(1000.0, ymin))
        ymax = max(0.0, min(1000.0, ymax))
        xmin = max(0.0, min(1000.0, xmin))
        xmax = max(0.0, min(1000.0, xmax))
        if ymax <= ymin + 5 or xmax <= xmin + 5:
            continue
        x1 = int(round(xmin / 1000.0 * img_w))
        y1 = int(round(ymin / 1000.0 * img_h))
        x2 = int(round(xmax / 1000.0 * img_w))
        y2 = int(round(ymax / 1000.0 * img_h))
        if (x2 - x1) < 12 or (y2 - y1) < 12:
            continue
        orientation = str(item.get("orientation") or "auto").lower()
        if orientation not in ("vertical", "horizontal"):
            orientation = "vertical" if (y2 - y1) > (x2 - x1) * 1.15 else "horizontal"
        bg_type = str(item.get("bg_type") or "white").lower()
        if bg_type not in ("white", "dark", "complex"):
            bg_type = "white"
        out.append({
            "box": [int(ymin), int(xmin), int(ymax), int(xmax)],
            "px_box": [x1, y1, x2, y2],
            "source_text": str(item.get("source_text") or "").strip(),
            "translated_text": translated,
            "orientation": orientation,
            "bg_type": bg_type,
            "text_color": str(item.get("text_color") or "").strip(),
        })
    return out


async def detect_and_translate_regions(
    img: Image.Image,
    *,
    config: Dict[str, str],
    target_lang: str,
    style: str,
) -> List[Dict[str, Any]]:
    jpeg_b64 = _prepare_vision_jpeg_b64(img)
    prompt = _build_vision_prompt(target_lang, style)
    protocol = model_settings.provider_protocol(config.get("provider", ""))

    if protocol == "anthropic":
        url = model_settings._messages_url(config["base_url"])
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": model_settings.ANTHROPIC_VERSION,
        }
        if config.get("api_key"):
            headers["x-api-key"] = config["api_key"]
        payload: Dict[str, Any] = {
            "model": config["model"],
            "max_tokens": 4096,
            "temperature": 0.2,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": jpeg_b64,
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
    else:
        url = model_settings.chat_url(config["base_url"])
        headers = model_settings._headers(config)
        payload = {
            "model": config["model"],
            "temperature": 0.2,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{jpeg_b64}"},
                        },
                    ],
                }
            ],
        }

    try:
        async with make_async_client(timeout=120.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
    except Exception as exc:
        raise ComicTranslateError(f"调用视觉模型失败：{exc}", status_code=502) from exc

    if resp.status_code >= 400:
        msg = model_settings._error_message(resp)
        low = msg.lower()
        if any(tok in low for tok in ("image_url", "vision", "multimodal", "unsupported", "unknown variant")):
            raise ComicTranslateError(
                f"当前模型（{config['model']}）不支持图片识别。请在「AI 汉化设置」中开启专用视觉模型（如 gemini-2.5-flash / gpt-4o-mini / qwen-vl-max / claude-sonnet-4-6）。",
                status_code=400,
            )
        raise ComicTranslateError(msg, status_code=502)

    try:
        data = resp.json()
    except ValueError as exc:
        raise ComicTranslateError("视觉模型返回了非 JSON 内容", status_code=502) from exc

    raw_text = ""
    if protocol == "anthropic":
        blocks = data.get("content") if isinstance(data, dict) else []
        if isinstance(blocks, list):
            raw_text = "".join(
                str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
            )
    else:
        choices = data.get("choices") if isinstance(data, dict) else []
        if isinstance(choices, list) and choices:
            msg_obj = choices[0].get("message") if isinstance(choices[0], dict) else {}
            content = msg_obj.get("content") if isinstance(msg_obj, dict) else ""
            if isinstance(content, list):
                raw_text = "".join(
                    str(part.get("text") or "")
                    for part in content
                    if isinstance(part, dict) and part.get("type") == "text"
                )
            else:
                raw_text = str(content or "")

    parsed = _extract_json_payload(raw_text)
    return _normalize_regions(parsed.get("regions"), img.width, img.height)


def _sample_border_stats(bgr: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> Tuple[Tuple[int, int, int], float]:
    h, w = bgr.shape[:2]
    pad = 3
    bx1, by1 = max(0, x1 - pad), max(0, y1 - pad)
    bx2, by2 = min(w, x2 + pad), min(h, y2 + pad)
    roi = bgr[by1:by2, bx1:bx2]
    if roi.size == 0:
        return (255, 255, 255), 0.0
    rh, rw = roi.shape[:2]
    if rh <= 6 or rw <= 6:
        med = np.median(roi.reshape(-1, 3), axis=0)
        std = float(np.std(roi))
        return (int(med[0]), int(med[1]), int(med[2])), std
    ring = np.concatenate(
        [
            roi[:3, :, :].reshape(-1, 3),
            roi[-3:, :, :].reshape(-1, 3),
            roi[:, :3, :].reshape(-1, 3),
            roi[:, -3:, :].reshape(-1, 3),
        ],
        axis=0,
    )
    med = np.median(ring, axis=0)
    std = float(np.mean(np.std(ring, axis=0)))
    return (int(med[0]), int(med[1]), int(med[2])), std


def erase_text_regions(img: Image.Image, regions: List[Dict[str, Any]]) -> Tuple[Image.Image, List[Dict[str, Any]]]:
    """Erase original text inside each region using clean bubble fill or OpenCV Telea inpainting."""
    rgb = np.array(img.convert("RGB"))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]

    enriched: List[Dict[str, Any]] = []
    for reg in regions:
        x1, y1, x2, y2 = reg["px_box"]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        rw, rh = x2 - x1, y2 - y1
        if rw < 8 or rh < 8:
            continue

        bg_bgr, border_std = _sample_border_stats(bgr, x1, y1, x2, y2)
        bg_luma = 0.114 * bg_bgr[0] + 0.587 * bg_bgr[1] + 0.299 * bg_bgr[2]
        is_uniform = border_std < 26.0 or reg["bg_type"] in ("white", "dark")

        if is_uniform and border_std < 38.0:
            # Smooth feathered rounded-pill / ellipse fill matching sampled bubble background
            mask = np.zeros((rh, rw), dtype=np.float32)
            cv2.ellipse(
                mask,
                (rw // 2, rh // 2),
                (max(1, int(rw * 0.48)), max(1, int(rh * 0.48))),
                0,
                0,
                360,
                1.0,
                -1,
            )
            # Also cover inner rectangle slightly so corner characters are cleanly erased
            inset_x = max(1, int(rw * 0.08))
            inset_y = max(1, int(rh * 0.08))
            cv2.rectangle(mask, (inset_x, inset_y), (max(inset_x + 1, rw - inset_x), max(inset_y + 1, rh - inset_y)), 1.0, -1)
            ksize = max(3, (min(rw, rh) // 12) | 1)
            mask = cv2.GaussianBlur(mask, (ksize, ksize), 0)
            roi = bgr[y1:y2, x1:x2].astype(np.float32)
            fill = np.full_like(roi, bg_bgr, dtype=np.float32)
            blended = roi * (1.0 - mask[..., None]) + fill * mask[..., None]
            bgr[y1:y2, x1:x2] = np.clip(blended, 0, 255).astype(np.uint8)
        else:
            # Complex/screentone background: detect high-contrast foreground strokes & Telea inpaint
            roi = bgr[y1:y2, x1:x2]
            gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            if bg_luma >= 128:
                text_mask = cv2.adaptiveThreshold(
                    gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 10
                )
            else:
                text_mask = cv2.adaptiveThreshold(
                    gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 15, -10
                )
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
            text_mask = cv2.dilate(text_mask, kernel, iterations=1)
            inpainted = cv2.inpaint(roi, text_mask, 4, cv2.INPAINT_TELEA)
            bgr[y1:y2, x1:x2] = inpainted

        item = dict(reg)
        item["_bg_luma"] = bg_luma
        item["_is_complex"] = not (is_uniform and border_std < 38.0)
        enriched.append(item)

    cleaned_rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return Image.fromarray(cleaned_rgb), enriched


_FONT_CACHE: Dict[int, ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_FONT_PATH_RESOLVED: Optional[str] = None


def _find_cjk_font_path() -> Optional[str]:
    global _FONT_PATH_RESOLVED
    if _FONT_PATH_RESOLVED is not None:
        return _FONT_PATH_RESOLVED or None
    candidates = [
        # Windows
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
        # macOS
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        # Linux
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    for path in candidates:
        if os.path.isfile(path):
            _FONT_PATH_RESOLVED = path
            return path
    _FONT_PATH_RESOLVED = ""
    return None


def _get_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    sz = max(10, int(size))
    cached = _FONT_CACHE.get(sz)
    if cached is not None:
        return cached
    font_path = _find_cjk_font_path()
    if font_path:
        try:
            font = ImageFont.truetype(font_path, sz)
            _FONT_CACHE[sz] = font
            return font
        except OSError:
            pass
    font = ImageFont.load_default()
    _FONT_CACHE[sz] = font
    return font


def _wrap_horizontal(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> List[str]:
    lines: List[str] = []
    for para in text.splitlines():
        para = para.strip()
        if not para:
            continue
        cur = ""
        for ch in para:
            cand = cur + ch
            bbox = draw.textbbox((0, 0), cand, font=font)
            if (bbox[2] - bbox[0]) <= max_width or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = ch
        if cur:
            lines.append(cur)
    return lines or [text]


def _draw_horizontal_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: Tuple[int, int, int, int],
    fill: Tuple[int, int, int],
    stroke_fill: Optional[Tuple[int, int, int]],
    stroke_width: int,
) -> None:
    x1, y1, x2, y2 = box
    pad_x = max(4, int((x2 - x1) * 0.08))
    pad_y = max(4, int((y2 - y1) * 0.08))
    avail_w = max(16, (x2 - x1) - pad_x * 2)
    avail_h = max(16, (y2 - y1) - pad_y * 2)

    best_size = 12
    best_lines = [text]
    lo, hi = 11, min(44, max(14, int(avail_h * 0.65)))
    while lo <= hi:
        mid = (lo + hi) // 2
        font = _get_font(mid)
        lines = _wrap_horizontal(draw, text, font, avail_w)
        line_h = int(mid * 1.24)
        total_h = line_h * len(lines)
        max_lw = max((draw.textbbox((0, 0), ln, font=font)[2] for ln in lines), default=0)
        if total_h <= avail_h and max_lw <= avail_w + 4:
            best_size = mid
            best_lines = lines
            lo = mid + 1
        else:
            hi = mid - 1

    font = _get_font(best_size)
    line_h = int(best_size * 1.24)
    total_h = line_h * len(best_lines)
    cur_y = y1 + (y2 - y1 - total_h) // 2
    for ln in best_lines:
        bbox = draw.textbbox((0, 0), ln, font=font)
        lw = bbox[2] - bbox[0]
        cur_x = x1 + (x2 - x1 - lw) // 2
        draw.text(
            (cur_x, cur_y),
            ln,
            font=font,
            fill=fill,
            stroke_width=stroke_width if stroke_fill else 0,
            stroke_fill=stroke_fill,
        )
        cur_y += line_h


def _split_vertical_columns(text: str, chars_per_col: int) -> List[str]:
    clean = text.translate(VERTICAL_PUNCT_MAP)
    cols: List[str] = []
    for para in clean.splitlines():
        para = para.strip()
        if not para:
            continue
        for i in range(0, len(para), max(1, chars_per_col)):
            cols.append(para[i : i + max(1, chars_per_col)])
    return cols or [clean]


def _draw_vertical_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: Tuple[int, int, int, int],
    fill: Tuple[int, int, int],
    stroke_fill: Optional[Tuple[int, int, int]],
    stroke_width: int,
) -> None:
    x1, y1, x2, y2 = box
    pad_x = max(4, int((x2 - x1) * 0.10))
    pad_y = max(4, int((y2 - y1) * 0.08))
    avail_w = max(16, (x2 - x1) - pad_x * 2)
    avail_h = max(16, (y2 - y1) - pad_y * 2)

    best_size = 12
    best_cols = [text]
    lo, hi = 11, min(40, max(14, int(avail_w * 0.65)))
    while lo <= hi:
        mid = (lo + hi) // 2
        char_step = int(mid * 1.12)
        col_step = int(mid * 1.24)
        chars_per_col = max(1, avail_h // max(1, char_step))
        cols = _split_vertical_columns(text, chars_per_col)
        total_w = col_step * len(cols)
        if total_w <= avail_w:
            best_size = mid
            best_cols = cols
            lo = mid + 1
        else:
            hi = mid - 1

    font = _get_font(best_size)
    char_step = int(best_size * 1.12)
    col_step = int(best_size * 1.24)
    total_w = col_step * len(best_cols)
    # Right-to-left traditional manga column order
    right_start_x = x1 + (x2 - x1 + total_w) // 2 - col_step
    for col_idx, col_text in enumerate(best_cols):
        col_x = right_start_x - col_idx * col_step
        col_h = char_step * len(col_text)
        start_y = y1 + (y2 - y1 - col_h) // 2
        for char_idx, ch in enumerate(col_text):
            bbox = draw.textbbox((0, 0), ch, font=font)
            cw = bbox[2] - bbox[0]
            cx = col_x + (col_step - cw) // 2
            cy = start_y + char_idx * char_step
            draw.text(
                (cx, cy),
                ch,
                font=font,
                fill=fill,
                stroke_width=stroke_width if stroke_fill else 0,
                stroke_fill=stroke_fill,
            )


def render_translated_regions(
    img: Image.Image,
    regions: List[Dict[str, Any]],
    *,
    target_lang: str = "zh-CN",
    layout_mode: str = "auto",
) -> Image.Image:
    canvas = img.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas)
    is_cjk_target = target_lang.startswith("zh")

    for reg in regions:
        x1, y1, x2, y2 = reg["px_box"]
        text = reg["translated_text"]
        bg_luma = float(reg.get("_bg_luma", 240.0))
        is_complex = bool(reg.get("_is_complex", False))

        if bg_luma < 115:
            fill = (250, 250, 250)
            stroke_fill = (18, 18, 18) if is_complex else None
        else:
            fill = (20, 20, 22)
            stroke_fill = (255, 255, 255) if is_complex else None
        stroke_width = 2 if stroke_fill else 0

        use_vertical = False
        if is_cjk_target:
            if layout_mode == "vertical":
                use_vertical = True
            elif layout_mode == "horizontal":
                use_vertical = False
            else:
                use_vertical = reg.get("orientation") == "vertical" and (y2 - y1) >= (x2 - x1) * 0.95

        if use_vertical:
            _draw_vertical_text(draw, text, (x1, y1, x2, y2), fill, stroke_fill, stroke_width)
        else:
            _draw_horizontal_text(draw, text, (x1, y1, x2, y2), fill, stroke_fill, stroke_width)

    return canvas


async def translate_comic_page(
    *,
    image_path: str = "",
    image_url: str = "",
    image_b64: str = "",
    source_id: str = "",
    target_lang: Optional[str] = None,
    layout_mode: Optional[str] = None,
    style: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    cfg = get_translate_config()
    eff_lang = target_lang or cfg["target_lang"]
    eff_layout = layout_mode or cfg["layout_mode"]
    eff_style = style or cfg["style"]
    vision_cfg = resolve_vision_settings()

    raw_bytes, img_hash = await _load_source_image_bytes(
        image_path=image_path,
        image_url=image_url,
        image_b64=image_b64,
        source_id=source_id,
    )
    cache_key = hashlib.sha256(
        f"{img_hash}|{eff_lang}|{eff_layout}|{eff_style}|{vision_cfg['model']}".encode("utf-8")
    ).hexdigest()[:24]

    cache_dir = _translated_cache_dir()
    out_png = cache_dir / f"{cache_key}.png"
    out_meta = cache_dir / f"{cache_key}.json"
    rel_out = out_png.relative_to(paths.DATA_DIR).as_posix()
    translated_url = f"/api/gallery/file?path={rel_out}"

    if not force and out_png.is_file() and out_meta.is_file():
        try:
            meta = json.loads(out_meta.read_text(encoding="utf-8"))
            return {
                "ok": True,
                "cached": True,
                "cache_key": cache_key,
                "translated_path": rel_out,
                "translated_url": translated_url,
                "region_count": len(meta.get("regions") or []),
                "regions": meta.get("regions") or [],
                "model": meta.get("model") or vision_cfg["model"],
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception:
            pass

    try:
        pil_img = Image.open(io.BytesIO(raw_bytes))
        pil_img.load()
    except Exception as exc:
        raise ComicTranslateError(f"无法解析漫画图片格式：{exc}", status_code=400) from exc

    regions = await detect_and_translate_regions(
        pil_img,
        config=vision_cfg,
        target_lang=eff_lang,
        style=eff_style,
    )
    if regions:
        cleaned_img, enriched = erase_text_regions(pil_img, regions)
        final_img = render_translated_regions(
            cleaned_img,
            enriched,
            target_lang=eff_lang,
            layout_mode=eff_layout,
        )
    else:
        final_img = pil_img.convert("RGB")

    final_img.save(out_png, format="PNG", optimize=True)
    public_regions = [
        {
            "box": r["box"],
            "source_text": r["source_text"],
            "translated_text": r["translated_text"],
            "orientation": r["orientation"],
        }
        for r in regions
    ]
    out_meta.write_text(
        json.dumps(
            {
                "cache_key": cache_key,
                "model": vision_cfg["model"],
                "target_lang": eff_lang,
                "layout_mode": eff_layout,
                "style": eff_style,
                "regions": public_regions,
                "created_at": _now_iso(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "ok": True,
        "cached": False,
        "cache_key": cache_key,
        "translated_path": rel_out,
        "translated_url": translated_url,
        "region_count": len(public_regions),
        "regions": public_regions,
        "model": vision_cfg["model"],
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }


def list_translate_jobs() -> List[Dict[str, Any]]:
    with _JOBS_LOCK:
        return sorted(_JOBS.values(), key=lambda j: j.get("created_at", ""), reverse=True)


def get_translate_job(job_id: str) -> Optional[Dict[str, Any]]:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None


def enqueue_book_translate_job(
    *,
    offline_item_id: str,
    target_lang: Optional[str] = None,
    layout_mode: Optional[str] = None,
    style: Optional[str] = None,
) -> Dict[str, Any]:
    # Pre-validate vision settings before starting background job
    resolve_vision_settings()

    items = gallery_archive.list_offline_galleries()
    target = next((it for it in items if it.get("id") == offline_item_id), None)
    if not target:
        raise ComicTranslateError("未找到对应的离线漫画条目", status_code=404)
    image_paths = target.get("image_paths") or []
    if not image_paths:
        raise ComicTranslateError("该条目不包含可汉化的漫画图片", status_code=400)

    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "offline_item_id": offline_item_id,
        "title": str(target.get("title") or "comic"),
        "status": "running",
        "total": len(image_paths),
        "completed": 0,
        "translated_regions": 0,
        "result_item_id": "",
        "error": "",
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    }
    with _JOBS_LOCK:
        _JOBS[job_id] = job

    async def _runner() -> None:
        translated_rel_paths: List[str] = []
        total_regions = 0
        try:
            for rel_img in image_paths:
                res = await translate_comic_page(
                    image_path=str(rel_img),
                    target_lang=target_lang,
                    layout_mode=layout_mode,
                    style=style,
                )
                translated_rel_paths.append(res["translated_path"])
                total_regions += int(res.get("region_count") or 0)
                with _JOBS_LOCK:
                    job["completed"] += 1
                    job["translated_regions"] = total_regions
                    job["updated_at"] = _now_iso()

            # Save translated pages as a new offline gallery item for reading & CBZ/PDF export
            new_slug = f"ai-zh-{uuid.uuid4().hex[:10]}"
            dest_dir = gallery_archive._private_galleries_dir() / new_slug
            dest_dir.mkdir(parents=True, exist_ok=True)
            saved_files: List[Path] = []
            for idx, src_rel in enumerate(translated_rel_paths, start=1):
                src_file = (paths.DATA_DIR / src_rel).resolve()
                dst_file = dest_dir / f"{idx:04d}.png"
                dst_file.write_bytes(src_file.read_bytes())
                saved_files.append(dst_file)

            orig_title = str(target.get("title") or "未命名漫画")
            new_title = orig_title if orig_title.startswith("【AI汉化】") else f"【AI汉化】{orig_title}"
            gallery_archive._register_offline_gallery(new_slug, new_title, saved_files)

            with _JOBS_LOCK:
                job["status"] = "completed"
                job["result_item_id"] = new_slug
                job["updated_at"] = _now_iso()
        except Exception as exc:
            with _JOBS_LOCK:
                job["status"] = "failed"
                job["error"] = str(getattr(exc, "message", None) or exc)
                job["updated_at"] = _now_iso()
        finally:
            _JOB_TASKS.pop(job_id, None)

    loop = asyncio.get_running_loop()
    _JOB_TASKS[job_id] = loop.create_task(_runner())
    return dict(job)
