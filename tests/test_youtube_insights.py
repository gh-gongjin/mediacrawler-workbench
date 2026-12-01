from __future__ import annotations

import asyncio
from datetime import date, timedelta

import httpx
import pytest

import paths
from api.services import youtube_insights
from api.services.publish import credentials, oauth


def _fake_store(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        credentials,
        "youtube_status",
        lambda: {
            "configured": True,
            "authorized": True,
            "analytics_ready": True,
            "account_name": "测试频道",
            "channel_id": "UC_TEST",
            "scope": f"{credentials.ANALYTICS_SCOPE} https://www.googleapis.com/auth/youtube.upload",
        },
    )
    monkeypatch.setattr(credentials, "youtube_access_token", lambda: "token")
    # 报表链路默认关掉，避免单测触发真实 Reporting API 请求
    monkeypatch.setattr(
        youtube_insights, "sync_reach", lambda channel_id, token, create_job=True: {"state": "off"}
    )
    monkeypatch.setattr(
        youtube_insights,
        "_channel",
        lambda token: {
            "channel_id": "UC_TEST",
            "title": "测试频道",
            "thumbnail": "https://example.com/c.jpg",
            "subscribers": 1200,
            "uploads_playlist": "UU_TEST",
        },
    )
    monkeypatch.setattr(youtube_insights, "_video_ids", lambda token, uploads, limit: ["v1", "v2", "v3"])
    monkeypatch.setattr(
        youtube_insights,
        "_videos",
        lambda token, ids: [
            {
                "video_id": vid,
                "title": title,
                "description": "",
                "published_at": "2026-10-01T00:00:00Z",
                "thumbnail": "",
                "duration_sec": 60,
                "views": 100,
                "likes": 10,
                "comments": 2,
            }
            for vid, title in (
                ("v1", "第一天 发生了什么？"),
                ("v2", "第二集 复盘"),
                ("v3", "随便聊聊"),
            )
        ],
    )
    monkeypatch.setattr(
        youtube_insights,
        "_analytics_videos",
        lambda token, start, end, limit: [
            {
                "video": "v1",
                "impressions": 1000,
                "impressionclickthroughrate": 8.0,
                "views": 80,
                "averageviewduration": 42,
                "averageviewpercentage": 70,
                "likes": 8,
                "comments": 2,
                "shares": 1,
                "subscribersgained": 3,
            },
            {
                "video": "v2",
                "impressions": 1000,
                "impressionclickthroughrate": 3.0,
                "views": 30,
                "averageviewduration": 20,
                "averageviewpercentage": 30,
                "likes": 2,
                "comments": 0,
                "shares": 0,
                "subscribersgained": 0,
            },
            {
                "video": "v3",
                "impressions": 1000,
                "impressionclickthroughrate": 4.0,
                "views": 40,
                "averageviewduration": 30,
                "averageviewpercentage": 50,
                "likes": 3,
                "comments": 1,
                "shares": 0,
                "subscribersgained": 1,
            },
        ],
    )
    monkeypatch.setattr(
        youtube_insights,
        "_analytics_daily",
        lambda token, start, end: [
            {
                "day": (end - timedelta(days=1)).isoformat(),
                "impressions": 3000,
                "impressionclickthroughrate": 5.0,
                "views": 150,
                "averageviewduration": 30,
                "averageviewpercentage": 50,
                "likes": 13,
                "comments": 3,
                "shares": 1,
                "subscribersgained": 4,
            }
        ],
    )
    monkeypatch.setattr(
        youtube_insights,
        "_analytics_traffic",
        lambda token, start, end: [{"insighttrafficsourcetype": "YT_SEARCH", "views": 100, "impressions": 2000}],
    )


def test_oauth_requests_analytics_scope():
    assert credentials.ANALYTICS_SCOPE in oauth.SCOPES


def test_metrics_do_not_request_unsupported_reach_metrics():
    metrics = set(youtube_insights.METRICS.split(","))
    assert "impressions" not in metrics
    assert "impressionClickThroughRate" not in metrics
    assert "views" in metrics


