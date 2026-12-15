# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布任务队列的离线断言（docs/14 v2 §9 M3）。

不访问任何外部平台：``channels.run`` 一律替换成本地假实现，任务库落在
pytest 的 tmp_path。覆盖拆单、幂等含通道、读回、重试沿用原通道、取消、
重启收编、端点注册与 works 的 done 计数。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from api.services.publish import channels, manager, registry, works
from api.services.publish.base import PublishError
from api.services.publish.channels.base import UploadResult


def _channel(
    code: str,
    name: str,
    ready: bool = True,
    default: bool = False,
    visibilities: tuple[str, ...] = (),
) -> dict:
    return {
        "code": code,
        "name": name,
        "label": name,
        "ready": ready,
        "reason": "" if ready else "未授权",
        "implemented": True,
        "default": default,
        "visibilities": list(visibilities),
        "capabilities": {"resumable": code == "api_v3"},
    }


def _platforms(ready: bool = True) -> dict:
    return {
        "platforms": [
            {
                "code": "youtube",
                "name": "YouTube",
                "planned": False,
                "default_visibility": "private",
                "visibilities": [
                    {"code": "private", "label": "私密", "hint": ""},
                    {"code": "unlisted", "label": "不公开", "hint": ""},
                    {"code": "public", "label": "公开", "hint": ""},
                ],
                # 与 registry 一致：官方 API 在前（默认），Studio 排后
                "channels": [
                    _channel(
                        "api_v3",
                        "Data API v3",
                        ready,
                        True,
                        ("private", "unlisted", "public"),
                    ),
                    _channel(
                        "studio",
                        "Studio 浏览器自动化",
                        ready,
                        False,
                        ("private", "unlisted"),
                    ),
                ],
            },
            {
                "code": "bilibili",
                "name": "哔哩哔哩",
                "planned": False,
                "default_visibility": "draft",
                "visibilities": [
                    {"code": "draft", "label": "草稿", "hint": ""},
                    {"code": "public", "label": "公开", "hint": ""},
                ],
                "channels": [_channel("bili_studio", "创作中心投稿", ready, True)],
            },
        ],
        "notes": [],
        "implemented_channels": 3 if ready else 0,
        "notice": "" if ready else "未就绪",
    }


@pytest.fixture
def video_file(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"fake-video-content")
    return path


@pytest.fixture
def mgr(monkeypatch, tmp_path: Path, video_file: Path):
    monkeypatch.setattr(registry, "list_platforms", lambda: _platforms())
    monkeypatch.setattr(works, "work_file", lambda ref: video_file)
    instance = manager.PublishManager(
        store_path=tmp_path / "publish_tasks.json", autostart=False
    )
    return instance


def _payload(**extra) -> dict:
    base = {
        "work_id": "work-1",
        "platforms": ["youtube", "bilibili"],
        "channels": {},
        "title": "测试视频",
    }
    base.update(extra)
    return base


def _success(request):
    return UploadResult(
        platform=request.platform,
        channel=request.channel,
        platform_item_id="item-123",
        platform_url="https://example.invalid/watch?v=item-123",
        requested_visibility=request.requested_visibility,
        actual_visibility="private" if request.platform == "youtube" else "draft",
    )


def test_create_splits_by_platform_and_defaults_to_api_v3(mgr):
    result = mgr.create(_payload())

    assert len(result["task_ids"]) == 2
    youtube = next(t for t in result["tasks"] if t["platform"] == "youtube")
    bilibili = next(t for t in result["tasks"] if t["platform"] == "bilibili")
    assert youtube["channel"] == "api_v3"  # 官方 API 优先（结构化读回 + 断点续传）
    assert bilibili["channel"] == "bili_studio"
    assert youtube["requested_visibility"] == "private"
    assert bilibili["requested_visibility"] == "draft"
    assert all(t["status"] == "queued" for t in result["tasks"])
    # 本机绝对路径不能下发到前端
    assert all("file_path" not in t for t in result["tasks"])


