# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""从视频里提取音频。

默认输出 ``m4a``：源音轨是 AAC / ALAC 时直接 ``-c:a copy``，秒级完成且零损失；
其他编码转 AAC 192K。也支持 ``mp3``（libmp3lame 256K）与 ``wav``（pcm_s16le）。

成品和原视频放在同一目录、同名换后缀（``clip.mp4`` → ``clip.m4a``），用户不用
去别处找；重新提取会覆盖同一条音轨的旧成品，只有同名文件不属于这条素材时才加
`` (n)`` 序号。来源与去水印一致：``download`` 是链接下载任务，``material`` 是
素材库里的本地媒体文件。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from media_downloader.ffmpeg import ffmpeg_path, ffprobe_path
import paths
from paths import RUNTIME_DIR
from tools import utils

from ..schemas.audio_extract import (
    AudioExtractInspectResponse,
    AudioExtractMode,
    AudioExtractSourceKind,
    AudioExtractTask,
    AudioExtractTasksResponse,
    AudioOutput,
    AudioTrack,
)
from . import notifications
from .link_download import LinkDownloadError, link_download_manager

TASKS_PATH = RUNTIME_DIR / "audio_extract_tasks.json"
RESTART_INTERRUPTED = "服务重启，处理已中断"
MAX_CONCURRENT = 1