def test_overview_schema_exposes_reach_available():
    from api.schemas.youtube_insights import YtOverview

    assert "reach_available" in YtOverview.model_fields


def test_schema_exposes_reach_sync_fields():
    from api.schemas.youtube_insights import YtInsightsStatus, YtOverview, YtSyncResponse

    assert "reach_state" in YtOverview.model_fields
    assert "reach_until" in YtOverview.model_fields
    assert "reach" in YtInsightsStatus.model_fields
    assert "reach" in YtSyncResponse.model_fields


def test_traffic_rows_map_dimension_to_source():
    rows = youtube_insights._normalize_traffic(
        [
            {"insighttrafficsourcetype": "SUBSCRIBER", "views": 8167},
            {"insighttrafficsourcetype": "", "views": 10},
        ]
    )
    assert rows == [{"source": "SUBSCRIBER", "views": 8167, "impressions": 0}]


def test_no_reach_classification_uses_retention():
    items = [
        {"impressions": 0, "ctr": 0, "views": 100, "avg_percentage": 30},
        {"impressions": 0, "ctr": 0, "views": 100, "avg_percentage": 50},
        {"impressions": 0, "ctr": 0, "views": 100, "avg_percentage": 60},
    ]
    youtube_insights._classify(items[0], 0, 50, 100)
    assert items[0]["verdict"] == "retention_weak"
    assert items[0]["action"] == "fix_opening"
    bottleneck = youtube_insights._bottleneck(items)
    assert bottleneck["key"] == "retention"
    assert bottleneck["action"] == "fix_opening"


def test_youtube_status_exposes_analytics_ready(monkeypatch):
    base = {
        "client_id": "cid",
        "client_secret": "secret",
        "refresh_token": "refresh",
        "token_state": "valid",
        "channel_id": "UC",
    }
    monkeypatch.setattr(
        credentials,
        "_read",
        lambda: credentials._normalize(
            {"youtube": {**base, "scope": credentials.ANALYTICS_SCOPE}}
        ),
    )
    status = credentials.youtube_status()
    assert status["analytics_ready"] is True
    assert status["channel_id"] == "UC"

    monkeypatch.setattr(
        credentials,
        "_read",
        lambda: credentials._normalize({"youtube": {**base, "scope": "youtube.upload"}}),
    )
    status = credentials.youtube_status()
    assert status["analytics_ready"] is False