def test_same_work_only_one_youtube_task(mgr):
    result = mgr.create(_payload(platforms=["youtube"]))
    assert len(result["task_ids"]) == 1
    assert result["tasks"][0]["channel"] == "api_v3"


def test_idempotency_key_includes_channel(mgr):
    first = mgr.create(_payload(platforms=["youtube"]))
    again = mgr.create(_payload(platforms=["youtube"]))
    assert first["task_ids"]
    assert again["task_ids"] == []
    assert len(again["duplicates"]) == 1

    switched = mgr.create(
        _payload(platforms=["youtube"], channels={"youtube": "studio"})
    )
    assert len(switched["task_ids"]) == 1
    assert switched["tasks"][0]["channel"] == "studio"


def test_channel_not_ready_rejects_whole_batch(monkeypatch, mgr):
    monkeypatch.setattr(registry, "list_platforms", lambda: _platforms(ready=False))
    with pytest.raises(PublishError) as error:
        mgr.create(_payload())
    assert "尚未就绪" in error.value.message + error.value.detail
    assert mgr.list_tasks()["counts"]["all"] == 0


def test_unknown_channel_and_duplicate_platform_are_rejected(mgr):
    with pytest.raises(PublishError):
        mgr.create(_payload(channels={"youtube": "not_exist"}))
    with pytest.raises(PublishError):
        mgr.create(_payload(platforms=["youtube", "youtube"]))


def test_run_sync_writes_readback_fields(monkeypatch, mgr):
    seen = []
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)

    def fake_run(request):
        seen.append(request)
        request.emit(0.5, "上传中")
        return _success(request)

    monkeypatch.setattr(channels, "run", fake_run)
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    mgr.run_sync(task_id)

    task = mgr.get(task_id)
    assert task["status"] == "succeeded"
    assert task["progress"] == 100.0
    assert task["platform_item_id"] == "item-123"
    assert task["actual_visibility"] == "private"
    assert task["verified"] is True
    assert task["finished_at"]
    assert seen[0].channel == "api_v3"
    assert mgr.published_work_ids() == {"work-1"}


def test_draft_task_view_points_to_platform_draft_box(monkeypatch, mgr):
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)

    def draft_without_url(request):
        return UploadResult(
            platform=request.platform,
            channel=request.channel,
            platform_item_id="cid-1",
            platform_url="",
            requested_visibility=request.requested_visibility,
            actual_visibility="draft",
        )

    monkeypatch.setattr(channels, "run", draft_without_url)
    task_id = mgr.create(_payload(platforms=["bilibili"]))["task_ids"][0]
    mgr.run_sync(task_id)

    task = mgr.get(task_id)
    assert task["actual_visibility"] == "draft"
    # 草稿不在平台视频列表里，也没有 BV 链接：视图补草稿箱入口，「查看」才不会消失
    assert task["platform_url"] == channels.draft_box_url("bilibili") != ""


def test_run_sync_failure_keeps_error_and_allows_retry(monkeypatch, mgr):
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)

    def boom(request):
        raise PublishError("上传失败", "平台拒绝了这次请求")

    monkeypatch.setattr(channels, "run", boom)
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    mgr.run_sync(task_id)
    assert mgr.get(task_id)["status"] == "failed"
    assert "上传失败" in mgr.get(task_id)["error"]

    monkeypatch.setattr(channels, "run", _success)
    retried = mgr.retry(task_id)
    assert retried["status"] == "queued"  # autostart=False，测试自己跑
    assert retried["retry_count"] == 1
    assert retried["channel"] == "api_v3"  # 沿用原通道，不 failover
    mgr.run_sync(task_id)
    assert mgr.get(task_id)["status"] == "succeeded"


def test_cancel_only_queued_and_cancelled_key_is_reusable(mgr):
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    assert mgr.cancel(task_id)["status"] == "canceled"
    with pytest.raises(PublishError):
        mgr.cancel(task_id)
    again = mgr.create(_payload(platforms=["youtube"]))
    assert len(again["task_ids"]) == 1  # 已取消不占幂等键


