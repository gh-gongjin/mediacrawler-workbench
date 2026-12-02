# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""从视频/音频提取纯文字。

优先复用源文件旁已有的字幕（``<stem>.<lang>.srt``），不再跑一遍模型；没有字幕时
复用 subtitle_manager 的 Whisper 链路（同一套并发槽位与权重），只识别不写字幕。

成品和原媒体同目录、同名换 ``.txt`` 后缀（``clip.mp4`` → ``clip.txt``）；重新提取
覆盖旧成品，只有同名文件不属于这条素材时才加 `` (n)``。来源与提取音频一致：
``download`` 是链接下载任务，``material`` 是素材库里的本地媒体文件。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import paths
from paths import RUNTIME_DIR
from tools import utils

from ..schemas.text_extract import (
    TextExtractInspectResponse,
    TextExtractTask,
    TextExtractTasksResponse,
    TextOutput,
)
from . import notifications, text_polish
from .link_download import LinkDownloadError, link_download_manager
from .subtitle import (
    SubtitleCanceled,
    SubtitleError,
    subtitle_manager,
    subtitle_path,
)

TASKS_PATH = RUNTIME_DIR / "text_extract_tasks.json"
RESTART_INTERRUPTED = "服务重启，提取已中断"
MAX_CONCURRENT = 1
# AI 校对本旁挂在原文旁：clip.txt → clip.校对.txt，删掉即可回退
POLISHED_SUFFIX = ".校对"

# 复用字幕时的偏好：中文原文最常见，其次英文；翻译轨也照样能当文字用
_SUBTITLE_PREFERENCE = ("zh", "en", "ko", "ja")

_SRT_TIME = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_CJK_CHAR = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
# 中文一段 200 字上下、英文 600 字符；只在大停顿处另起一段，其余按行折行
PARAGRAPH_CHARS_CJK = 200
PARAGRAPH_CHARS_LATIN = 600
# 单行 36 个汉字 / 96 个拉丁字符：接近公众号与字幕阅读的舒适宽度
LINE_CHARS_CJK = 36
LINE_CHARS_LATIN = 96
# 相邻片段间隔超过这个时长才算自然停顿（换气、段落转场）
PARAGRAPH_GAP_SECONDS = 2.5
_SENTENCE_TAIL = set("。！？…!?.")
_SOFT_BREAK = set("，、；：,;:")
_TRAILING_QUOTES = set("”’」』）】》\"'")
# 折行时这些字符不许落在行首，引号/前括号不许落在行尾
_NO_LINE_START = _SENTENCE_TAIL | _SOFT_BREAK | _TRAILING_QUOTES
_NO_LINE_END = set("“‘「『（【《")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _is_cjk_char(char: str) -> bool:
    return bool(char) and bool(_CJK_CHAR.match(char))


def _join_pieces(pieces: List[str]) -> str:
    """拼接字幕行：中文直接连，拉丁文本之间补一个空格。"""
    text = ""
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if text and not _is_cjk_char(text[-1]) and not _is_cjk_char(piece[0]):
            text += " "
        text += piece
    return text


def _ends_sentence(text: str) -> bool:
    stripped = text.rstrip()
    while stripped and stripped[-1] in _TRAILING_QUOTES:
        stripped = stripped[:-1].rstrip()
    return bool(stripped) and stripped[-1] in _SENTENCE_TAIL


def _split_sentences(text: str) -> List[str]:
    """按句末标点切句，保留标点；英文句点后必须跟空白或结尾，避免拆开小数与缩写。"""
    pieces: List[str] = []
    start = 0
    for index, char in enumerate(text):
        if char not in "。！？…!?" and char != ".":
            continue
        if char == "." and index + 1 < len(text) and not text[index + 1].isspace():
            continue
        end = index + 1
        while end < len(text) and text[end] in _TRAILING_QUOTES:
            end += 1
        pieces.append(text[start:end])
        start = end
    if start < len(text):
        pieces.append(text[start:])
    return [piece.strip() for piece in pieces if piece.strip()]


def _timestamp_seconds(hours: str, minutes: str, seconds: str, millis: str) -> float:
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(millis.ljust(3, "0")) / 1000
    )