def test_sync_and_overview(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    _fake_store(monkeypatch)

    result = youtube_insights.sync(days=28, limit=10)
    assert result["videos"] == 3
    assert result["analytics_rows"] == 3

    data = youtube_insights.overview(28)
    assert data["channel_id"] == "UC_TEST"
    assert data["data_state"] == "ready"
    assert data["totals"]["videos"] == 3
    assert data["totals"]["impressions"] == 3000
    assert data["totals"]["views"] == 150
    assert data["totals"]["ctr"] == pytest.approx(5.0)
    assert data["videos"][0]["video_id"] == "v1"
    assert data["videos"][0]["verdict"] == "winner"
    assert data["bottleneck"]["key"] in {"ctr", "retention"}


def test_overview_without_data(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(
        credentials,
        "youtube_status",
        lambda: {"authorized": True, "channel_id": "UC_EMPTY", "scope": ""},
    )
    data = youtube_insights.overview(28)
    assert data["data_state"] == "empty"
    assert data["videos"] == []


def test_report_falls_back_when_model_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    _fake_store(monkeypatch)

    youtube_insights.sync(days=28, limit=10)

    def _boom():
        raise RuntimeError("no model")

    monkeypatch.setattr(youtube_insights.model_settings, "resolve_settings", _boom)
    report = asyncio.run(youtube_insights.report(28, "zh-CN"))
    assert report["used_ai"] is False
    assert report["summary"]
    assert report["actions"]


def _google_response(status: int, message: str, *, reason: str = "") -> httpx.Response:
    return httpx.Response(
        status,
        json={"error": {"code": status, "message": message, "errors": [{"reason": reason}]}},
        request=httpx.Request("GET", "https://example.com"),
    )


def test_analytics_api_disabled_returns_actionable_code(monkeypatch):
    monkeypatch.setattr(youtube_insights, "_proxy", lambda url: None)
    monkeypatch.setattr(
        youtube_insights.httpx,
        "get",
        lambda *args, **kwargs: _google_response(
            403,
            "YouTube Analytics API has not been used in project 123 before or it is disabled.",
            reason="accessNotConfigured",
        ),
    )
    with pytest.raises(youtube_insights.InsightsError) as caught:
        youtube_insights._request(youtube_insights.ANALYTICS_API, {}, "token")
    assert caught.value.code == "analytics_api_disabled"
    assert "启用" in caught.value.detail


def test_analytics_insufficient_scope_returns_actionable_code(monkeypatch):
    monkeypatch.setattr(youtube_insights, "_proxy", lambda url: None)
    monkeypatch.setattr(
        youtube_insights.httpx,
        "get",
        lambda *args, **kwargs: _google_response(
            403,
            "Request had insufficient authentication scopes.",
            reason="insufficientPermissions",
        ),
    )
    with pytest.raises(youtube_insights.InsightsError) as caught:
        youtube_insights._request(youtube_insights.ANALYTICS_API, {}, "token")
    assert caught.value.code == "analytics_scope_missing"
    assert "重新授权" in caught.value.detail


def test_sync_rejects_token_without_analytics_scope(monkeypatch):
    monkeypatch.setattr(
        credentials,
        "youtube_status",
        lambda: {
            "authorized": True,
            "analytics_ready": False,
            "scope": "https://www.googleapis.com/auth/youtube.upload",
        },
    )
    with pytest.raises(youtube_insights.InsightsError) as caught:
        youtube_insights.sync(days=28, limit=10)
    assert caught.value.code == "analytics_scope_missing"
    assert "YouTube Analytics" in caught.value.message


# ---------------------------------------------------------------- reach 报表同步


def _reach_csv(*rows: str) -> str:
    header = "date,channel_id,video_id,video_thumbnail_impressions,video_thumbnail_impressions_ctr"
    return "\n".join([header, *rows]) + "\n"


def _no_impressions_videos(token, start, end, limit):
    # 与真实 Analytics 接口一致：不返回 impressions，展现只能来自 reach 报表
    return [
        {"video": "v1", "views": 80, "averageviewduration": 42, "averageviewpercentage": 70, "likes": 8, "comments": 2, "shares": 1, "subscribersgained": 3},
        {"video": "v2", "views": 30, "averageviewduration": 20, "averageviewpercentage": 30, "likes": 2, "comments": 0, "shares": 0, "subscribersgained": 0},
        {"video": "v3", "views": 40, "averageviewduration": 30, "averageviewpercentage": 50, "likes": 3, "comments": 1, "shares": 0, "subscribersgained": 1},
    ]


def test_parse_reach_csv_normalizes_ctr_ratio():
    rows = youtube_insights._parse_reach_csv(
        _reach_csv(
            "2026-11-20,UC_TEST,v1,2000,0.052",
            "2026-11-21,UC_TEST,v1,1000,6.5",
            # Reporting 实际下发的是 YYYYMMDD，不是 ISO
            "20261124,UC_TEST,v1,300,0.03",
            # 认不出的数字不再被当 Excel 序列号算到 9999 年外
            "20261132,UC_TEST,v1,999,0.9",
            ",UC_TEST,v2,100,0.1",
            "2026-11-21,UC_TEST,,100,0.1",
        )
    )
    assert [row["video_id"] for row in rows] == ["v1", "v1", "v1"]
    assert rows[0]["day"] == "2026-11-20"
    assert rows[0]["impressions"] == 2000
    assert rows[0]["ctr"] == pytest.approx(5.2)
    assert rows[1]["ctr"] == pytest.approx(6.5)
    assert rows[2]["day"] == "2026-11-24"
    assert rows[2]["impressions"] == 300


def test_ensure_reach_job_reuses_stored_job(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    youtube_insights._save_reach_state("UC_TEST", job_id="job-1", created_at="2026-11-01")

    def _no_call(*args, **kwargs):
        raise AssertionError("已有任务时不应再请求 Reporting API")

    monkeypatch.setattr(youtube_insights, "_reporting_call", _no_call)
    assert youtube_insights.ensure_reach_job("token", "UC_TEST") == "job-1"


def test_ensure_reach_job_picks_existing_reach_job(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    calls = []

    def _call(method, path, token, *, params=None, body=None):
        calls.append(method)
        return {
            "jobs": [
                {"id": "job-a", "reportTypeId": "channel_a1"},
                {"id": "job-r", "reportTypeId": youtube_insights.REACH_REPORT_TYPE},
            ]
        }

    monkeypatch.setattr(youtube_insights, "_reporting_call", _call)
    assert youtube_insights.ensure_reach_job("token", "UC_TEST") == "job-r"
    assert calls == ["GET"]


def test_ensure_reach_job_creates_once(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    calls = []

    def _call(method, path, token, *, params=None, body=None):
        calls.append((method, path))
        if method == "GET":
            return {"jobs": []}
        return {"id": "job-new"}

    monkeypatch.setattr(youtube_insights, "_reporting_call", _call)
    assert youtube_insights.ensure_reach_job("token", "UC_TEST") == "job-new"
    assert calls == [("GET", "/jobs"), ("POST", "/jobs")]
    # 第二次走本地记录，不再打接口
    assert youtube_insights.ensure_reach_job("token", "UC_TEST") == "job-new"
    assert len(calls) == 2


def test_ensure_reach_job_skips_creation_when_not_allowed(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(
        youtube_insights, "_reporting_call", lambda *a, **k: {"jobs": []}
    )
    assert youtube_insights.ensure_reach_job("token", "UC_TEST", create=False) == ""


def test_ingest_reach_dedupes_reports(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    reports = [
        {
            "id": "r1",
            "downloadUrl": "https://example.com/r1",
            "startTime": "2026-11-20T00:00:00Z",
            "endTime": "2026-11-21T00:00:00Z",
        }
    ]
    monkeypatch.setattr(
        youtube_insights, "_list_reach_reports", lambda token, job_id: reports
    )
    monkeypatch.setattr(
        youtube_insights,
        "_download_reach_csv",
        lambda url, token: _reach_csv(
            "2026-11-20,UC_TEST,v1,2000,0.052",
            "2026-11-21,UC_TEST,v2,500,0.08",
        ),
    )
    first = youtube_insights._ingest_reach("token", "UC_TEST", "job-1")
    assert first["state"] == "ready"
    assert first["new_reports"] == 1
    assert first["new_rows"] == 2
    assert first["until"] == "2026-11-21"
    second = youtube_insights._ingest_reach("token", "UC_TEST", "job-1")
    assert second["new_reports"] == 0
    assert second["new_rows"] == 0
    with youtube_insights._conn() as conn:
        count = conn.execute(
            "SELECT COUNT(1) AS n FROM reach_daily WHERE channel_id='UC_TEST'"
        ).fetchone()["n"]
    assert count == 2


def test_reporting_api_disabled_maps_to_actionable_code(monkeypatch):
    monkeypatch.setattr(youtube_insights, "_proxy", lambda url: None)
    monkeypatch.setattr(
        youtube_insights.httpx,
        "request",
        lambda *args, **kwargs: _google_response(
            403,
            "YouTube Reporting API has not been used in project 1 before or it is disabled.",
            reason="accessNotConfigured",
        ),
    )
    with pytest.raises(youtube_insights.InsightsError) as caught:
        youtube_insights._reporting_call("GET", "/jobs", "token")
    assert caught.value.code == "reporting_api_disabled"


def test_sync_keeps_analytics_when_reporting_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    real_sync_reach = youtube_insights.sync_reach
    _fake_store(monkeypatch)
    # 还原真实 sync_reach，验证它自己的降级与状态落库
    monkeypatch.setattr(youtube_insights, "sync_reach", real_sync_reach)
    monkeypatch.setattr(youtube_insights, "_analytics_videos", _no_impressions_videos)

    def _disabled(*args, **kwargs):
        raise youtube_insights.InsightsError(
            "YouTube Reporting API 还没有启用", "启用后重试", code="reporting_api_disabled"
        )

    monkeypatch.setattr(youtube_insights, "_reporting_call", _disabled)
    result = youtube_insights.sync(days=28, limit=10)
    assert result["analytics_rows"] == 3
    assert result["reach"]["state"] == "error"
    assert result["reach"]["code"] == "reporting_api_disabled"
    assert not any("封面展现" in warning for warning in result["warnings"])

    status = youtube_insights.status()
    assert status["reach"]["state"] == "api_disabled"
    data = youtube_insights.overview(28)
    assert data["reach_available"] is False
    # 报表状态由 reach_state 交给页头分状态展示，notes 不再重复播报
    assert data["reach_state"] == "api_disabled"
    assert not any("Reporting API" in note for note in data["notes"])


def test_overview_merges_reach_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    _fake_store(monkeypatch)
    monkeypatch.setattr(youtube_insights, "_analytics_videos", _no_impressions_videos)
    youtube_insights.sync(days=28, limit=10)
    day = (date.today() - timedelta(days=2)).isoformat()
    with youtube_insights._conn() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO reach_daily(channel_id,video_id,day,impressions,ctr,updated_at) "
            "VALUES(?,?,?,?,?,?)",
            [
                ("UC_TEST", "v1", day, 2000, 4.0, "2026-11-25"),
                ("UC_TEST", "v2", day, 1000, 10.0, "2026-11-25"),
            ],
        )
    data = youtube_insights.overview(28)
    videos = {video["video_id"]: video for video in data["videos"]}
    assert videos["v1"]["impressions"] == 2000
    assert videos["v1"]["ctr"] == pytest.approx(4.0)
    assert videos["v2"]["impressions"] == 1000
    assert videos["v2"]["ctr"] == pytest.approx(10.0)
    assert videos["v3"]["impressions"] == 0
    assert data["totals"]["impressions"] == 3000
    assert data["totals"]["ctr"] == pytest.approx(6.0)
    assert data["reach_available"] is True
    assert data["reach_state"] == "ready"
    assert data["reach_until"] == day
    assert not any("不返回封面展现量" in note for note in data["notes"])
    point = data["series"][0]
    assert point["impressions"] == 3000
    assert point["ctr"] == pytest.approx(6.0)


def test_poll_reach_skips_without_authorization(monkeypatch):
    monkeypatch.setattr(credentials, "youtube_status", lambda: {"authorized": False})

    def _no_call(*args, **kwargs):
        raise AssertionError("未授权时不应触发报表同步")

    monkeypatch.setattr(youtube_insights, "sync_reach", _no_call)
    assert youtube_insights.poll_reach_once() == {"state": "skipped"}

    monkeypatch.setattr(
        credentials,
        "youtube_status",
        lambda: {"authorized": True, "scope": "youtube.upload", "channel_id": "UC_TEST"},
    )
    assert youtube_insights.poll_reach_once() == {"state": "skipped"}


def test_reach_scheduler_start_stop(monkeypatch):
    calls = []

    def _poll():
        calls.append(1)
        return {"state": "skipped"}

    monkeypatch.setattr(youtube_insights, "poll_reach_once", _poll)
    monkeypatch.setattr(youtube_insights, "REACH_POLL_SECONDS", 3600)

    async def _run():
        youtube_insights.start_reach_scheduler()
        youtube_insights.start_reach_scheduler()  # 重复启动不叠加任务
        task = youtube_insights._scheduler_task
        await asyncio.sleep(0.2)
        await youtube_insights.stop_reach_scheduler()
        assert task is not None
        assert task.cancelled()

    asyncio.run(_run())
    assert youtube_insights._scheduler_task is None
    assert calls == [1]