def test_delete_removes_terminal_record_and_persists(tmp_path, mgr):
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    mgr.cancel(task_id)

    assert mgr.delete(task_id) == {"ok": True, "id": task_id}
    with pytest.raises(PublishError) as error:
        mgr.get(task_id)
    assert error.value.status_code == 404
    assert mgr.list_tasks()["counts"]["all"] == 0

    # 删掉的不只是内存里的字典项，重启后也不能诈尸
    reopened = manager.PublishManager(
        store_path=tmp_path / "publish_tasks.json", autostart=False
    )
    assert reopened.list_tasks()["counts"]["all"] == 0


def test_delete_rejects_active_task(mgr):
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]

    with pytest.raises(PublishError) as error:
        mgr.delete(task_id)
    assert "进行中" in error.value.message
    assert mgr.get(task_id)["status"] == "queued"  # 拒绝时不留下半删状态


def test_delete_unknown_task_raises_404(mgr):
    with pytest.raises(PublishError) as error:
        mgr.delete("ghost-task")
    assert error.value.status_code == 404


def test_delete_succeeded_record_returns_work_to_pending(monkeypatch, mgr):
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)
    monkeypatch.setattr(channels, "run", _success)
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    mgr.run_sync(task_id)
    assert mgr.published_work_ids() == {"work-1"}
    assert mgr.published_work_counts() == {"work-1": 1}

    mgr.delete(task_id)
    # 记录删了，成品就回到「待发布」，行内「已发 N 次」也随之清零
    assert mgr.published_work_ids() == set()
    assert mgr.published_work_counts() == {}


def test_delete_endpoint_removes_record_and_returns_404(monkeypatch, mgr):
    from fastapi.testclient import TestClient

    from api.main import app

    monkeypatch.setattr(manager, "publish_manager", mgr)
    client = TestClient(app)
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    mgr.cancel(task_id)

    response = client.delete(f"/api/publish/tasks/{task_id}")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "id": task_id}

    again = client.delete(f"/api/publish/tasks/{task_id}")
    assert again.status_code == 404
    assert again.json()["detail"]["message"] == "发布任务不存在"


def test_restart_adopts_active_tasks_as_failed(tmp_path, monkeypatch, video_file):
    store = tmp_path / "publish_tasks.json"
    payload = {
        "version": 1,
        "tasks": [
            {
                "id": "orphan-1",
                "work_id": "work-1",
                "platform": "youtube",
                "channel": "studio",
                "status": "uploading",
                "progress": 62.0,
                "upload_session_uri": "https://upload.invalid/session",
            },
            {
                "id": "done-1",
                "work_id": "work-2",
                "platform": "bilibili",
                "channel": "bili_studio",
                "status": "succeeded",
                "platform_item_id": "aid-1",
            },
        ],
    }
    store.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(registry, "list_platforms", lambda: _platforms())
    monkeypatch.setattr(works, "work_file", lambda ref: video_file)

    reopened = manager.PublishManager(store_path=store, autostart=False)
    orphan = reopened.get("orphan-1")
    assert orphan["status"] == "failed"
    assert "重启" in orphan["error"]
    assert orphan["upload_session_uri"]  # 断点会话保留给重试
    assert reopened.get("done-1")["status"] == "succeeded"


def test_list_tasks_status_filters_and_counts(monkeypatch, mgr):
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)
    monkeypatch.setattr(channels, "run", _success)
    ok = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    mgr.run_sync(ok)
    pending = mgr.create(_payload(platforms=["bilibili"]))["task_ids"][0]

    listed = mgr.list_tasks()
    assert listed["counts"]["all"] == 2
    assert listed["counts"]["done"] == 1
    assert listed["counts"]["running"] == 1
    assert len(mgr.list_tasks("done")["items"]) == 1
    assert [item["id"] for item in mgr.list_tasks("running")["items"]] == [pending]


def test_works_done_filter_uses_real_tasks(monkeypatch, mgr):
    monkeypatch.setattr(manager, "publish_manager", mgr)
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)
    monkeypatch.setattr(channels, "run", _success)
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    mgr.run_sync(task_id)

    monkeypatch.setattr(
        works,
        "_published_work_ids",
        lambda: mgr.published_work_ids(),
    )
    assert works._published_work_ids() == {"work-1"}