def _wrap_line(text: str, limit: int) -> List[str]:
    """按行宽折行：优先断在逗号/空白之后，标点不落行首、引号不落行尾。"""
    if len(text) <= limit:
        return [text] if text else []
    lines: List[str] = []
    start = 0
    length = len(text)
    while length - start > limit:
        cut = -1
        for index in range(start + limit, start + max(limit // 2, 1), -1):
            if index < length and text[index] in _NO_LINE_START:
                continue
            if text[index - 1] in _SOFT_BREAK or text[index - 1].isspace():
                cut = index
                break
        if cut <= start:
            cut = start + limit
            while cut < length and text[cut] in _NO_LINE_START:
                cut += 1
        while cut > start and text[cut - 1] in _NO_LINE_END:
            cut -= 1
        if cut <= start:
            cut = start + limit
        piece = text[start:cut].strip()
        if piece:
            lines.append(piece)
        start = cut
        while start < length and text[start].isspace():
            start += 1
    tail = text[start:].strip()
    if tail:
        lines.append(tail)
    return lines or [text]


def parse_srt(content: str) -> List[Tuple[float, float, str]]:
    """把 SRT 解成 ``(start, end, text)``，容忍序号缺失、BOM 与行内换行。"""
    cues: List[Tuple[float, float, str]] = []
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
    for block in blocks:
        lines = [line.strip().lstrip("\ufeff") for line in block.splitlines()]
        lines = [line for line in lines if line]
        if not lines:
            continue
        stamp_index = 0
        if not _SRT_TIME.search(lines[0]) and len(lines) > 1:
            stamp_index = 1
        match = _SRT_TIME.search(lines[stamp_index])
        if not match:
            continue
        start = _timestamp_seconds(*match.groups()[:4])
        end = _timestamp_seconds(*match.groups()[4:])
        text = _join_pieces(lines[stamp_index + 1 :])
        if text:
            cues.append((start, max(end, start), text))
    return cues


def compose_paragraphs(cues: List[Tuple[float, float, str]]) -> Tuple[str, int]:
    """把识别片段拼成按自然停顿分段、段内按行宽折行的纯文本。

    同一段里的句子首尾相接，不再一句一行；只有片段间隔超过自然停顿、或上一
    片段没带句末标点（识别本身给出的分句断点）时才换行/换段。超宽行在逗号
    或字数上限处折行，并保证标点不落在行首。
    """
    cue_texts = [text.strip() for _start, _end, text in cues if text.strip()]
    cjk = bool(cue_texts) and sum(
        1 for char in "".join(cue_texts[:20]) if _is_cjk_char(char)
    ) >= len("".join(cue_texts[:20])) * 0.3
    limit = PARAGRAPH_CHARS_CJK if cjk else PARAGRAPH_CHARS_LATIN
    line_limit = LINE_CHARS_CJK if cjk else LINE_CHARS_LATIN
    joiner = "" if cjk else " "

    paragraphs: List[List[str]] = []
    blocks: List[str] = []
    block = ""
    previous_end: Optional[float] = None
    previous_ended = True

    def push_block() -> None:
        nonlocal block
        if block.strip():
            blocks.append(block.strip())
        block = ""

    def flush() -> None:
        nonlocal blocks
        push_block()
        if blocks:
            lines: List[str] = []
            for raw in blocks:
                lines.extend(_wrap_line(raw, line_limit))
            if lines:
                paragraphs.append(lines)
        blocks = []

    for start, end, text in cues:
        text = " ".join(text.split())
        if not text:
            continue
        paused = (
            previous_end is not None and start - previous_end >= PARAGRAPH_GAP_SECONDS
        )
        if paused:
            flush()
        elif block and not previous_ended:
            # 上一片段没句末标点：识别给出的分句断点，保留换行免得两句黏成一句
            push_block()
        for sentence in _split_sentences(text) or [text]:
            if block and len(block) + len(sentence) > limit:
                push_block()
            if block:
                block += joiner + sentence
            else:
                block = sentence
        previous_ended = _ends_sentence(text)
        previous_end = end
    flush()
    body = "\n\n".join("\n".join(paragraph) for paragraph in paragraphs)
    return body, len(paragraphs)


def count_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


class TextExtractError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class _Media:
    __slots__ = ("path", "title")

    def __init__(self, path: Path, title: str) -> None:
        self.path = path
        self.title = title


class TextExtractManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, asyncio.Task] = {}
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT)
        self._load()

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
            task_id = str(item["id"])
            item.pop("_cancel", None)
            item.pop("part_path", None)
            if item.get("status") in ("queued", "processing"):
                output = Path(str(item.get("output_path") or ""))
                if output.is_file() and output.stat().st_size > 0:
                    try:
                        content = output.read_text(encoding="utf-8-sig")
                    except OSError:
                        content = ""
                    item["status"] = "completed"
                    item["progress"] = 100
                    item["stage"] = ""
                    item["error"] = None
                    item["output_size"] = output.stat().st_size
                    item["char_count"] = count_chars(content)
                    item["paragraphs"] = len(
                        [part for part in content.split("\n\n") if part.strip()]
                    )
                    item["finished_at"] = item.get("finished_at") or _now()
                    utils.logger.info(f"[TextExtract] 收编已完成的成品: {output.name}")
                else:
                    item["status"] = "failed"
                    item["error"] = RESTART_INTERRUPTED
                    item["stage"] = ""
                    item["finished_at"] = item.get("finished_at") or _now()
            self._tasks[task_id] = item

    def _persist(self) -> None:
        payload = [
            {key: value for key, value in task.items() if not key.startswith("_")}
            for task in self._tasks.values()
        ]
        TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(TASKS_PATH, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)

    def _display_path(self, path: Path) -> str:
        """对外用 ``data/…`` 形式，和素材库 ``local_path`` 同一套口径。"""
        try:
            relative = path.resolve().relative_to(paths.DATA_HOME.resolve())
        except (OSError, ValueError):
            return path.as_posix()
        parts = relative.parts
        if parts and parts[0] == "data":
            return Path(*parts).as_posix()
        return (Path("data") / relative).as_posix()

    def _public(self, task: Dict[str, Any]) -> TextExtractTask:
        output = Path(str(task.get("output_path") or ""))
        return TextExtractTask(
            id=task["id"],
            source_kind=task.get("source_kind") or "download",
            source_ref=task.get("source_ref") or "",
            title=task.get("title") or "",
            filename=task.get("filename") or "",
            status=task.get("status") or "queued",
            stage=task.get("stage") or "",
            progress=int(task.get("progress") or 0),
            duration=float(task.get("duration") or 0),
            source_size=int(task.get("source_size") or 0),
            output_path=self._display_path(output) if str(output) else "",
            output_name=output.name if str(output) else "",
            output_size=task.get("output_size"),
            char_count=int(task.get("char_count") or 0),
            paragraphs=int(task.get("paragraphs") or 0),
            origin=task.get("origin") or "whisper",
            subtitle_file=str(task.get("subtitle_file") or ""),
            error=task.get("error"),
            created_at=task.get("created_at") or _now(),
            finished_at=task.get("finished_at"),
        )

    def list_tasks(
        self,
        source_kind: Optional[str] = None,
        source_ref: Optional[str] = None,
    ) -> TextExtractTasksResponse:
        tasks = sorted(
            self._tasks.values(),
            key=lambda item: str(item.get("created_at") or ""),
            reverse=True,
        )
        if source_kind:
            tasks = [item for item in tasks if item.get("source_kind") == source_kind]
        if source_ref:
            tasks = [item for item in tasks if item.get("source_ref") == source_ref]
        return TextExtractTasksResponse(tasks=[self._public(item) for item in tasks])

    def get_task(self, task_id: str) -> TextExtractTask:
        return self._public(self._task_of(task_id))

    def _task_of(self, task_id: str) -> Dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise TextExtractError("提取任务不存在", status_code=404)
        return task

    def _drop_outputs(self, source_kind: str, source_ref: str) -> None:
        """重新提取前清掉这条素材的旧文本与任务记录。"""
        for task_id, task in list(self._tasks.items()):
            if (
                task.get("source_kind") != source_kind
                or task.get("source_ref") != source_ref
                or task.get("status") != "completed"
            ):
                continue
            output = Path(str(task.get("output_path") or ""))
            with contextlib.suppress(OSError):
                output.unlink()
            with contextlib.suppress(OSError):
                self._polished_path(output).unlink()
            self._tasks.pop(task_id, None)
        self._persist()

    # ------------------------------------------------------------------ 来源

    def _media(self, source_kind: str, source_ref: str) -> _Media:
        if source_kind == "download":
            try:
                path = link_download_manager.media_path(source_ref)
            except LinkDownloadError as exc:
                raise TextExtractError(
                    exc.message, exc.detail, exc.status_code
                ) from exc
            job = link_download_manager.job_dict(source_ref) or {}
            return _Media(path=path, title=str(job.get("title") or path.stem))
        if source_kind == "material":
            return self._material_media(source_ref)
        raise TextExtractError("未知的媒体来源", status_code=400)

    def _material_media(self, ref: str) -> _Media:
        raw = str(ref or "").strip()
        parts = Path(raw).parts
        if (
            not raw
            or raw.startswith(("/", "\\"))
            or Path(raw).is_absolute()
            or Path(raw).drive
            or ".." in parts
        ):
            raise TextExtractError("文件路径不合法", status_code=403)
        home = paths.DATA_HOME.resolve()
        candidate = (home / raw).resolve()
        try:
            candidate.relative_to(home)
        except ValueError as exc:
            raise TextExtractError("文件路径不合法", status_code=403) from exc
        if not candidate.is_file():
            raise TextExtractError("文件已被移动或删除", status_code=404)
        return _Media(path=candidate, title=candidate.stem)

    # ------------------------------------------------------------------ 选路

    def _probe(self, path: Path) -> Dict[str, Any]:
        try:
            size = path.stat().st_size
        except OSError:
            return {"duration": 0.0, "size": 0}
        info = subtitle_manager.probe_path(path)
        return {
            "duration": float(info.get("duration") or 0),
            "has_audio": info.get("has_audio"),
            "size": size,
        }

    def _subtitle_cues(
        self, media: Path
    ) -> Tuple[str, str, List[Tuple[float, float, str]]]:
        """复用源文件旁已有字幕；找不到可用字幕时返回空。"""
        for lang in _SUBTITLE_PREFERENCE:
            target = subtitle_path(media, lang)
            if not target.is_file():
                continue
            try:
                content = target.read_text(encoding="utf-8-sig")
            except OSError:
                continue
            cues = parse_srt(content)
            if cues:
                return lang, target.name, cues
        return "", "", []

    def _is_own_output(self, source_kind: str, source_ref: str, path: Path) -> bool:
        """这个路径是否是我们为同一素材记下的成品。"""
        target = os.path.normcase(str(path))
        for task in self._tasks.values():
            if (
                task.get("source_kind") != source_kind
                or task.get("source_ref") != source_ref
            ):
                continue
            if os.path.normcase(str(task.get("output_path") or "")) == target:
                return True
        return False

    def _output_path(
        self, source_kind: str, source_ref: str, source: Path
    ) -> Path:
        """成品和媒体同目录：``clip.mp4`` → ``clip.txt``。

        同名文件是这条素材的旧成品时直接复用（重新提取覆盖它）；用户自己的同名
        文本才加 `` (n)``，不误覆盖。
        """
        candidate = source.with_suffix(".txt")
        if not candidate.exists() or self._is_own_output(source_kind, source_ref, candidate):
            return candidate
        index = 1
        while True:
            alternate = source.with_name(f"{source.stem} ({index}).txt")
            if not alternate.exists() and not self._is_own_output(
                source_kind, source_ref, alternate
            ):
                return alternate
            index += 1

    def _polished_path(self, output: Path) -> Path:
        return output.with_name(f"{output.stem}{POLISHED_SUFFIX}{output.suffix}")

    def _existing_output(self, source_kind: str, source_ref: str) -> List[TextOutput]:
        outputs: List[TextOutput] = []
        for task in self._tasks.values():
            if task.get("status") != "completed":
                continue
            if (
                task.get("source_kind") != source_kind
                or task.get("source_ref") != source_ref
            ):
                continue
            output = Path(str(task.get("output_path") or ""))
            if not output.is_file():
                continue
            outputs.append(
                TextOutput(
                    task_id=str(task["id"]),
                    path=self._display_path(output),
                    name=output.name,
                    size=output.stat().st_size,
                    char_count=int(task.get("char_count") or 0),
                    paragraphs=int(task.get("paragraphs") or 0),
                    origin=task.get("origin") or "whisper",
                    subtitle_file=str(task.get("subtitle_file") or ""),
                    polished=self._polished_path(output).is_file(),
                )
            )
        outputs.sort(key=lambda item: item.name)
        return outputs

    def output_count(self, source_kind: str, source_ref: str) -> int:
        """已有成品份数，只查任务记录与文件，不探测媒体。"""
        return len(self._existing_output(source_kind, source_ref))

    def inspect(self, source_kind: str, source_ref: str) -> TextExtractInspectResponse:
        media = self._media(source_kind, source_ref)
        info = self._probe(media.path)
        task = next(
            (
                item
                for item in sorted(
                    self._tasks.values(),
                    key=lambda value: str(value.get("created_at") or ""),
                    reverse=True,
                )
                if item.get("source_kind") == source_kind
                and item.get("source_ref") == source_ref
            ),
            None,
        )
        has_audio = info.get("has_audio")
        return TextExtractInspectResponse(
            source_kind=source_kind,
            source_ref=source_ref,
            title=media.title,
            filename=media.path.name,
            duration=float(info.get("duration") or 0),
            size=int(info.get("size") or 0),
            has_audio=bool(has_audio) if has_audio is not None else True,
            outputs=self._existing_output(source_kind, source_ref),
            task=self._public(task) if task else None,
        )

    # ------------------------------------------------------------------ 启动

    def start(
        self,
        source_kind: str,
        source_ref: str,
        force: bool = False,
    ) -> TextExtractTask:
        media = self._media(source_kind, source_ref)
        info = self._probe(media.path)
        _lang, _name, cues = self._subtitle_cues(media.path)
        if info.get("has_audio") is False and not cues:
            raise TextExtractError("这个文件没有音轨，无法提取文字", status_code=400)

        for task in self._tasks.values():
            if (
                task.get("source_kind") == source_kind
                and task.get("source_ref") == source_ref
                and task.get("status") in ("queued", "processing")
            ):
                return self._public(task)

        if force:
            self._drop_outputs(source_kind, source_ref)
        else:
            for task in self._tasks.values():
                if (
                    task.get("source_kind") == source_kind
                    and task.get("source_ref") == source_ref
                    and task.get("status") == "completed"
                    and Path(str(task.get("output_path") or "")).is_file()
                ):
                    return self._public(task)

        models = subtitle_manager.model_status()
        if not cues and not (
            models["whisper"]["ready"] or models["sense_voice"]["ready"]
        ):
            raise TextExtractError(
                "语音识别模型未下载，请先在字幕窗口下载模型",
                detail="whisper",
                status_code=409,
            )

        output = self._output_path(source_kind, source_ref, media.path)
        output.parent.mkdir(parents=True, exist_ok=True)
        task_id = f"tx_{uuid.uuid4().hex[:10]}"
        task: Dict[str, Any] = {
            "id": task_id,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "title": media.title,
            "filename": media.path.name,
            "status": "queued",
            "stage": "",
            "progress": 0,
            "duration": float(info.get("duration") or 0),
            "source_size": int(info.get("size") or 0),
            "source_path": str(media.path),
            "output_path": str(output),
            "part_path": str(output.with_name(f"{output.stem}.part{output.suffix}")),
            "output_size": None,
            "char_count": 0,
            "paragraphs": 0,
            "origin": "subtitle" if cues else "whisper",
            "subtitle_file": _name if cues else "",
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id))
        return self._public(task)

    async def cancel(self, task_id: str) -> TextExtractTask:
        task = self._task_of(task_id)
        if task.get("status") not in ("queued", "processing"):
            return self._public(task)
        task["_cancel"] = True
        runner = self._runners.get(task_id)
        if runner is not None and not runner.done():
            # 识别线程不能被强杀，处理中的任务等它跑到下一处自查取消标记；
            # 排队中的任务没有线程在跑，直接取消协程即可。
            if task.get("status") == "queued":
                runner.cancel()
        # 界面要立刻看到已取消；处理中的识别线程收尾时会再次确认取消标记，不写成品
        task["status"] = "canceled"
        task["stage"] = ""
        task["error"] = "已取消提取"
        task["finished_at"] = _now()
        with contextlib.suppress(OSError):
            Path(str(task.get("part_path") or "")).unlink()
        task.pop("part_path", None)
        self._persist()
        return self._public(task)

    # ------------------------------------------------------------------ 执行

    async def _run(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        async with self._semaphore:
            if task.pop("_cancel", False):
                task["status"] = "canceled"
                task["stage"] = ""
                task["error"] = "已取消提取"
                task["finished_at"] = _now()
                self._persist()
                return
            task["status"] = "processing"
            task["stage"] = "preparing"
            task["progress"] = 0
            self._persist()
            try:
                await self._extract(task)
            except (SubtitleCanceled, asyncio.CancelledError):
                task["status"] = "canceled"
                task["stage"] = ""
                task["error"] = "已取消提取"
                task["finished_at"] = _now()
                with contextlib.suppress(OSError):
                    Path(str(task.get("part_path") or "")).unlink()
                self._persist()
            except Exception as exc:  # noqa: BLE001
                with contextlib.suppress(OSError):
                    Path(str(task.get("part_path") or "")).unlink()
                if task.get("status") == "canceled":
                    return
                utils.logger.warning(f"[TextExtract] 提取失败 {task_id}: {exc}")
                task["status"] = "failed"
                task["stage"] = ""
                task["error"] = getattr(exc, "message", "") or str(exc) or "提取失败"
                task["finished_at"] = _now()
                self._persist()
                notifications.emit(
                    type="text_extract.failed",
                    category="download",
                    level="bad",
                    title_key="notification.textExtractFailed.title",
                    title_params={
                        "title": str(task.get("title") or ""),
                        "platform": "local",
                    },
                    body_key="notification.textExtractFailed.body",
                    body_params={},
                    detail=str(exc) or "",
                    dedupe_key=f"text_extract:{task_id}:failed",
                    action={"kind": "library", "ref": ""},
                    origin="manual",
                    toast=True,
                )
            finally:
                task.pop("part_path", None)
                self._runners.pop(task_id, None)

    async def _extract(self, task: Dict[str, Any]) -> None:
        media = Path(str(task["source_path"]))
        lang, subtitle_name, cues = self._subtitle_cues(media)
        origin = "subtitle"
        if cues:
            task["stage"] = "reading"
            task["progress"] = 30
            self._persist()
        else:
            origin = "whisper"
            language, cues, duration = await self._transcribe(task)
            if language:
                task["language"] = language
            if duration:
                task["duration"] = duration
        if task.get("_cancel"):
            raise SubtitleCanceled()

        body, paragraphs = compose_paragraphs(cues)
        if not body.strip():
            raise TextExtractError("没有识别到任何文字内容", status_code=400)
        task["stage"] = "writing"
        task["progress"] = 97
        self._persist()

        output = Path(str(task["output_path"]))
        part = Path(str(task["part_path"]))
        part.parent.mkdir(parents=True, exist_ok=True)
        try:
            part.write_text(body.strip() + "\n", encoding="utf-8")
            os.replace(part, output)
        except OSError as exc:
            raise TextExtractError("文字文件写入失败", str(exc), status_code=500) from exc

        task["progress"] = 100
        task["status"] = "completed"
        task["stage"] = ""
        task["origin"] = origin
        task["subtitle_file"] = subtitle_name if origin == "subtitle" else ""
        task["output_size"] = output.stat().st_size
        task["char_count"] = count_chars(body)
        task["paragraphs"] = paragraphs
        task["finished_at"] = _now()
        self._persist()
        notifications.emit(
            type="text_extract.completed",
            category="download",
            level="good",
            title_key="notification.textExtractCompleted.title",
            title_params={
                "title": str(task.get("title") or ""),
                "platform": "local",
            },
            body_key="notification.textExtractCompleted.body",
            body_params={
                "title": str(task.get("title") or ""),
                "chars": int(task.get("char_count") or 0),
            },
            dedupe_key=f"text_extract:{task.get('id')}:completed",
            action={"kind": "library", "ref": self._display_path(output)},
            origin="manual",
            toast=True,
        )

    async def _transcribe(
        self, task: Dict[str, Any]
    ) -> Tuple[str, List[Tuple[float, float, str]], float]:
        media = Path(str(task["source_path"]))

        def on_progress(stage: str, progress: int) -> None:
            task["stage"] = stage
            task["progress"] = max(0, min(95, int(progress)))
            self._persist()

        def should_cancel() -> bool:
            return bool(task.get("_cancel"))

        try:
            return await subtitle_manager.transcribe_path(
                media,
                on_progress=on_progress,
                should_cancel=should_cancel,
                permissive=True,
                prose=True,
            )
        except SubtitleError as exc:
            raise TextExtractError(exc.message, exc.detail, exc.status_code) from exc

    # ------------------------------------------------------------------ 读取

    def _base_output_file(self, source_kind: str, source_ref: str) -> Path:
        """识别原文（``clip.txt``），不带 AI 校对本。"""
        media = self._media(source_kind, source_ref)
        outputs = self._existing_output(source_kind, source_ref)
        for item in outputs:
            path = Path(str(item.path))
            if not path.is_absolute():
                path = paths.DATA_HOME / path
            if path.is_file():
                return path
        # 兜底：任务记录里还没有但源文件旁已有同名文本（例如旧版本产物）
        candidate = media.path.with_suffix(".txt")
        if candidate.is_file():
            return candidate
        raise TextExtractError("还没有提取文字，请先提取", status_code=404)

    def _output_file(self, source_kind: str, source_ref: str) -> Path:
        """当前生效的成品：有 AI 校对本就读校对本，否则读原文。"""
        base = self._base_output_file(source_kind, source_ref)
        polished = self._polished_path(base)
        return polished if polished.is_file() else base

    def read_file(self, source_kind: str, source_ref: str) -> Dict[str, Any]:
        base = self._base_output_file(source_kind, source_ref)
        path = self._polished_path(base)
        polished = path.is_file()
        if not polished:
            path = base
        try:
            content = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise TextExtractError("文字文件读取失败", str(exc), status_code=500) from exc
        return {
            "path": self._display_path(path),
            "content": content,
            "char_count": count_chars(content),
            "paragraphs": len([part for part in content.split("\n\n") if part.strip()]),
            "polished": polished,
        }

    def download_path(self, source_kind: str, source_ref: str) -> Path:
        return self._output_file(source_kind, source_ref)

    # ------------------------------------------------------------------ 校对

    async def polish(self, source_kind: str, source_ref: str) -> Dict[str, Any]:
        base = self._base_output_file(source_kind, source_ref)
        try:
            original = base.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise TextExtractError("文字文件读取失败", str(exc), status_code=500) from exc
        media = self._media(source_kind, source_ref)
        try:
            return await text_polish.polish_text(original, title=media.title)
        except text_polish.PolishError as exc:
            raise TextExtractError(exc.message, exc.detail, exc.status_code) from exc

    def apply_polish(
        self, source_kind: str, source_ref: str, content: str
    ) -> Dict[str, Any]:
        base = self._base_output_file(source_kind, source_ref)
        body = (content or "").strip()
        if not body:
            raise TextExtractError("校对后的文字为空", status_code=400)
        try:
            original = base.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise TextExtractError("文字文件读取失败", str(exc), status_code=500) from exc
        before = count_chars(original)
        after = count_chars(body)
        # 允许小幅增删，但挡住把整篇换成别的内容
        if before and not 0.6 <= after / before <= 1.6:
            raise TextExtractError(
                "校对结果与原文长度差异过大，已拒绝写入", status_code=400
            )
        target = self._polished_path(base)
        temp = target.with_name(f"{target.stem}.tmp{target.suffix}")
        try:
            temp.write_text(body + "\n", encoding="utf-8")
            os.replace(temp, target)
        except OSError as exc:
            with contextlib.suppress(OSError):
                temp.unlink()
            raise TextExtractError("校对稿写入失败", str(exc), status_code=500) from exc
        return self.read_file(source_kind, source_ref)

    def revert_polish(self, source_kind: str, source_ref: str) -> Dict[str, Any]:
        base = self._base_output_file(source_kind, source_ref)
        with contextlib.suppress(OSError):
            self._polished_path(base).unlink()
        return self.read_file(source_kind, source_ref)

    async def shutdown(self) -> None:
        for task_id, runner in list(self._runners.items()):
            if not runner.done():
                task = self._tasks.get(task_id)
                if task is not None:
                    task["_cancel"] = True
                runner.cancel()
        self._persist()


text_extract_manager = TextExtractManager()