FORMATS: tuple[str, ...] = ("m4a", "mp3", "wav")
# 只有这些编码能原样装进对应容器；其余一律转码
_COPYABLE: Dict[str, set[str]] = {
    "m4a": {"aac", "alac"},
    "mp3": {"mp3"},
    "wav": {
        "pcm_s16le",
        "pcm_s24le",
        "pcm_s32le",
        "pcm_f32le",
        "pcm_s16be",
        "pcm_s24be",
    },
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


class AudioExtractError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class _Media:
    __slots__ = ("path", "title", "url", "entry_hint")

    def __init__(
        self, path: Path, title: str, url: str = "", entry_hint: str = "video"
    ) -> None:
        self.path = path
        self.title = title
        self.url = url
        self.entry_hint = entry_hint


class AudioExtractManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._procs: Dict[str, asyncio.subprocess.Process] = {}
        self._runners: Dict[str, asyncio.Task] = {}
        self._probes: Dict[str, tuple[int, int, Dict[str, Any]]] = {}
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
                    item["status"] = "completed"
                    item["progress"] = 100
                    item["stage"] = ""
                    item["error"] = None
                    item["output_size"] = output.stat().st_size
                    item["finished_at"] = item.get("finished_at") or _now()
                    utils.logger.info(f"[AudioExtract] 收编已完成的成品: {output.name}")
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

    def _public(self, task: Dict[str, Any]) -> AudioExtractTask:
        output = Path(str(task.get("output_path") or ""))
        return AudioExtractTask(
            id=task["id"],
            source_kind=task.get("source_kind") or "download",
            source_ref=task.get("source_ref") or "",
            title=task.get("title") or "",
            filename=task.get("filename") or "",
            format=task.get("format") or "m4a",
            track_index=int(task.get("track_index") or 0),
            codec=str(task.get("codec") or ""),
            mode=task.get("mode") or "transcode",
            status=task.get("status") or "queued",
            stage=task.get("stage") or "",
            progress=int(task.get("progress") or 0),
            duration=float(task.get("duration") or 0),
            source_size=int(task.get("source_size") or 0),
            output_path=self._display_path(output) if str(output) else "",
            output_name=output.name if str(output) else "",
            output_size=task.get("output_size"),
            error=task.get("error"),
            created_at=task.get("created_at") or _now(),
            finished_at=task.get("finished_at"),
        )

    def list_tasks(
        self,
        source_kind: Optional[str] = None,
        source_ref: Optional[str] = None,
    ) -> AudioExtractTasksResponse:
        tasks = sorted(
            self._tasks.values(),
            key=lambda item: str(item.get("created_at") or ""),
            reverse=True,
        )
        if source_kind:
            tasks = [item for item in tasks if item.get("source_kind") == source_kind]
        if source_ref:
            tasks = [item for item in tasks if item.get("source_ref") == source_ref]
        return AudioExtractTasksResponse(tasks=[self._public(item) for item in tasks])

    def get_task(self, task_id: str) -> AudioExtractTask:
        return self._public(self._task_of(task_id))

    def _task_of(self, task_id: str) -> Dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise AudioExtractError("提取任务不存在", status_code=404)
        return task

    def _drop_outputs(
        self,
        source_kind: str,
        source_ref: str,
        fmt: str,
        track_index: int,
    ) -> None:
        """重新提取前清掉同一音轨同一格式的旧成品与任务记录。"""
        for task_id, task in list(self._tasks.items()):
            if (
                task.get("source_kind") != source_kind
                or task.get("source_ref") != source_ref
                or task.get("format") != fmt
                or int(task.get("track_index") or 0) != int(track_index)
                or task.get("status") != "completed"
            ):
                continue
            with contextlib.suppress(OSError):
                Path(str(task.get("output_path") or "")).unlink()
            self._tasks.pop(task_id, None)
        self._persist()

    # ------------------------------------------------------------------ 探测

    def _probe(self, path: Path) -> Dict[str, Any]:
        try:
            stat = path.stat()
        except OSError:
            return {"tracks": [], "duration": 0.0, "size": 0}
        key = str(path.resolve())
        cached = self._probes.get(key)
        if cached and cached[0] == int(stat.st_mtime) and cached[1] == stat.st_size:
            return cached[2]
        probe = ffprobe_path()
        if not probe:
            raise AudioExtractError("缺少音视频处理组件，无法读取音轨", status_code=500)
        cmd = [
            probe,
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index,codec_name,channels,sample_rate,bit_rate,disposition:"
            "stream_tags=language,title:format=duration,size",
            "-of",
            "json",
            str(path),
        ]
        try:
            result = subprocess.run(
                cmd, capture_output=True, timeout=30, creationflags=_flags()
            )
            data = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            raise AudioExtractError("读取音轨失败", str(exc), status_code=500) from exc
        tracks: List[Dict[str, Any]] = []
        for stream in data.get("streams") or []:
            tags = stream.get("tags") or {}
            disposition = stream.get("disposition") or {}
            tracks.append(
                {
                    "index": int(stream.get("index") or 0),
                    "codec": str(stream.get("codec_name") or ""),
                    "channels": int(stream.get("channels") or 0),
                    "sample_rate": int(stream.get("sample_rate") or 0),
                    "bit_rate": int(stream.get("bit_rate") or 0),
                    "language": str(tags.get("language") or ""),
                    "title": str(tags.get("title") or ""),
                    "default": bool(int(disposition.get("default") or 0)),
                }
            )
        fmt = data.get("format") or {}
        try:
            duration = float(fmt.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0.0
        info = {
            "tracks": tracks,
            "duration": round(duration, 3),
            "size": int(fmt.get("size") or stat.st_size),
        }
        self._probes[key] = (int(stat.st_mtime), stat.st_size, info)
        return info

    # ------------------------------------------------------------------ 来源

    def _media(self, source_kind: str, source_ref: str) -> _Media:
        if source_kind == "download":
            try:
                path = link_download_manager.media_path(source_ref)
            except LinkDownloadError as exc:
                raise AudioExtractError(
                    exc.message, exc.detail, exc.status_code
                ) from exc
            job = link_download_manager.job_dict(source_ref) or {}
            return _Media(
                path=path,
                title=str(job.get("title") or path.stem),
                url=str(job.get("url") or ""),
            )
        if source_kind == "material":
            return self._material_media(source_ref)
        raise AudioExtractError("未知的媒体来源", status_code=400)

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
            raise AudioExtractError("文件路径不合法", status_code=403)
        home = paths.DATA_HOME.resolve()
        candidate = (home / raw).resolve()
        try:
            candidate.relative_to(home)
        except ValueError as exc:
            raise AudioExtractError("文件路径不合法", status_code=403) from exc
        if not candidate.is_file():
            raise AudioExtractError("文件已被移动或删除", status_code=404)
        return _Media(path=candidate, title=candidate.stem)

    # ------------------------------------------------------------------ 选路

    def _track_of(
        self, tracks: List[Dict[str, Any]], track_index: Optional[int]
    ) -> Dict[str, Any]:
        if track_index is not None:
            for track in tracks:
                if int(track["index"]) == int(track_index):
                    return track
            raise AudioExtractError("指定的音轨不存在", status_code=400)
        for track in tracks:
            if track.get("default"):
                return track
        return tracks[0]

    def _mode(self, fmt: str, codec: str) -> AudioExtractMode:
        return "copy" if codec in _COPYABLE.get(fmt, set()) else "transcode"

    def _is_own_output(
        self,
        source_kind: str,
        source_ref: str,
        path: Path,
        track_index: int,
    ) -> bool:
        """这个路径是否是我们为同一素材、同一音轨记下的成品。"""
        target = os.path.normcase(str(path))
        for task in self._tasks.values():
            if (
                task.get("source_kind") != source_kind
                or task.get("source_ref") != source_ref
                or int(task.get("track_index") or 0) != int(track_index)
            ):
                continue
            if os.path.normcase(str(task.get("output_path") or "")) == target:
                return True
        return False

    def _output_path(
        self,
        source_kind: str,
        source_ref: str,
        source: Path,
        fmt: str,
        track_index: int,
    ) -> Path:
        """成品和视频同目录：``clip.mp4`` → ``clip.m4a``。

        同名文件是同一素材同一音轨的旧成品时直接复用（重新提取覆盖它）；
        属于另一条音轨或用户自己的同名文件才加 `` (n)``，不误覆盖。
        """
        candidate = source.with_suffix(f".{fmt}")
        if not candidate.exists() or self._is_own_output(
            source_kind, source_ref, candidate, track_index
        ):
            return candidate
        index = 1
        while True:
            alternate = source.with_name(f"{source.stem} ({index}).{fmt}")
            if not alternate.exists() and not self._is_own_output(
                source_kind, source_ref, alternate, track_index
            ):
                return alternate
            index += 1

    def _existing_output(
        self, source_kind: str, source_ref: str
    ) -> List[AudioOutput]:
        outputs: List[AudioOutput] = []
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
                AudioOutput(
                    task_id=str(task["id"]),
                    path=self._display_path(output),
                    name=output.name,
                    format=task.get("format") or "m4a",
                    size=output.stat().st_size,
                    mode=task.get("mode") or "transcode",
                )
            )
        outputs.sort(key=lambda item: item.name)
        return outputs

    def output_count(self, source_kind: str, source_ref: str) -> int:
        """已有成品份数，只查任务记录与文件，不探测媒体。"""
        return len(self._existing_output(source_kind, source_ref))

    def inspect(self, source_kind: str, source_ref: str) -> AudioExtractInspectResponse:
        media = self._media(source_kind, source_ref)
        info = self._probe(media.path)
        tracks = info.get("tracks") or []
        if not tracks:
            raise AudioExtractError("这个文件没有音轨", status_code=400)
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
        return AudioExtractInspectResponse(
            source_kind=source_kind,
            source_ref=source_ref,
            title=media.title,
            filename=media.path.name,
            duration=float(info.get("duration") or 0),
            size=int(info.get("size") or 0),
            tracks=[AudioTrack(**track) for track in tracks],
            outputs=self._existing_output(source_kind, source_ref),
            task=self._public(task) if task else None,
        )

    # ------------------------------------------------------------------ 启动

    def start(
        self,
        source_kind: str,
        source_ref: str,
        fmt: str = "m4a",
        track_index: Optional[int] = None,
        force: bool = False,
    ) -> AudioExtractTask:
        if fmt not in FORMATS:
            raise AudioExtractError("未知的输出格式", status_code=400)
        media = self._media(source_kind, source_ref)
        info = self._probe(media.path)
        tracks = info.get("tracks") or []
        if not tracks:
            raise AudioExtractError("这个文件没有音轨", status_code=400)
        track = self._track_of(tracks, track_index)

        for task in self._tasks.values():
            if (
                task.get("source_kind") == source_kind
                and task.get("source_ref") == source_ref
                and task.get("status") in ("queued", "processing")
            ):
                return self._public(task)

        if force:
            self._drop_outputs(
                source_kind, source_ref, fmt, int(track["index"])
            )
        else:
            for task in self._tasks.values():
                if (
                    task.get("source_kind") == source_kind
                    and task.get("source_ref") == source_ref
                    and task.get("status") == "completed"
                    and task.get("format") == fmt
                    and int(task.get("track_index") or 0) == int(track["index"])
                    and Path(str(task.get("output_path") or "")).is_file()
                ):
                    return self._public(task)

        if not ffmpeg_path():
            raise AudioExtractError("缺少音视频处理组件，无法提取音频", status_code=500)

        output = self._output_path(
            source_kind, source_ref, media.path, fmt, int(track["index"])
        )
        if os.path.normcase(str(output)) == os.path.normcase(str(media.path)):
            # 源文件本身已是该格式的音频，成品会和源文件同名，不能自己覆盖自己
            raise AudioExtractError("这个文件已经是该格式的音频，无需再提取", status_code=400)
        output.parent.mkdir(parents=True, exist_ok=True)
        task_id = f"ae_{uuid.uuid4().hex[:10]}"
        task: Dict[str, Any] = {
            "id": task_id,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "title": media.title,
            "filename": media.path.name,
            "format": fmt,
            "track_index": int(track["index"]),
            "codec": str(track.get("codec") or ""),
            "mode": self._mode(fmt, str(track.get("codec") or "")),
            "status": "queued",
            "stage": "",
            "progress": 0,
            "duration": float(info.get("duration") or 0),
            "source_size": int(info.get("size") or 0),
            "source_path": str(media.path),
            "output_path": str(output),
            "part_path": str(output.with_name(f"{output.stem}.part{output.suffix}")),
            "output_size": None,
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id))
        return self._public(task)

    async def cancel(self, task_id: str) -> AudioExtractTask:
        task = self._task_of(task_id)
        if task.get("status") not in ("queued", "processing"):
            return self._public(task)
        task["_cancel"] = True
        part = Path(str(task.get("part_path") or "")) if task.get("part_path") else None
        runner = self._runners.get(task_id)
        if runner is not None and not runner.done():
            runner.cancel()
        proc = self._procs.get(task_id)
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
        task["status"] = "canceled"
        task["stage"] = ""
        task["error"] = "已取消提取"
        task["finished_at"] = _now()
        if part is not None:
            with contextlib.suppress(OSError):
                part.unlink()
        task.pop("part_path", None)
        self._persist()
        return self._public(task)

    # ------------------------------------------------------------------ 执行

    def _command(self, task: Dict[str, Any]) -> List[str]:
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise AudioExtractError("缺少音视频处理组件", status_code=500)
        fmt = str(task.get("format") or "m4a")
        args: List[str]
        if task.get("mode") == "copy":
            args = ["-c:a", "copy"]
            if fmt == "m4a":
                args += ["-movflags", "+faststart"]
        elif fmt == "m4a":
            args = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
        elif fmt == "mp3":
            args = ["-c:a", "libmp3lame", "-b:a", "256k"]
        else:
            args = ["-c:a", "pcm_s16le"]
        return [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-i",
            str(task["source_path"]),
            "-map",
            f"0:{int(task['track_index'])}",
            "-vn",
            *args,
            "-progress",
            "pipe:1",
            "-nostats",
            str(task["part_path"]),
        ]

    async def _run(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        async with self._semaphore:
            if task.pop("_cancel", False):
                return
            task["status"] = "processing"
            task["stage"] = "extracting"
            task["progress"] = 0
            self._persist()
            try:
                await self._extract(task)
            except asyncio.CancelledError:
                task["status"] = "canceled"
                task["stage"] = ""
                task["error"] = "已取消提取"
                task["finished_at"] = _now()
                with contextlib.suppress(OSError):
                    Path(str(task.get("part_path") or "")).unlink()
                self._persist()
                raise
            except Exception as exc:  # noqa: BLE001
                with contextlib.suppress(OSError):
                    Path(str(task.get("part_path") or "")).unlink()
                if task.get("status") == "canceled":
                    return
                utils.logger.warning(f"[AudioExtract] 提取失败 {task_id}: {exc}")
                task["status"] = "failed"
                task["stage"] = ""
                task["error"] = getattr(exc, "message", "") or str(exc) or "提取失败"
                task["finished_at"] = _now()
                self._persist()
                notifications.emit(
                    type="audio_extract.failed",
                    category="download",
                    level="bad",
                    title_key="notification.audioExtractFailed.title",
                    title_params={
                        "title": str(task.get("title") or ""),
                        "platform": "local",
                    },
                    body_key="notification.audioExtractFailed.body",
                    body_params={},
                    detail=str(exc) or "",
                    dedupe_key=f"audio_extract:{task_id}:failed",
                    action={"kind": "library", "ref": ""},
                    origin="manual",
                    toast=True,
                )
            finally:
                task.pop("part_path", None)
                self._procs.pop(task_id, None)
                self._runners.pop(task_id, None)

    async def _extract(self, task: Dict[str, Any]) -> None:
        cmd = self._command(task)
        duration = float(task.get("duration") or 0)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_flags(),
        )
        self._procs[str(task["id"])] = proc
        stderr_chunks: List[str] = []

        async def read_stderr() -> None:
            assert proc.stderr is not None
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                stderr_chunks.append(line.decode("utf-8", "ignore"))
                if len(stderr_chunks) > 40:
                    stderr_chunks.pop(0)

        stderr_task = asyncio.create_task(read_stderr())
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "ignore").strip()
                if not text or "=" not in text:
                    continue
                key, _, value = text.partition("=")
                if key not in ("out_time_us", "out_time_ms"):
                    continue
                try:
                    seconds = int(value) / 1_000_000
                except ValueError:
                    continue
                if duration <= 0:
                    continue
                progress = max(0, min(99, int(seconds / duration * 100)))
                if progress != task.get("progress"):
                    task["progress"] = progress
                    self._persist()
            code = await proc.wait()
        finally:
            await stderr_task

        if code != 0:
            lines = [
                ln.strip()
                for ln in "".join(stderr_chunks).strip().splitlines()
                if ln.strip()
            ]
            raise AudioExtractError(
                lines[-1] if lines else "提取失败", status_code=500
            )

        part = Path(str(task["part_path"]))
        if not part.is_file() or part.stat().st_size <= 0:
            raise AudioExtractError("提取完成但没有生成文件", status_code=500)

        probe = ffprobe_path()
        if probe and duration > 1:
            output_duration = float(self._probe(part).get("duration") or 0)
            if output_duration <= 0 or output_duration < duration * 0.95:
                raise AudioExtractError("成品时长比原音轨短，已放弃", status_code=500)

        task["stage"] = "finalizing"
        self._persist()
        target = Path(str(task["output_path"]))
        with contextlib.suppress(OSError):
            if target.exists():
                target.unlink()
        part.replace(target)
        task["progress"] = 100
        task["status"] = "completed"
        task["stage"] = ""
        task["output_size"] = target.stat().st_size
        task["finished_at"] = _now()
        self._persist()
        notifications.emit(
            type="audio_extract.completed",
            category="download",
            level="good",
            title_key="notification.audioExtractCompleted.title",
            title_params={
                "title": str(task.get("title") or ""),
                "platform": "local",
            },
            body_key="notification.audioExtractCompleted.body",
            body_params={
                "title": str(task.get("title") or ""),
                "size": int(task.get("output_size") or 0),
            },
            dedupe_key=f"audio_extract:{task.get('id')}:completed",
            action={"kind": "library", "ref": self._display_path(target)},
            origin="manual",
            toast=True,
        )

    async def shutdown(self) -> None:
        for task_id, runner in list(self._runners.items()):
            if not runner.done():
                task = self._tasks.get(task_id)
                if task is not None:
                    task["_cancel"] = True
                runner.cancel()
                proc = self._procs.get(task_id)
                if proc is not None and proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
        self._persist()


audio_extract_manager = AudioExtractManager()