def test_list_works_skips_hidden_materials(monkeypatch, tmp_path):
    from api.routers import library as library_router

    visible = tmp_path / "可见.mp4"
    hidden = tmp_path / "已隐藏.mp4"
    for path in (visible, hidden):
        path.write_bytes(b"v")
    rows = [
        {"id": "dy_1", "type": "video", "title": "可见", "local_path": str(visible)},
        {"id": "dy_2", "type": "video", "title": "已隐藏", "local_path": str(hidden)},
    ]
    monkeypatch.setattr(library_router, "collect_materials", lambda: rows)
    monkeypatch.setattr(library_router, "sorted_materials", lambda items, key: items)
    # 素材库里隐藏的作品不能继续出现在发布列表（计数也不含它）
    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: {"dy_2"})
    monkeypatch.setattr(works, "_published_work_ids", lambda: set())
    monkeypatch.setattr(works, "_published_work_counts", lambda: {})
    monkeypatch.setattr(works, "_probe", lambda path: None)
    # 本机会有真实的烧录成片 / 高光成品，固定为空才能断言「只剩 1 条可见素材」
    monkeypatch.setattr(works, "_burn_work_pairs", lambda *args, **kwargs: [])
    monkeypatch.setattr(works, "_highlight_work_pairs", lambda: [])

    result = works.list_works(limit=0)
    assert [item["id"] for item in result["items"]] == ["dy_1"]
    assert result["total"] == 1
    assert result["counts"]["all"] == 1


def test_task_endpoints_are_registered():
    from api.routers.publish import router

    routes = {(route.path, method) for route in router.routes for method in route.methods}
    assert ("/publish/tasks", "POST") in routes
    assert ("/publish/tasks", "GET") in routes
    assert ("/publish/tasks/{task_id}", "GET") in routes
    assert ("/publish/tasks/{task_id}/retry", "POST") in routes
    assert ("/publish/tasks/{task_id}/cancel", "POST") in routes
    assert ("/publish/tasks/{task_id}", "DELETE") in routes


def test_total_gate_is_open_by_default():
    """默认启动就能发布：不需要任何启动参数。

    这条守卫盯的是「用户体验」而不是内部实现 —— 发布能力曾经要求启动时额外加
    ``--publish``，用户装好、配好授权、重启服务后按钮仍是灰的，还看不出原因。
    """
    import os

    raw = os.getenv("MW_PUBLISH_ENABLED", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        pytest.skip("本次运行显式关闭了发布总闸")
    assert channels.PUBLISH_ENABLED is True
    assert channels.M3_GATE_REASON == ""


# --- 可见性选择（2026-11：公开可选，但只对支持的通道放开）------------------


def test_visibility_choice_is_honoured_per_platform(mgr):
    result = mgr.create(
        _payload(platforms=["youtube"], visibilities={"youtube": "public"})
    )

    assert result["tasks"][0]["requested_visibility"] == "public"


def test_visibility_defaults_to_platform_value_when_not_given(mgr):
    result = mgr.create(_payload(platforms=["youtube", "bilibili"]))

    youtube = next(t for t in result["tasks"] if t["platform"] == "youtube")
    bilibili = next(t for t in result["tasks"] if t["platform"] == "bilibili")
    assert youtube["requested_visibility"] == "private"
    assert bilibili["requested_visibility"] == "draft"


def test_public_on_studio_is_rejected_before_creating_task(mgr):
    with pytest.raises(PublishError) as error:
        mgr.create(
            _payload(
                platforms=["youtube"],
                channels={"youtube": "studio"},
                visibilities={"youtube": "public"},
            )
        )
    assert "不支持该可见性" in error.value.message
    assert "Data API v3" in error.value.detail
    assert mgr.list_tasks()["counts"]["all"] == 0


def test_unknown_visibility_code_is_rejected(mgr):
    with pytest.raises(PublishError) as error:
        mgr.create(
            _payload(platforms=["youtube"], visibilities={"youtube": "secret"})
        )
    assert "可见性不支持" in error.value.message


def test_publish_notifications_carry_title_for_body(monkeypatch, mgr):
    """通知正文模板是「{{title}} · 可见性」，参数里必须带 title，否则弹窗显示原样占位符。"""
    emitted = []
    monkeypatch.setattr(manager.notifications, "emit", lambda *a, **k: emitted.append(k))
    snapshot = {
        "id": "task-1",
        "platform": "youtube",
        "platform_name": "YouTube",
        "title": "战南荒【第九集】",
    }
    result = UploadResult(
        platform_item_id="vid-1",
        platform_url="https://youtu.be/vid-1",
        actual_visibility="private",
    )

    mgr._notify_succeeded(snapshot, result)
    mgr._notify_failed(snapshot, "网络中断")

    assert emitted[0]["body_params"]["title"] == "战南荒【第九集】"
    assert emitted[0]["body_params"]["visibility"] == "private"
    assert emitted[1]["body_params"]["title"] == "战南荒【第九集】"


def test_failure_keeps_warnings_collected_before_the_error(monkeypatch, mgr):
    """失败记录必须留下过程警示：否则「哪一步超时」在记录里完全看不到。"""
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)

    def boom(request):
        request.warnings.append("保存后上传对话框一直没有关闭")
        raise PublishError("读回失败", "只在列表看到没有 ID 的草稿")

    monkeypatch.setattr(channels, "run", boom)
    task_id = mgr.create(_payload(platforms=["youtube"]))["task_ids"][0]
    mgr.run_sync(task_id)

    task = mgr.get(task_id)
    assert task["status"] == "failed"
    assert task["warnings"] == ["保存后上传对话框一直没有关闭"]


