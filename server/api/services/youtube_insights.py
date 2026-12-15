"""YouTube 自己频道的漏斗诊断。

数据分两层：
1. Data API v3 拉公开事实（标题、封面、时长、发布时间、播放/点赞/评论）；
2. YouTube Analytics API 拉只有频道主才看得到的平均观看时长/百分比、
   涨粉与流量来源；频道报表不返回封面展现量与 CTR，页面明确标注不可用。

所有指标先落本地 SQLite 快照，页面查询不直接打 Google；诊断以本频道自己的
中位数/上四分位为基准，没有授权时明确显示「未授权」，绝不估算 CTR 或留存。
"""

from __future__ import annotations

import asyncio
import csv
import gzip
import hashlib
import io
import json
import logging
import math
import re
import sqlite3
import threading
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import httpx

import paths
from . import model_settings
from .publish import credentials

_LOGGER = logging.getLogger(__name__)

DATA_API = "https://www.googleapis.com/youtube/v3"
ANALYTICS_API = "https://youtubeanalytics.googleapis.com/v2/reports"

# 封面展现/CTR 只能走 YouTube Reporting API 的 reach 报表：
# channel_reach_basic_a1 维度 date/channel_id/video_id，指标
# video_thumbnail_impressions 与 video_thumbnail_impressions_ctr。
# Analytics API 的 channel==MINE 查询不返回这两项，强行带上会整份报表 400。
REPORTING_API = "https://youtubereporting.googleapis.com/v1"
REACH_REPORT_TYPE = "channel_reach_basic_a1"
REACH_JOB_NAME = "MediaCrawler Workbench reach"
REACH_POLL_SECONDS = 6 * 3600
# 报表任务首份数据约 T+2 天；报告文件保留 60 天，超过就再也拉不回来。
METRICS = (
    "views,averageViewDuration,averageViewPercentage,likes,comments,shares,subscribersGained"
)
MAX_VIDEOS = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS channel (
    channel_id TEXT PRIMARY KEY,
    title TEXT,
    thumbnail TEXT,
    subscribers INTEGER,
    uploads_playlist TEXT,
    traffic_json TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    channel_id TEXT,
    title TEXT,
    description TEXT,
    published_at TEXT,
    thumbnail TEXT,
    duration_sec INTEGER,
    views INTEGER,
    likes INTEGER,
    comments INTEGER,
    synced_at TEXT
);
CREATE TABLE IF NOT EXISTS video_metrics (
    channel_id TEXT,
    range_days INTEGER,
    video_id TEXT,
    impressions REAL,
    ctr REAL,
    views REAL,
    avg_duration REAL,
    avg_percentage REAL,
    likes REAL,
    comments REAL,
    shares REAL,
    subs_gained REAL,
    updated_at TEXT,
    PRIMARY KEY (channel_id, range_days, video_id)
);
CREATE TABLE IF NOT EXISTS daily (
    channel_id TEXT,
    day TEXT,
    impressions REAL,
    ctr REAL,
    views REAL,
    avg_duration REAL,
    avg_percentage REAL,
    likes REAL,
    comments REAL,
    shares REAL,
    subs_gained REAL,
    PRIMARY KEY (channel_id, day)
);
CREATE TABLE IF NOT EXISTS reports (
    channel_id TEXT,
    days INTEGER,
    fingerprint TEXT,
    payload TEXT,
    generated_at TEXT,
    PRIMARY KEY (channel_id, days)
);
CREATE TABLE IF NOT EXISTS reach_daily (
    channel_id TEXT,
    video_id TEXT,
    day TEXT,
    impressions REAL,
    ctr REAL,
    updated_at TEXT,
    PRIMARY KEY (channel_id, video_id, day)
);
CREATE TABLE IF NOT EXISTS reach_reports (
    report_id TEXT PRIMARY KEY,
    channel_id TEXT,
    job_id TEXT,
    period_start TEXT,
    period_end TEXT,
    ingested_at TEXT
);
CREATE TABLE IF NOT EXISTS reach_state (
    channel_id TEXT PRIMARY KEY,
    job_id TEXT,
    created_at TEXT,
    last_poll TEXT,
    last_error TEXT,
    updated_at TEXT
);
"""


class InsightsError(Exception):
    """带用户可读说明的诊断错误。"""

    def __init__(self, message: str, detail: str = "", code: str = "insights_error"):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.code = code


# ---------------------------------------------------------------- 基础工具


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db_path() -> Path:
    return paths.RUNTIME_DIR / "youtube_insights.sqlite3"


def _conn() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def _range(days: int) -> Tuple[date, date]:
    """Analytics 的成熟数据通常滞后 2–3 天，取「昨天」为结束日，避免末日空点。"""
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=max(int(days), 7) - 1)
    return start, end


def _num(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _int(value: Any) -> int:
    return int(round(_num(value)))


def _day_value(value: Any) -> str:
    """把 day 归一成 YYYY-MM-DD。

    Analytics 给 ISO 字符串；Reporting 的 reach 报表给 ``20261124`` 这种
    ``YYYYMMDD``；旧导出里还可能是 Excel 日期序列号。三种都要认，认不出就原样
    返回前 10 位交给调用方按 `len(day) != 10` 跳过。
    """
    text = str(value or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    if len(text) == 8 and text.isdigit():
        try:
            return date(int(text[:4]), int(text[4:6]), int(text[6:])).isoformat()
        except ValueError:
            return text[:10]
    try:
        serial = int(float(text))
    except (TypeError, ValueError):
        return text[:10]
    # 只把 Excel 日期区间的数字当序列号：8 位日期（20261124）若漏到这一步，
    # 加在 1899 上会直接算到 9999 年外，抛 OverflowError 把整次同步带崩。
    if not 1 <= serial <= 2958465:  # 2958465 = 9999-12-31
        return text[:10]
    return (date(1899, 12, 30) + timedelta(days=serial)).isoformat()


def _median(values: Sequence[float]) -> float:
    items = sorted(v for v in values if math.isfinite(v))
    if not items:
        return 0.0
    mid = len(items) // 2
    return items[mid] if len(items) % 2 else (items[mid - 1] + items[mid]) / 2


def _quantile(values: Sequence[float], ratio: float) -> float:
    items = sorted(v for v in values if math.isfinite(v))
    if not items:
        return 0.0
    index = min(len(items) - 1, max(0, int(round((len(items) - 1) * ratio))))
    return items[index]


_DURATION_RE = re.compile(
    r"^P(?:\d+D)?T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$"
)


def _parse_duration(value: str) -> int:
    match = _DURATION_RE.match(str(value or ""))
    if not match:
        return 0
    hours, minutes, seconds = match.groups()
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + int(float(seconds or 0))


def _proxy(url: str) -> Optional[str]:
    try:
        return credentials.proxy_for(url)
    except Exception:  # pragma: no cover - 代理配置异常不该阻断诊断
        return None


def _error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            return str(error.get("message") or error.get("status") or "")
        if isinstance(error, str):
            return error
    except ValueError:
        pass
    return (response.text or "").strip()[:300]


def _request(url: str, params: Dict[str, Any], token: str) -> Dict[str, Any]:
    try:
        response = httpx.get(
            url,
            params=params,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            proxy=_proxy(url),
            timeout=40.0,
        )
    except httpx.HTTPError as exc:
        raise InsightsError("连接 YouTube 失败", str(exc), code="youtube_network") from exc
    if response.status_code == 401:
        raise InsightsError(
            "YouTube 授权已失效",
            "请重新授权后再同步；刷新令牌可能已被撤销。",
            code="youtube_auth_expired",
        )
    if response.status_code == 403:
        message = _error_message(response)
        lowered = message.casefold()
        if url.startswith(ANALYTICS_API):
            if (
                "has not been used in project" in lowered
                or "is disabled" in lowered
                or "accessnotconfigured" in lowered
            ):
                raise InsightsError(
                    "YouTube Analytics API 还没有启用",
                    f"{message}（请在 Google Cloud 启用 YouTube Analytics API 后重试）",
                    code="analytics_api_disabled",
                )
            if "insufficient" in lowered and ("scope" in lowered or "permission" in lowered):
                raise InsightsError(
                    "授权缺少 YouTube Analytics 权限",
                    f"{message}（请重新授权并勾选「查看 YouTube 分析数据」）",
                    code="analytics_scope_missing",
                )
            raise InsightsError(
                "YouTube 拒绝了只读分析请求",
                f"{message}（需要 yt-analytics.readonly 权限；请在增长诊断页重新授权）",
                code="analytics_forbidden",
            )
        raise InsightsError(
            "YouTube 拒绝访问",
            message or "权限不足或项目配额已用完。",
            code="youtube_forbidden",
        )
    if response.status_code == 400:
        raise InsightsError(
            "YouTube 分析参数不合法",
            _error_message(response),
            code="youtube_bad_request",
        )
    if response.status_code == 429:
        raise InsightsError(
            "YouTube 接口调用过于频繁",
            _error_message(response) or "等待几分钟后重试。",
            code="youtube_rate_limited",
        )
    if response.status_code != 200:
        raise InsightsError(
            f"YouTube 接口返回 {response.status_code}",
            _error_message(response),
            code="youtube_http_error",
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise InsightsError("YouTube 返回内容不是 JSON", str(exc)) from exc
    if not isinstance(payload, dict):
        raise InsightsError("YouTube 返回格式异常", str(payload)[:300])
    return payload


def _data_get(path: str, params: Dict[str, Any], token: str) -> Dict[str, Any]:
    return _request(f"{DATA_API}/{path}", params, token)


def _analytics_get(params: Dict[str, Any], token: str) -> Dict[str, Any]:
    payload = _request(ANALYTICS_API, params, token)
    return payload


def _report_rows(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    headers = [str(item.get("name") or "").lower() for item in payload.get("columnHeaders") or []]
    rows: List[Dict[str, Any]] = []
    for raw in payload.get("rows") or []:
        if not isinstance(raw, list) or len(raw) < len(headers):
            continue
        # dimension 列可能是视频 ID / 来源字符串，不能统一下成 float
        rows.append({headers[i]: raw[i] for i in range(len(headers))})
    return rows


# ---------------------------------------------------------------- Reporting API


def _reporting_call(
    method: str,
    path: str,
    token: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    body: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    url = f"{REPORTING_API}{path}"
    try:
        response = httpx.request(
            method,
            url,
            params=params,
            json=body,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            proxy=_proxy(url),
            timeout=40.0,
        )
    except httpx.HTTPError as exc:
        raise InsightsError("连接 YouTube 报表服务失败", str(exc), code="reporting_network") from exc
    if response.status_code == 401:
        raise InsightsError(
            "YouTube 授权已失效",
            "请重新授权后再同步；刷新令牌可能已被撤销。",
            code="youtube_auth_expired",
        )
    if response.status_code == 403:
        message = _error_message(response)
        lowered = message.casefold()
        if (
            "has not been used in project" in lowered
            or "is disabled" in lowered
            or "accessnotconfigured" in lowered
        ):
            raise InsightsError(
                "YouTube Reporting API 还没有启用",
                f"{message}（请在 Google Cloud 启用 YouTube Reporting API 后重试）",
                code="reporting_api_disabled",
            )
        if "insufficient" in lowered and ("scope" in lowered or "permission" in lowered):
            raise InsightsError(
                "授权缺少 YouTube Analytics 权限",
                f"{message}（请重新授权并勾选「查看 YouTube 分析数据」）",
                code="reporting_scope_missing",
            )
        raise InsightsError(
            "YouTube 拒绝了报表请求",
            message or "需要 yt-analytics.readonly 权限。",
            code="reporting_forbidden",
        )
    if response.status_code == 404:
        raise InsightsError(
            "报表任务不存在",
            _error_message(response) or "任务可能已被删除，下次同步会重新创建。",
            code="reporting_job_missing",
        )
    if response.status_code == 429:
        raise InsightsError(
            "YouTube 接口调用过于频繁",
            _error_message(response) or "等待几分钟后重试。",
            code="youtube_rate_limited",
        )
    if response.status_code >= 400:
        raise InsightsError(
            f"YouTube 报表接口返回 {response.status_code}",
            _error_message(response),
            code="reporting_http_error",
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise InsightsError("YouTube 报表返回内容不是 JSON", str(exc)) from exc
    return payload if isinstance(payload, dict) else {}


def _reach_state_row(channel_id: str) -> Optional[sqlite3.Row]:
    with _conn() as conn:
        return conn.execute(
            "SELECT * FROM reach_state WHERE channel_id=?", (channel_id,)
        ).fetchone()


def _save_reach_state(channel_id: str, **fields: Any) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO reach_state(channel_id,job_id,created_at,last_poll,last_error,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(channel_id) DO UPDATE SET "
            "job_id=COALESCE(NULLIF(excluded.job_id,''),reach_state.job_id),"
            "created_at=COALESCE(NULLIF(reach_state.created_at,''),excluded.created_at),"
            "last_poll=COALESCE(NULLIF(excluded.last_poll,''),reach_state.last_poll),"
            "last_error=excluded.last_error,updated_at=excluded.updated_at",
            (
                channel_id,
                str(fields.get("job_id") or ""),
                str(fields.get("created_at") or ""),
                str(fields.get("last_poll") or ""),
                fields.get("last_error") or "",
                _now(),
            ),
        )


def ensure_reach_job(token: str, channel_id: str, *, create: bool = True) -> str:
    """复用已有 reach 报表任务；没有时按需创建一次（创建属于写操作，只走同步/轮询）。"""
    existing = _reach_state_row(channel_id)
    if existing and str(existing["job_id"] or ""):
        return str(existing["job_id"])
    payload = _reporting_call("GET", "/jobs", token, params={"pageSize": 100})
    job_id = ""
    for job in payload.get("jobs") or []:
        if not isinstance(job, dict):
            continue
        if str(job.get("reportTypeId") or "") == REACH_REPORT_TYPE and job.get("id"):
            job_id = str(job["id"])
            break
    if not job_id:
        if not create:
            return ""
        created = _reporting_call(
            "POST",
            "/jobs",
            token,
            body={"reportTypeId": REACH_REPORT_TYPE, "name": REACH_JOB_NAME},
        )
        job_id = str(created.get("id") or "")
        if not job_id:
            raise InsightsError("创建报表任务失败", "YouTube 没有返回任务 ID。", code="reporting_job_error")
        _LOGGER.info("已创建 YouTube reach 报表任务 %s", job_id)
    _save_reach_state(channel_id, job_id=job_id, created_at=_now(), last_error=None)
    return job_id


def _list_reach_reports(token: str, job_id: str) -> List[Dict[str, Any]]:
    reports: List[Dict[str, Any]] = []
    page_token = ""
    for _ in range(10):
        params: Dict[str, Any] = {"pageSize": 50}
        if page_token:
            params["pageToken"] = page_token
        payload = _reporting_call("GET", f"/jobs/{job_id}/reports", token, params=params)
        reports.extend(item for item in payload.get("reports") or [] if isinstance(item, dict))
        page_token = str(payload.get("nextPageToken") or "")
        if not page_token:
            break
    return reports


def _download_reach_csv(url: str, token: str) -> str:
    try:
        response = httpx.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            proxy=_proxy(url),
            timeout=120.0,
            follow_redirects=True,
        )
    except httpx.HTTPError as exc:
        raise InsightsError("下载报表文件失败", str(exc), code="reporting_download") from exc
    if response.status_code >= 400:
        raise InsightsError(
            f"下载报表文件返回 {response.status_code}",
            _error_message(response),
            code="reporting_download",
        )
    content = response.content
    if content[:2] == b"\x1f\x8b":
        content = gzip.decompress(content)
    return content.decode("utf-8-sig", errors="replace")


def _parse_reach_csv(text: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for raw in csv.DictReader(io.StringIO(text)):
        video_id = str(raw.get("video_id") or "").strip()
        day = _day_value(raw.get("date"))
        if not video_id or len(day) != 10:
            continue
        impressions = _num(raw.get("video_thumbnail_impressions"))
        ratio = _num(raw.get("video_thumbnail_impressions_ctr"))
        # Reporting 的 CTR 是 0–1 比率，Analytics 侧统一用百分数
        ctr = ratio * 100 if 0 < ratio <= 1 else ratio
        rows.append(
            {"video_id": video_id, "day": day, "impressions": impressions, "ctr": ctr}
        )
    return rows


def _ingest_reach(token: str, channel_id: str, job_id: str) -> Dict[str, Any]:
    with _conn() as conn:
        seen = {
            str(row["report_id"])
            for row in conn.execute(
                "SELECT report_id FROM reach_reports WHERE channel_id=?", (channel_id,)
            )
        }
    new_reports = 0
    new_rows = 0
    for report in _list_reach_reports(token, job_id):
        report_id = str(report.get("id") or "")
        download_url = str(report.get("downloadUrl") or "")
        if not report_id or not download_url or report_id in seen:
            continue
        rows = _parse_reach_csv(_download_reach_csv(download_url, token))
        now = _now()
        with _conn() as conn:
            for row in rows:
                conn.execute(
                    "INSERT OR REPLACE INTO reach_daily(channel_id,video_id,day,impressions,ctr,updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (
                        channel_id, row["video_id"], row["day"],
                        row["impressions"], row["ctr"], now,
                    ),
                )
            conn.execute(
                "INSERT OR REPLACE INTO reach_reports(report_id,channel_id,job_id,"
                "period_start,period_end,ingested_at) VALUES(?,?,?,?,?,?)",
                (
                    report_id, channel_id, job_id,
                    str(report.get("startTime") or ""), str(report.get("endTime") or ""), now,
                ),
            )
        seen.add(report_id)
        new_reports += 1
        new_rows += len(rows)
    with _conn() as conn:
        last = conn.execute(
            "SELECT MAX(day) AS d FROM reach_daily WHERE channel_id=?", (channel_id,)
        ).fetchone()
    until = str(last["d"] if last and last["d"] else "")
    _save_reach_state(channel_id, last_poll=_now(), last_error=None)
    return {
        "state": "ready" if until else "pending",
        "job_id": job_id,
        "new_reports": new_reports,
        "new_rows": new_rows,
        "until": until,
    }


def sync_reach(channel_id: str, token: str, *, create_job: bool = True) -> Dict[str, Any]:
    """确保报表任务存在并增量入库；失败写进 reach_state 供页面如实展示。"""
    try:
        job_id = ensure_reach_job(token, channel_id, create=create_job)
        if not job_id:
            return {"state": "off"}
        return _ingest_reach(token, channel_id, job_id)
    except InsightsError as exc:
        _save_reach_state(
            channel_id, last_poll=_now(), last_error=f"{exc.code}:{exc.message}"
        )
        raise


# ---------------------------------------------------------------- 拉取


def _channel(token: str) -> Dict[str, Any]:
    stored = credentials.youtube_status()
    channel_id = str(stored.get("channel_id") or "")
    params: Dict[str, Any] = {"part": "snippet,contentDetails,statistics"}
    if channel_id:
        params["id"] = channel_id
    else:
        params["mine"] = "true"
    payload = _data_get("channels", params, token)
    items = payload.get("items") or []
    if not items:
        raise InsightsError(
            "没有找到已授权的 YouTube 频道",
            "授权账号可能不是频道所有者，或频道已被删除。",
        )
    item = items[0]
    return {
        "channel_id": str(item.get("id") or channel_id),
        "title": str((item.get("snippet") or {}).get("title") or ""),
        "thumbnail": str(
            ((item.get("snippet") or {}).get("thumbnails") or {}).get("default", {}).get("url")
            or ""
        ),
        "subscribers": _int((item.get("statistics") or {}).get("subscriberCount")),
        "uploads_playlist": str(
            ((item.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads") or ""
        ),
    }


def _video_ids(token: str, uploads: str, limit: int) -> List[str]:
    ids: List[str] = []
    page_token = ""
    while len(ids) < limit:
        params: Dict[str, Any] = {
            "part": "contentDetails",
            "playlistId": uploads,
            "maxResults": min(50, limit - len(ids)),
        }
        if page_token:
            params["pageToken"] = page_token
        payload = _data_get("playlistItems", params, token)
        for item in payload.get("items") or []:
            video_id = str((item.get("contentDetails") or {}).get("videoId") or "")
            if video_id and video_id not in ids:
                ids.append(video_id)
        page_token = str(payload.get("nextPageToken") or "")
        if not page_token:
            break
    return ids


def _videos(token: str, ids: Sequence[str]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for start in range(0, len(ids), 50):
        chunk = ids[start : start + 50]
        payload = _data_get(
            "videos",
            {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(chunk),
                "maxResults": 50,
            },
            token,
        )
        for item in payload.get("items") or []:
            snippet = item.get("snippet") or {}
            stats = item.get("statistics") or {}
            thumbnails = snippet.get("thumbnails") or {}
            thumb = (
                (thumbnails.get("medium") or {}).get("url")
                or (thumbnails.get("default") or {}).get("url")
                or ""
            )
            result.append(
                {
                    "video_id": str(item.get("id") or ""),
                    "title": str(snippet.get("title") or ""),
                    "description": str(snippet.get("description") or "")[:4000],
                    "published_at": str(snippet.get("publishedAt") or ""),
                    "thumbnail": str(thumb),
                    "duration_sec": _parse_duration(
                        str((item.get("contentDetails") or {}).get("duration") or "")
                    ),
                    "views": _int(stats.get("viewCount")),
                    "likes": _int(stats.get("likeCount")),
                    "comments": _int(stats.get("commentCount")),
                }
            )
    return result


def _analytics_videos(token: str, start: date, end: date, limit: int) -> List[Dict[str, Any]]:
    payload = _analytics_get(
        {
            "ids": "channel==MINE",
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "metrics": METRICS,
            "dimensions": "video",
            "sort": "-views",
            "maxResults": min(max(limit, 10), 200),
        },
        token,
    )
    return _report_rows(payload)


def _analytics_daily(token: str, start: date, end: date) -> List[Dict[str, Any]]:
    payload = _analytics_get(
        {
            "ids": "channel==MINE",
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "metrics": METRICS,
            "dimensions": "day",
            "sort": "day",
            "maxResults": 400,
        },
        token,
    )
    return _report_rows(payload)


def _analytics_traffic(token: str, start: date, end: date) -> List[Dict[str, Any]]:
    payload = _analytics_get(
        {
            "ids": "channel==MINE",
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "metrics": "views",
            "dimensions": "insightTrafficSourceType",
            "sort": "-views",
            "maxResults": 25,
        },
        token,
    )
    return _normalize_traffic(_report_rows(payload))


def _normalize_traffic(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    traffic = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        source = str(row.get("source") or row.get("insighttrafficsourcetype") or "").strip()
        if not source:
            continue
        traffic.append(
            {
                "source": source,
                "views": _num(row.get("views")),
                "impressions": _num(row.get("impressions")),
            }
        )
    return traffic


# ---------------------------------------------------------------- 存储


def _store_metrics(channel_id: str, days: int, rows: Sequence[Dict[str, Any]]) -> None:
    """单独落一组窗口口径的 video_metrics，供 7/28 天视图直接命中。"""
    now = _now()
    with _conn() as conn:
        conn.execute(
            "DELETE FROM video_metrics WHERE channel_id=? AND range_days=?",
            (channel_id, days),
        )
        for row in rows:
            conn.execute(
                "INSERT OR REPLACE INTO video_metrics(channel_id,range_days,video_id,"
                "impressions,ctr,views,avg_duration,avg_percentage,likes,comments,shares,"
                "subs_gained,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    channel_id, days, str(row.get("video") or ""),
                    _num(row.get("impressions")), _num(row.get("impressionclickthroughrate")),
                    _num(row.get("views")), _num(row.get("averageviewduration")),
                    _num(row.get("averageviewpercentage")), _num(row.get("likes")),
                    _num(row.get("comments")), _num(row.get("shares")),
                    _num(row.get("subscribersgained")), now,
                ),
            )


def _store(channel: Dict[str, Any], videos: Sequence[Dict[str, Any]], start: date, end: date,
           video_rows: Sequence[Dict[str, Any]], daily_rows: Sequence[Dict[str, Any]],
           traffic: Sequence[Dict[str, Any]]) -> None:
    days = (end - start).days + 1
    now = _now()
    with _conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO channel(channel_id,title,thumbnail,subscribers,"
            "uploads_playlist,traffic_json,updated_at) VALUES(?,?,?,?,?,?,?)",
            (
                channel["channel_id"], channel["title"], channel["thumbnail"],
                channel["subscribers"], channel["uploads_playlist"],
                json.dumps(list(traffic), ensure_ascii=False), now,
            ),
        )
        for item in videos:
            conn.execute(
                "INSERT OR REPLACE INTO videos(video_id,channel_id,title,description,"
                "published_at,thumbnail,duration_sec,views,likes,comments,synced_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    item["video_id"], channel["channel_id"], item["title"], item["description"],
                    item["published_at"], item["thumbnail"], item["duration_sec"],
                    item["views"], item["likes"], item["comments"], now,
                ),
            )
        conn.execute(
            "DELETE FROM video_metrics WHERE channel_id=? AND range_days=?",
            (channel["channel_id"], days),
        )
        for row in video_rows:
            conn.execute(
                "INSERT OR REPLACE INTO video_metrics(channel_id,range_days,video_id,"
                "impressions,ctr,views,avg_duration,avg_percentage,likes,comments,shares,"
                "subs_gained,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    channel["channel_id"], days, str(row.get("video") or ""),
                    _num(row.get("impressions")), _num(row.get("impressionclickthroughrate")),
                    _num(row.get("views")), _num(row.get("averageviewduration")),
                    _num(row.get("averageviewpercentage")), _num(row.get("likes")),
                    _num(row.get("comments")), _num(row.get("shares")),
                    _num(row.get("subscribersgained")), now,
                ),
            )
        conn.execute(
            "DELETE FROM daily WHERE channel_id=? AND day>=? AND day<=?",
            (channel["channel_id"], start.isoformat(), end.isoformat()),
        )
        for row in daily_rows:
            day = _day_value(row.get("day"))
            conn.execute(
                "INSERT OR REPLACE INTO daily(channel_id,day,impressions,ctr,views,"
                "avg_duration,avg_percentage,likes,comments,shares,subs_gained) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    channel["channel_id"], day, _num(row.get("impressions")),
                    _num(row.get("impressionclickthroughrate")), _num(row.get("views")),
                    _num(row.get("averageviewduration")), _num(row.get("averageviewpercentage")),
                    _num(row.get("likes")), _num(row.get("comments")), _num(row.get("shares")),
                    _num(row.get("subscribersgained")),
                ),
            )
        conn.execute(
            "DELETE FROM reports WHERE channel_id=? AND days=?",
            (channel["channel_id"], days),
        )


# ---------------------------------------------------------------- 同步 / 状态


def _reach_phase(state_row: Optional[sqlite3.Row], reach_until: str) -> str:
    """off=没任务；pending=任务已建但还没有报表；api_disabled/error=如实上报。"""
    if reach_until:
        return "ready"
    if state_row is None:
        return "off"
    error = str(state_row["last_error"] or "")
    if error.startswith("reporting_api_disabled"):
        return "api_disabled"
    if error:
        return "error"
    return "pending" if str(state_row["job_id"] or "") else "off"


def status() -> Dict[str, Any]:
    stored = credentials.youtube_status()
    channel_id = str(stored.get("channel_id") or "")
    with _conn() as conn:
        if not channel_id:
            latest = conn.execute(
                "SELECT channel_id FROM channel ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            channel_id = str(latest["channel_id"] if latest else "")
        row = conn.execute(
            "SELECT * FROM channel WHERE channel_id=?", (channel_id,)
        ).fetchone() if channel_id else None
        last = conn.execute(
            "SELECT MAX(synced_at) AS last FROM videos WHERE channel_id=?", (channel_id,)
        ).fetchone() if channel_id else None
        count = conn.execute(
            "SELECT COUNT(1) AS n FROM video_metrics WHERE channel_id=?", (channel_id,)
        ).fetchone() if channel_id else None
        reach_state = conn.execute(
            "SELECT * FROM reach_state WHERE channel_id=?", (channel_id,)
        ).fetchone() if channel_id else None
        reach_last = conn.execute(
            "SELECT MAX(day) AS d FROM reach_daily WHERE channel_id=?", (channel_id,)
        ).fetchone() if channel_id else None
        daily_last = conn.execute(
            "SELECT MAX(day) AS d FROM daily WHERE channel_id=?", (channel_id,)
        ).fetchone() if channel_id else None
    scope = str(stored.get("scope") or "")
    analytics_ready = credentials.ANALYTICS_SCOPE in scope.split()
    reach_until = str(reach_last["d"] if reach_last and reach_last["d"] else "")
    # Analytics 快照会滞后 T+2~T+3，页面必须能说清「曲线停在哪天」，否则会被误读成断流。
    data_until = str(daily_last["d"] if daily_last and daily_last["d"] else "")
    return {
        "configured": bool(stored.get("configured")),
        "authorized": bool(stored.get("authorized")),
        "analytics_ready": analytics_ready,
        "account_name": str(stored.get("account_name") or ""),
        "channel_id": channel_id,
        "channel_title": str(row["title"] if row else ""),
        "has_data": bool(count and count["n"]),
        "last_sync": str(last["last"] if last and last["last"] else ""),
        "data_until": data_until,
        "subscribers": int(row["subscribers"] or 0) if row else 0,
        "data_path": str(db_path()),
        "reach": {
            "state": _reach_phase(reach_state, reach_until),
            "job_id": str(reach_state["job_id"] if reach_state else ""),
            "last_poll": str(reach_state["last_poll"] if reach_state else ""),
            "last_error": str(reach_state["last_error"] if reach_state else ""),
            "until": reach_until,
        },
    }


def sync(days: int = 90, limit: int = 120) -> Dict[str, Any]:
    stored = credentials.youtube_status()
    if not stored.get("authorized"):
        raise InsightsError(
            "YouTube 尚未授权",
            "请先在发布设置完成 OAuth 授权。",
            code="youtube_not_authorized",
        )
    if credentials.ANALYTICS_SCOPE not in str(stored.get("scope") or "").split():
        raise InsightsError(
            "缺少 YouTube Analytics 只读权限",
            "需要重新授权一次，同意屏里勾选「查看 YouTube 分析数据」。",
            code="analytics_scope_missing",
        )
    token = credentials.youtube_access_token()
    channel = _channel(token)
    ids = _video_ids(token, channel["uploads_playlist"], min(int(limit), MAX_VIDEOS))
    videos = _videos(token, ids)
    start, end = _range(days)
    warnings: List[str] = []
    try:
        video_rows = _analytics_videos(token, start, end, len(ids) or int(limit))
    except InsightsError:
        raise
    try:
        daily_rows = _analytics_daily(token, start, end)
    except InsightsError as exc:
        _LOGGER.warning("YouTube 日粒度分析失败: %s", exc)
        daily_rows = []
        warnings.append("日趋势拉取失败，KPI 改用视频粒度汇总。")
    try:
        traffic = _analytics_traffic(token, start, end)
    except InsightsError as exc:
        _LOGGER.warning("YouTube 流量来源拉取失败: %s", exc)
        traffic = []
        warnings.append("流量来源暂不可用，诊断仍按视频与日趋势计算。")
    _store(channel, videos, start, end, video_rows, daily_rows, traffic)
    # 7/28 天视图此前会命中空集合（只落 90 天一组），页面一片 0 被读成断流；
    # 这里顺手补两档短窗口，代价是每次同步多两次只读查询。
    for extra_days in (7, 28):
        if extra_days == int(days):
            continue
        try:
            extra_start, extra_end = _range(extra_days)
            extra_rows = _analytics_videos(token, extra_start, extra_end, len(ids) or int(limit))
        except InsightsError as exc:
            _LOGGER.warning("YouTube %s 天粒度分析失败: %s", extra_days, exc)
            continue
        _store_metrics(channel["channel_id"], extra_days, extra_rows)
    if not video_rows:
        warnings.append("该时间范围内没有可用的播放分析数据，可能需要等 2–3 天数据成熟。")
    # 报表任务属于写操作，只在用户点「同步数据」时创建；失败不拖累 Analytics 结果。
    reach: Dict[str, Any]
    try:
        reach = sync_reach(channel["channel_id"], token, create_job=True)
    except InsightsError as exc:
        _LOGGER.warning("YouTube 报表同步失败: %s", exc)
        reach = {"state": "error", "code": exc.code, "message": exc.message}
        if exc.code not in ("reporting_api_disabled",):
            warnings.append(f"封面展现/CTR 报表暂不可用：{exc.message}")
    return {
        "ok": True,
        "channel_id": channel["channel_id"],
        "channel_title": channel["title"],
        "videos": len(videos),
        "analytics_rows": len(video_rows),
        "daily_rows": len(daily_rows),
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "synced_at": _now(),
        "warnings": warnings,
        "reach": reach,
    }


# ---------------------------------------------------------------- 诊断


def _video_insights(rows: Iterable[sqlite3.Row]) -> Tuple[List[Dict[str, Any]], float, float, float]:
    items = []
    for row in rows:
        views = _num(row["views"])
        impressions = _num(row["impressions"])
        ctr = _num(row["ctr"])
        percentage = _num(row["avg_percentage"])
        items.append(
            {
                "video_id": str(row["video_id"]),
                "title": str(row["title"] or ""),
                "thumbnail": str(row["thumbnail"] or ""),
                "published_at": str(row["published_at"] or ""),
                "duration_sec": _int(row["duration_sec"]),
                "views": views,
                "likes": _num(row["likes"]),
                "comments": _num(row["comments"]),
                "impressions": impressions,
                "ctr": ctr,
                "avg_duration": _num(row["avg_duration"]),
                "avg_percentage": percentage,
                "shares": _num(row["shares"]),
                "subscribers": _num(row["subs_gained"]),
                "engagement_rate": (
                    (_num(row["likes"]) + _num(row["comments"]) + _num(row["shares"]))
                    / views * 100 if views else 0
                ),
            }
        )
    with_impressions = [item for item in items if item["impressions"] > 0]
    median_ctr = _median([item["ctr"] for item in with_impressions])
    median_ret = _median([item["avg_percentage"] for item in items if item["avg_percentage"] > 0])
    median_views = _median([item["views"] for item in items if item["views"] > 0])
    return items, median_ctr, median_ret, median_views


def _classify(item: Dict[str, Any], median_ctr: float, median_ret: float,
              median_views: float) -> None:
    flags: List[str] = []
    ret_ratio = item["avg_percentage"] / median_ret if median_ret else 0
    view_ratio = item["views"] / median_views if median_views else 0
    if item["impressions"] <= 0:
        # channel report 不返回封面展现/CTR，只能按留存和播放量判断内容侧问题
        if not item["avg_percentage"]:
            item["verdict"] = "insufficient"
            item["action"] = "need_data"
            item["flags"] = ["no_retention"]
            return
        if ret_ratio and ret_ratio < 0.8:
            item["verdict"] = "retention_weak"
            item["action"] = "fix_opening"
            item["flags"] = ["retention_low", "no_impressions"]
        elif view_ratio and view_ratio < 0.65:
            item["verdict"] = "insufficient"
            item["action"] = "need_data"
            item["flags"] = ["views_low", "no_impressions"]
        else:
            item["verdict"] = "steady"
            item["action"] = "keep"
            item["flags"] = ["no_impressions"]
        return
    ctr_ratio = item["ctr"] / median_ctr if median_ctr else 0
    if ctr_ratio < 0.8:
        flags.append("ctr_low")
    if ret_ratio and ret_ratio < 0.8:
        flags.append("retention_low")
    if view_ratio and view_ratio < 0.65:
        flags.append("views_low")
    if ctr_ratio >= 1.15 and (not ret_ratio or ret_ratio >= 1.0):
        flags.append("winner")
    if "ctr_low" in flags and "retention_low" in flags:
        item["verdict"] = "both_weak"
        item["action"] = "both"
    elif "ctr_low" in flags:
        item["verdict"] = "packaging_weak"
        item["action"] = "rewrite_packaging"
    elif "retention_low" in flags:
        item["verdict"] = "retention_weak"
        item["action"] = "fix_opening"
    elif "winner" in flags:
        item["verdict"] = "winner"
        item["action"] = "replicate"
    else:
        item["verdict"] = "steady"
        item["action"] = "keep"
    item["flags"] = flags


_TITLE_PATTERNS = {
    "question": lambda title: "?" in title or "？" in title,
    "number": lambda title: any(char.isdigit() for char in title),
    "series": lambda title: "第" in title and ("集" in title or "季" in title) or "EP" in title.upper(),
    "short": lambda title: len(title) <= 30,
    "long": lambda title: len(title) > 30,
    "emoji": lambda title: any(ord(char) > 0x1F000 for char in title),
}


def _patterns(items: Sequence[Dict[str, Any]], overall_ctr: float, overall_ret: float) -> List[Dict[str, Any]]:
    patterns: List[Dict[str, Any]] = []
    has_reach = any(item["impressions"] > 0 for item in items)
    for key, predicate in _TITLE_PATTERNS.items():
        group = [item for item in items if predicate(item["title"])]
        if len(group) < 3:
            continue
        avg_ctr = sum(item["ctr"] for item in group) / len(group)
        avg_ret = sum(item["avg_percentage"] for item in group) / len(group)
        avg_views = sum(item["views"] for item in group) / len(group)
        if has_reach:
            note = "higher_ctr" if overall_ctr and avg_ctr >= overall_ctr * 1.1 else (
                "lower_ctr" if overall_ctr and avg_ctr <= overall_ctr * 0.9 else "flat"
            )
        else:
            note = "higher_retention" if overall_ret and avg_ret >= overall_ret * 1.1 else (
                "lower_retention" if overall_ret and avg_ret <= overall_ret * 0.9 else "flat"
            )
        patterns.append(
            {
                "key": key,
                "label": key,
                "samples": len(group),
                "ctr": avg_ctr,
                "retention": avg_ret,
                "views": avg_views,
                "note": note,
            }
        )
    patterns.sort(key=lambda item: item["ctr"] if has_reach else item["retention"], reverse=True)
    return patterns[:5]


def overview(days: int = 90) -> Dict[str, Any]:
    start, end = _range(days)
    stored = credentials.youtube_status()
    channel_id = str(stored.get("channel_id") or "")
    if not channel_id:
        with _conn() as conn:
            latest = conn.execute(
                "SELECT channel_id FROM channel ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            channel_id = str(latest["channel_id"] if latest else "")
    if not channel_id:
        return {
            "channel_id": "",
            "channel_title": "",
            "range": {"start": start.isoformat(), "end": end.isoformat()},
            "generated_at": _now(),
            "data_state": "unauthorized",
            "notes": ["尚未授权 YouTube 频道。"],
        }
    with _conn() as conn:
        channel = conn.execute(
            "SELECT * FROM channel WHERE channel_id=?", (channel_id,)
        ).fetchone()
        rows = conn.execute(
            "SELECT v.*, m.impressions, m.ctr, m.views AS metric_views, m.avg_duration, "
            "m.avg_percentage, m.likes AS metric_likes, m.comments AS metric_comments, "
            "m.shares, m.subs_gained FROM video_metrics m JOIN videos v "
            "ON v.video_id=m.video_id WHERE m.channel_id=? AND m.range_days=? "
            "ORDER BY m.views DESC",
            (channel_id, int(days)),
        ).fetchall()
        daily = conn.execute(
            "SELECT * FROM daily WHERE channel_id=? AND day>=? AND day<=? ORDER BY day",
            (channel_id, start.isoformat(), end.isoformat()),
        ).fetchall()
        reach_rows = conn.execute(
            "SELECT video_id, day, impressions, ctr FROM reach_daily "
            "WHERE channel_id=? AND day>=? AND day<=?",
            (channel_id, start.isoformat(), end.isoformat()),
        ).fetchall()
        reach_state = conn.execute(
            "SELECT * FROM reach_state WHERE channel_id=?", (channel_id,)
        ).fetchone()
        reach_last = conn.execute(
            "SELECT MAX(day) AS d FROM reach_daily WHERE channel_id=?", (channel_id,)
        ).fetchone()
    # 统一列名，避免 SQL alias 与 _video_insights 的取值名冲突
    normalized_rows = []
    for row in rows:
        data = dict(row)
        data["views"] = data.get("metric_views", data.get("views", 0))
        data["likes"] = data.get("metric_likes", data.get("likes", 0))
        data["comments"] = data.get("metric_comments", data.get("comments", 0))
        normalized_rows.append(data)
    items, median_ctr, median_ret, median_views = _video_insights(normalized_rows)  # type: ignore[arg-type]
    # reach 报表按日给出「展现 + CTR」，这里聚合成作品级展现与加权 CTR（点击/展现）
    reach_video: Dict[str, List[float]] = {}
    reach_day: Dict[str, List[float]] = {}
    for row in reach_rows:
        impressions_row = _num(row["impressions"])
        ctr_row = _num(row["ctr"])
        clicks = impressions_row * ctr_row / 100
        video_acc = reach_video.setdefault(str(row["video_id"]), [0.0, 0.0])
        video_acc[0] += impressions_row
        video_acc[1] += clicks
        day_acc = reach_day.setdefault(str(row["day"]), [0.0, 0.0])
        day_acc[0] += impressions_row
        day_acc[1] += clicks
    for item in items:
        acc = reach_video.get(item["video_id"])
        if acc and acc[0] > 0:
            item["impressions"] = acc[0]
            item["ctr"] = acc[1] / acc[0] * 100
    if reach_video:
        median_ctr = _median(
            [item["ctr"] for item in items if item["impressions"] > 0 and item["ctr"] > 0]
        )
    for item in items:
        _classify(item, median_ctr, median_ret, median_views)

    reach_available = any(item["impressions"] > 0 for item in items)
    impressions = sum(item["impressions"] for item in items)
    views = sum(item["views"] for item in items)
    likes = sum(item["likes"] for item in items)
    comments = sum(item["comments"] for item in items)
    shares = sum(item["shares"] for item in items)
    subscribers = sum(item["subscribers"] for item in items)
    weighted_duration = (
        sum(item["avg_duration"] * item["views"] for item in items) / views if views else 0
    )
    weighted_retention = (
        sum(item["avg_percentage"] * item["views"] for item in items) / views if views else 0
    )
    totals = {
        "videos": len(items),
        "impressions": impressions,
        "views": views,
        "ctr": (
            sum(item["ctr"] * item["impressions"] for item in items) / impressions
            if impressions else 0
        ),
        "avg_duration": weighted_duration,
        "avg_percentage": weighted_retention,
        "likes": likes,
        "comments": comments,
        "shares": shares,
        "subscribers": subscribers,
        "engagement_rate": ((likes + comments + shares) / views * 100) if views else 0,
    }
    overall_ctr = _median([item["ctr"] for item in items if item["impressions"] > 0]) if reach_available else 0
    overall_ret = _median([item["avg_percentage"] for item in items if item["avg_percentage"] > 0])
    patterns = _patterns(items, overall_ctr, overall_ret)
    bottleneck = _bottleneck(items)

    series = []
    if daily:
        for row in daily:
            point = {
                "day": str(row["day"]),
                "impressions": _num(row["impressions"]),
                "views": _num(row["views"]),
                "ctr": _num(row["ctr"]),
                "avg_duration": _num(row["avg_duration"]),
                "avg_percentage": _num(row["avg_percentage"]),
                "subscribers": _num(row["subs_gained"]),
            }
            acc = reach_day.get(point["day"])
            if acc and acc[0] > 0:
                point["impressions"] = acc[0]
                point["ctr"] = acc[1] / acc[0] * 100
            series.append(point)
    traffic: List[Dict[str, Any]] = []
    if channel and channel["traffic_json"]:
        try:
            traffic = _normalize_traffic(json.loads(channel["traffic_json"]) or [])
        except (TypeError, ValueError):
            traffic = []
    data_state = "ready" if items else "empty"
    reach_until = str(reach_last["d"] if reach_last and reach_last["d"] else "")
    reach_phase = _reach_phase(reach_state, reach_until)
    notes = []
    if not reach_available and items:
        # 报表四种状态（未启用/已建待到达/失败/已就绪）由页头能力提示条分状态展示，
        # 这里不再重复播报，避免同一句话出现两遍或前后矛盾
        notes.append("YouTube Analytics API 不返回封面展现量与 CTR；本页按播放、留存和互动诊断，展现/CTR 显示为不可用。")
    if len(items) < 10:
        notes.append("样本不足 10 条，比例结论只作方向参考，不宜当成稳定规律。")
    if not items:
        notes.append("本地还没有该时间范围的数据，先点「同步 YouTube 数据」。")
    return {
        "channel_id": channel_id,
        "channel_title": str(channel["title"] if channel else stored.get("account_name") or ""),
        "channel_thumbnail": str(channel["thumbnail"] if channel else ""),
        "subscribers": _int(channel["subscribers"] if channel else 0),
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "totals": totals,
        "series": series,
        "videos": items,
        "patterns": patterns,
        "bottleneck": bottleneck,
        "traffic": traffic,
        "generated_at": _now(),
        "data_state": data_state,
        "reach_available": reach_available,
        "reach_state": reach_phase,
        "reach_until": reach_until,
        "notes": notes,
        "sample_size": len(items),
    }


def _bottleneck(items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    usable = [item for item in items if item["impressions"] > 0]
    if len(usable) < 3:
        # 没有封面展现数据时，退化为只看留存：仍能给「先修开头」的方向。
        retained = [item for item in items if item["avg_percentage"] > 0]
        if len(retained) < 3:
            return {
                "key": "insufficient",
                "label": "insufficient",
                "evidence": "insufficient",
                "action": "need_more_data",
            }
        med_ret = _median([item["avg_percentage"] for item in retained])
        top_ret = _quantile([item["avg_percentage"] for item in retained], 0.75)
        if top_ret <= med_ret:
            return {
                "key": "insufficient",
                "label": "insufficient",
                "evidence": "insufficient",
                "action": "need_more_data",
            }
        return {
            "key": "retention",
            "label": "retention",
            "value": med_ret,
            "baseline": top_ret,
            "unit": "%",
            "evidence": "median_vs_upper_quartile",
            "action": "fix_opening",
        }
    med_ctr = _median([item["ctr"] for item in usable])
    top_ctr = _quantile([item["ctr"] for item in usable], 0.75)
    med_ret = _median([item["avg_percentage"] for item in usable if item["avg_percentage"] > 0])
    top_ret = _quantile([item["avg_percentage"] for item in usable], 0.75)
    ctr_gap = (top_ctr - med_ctr) / med_ctr if med_ctr else 0
    ret_gap = (top_ret - med_ret) / med_ret if med_ret else 0
    if ctr_gap >= ret_gap:
        return {
            "key": "ctr",
            "label": "ctr",
            "value": med_ctr,
            "baseline": top_ctr,
            "unit": "%",
            "evidence": "median_vs_upper_quartile",
            "action": "rewrite_packaging",
        }
    return {
        "key": "retention",
        "label": "retention",
        "value": med_ret,
        "baseline": top_ret,
        "unit": "%",
        "evidence": "median_vs_upper_quartile",
        "action": "fix_opening",
    }


# ---------------------------------------------------------------- AI 报告


def _range_days_from_range(range_obj: Dict[str, Any]) -> int:
    try:
        start = date.fromisoformat(str(range_obj.get("start") or ""))
        end = date.fromisoformat(str(range_obj.get("end") or ""))
        return max(1, (end - start).days + 1)
    except ValueError:
        return 90


def _facts(overview_data: Dict[str, Any]) -> Dict[str, Any]:
    videos = overview_data.get("videos") or []
    winners = sorted(videos, key=lambda item: item.get("views", 0), reverse=True)[:5]
    weak = [
        item for item in videos
        if item.get("verdict") in ("both_weak", "packaging_weak", "retention_weak")
    ][:5]
    return {
        "channel": overview_data.get("channel_title"),
        "range": overview_data.get("range"),
        "days": _range_days_from_range(overview_data.get("range") or {}),
        "totals": overview_data.get("totals"),
        "bottleneck": overview_data.get("bottleneck"),
        "reach_available": bool(overview_data.get("reach_available")),
        "top_videos": [
            {
                "title": item.get("title"),
                "views": item.get("views"),
                "ctr": round(item.get("ctr", 0), 2),
                "retention": round(item.get("avg_percentage", 0), 1),
                "verdict": item.get("verdict"),
            }
            for item in winners
        ],
        "weak_videos": [
            {
                "title": item.get("title"),
                "views": item.get("views"),
                "ctr": round(item.get("ctr", 0), 2),
                "retention": round(item.get("avg_percentage", 0), 1),
                "verdict": item.get("verdict"),
            }
            for item in weak
        ],
        "patterns": overview_data.get("patterns"),
        "sample_size": overview_data.get("sample_size"),
    }


def _fingerprint(overview_data: Dict[str, Any], locale: str = "") -> str:
    facts = _facts(overview_data)
    return hashlib.sha1(
        (locale + json.dumps(facts, sort_keys=True, ensure_ascii=False)).encode("utf-8")
    ).hexdigest()


def _fallback_report(facts: Dict[str, Any], locale: str) -> Dict[str, Any]:
    totals = facts.get("totals") or {}
    bottleneck = facts.get("bottleneck") or {}
    top = facts.get("top_videos") or []
    weak = facts.get("weak_videos") or []
    channel = facts.get("channel") or ""
    window = int(facts.get("days") or 90)
    prefix = (
        f"{channel} 近 {window} 天" if locale.startswith("zh")
        else f"{channel} · last {window} days"
    )
    reach = bool(facts.get("reach_available"))
    if locale.startswith("zh"):
        if reach:
            summary = (
                f"{prefix}共 {int(totals.get('videos', 0))} 条视频、{int(totals.get('views', 0))} 次播放，"
                f"整体 CTR {totals.get('ctr', 0):.1f}%、平均观看 {totals.get('avg_percentage', 0):.1f}%。"
                f"当前最大瓶颈在{'封面标题点击率' if bottleneck.get('key') == 'ctr' else '开头留存'}："
                f"中位数 {bottleneck.get('value', 0):.1f}% 对频道上四分位 {bottleneck.get('baseline', 0):.1f}%。"
            )
        else:
            summary = (
                f"{prefix}共 {int(totals.get('videos', 0))} 条视频、{int(totals.get('views', 0))} 次播放，"
                f"平均观看 {totals.get('avg_percentage', 0):.1f}%。"
                "YouTube Analytics API 不返回封面展现量与 CTR，本次只按留存和播放诊断。"
                f"当前瓶颈在开头留存：中位数 {bottleneck.get('value', 0):.1f}% 对频道上四分位 {bottleneck.get('baseline', 0):.1f}%。"
            )
        actions = [
            {
                "title": "先修开头留人" if not reach else "先修包装再改内容",
                "why": "没有 CTR 数据，先把开头 15 秒的承诺和节奏修好，留存提升后再谈包装。"
                if not reach
                else "同一批视频的点击率差距比留存差距更大，先修封面标题能用最低成本换来更多播放。",
                "how": "选 3 条留存中位线附近的旧视频，只改前 15 秒的钩子与节奏，7 天后回看平均观看比例。"
                if not reach
                else "选 3 条中位线附近的旧视频，只改标题与封面，7 天后回看 CTR 变化。",
            },
            {
                "title": "复制高播放视频的结构",
                "why": f"播放最高的是《{top[0]['title'] if top else '—'}》，说明这个选题角度有需求。",
                "how": "把它的开场钩子、叙事顺序和标题句式拆成模板，下一批视频沿用。",
            },
            {
                "title": "低效视频先不动内容",
                "why": f"有 {len(weak)} 条视频留存明显低于频道中位数，改内容成本高。",
                "how": "先改开头 15 秒或换封面标题，观察 7 天；留存没起来再考虑重剪。",
            },
        ]
    elif locale.startswith("ko"):
        if reach:
            summary = (
                f"{prefix}: {int(totals.get('videos', 0))} videos, {int(totals.get('views', 0))} views, "
                f"CTR {totals.get('ctr', 0):.1f}%, average viewed {totals.get('avg_percentage', 0):.1f}%. "
                "The biggest gap is packaging." if bottleneck.get("key") == "ctr" else
                f"{prefix}: {int(totals.get('videos', 0))} videos, {int(totals.get('views', 0))} views. "
                "The biggest gap is early retention."
            )
        else:
            summary = (
                f"{prefix}: {int(totals.get('videos', 0))} videos, {int(totals.get('views', 0))} views, "
                f"average viewed {totals.get('avg_percentage', 0):.1f}%. "
                "YouTube Analytics API does not return thumbnail impressions or CTR, so this report uses retention and views only. "
                "The biggest gap is early retention."
            )
        actions = [
            {"title": "Fix early retention first" if not reach else "Fix packaging first", "why": "Without CTR data, fix the first 15 seconds and retention before packaging." if not reach else "CTR spread is wider than retention spread.", "how": "Change the hook and pacing of three mid-performing videos, review average viewed after 7 days." if not reach else "Change title and thumbnail on three mid-performing videos, review after 7 days."},
            {"title": "Copy the top structure", "why": "The highest-view video proves the topic angle works.", "how": "Reuse its hook, order and title pattern."},
            {"title": "Leave weak content alone for now", "why": "Re-editing costs more than an opening or packaging test.", "how": "Edit the first 15 seconds or swap cover and title first, then decide."},
        ]
    else:
        if reach:
            summary = (
                f"{prefix}: {int(totals.get('videos', 0))} videos, {int(totals.get('views', 0))} views, "
                f"CTR {totals.get('ctr', 0):.1f}%, average viewed {totals.get('avg_percentage', 0):.1f}%. "
                f"The widest gap is {'packaging (CTR)' if bottleneck.get('key') == 'ctr' else 'early retention'}: "
                f"median {bottleneck.get('value', 0):.1f}% vs upper quartile {bottleneck.get('baseline', 0):.1f}%."
            )
        else:
            summary = (
                f"{prefix}: {int(totals.get('videos', 0))} videos, {int(totals.get('views', 0))} views, "
                f"average viewed {totals.get('avg_percentage', 0):.1f}%. "
                "YouTube Analytics API does not return thumbnail impressions or CTR, so this report uses retention and views only. "
                f"The biggest gap is early retention: median {bottleneck.get('value', 0):.1f}% vs upper quartile {bottleneck.get('baseline', 0):.1f}%."
            )
        actions = [
            {"title": "Fix early retention first" if not reach else "Fix packaging before re-editing", "why": "Without CTR data, fix the first 15 seconds and retention before packaging." if not reach else "CTR spread is wider than retention spread.", "how": "Change the hook and pacing of three mid-performing videos, review average viewed after 7 days." if not reach else "Change title and thumbnail on three mid-performing videos, review after 7 days."},
            {"title": "Copy the top performer's structure", "why": f"“{top[0]['title'] if top else '—'}” shows the topic angle has demand.", "how": "Turn its hook, order and title pattern into a template."},
            {"title": "Do not touch weak content yet", "why": "Re-editing costs more than an opening or packaging test.", "how": "Edit the first 15 seconds or swap cover and title first, then decide."},
        ]
    winners = [
        f"《{item['title']}》 {int(item['views'])} 播放、CTR {item['ctr']:.1f}%"
        if locale.startswith("zh") and reach
        else f"《{item['title']}》 {int(item['views'])} 播放、留存 {item['retention']:.1f}%"
        if locale.startswith("zh")
        else f"“{item['title']}”: {int(item['views'])} views, CTR {item['ctr']:.1f}%"
        if reach
        else f"“{item['title']}”: {int(item['views'])} views, retention {item['retention']:.1f}%"
        for item in top[:3]
    ]
    leaks = [
        f"《{item['title']}》 CTR {item['ctr']:.1f}%、留存 {item['retention']:.1f}%"
        if locale.startswith("zh") and reach
        else f"《{item['title']}》 留存 {item['retention']:.1f}%"
        if locale.startswith("zh")
        else f"“{item['title']}”: CTR {item['ctr']:.1f}%, retention {item['retention']:.1f}%"
        if reach
        else f"“{item['title']}”: retention {item['retention']:.1f}%"
        for item in weak[:3]
    ]
    ideas = []
    for item in top[:2]:
        title = item.get("title") or ""
        ideas.append(
            {
                "based_on": title,
                "title": title if len(title) <= 60 else title[:57] + "…",
                "why": "复用已验证的选题角度" if locale.startswith("zh") else "Reuse a proven angle",
            }
        )
    return {
        "summary": summary,
        "wins": winners,
        "leaks": leaks,
        "actions": actions,
        "title_ideas": ideas,
        "used_ai": False,
        "generated_at": _now(),
        "note": "本地规则报告：AI 模型不可用或未配置；所有数字来自本频道快照。",
    }


async def report(days: int = 90, locale: str = "zh-CN", force: bool = False) -> Dict[str, Any]:
    overview_data = overview(days)
    channel_id = str(overview_data.get("channel_id") or "")
    if not channel_id or not overview_data.get("videos"):
        raise InsightsError(
            "还没有足够的数据生成报告",
            "先同步 YouTube 数据；若刚发布视频，Analytics 通常要等 2–3 天。",
        )
    fingerprint = _fingerprint(overview_data, locale)
    with _conn() as conn:
        cached = conn.execute(
            "SELECT * FROM reports WHERE channel_id=? AND days=?", (channel_id, int(days))
        ).fetchone()
    if cached and not force and cached["fingerprint"] == fingerprint:
        try:
            payload = json.loads(cached["payload"])
            payload["cached"] = True
            return payload
        except (TypeError, ValueError):
            pass

    facts = _facts(overview_data)
    language = "中文（简体）" if locale.startswith("zh") else (
        "한국어" if locale.startswith("ko") else "English"
    )
    system_prompt = (
        "你是 YouTube 频道增长分析师。只根据给定的事实做判断，禁止编造播放量、"
        "CTR、留存或外部行业基准。所有建议必须点名具体视频或数字。"
        f"请用{language}输出严格 JSON，不要 Markdown。"
    )
    if not facts.get("reach_available"):
        system_prompt += (
            "事实里 reach_available=false，说明 YouTube Analytics API 不返回封面展现量和 CTR；"
            "不得引用、推断或评价 CTR / 展现量，只按播放、留存和互动诊断。"
        )
    user_prompt = (
        f"这是我自己频道近 {days} 天的漏斗数据：\n"
        f"{json.dumps(facts, ensure_ascii=False)}\n\n"
        "请输出 JSON：\n"
        '{"summary":"三句话内说清最大瓶颈","wins":["做对了什么，引用视频和数字"],'
        '"leaks":["漏在哪里，引用视频和数字"],'
        '"actions":[{"title":"7 天内可执行的动作","why":"为什么","how":"具体怎么做"}],'
        '"title_ideas":[{"based_on":"基于哪条视频","title":"候选标题","why":"为什么这样改"}]}\n'
        "要求：wins/leaks 各 3 条；actions 3–5 条，必须能在 7 天内完成；"
        "title_ideas 5 条，不超过 100 字符，不承诺具体 CTR 数值。"
    )
    used_ai = False
    payload: Optional[Dict[str, Any]] = None
    try:
        config = model_settings.resolve_settings()
        reply = await model_settings.chat(
            config,
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.45,
            json_mode=True,
            timeout=60,
        )
        payload = _parse_report(reply)
        used_ai = True
    except Exception as exc:  # 模型不可用不该让整个诊断页失败
        _LOGGER.warning("YouTube 诊断 AI 报告失败，用本地规则兜底: %s", exc)
    if not payload:
        payload = _fallback_report(facts, locale)
    payload["used_ai"] = used_ai
    payload["generated_at"] = _now()
    payload.setdefault("note", "")
    with _conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO reports(channel_id,days,fingerprint,payload,generated_at) "
            "VALUES(?,?,?,?,?)",
            (channel_id, int(days), fingerprint, json.dumps(payload, ensure_ascii=False), _now()),
        )
    return payload


def _parse_report(reply: str) -> Dict[str, Any]:
    text = str(reply or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("report is not an object")
    summary = str(data.get("summary") or "").strip()
    if not summary:
        raise ValueError("report summary missing")
    return {
        "summary": summary[:600],
        "wins": [str(item)[:300] for item in (data.get("wins") or [])][:5],
        "leaks": [str(item)[:300] for item in (data.get("leaks") or [])][:5],
        "actions": [
            {
                "title": str(item.get("title") or "")[:120],
                "why": str(item.get("why") or "")[:300],
                "how": str(item.get("how") or "")[:400],
            }
            for item in (data.get("actions") or [])
            if isinstance(item, dict)
        ][:5],
        "title_ideas": [
            {
                "based_on": str(item.get("based_on") or "")[:160],
                "title": str(item.get("title") or "")[:100],
                "why": str(item.get("why") or "")[:300],
            }
            for item in (data.get("title_ideas") or [])
            if isinstance(item, dict) and str(item.get("title") or "").strip()
        ][:6],
    }


def _parse_retention(reply: Dict[str, Any]) -> List[Dict[str, float]]:
    points = []
    for row in _report_rows(reply):
        ratio = _num(row.get("elapsedvideotimeratio"))
        points.append(
            {
                "ratio": ratio,
                "audience": _num(row.get("audiencewatchratio")) * 100,
                "relative": _num(row.get("relativeretentionperformance")),
            }
        )
    return points


def retention(video_id: str) -> Dict[str, Any]:
    if not video_id:
        raise InsightsError("缺少视频 ID")
    token = credentials.youtube_access_token()
    with _conn() as conn:
        row = conn.execute("SELECT * FROM videos WHERE video_id=?", (video_id,)).fetchone()
    published = date.today() - timedelta(days=364)
    if row and row["published_at"]:
        try:
            published = datetime.fromisoformat(
                str(row["published_at"]).replace("Z", "+00:00")
            ).date()
        except ValueError:
            pass
    max_start = date.today() - timedelta(days=364)
    start = max(published, max_start)
    try:
        payload = _analytics_get(
            {
                "ids": "channel==MINE",
                "startDate": start.isoformat(),
                "endDate": (date.today() - timedelta(days=1)).isoformat(),
                "metrics": "audienceWatchRatio,relativeRetentionPerformance",
                "dimensions": "elapsedVideoTimeRatio",
                "filters": f"video=={video_id}",
                "sort": "elapsedVideoTimeRatio",
            },
            token,
        )
    except InsightsError as exc:
        return {
            "available": False,
            "video_id": video_id,
            "points": [],
            "note": exc.message,
            "raw": {"detail": exc.detail},
        }
    return {
        "available": True,
        "video_id": video_id,
        "points": _parse_retention(payload),
        "note": "",
        "raw": {},
    }


_scheduler_task: Optional[asyncio.Task] = None


def poll_reach_once() -> Dict[str, Any]:
    """后台轮询：已授权就确保报表任务并增量拉取，网络失败只记状态不抛。"""
    stored = credentials.youtube_status()
    if not stored.get("authorized"):
        return {"state": "skipped"}
    if credentials.ANALYTICS_SCOPE not in str(stored.get("scope") or "").split():
        return {"state": "skipped"}
    channel_id = str(stored.get("channel_id") or "")
    if not channel_id:
        with _conn() as conn:
            latest = conn.execute(
                "SELECT channel_id FROM channel ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            channel_id = str(latest["channel_id"] if latest else "")
    if not channel_id:
        return {"state": "skipped"}
    try:
        token = credentials.youtube_access_token()
        return sync_reach(channel_id, token, create_job=True)
    except InsightsError as exc:
        _LOGGER.warning("YouTube 报表轮询失败: %s", exc)
        return {"state": "error", "code": exc.code, "message": exc.message}
    except Exception as exc:  # noqa: BLE001 - 轮询不允许把服务带崩
        _LOGGER.exception("YouTube 报表轮询异常")
        return {"state": "error", "code": "reporting_unknown", "message": str(exc)}


async def _reach_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(poll_reach_once)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _LOGGER.exception("YouTube 报表轮询异常")
        await asyncio.sleep(REACH_POLL_SECONDS)


def start_reach_scheduler() -> None:
    global _scheduler_task
    if _scheduler_task is not None and not _scheduler_task.done():
        return
    _scheduler_task = asyncio.get_running_loop().create_task(_reach_loop())


async def stop_reach_scheduler() -> None:
    global _scheduler_task
    task = _scheduler_task
    _scheduler_task = None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


# ---------------------------------------------------------------- 自动同步
# Analytics 快照只落本地 SQLite，服务端不主动拉就跟不上 Studio，
# 页面会停在几天前，看起来像「断流」。这里每小时检查一次，累计满 20 小时再全量同步。

_AUTO_SYNC_SECONDS = 3600
_AUTO_SYNC_GAP_HOURS = 20

_auto_sync_task: Optional[asyncio.Task] = None


def auto_sync_once() -> Dict[str, Any]:
    """距上次同步满 _AUTO_SYNC_GAP_HOURS 小时就补一次全量快照，任何失败都不抛给调用方。"""
    stored = credentials.youtube_status()
    if not stored.get("authorized"):
        return {"state": "skipped", "reason": "unauthorized"}
    if credentials.ANALYTICS_SCOPE not in str(stored.get("scope") or "").split():
        return {"state": "skipped", "reason": "no_analytics_scope"}
    with _conn() as conn:
        row = conn.execute("SELECT MAX(synced_at) AS last FROM videos").fetchone()
    last = str((row["last"] if row else "") or "")
    if last:
        try:
            stamp: Optional[datetime] = datetime.fromisoformat(last)
        except ValueError:
            stamp = None
        if stamp is not None:
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - stamp < timedelta(hours=_AUTO_SYNC_GAP_HOURS):
                return {"state": "skipped", "reason": "recent", "last_sync": last}
    try:
        result = sync(90, 120)
    except InsightsError as exc:
        _LOGGER.warning("YouTube 自动同步失败: %s", exc)
        return {"state": "error", "code": exc.code, "message": exc.message}
    except Exception as exc:  # noqa: BLE001 - 后台任务不允许把服务带崩
        _LOGGER.exception("YouTube 自动同步异常")
        return {"state": "error", "code": "sync_unknown", "message": str(exc)}
    return {
        "state": "done",
        "synced_at": str(result.get("synced_at") or ""),
        "videos": result.get("videos"),
        "daily_rows": result.get("daily_rows"),
    }


async def _auto_sync_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(auto_sync_once)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _LOGGER.exception("YouTube 自动同步异常")
        await asyncio.sleep(_AUTO_SYNC_SECONDS)


def start_sync_scheduler() -> None:
    global _auto_sync_task
    if _auto_sync_task is not None and not _auto_sync_task.done():
        return
    _auto_sync_task = asyncio.get_running_loop().create_task(_auto_sync_loop())


async def stop_sync_scheduler() -> None:
    global _auto_sync_task
    task = _auto_sync_task
    _auto_sync_task = None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


__all__ = [
    "InsightsError",
    "auto_sync_once",
    "db_path",
    "overview",
    "poll_reach_once",
    "report",
    "retention",
    "start_reach_scheduler",
    "start_sync_scheduler",
    "status",
    "stop_reach_scheduler",
    "stop_sync_scheduler",
    "sync",
]