def test_scheduled_publish_delays_execution_and_cancels_cleanly(monkeypatch, mgr):
    from datetime import datetime, timedelta

    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)
    monkeypatch.setattr(channels, "run", _success)
    mgr._autostart = True
    future = (datetime.now().astimezone() + timedelta(hours=1)).isoformat()
    payload = _payload(platforms=["youtube"])
    payload["scheduled_at"] = future

    res = mgr.create(payload)
    task_id = res["task_ids"][0]
    task = mgr.get(task_id)
    assert task["status"] == "queued"
    assert task["scheduled_at"] != ""
    assert "定时" in task["stage"]
    assert task_id in mgr._timers

    canceled = mgr.cancel(task_id)
    assert canceled["status"] == "canceled"
    assert task_id not in mgr._timers


def test_scheduled_publish_rejects_past_or_invalid_time(mgr):
    from datetime import datetime, timedelta

    past = (datetime.now().astimezone() - timedelta(minutes=5)).isoformat()
    payload = _payload(platforms=["youtube"])
    payload["scheduled_at"] = past
    with pytest.raises(PublishError) as exc:
        mgr.create(payload)
    assert "过期" in exc.value.message

    payload["scheduled_at"] = "not-a-date"
    with pytest.raises(PublishError) as exc2:
        mgr.create(payload)
    assert "格式无效" in exc2.value.message


def test_scheduled_publish_rearms_on_restart(tmp_path):
    from datetime import datetime, timedelta

    store = tmp_path / "publish_tasks.json"
    future_ts = (datetime.now().astimezone() + timedelta(hours=2)).timestamp()
    store.write_text(
        json.dumps(
            {
                "version": 1,
                "tasks": [
                    {
                        "id": "sched-1",
                        "work_id": "work-1",
                        "platform": "youtube",
                        "channel": "studio",
                        "status": "queued",
                        "stage": "定时 2026-12-07 19:00:00",
                        "scheduled_at": "2026-12-07 19:00:00",
                        "scheduled_ts": future_ts,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    reopened = manager.PublishManager(store_path=store, autostart=True)
    assert reopened.get("sched-1")["status"] == "queued"
    assert "sched-1" in reopened._timers
    reopened.cancel("sched-1")


