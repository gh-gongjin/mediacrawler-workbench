# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载库分组：存储、校验与接口。"""

import json

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import link_download as link_router
from api.services import link_download


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "SOCIAL_GROUPS_PATH", tmp_path / "social_groups.json")
    # 补录逻辑会在构造时扫 DOWNLOAD_DIR，指到空目录免得把真机下载也读进来
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    # 平台默认分组在别的用例里只看被点名的分组，关掉免得干扰
    monkeypatch.setattr(link_download, "SEED_VIDEO_PLATFORM_GROUPS", False)
    current = link_download.LinkDownloadManager()
    monkeypatch.setattr(link_download, "link_download_manager", current)
    monkeypatch.setattr(link_router, "link_download_manager", current)
    for index in (1, 2):
        job_id = f"dl_{index}"
        current._jobs[job_id] = {
            "id": job_id,
            "filename": f"video-{index}.mp4",
            "status": "completed",
            "created_at": "2026-10-27T10:00:00",
            "finished_at": "2026-10-27T10:01:00",
            "_base": str(tmp_path / f"video-{index}"),
        }
    current._persist()
    return current


def test_group_crud_persists(manager, tmp_path):
    created = manager.create_group("  素材  ")
    assert created.name == "素材"

    groups = manager.list_groups().groups
    assert [group.name for group in groups] == ["素材"]

    saved = json.loads((tmp_path / "groups.json").read_text(encoding="utf-8"))
    assert saved[0]["id"] == created.id
    assert saved[0]["name"] == "素材"

    renamed = manager.rename_group(created.id, "教程")
    assert renamed.name == "教程"

    moved = manager.delete_group(created.id)
    assert moved == 0
    assert manager.list_groups().groups == []
    assert json.loads((tmp_path / "groups.json").read_text(encoding="utf-8")) == []


def test_group_names_are_validated(manager):
    with pytest.raises(link_download.LinkDownloadError) as empty:
        manager.create_group("   ")
    assert empty.value.message == "分组名称不能为空"

    with pytest.raises(link_download.LinkDownloadError) as too_long:
        manager.create_group("x" * (link_download.MAX_GROUP_NAME + 1))
    assert "最多" in too_long.value.message

    manager.create_group("素材")
    with pytest.raises(link_download.LinkDownloadError) as duplicate:
        manager.create_group(" 素材 ")
    assert duplicate.value.message == "同级已有同名分组"

    with pytest.raises(link_download.LinkDownloadError) as missing:
        manager.rename_group("g_missing", "新名字")
    assert missing.value.status_code == 404


def test_assign_and_clear_group(manager, tmp_path):
    group = manager.create_group("素材")

    job = manager.assign_job_group("dl_1", group.id)
    assert job.group_id == group.id

    saved = json.loads((tmp_path / "jobs.json").read_text(encoding="utf-8"))
    stored = {item["id"]: item for item in saved}
    assert stored["dl_1"]["group_id"] == group.id
    assert stored["dl_2"].get("group_id") is None

    cleared = manager.assign_job_group("dl_1", None)
    assert cleared.group_id is None

    with pytest.raises(link_download.LinkDownloadError) as unknown_group:
        manager.assign_job_group("dl_1", "g_missing")
    assert unknown_group.value.status_code == 404

    with pytest.raises(link_download.LinkDownloadError) as unknown_job:
        manager.assign_job_group("dl_missing", group.id)
    assert unknown_job.value.status_code == 404


def test_social_groups_assign_and_persist(manager, tmp_path):
    """自媒体分组：素材是只读的采集结果，归属单独存一份 `平台:作品ID` 映射。"""
    group = manager.create_group("临渊精选", entry="social")
    assert [item.id for item in manager.list_groups("social").groups] == [group.id]
    # 视频站入口不该看到自媒体分组
    assert manager.list_groups("video").groups == []

    assignments = manager.assign_social_group("douyin", "12345", group.id)
    assert assignments == {"douyin:12345": group.id}
    saved = json.loads((tmp_path / "social_groups.json").read_text(encoding="utf-8"))
    assert saved == {"douyin:12345": group.id}

    # 归到别的入口的分组不能收自媒体素材
    web_group = manager.create_group("网页素材", entry="web")
    with pytest.raises(link_download.LinkDownloadError) as wrong_entry:
        manager.assign_social_group("douyin", "12345", web_group.id)
    assert "另一个入口" in wrong_entry.value.message

    assert manager.assign_social_group("douyin", "12345", None) == {}


def test_social_group_delete_lifts_assignments(manager):
    parent = manager.create_group("合集", entry="social")
    child = manager.create_group("子集", parent.id, entry="social")
    manager.assign_social_group("douyin", "1", child.id)
    manager.assign_social_group("douyin", "2", parent.id)

    # 删子集：组里的素材上提到上一级，不能被一起带走
    manager.delete_group(child.id)
    assert manager.social_group_map() == {"douyin:1": parent.id, "douyin:2": parent.id}

    manager.delete_group(parent.id)
    assert manager.social_group_map() == {}


def test_social_group_endpoints(manager):
    client = TestClient(app)

    created = client.post("/api/download/groups", json={"name": "临渊精选", "entry": "social"})
    assert created.status_code == 200
    group_id = created.json()["id"]

    assigned = client.post(
        "/api/download/social-groups/assign",
        json={"platform": "douyin", "note_id": "12345", "group_id": group_id},
    )
    assert assigned.status_code == 200
    assert assigned.json()["assignments"] == {"douyin:12345": group_id}

    listed = client.get("/api/download/social-groups")
    assert listed.json()["assignments"] == {"douyin:12345": group_id}

    # 挂到视频站分组要被接口拦成 400
    video_group = client.post("/api/download/groups", json={"name": "视频素材", "entry": "video"})
    rejected = client.post(
        "/api/download/social-groups/assign",
        json={"platform": "douyin", "note_id": "12345", "group_id": video_group.json()["id"]},
    )
    assert rejected.status_code == 400


def test_delete_group_moves_jobs_to_ungrouped(manager):
    group = manager.create_group("素材")
    manager.assign_job_group("dl_1", group.id)
    manager.assign_job_group("dl_2", group.id)

    assert manager.delete_group(group.id) == 2
    assert manager.list_jobs().jobs[0].group_id is None

    reloaded = link_download.LinkDownloadManager()
    assert all(job.group_id is None for job in reloaded.list_jobs().jobs)


def test_sub_group_forms_a_tree(manager, tmp_path):
    parent = manager.create_group("素材")
    child = manager.create_group("精选", parent.id)
    assert child.parent_id == parent.id

    listed = {group.id: group for group in manager.list_groups().groups}
    assert listed[parent.id].parent_id is None
    assert listed[child.id].parent_id == parent.id

    saved = json.loads((tmp_path / "groups.json").read_text(encoding="utf-8"))
    assert {item["id"]: item.get("parent_id") for item in saved} == {
        parent.id: None,
        child.id: parent.id,
    }

    reloaded = link_download.LinkDownloadManager()
    assert [group.parent_id for group in reloaded.list_groups().groups] == [
        None,
        parent.id,
    ]


def test_names_only_have_to_be_unique_within_a_level(manager):
    first = manager.create_group("P站")
    second = manager.create_group("B站")
    assert manager.create_group("精选", first.id).parent_id == first.id
    assert manager.create_group("精选", second.id).parent_id == second.id

    with pytest.raises(link_download.LinkDownloadError) as sibling:
        manager.create_group(" 精选 ", first.id)
    assert sibling.value.message == "同级已有同名分组"

    # 跨层级重名不算冲突，同层级重名才拦
    assert manager.rename_group(manager.create_group("收藏", first.id).id, "素材").name == "素材"
    with pytest.raises(link_download.LinkDownloadError) as rename_clash:
        manager.rename_group(manager.create_group("备用", first.id).id, "精选")
    assert rename_clash.value.message == "同级已有同名分组"


def test_sub_group_depth_is_capped(manager):
    level1 = manager.create_group("一级")
    level2 = manager.create_group("二级", level1.id)
    level3 = manager.create_group("三级", level2.id)
    assert manager._group_level(level3.id) == link_download.MAX_GROUP_LEVEL

    with pytest.raises(link_download.LinkDownloadError) as too_deep:
        manager.create_group("四级", level3.id)
    assert "最多分" in too_deep.value.message

    with pytest.raises(link_download.LinkDownloadError) as missing_parent:
        manager.create_group("挂在不存在的父级下", "g_missing")
    assert missing_parent.value.status_code == 404


def test_delete_group_promotes_children_and_their_jobs(manager):
    root = manager.create_group("素材")
    middle = manager.create_group("精选", root.id)
    leaf = manager.create_group("收藏", middle.id)
    manager.assign_job_group("dl_1", root.id)
    manager.assign_job_group("dl_2", middle.id)

    assert manager.delete_group(middle.id) == 1
    groups = {group.id: group for group in manager.list_groups().groups}
    assert groups[leaf.id].parent_id == root.id
    assert groups[root.id].parent_id is None
    jobs = {job.id: job.group_id for job in manager.list_jobs().jobs}
    assert jobs["dl_1"] == root.id
    # 被删分组里的文件上提一层，不是直接掉回未分组
    assert jobs["dl_2"] == root.id

    assert manager.delete_group(root.id) == 2
    jobs = {job.id: job.group_id for job in manager.list_jobs().jobs}
    assert jobs == {"dl_1": None, "dl_2": None}
    assert [group.id for group in manager.list_groups().groups] == [leaf.id]


@pytest.mark.asyncio
async def test_deleting_last_file_removes_auto_series_group(manager, tmp_path):
    group_id = manager._work_group_id("某剧")
    manager.assign_job_group("dl_1", group_id)
    manager.assign_job_group("dl_2", group_id)

    await manager.delete("dl_1", delete_file=True)
    # 还剩一条记录，分组要留着
    assert group_id in {group.id for group in manager.list_groups().groups}

    await manager.delete("dl_2", delete_file=True)
    assert group_id not in {group.id for group in manager.list_groups().groups}
    saved = json.loads((tmp_path / "groups.json").read_text(encoding="utf-8"))
    assert group_id not in {item["id"] for item in saved}


@pytest.mark.asyncio
async def test_deleting_last_file_keeps_manual_group(manager):
    group = manager.create_group("珍藏")
    manager.assign_job_group("dl_1", group.id)

    await manager.delete("dl_1", delete_file=True)
    # 手建分组是用户自己建的方盒子，空着也不该被顺手删掉
    assert group.id in {item.id for item in manager.list_groups().groups}


@pytest.mark.asyncio
async def test_batch_delete_also_drops_empty_auto_series_groups(manager):
    group_id = manager._work_group_id("某剧")
    manager.assign_job_group("dl_1", group_id)
    manager.assign_job_group("dl_2", group_id)

    await manager.batch_delete(["dl_1", "dl_2"], delete_file=True)
    assert group_id not in {group.id for group in manager.list_groups().groups}


def test_startup_prunes_empty_series_groups(tmp_path, monkeypatch):
    jobs = [_job("dl_keep", "https://example.com/keep.mp4", "2026-11-01T10:00:00")]
    groups = [
        {
            "id": "g_keep",
            "name": "某剧（1-2集）",
            "series_name": "某剧",
            "entry": "web",
            "created_at": "2026-11-01T09:00:00",
        },
        {
            "id": "g_stale",
            "name": "删光的作品",
            "series_name": "删光的作品",
            "entry": "web",
            "created_at": "2026-11-01T09:00:00",
        },
        {
            "id": "g_manual",
            "name": "手建分组",
            "entry": "web",
            "created_at": "2026-11-01T09:00:00",
        },
    ]
    jobs[0]["group_id"] = "g_keep"
    manager = _seed_manager(tmp_path, monkeypatch, jobs, groups)

    ids = {group.id for group in manager.list_groups().groups}
    assert "g_keep" in ids
    assert "g_stale" not in ids
    assert "g_manual" in ids


def test_dangling_parent_falls_back_to_top_level(manager, tmp_path):
    root = manager.create_group("素材")
    child = manager.create_group("精选", root.id)
    saved = json.loads((tmp_path / "groups.json").read_text(encoding="utf-8"))
    for item in saved:
        if item["id"] == root.id:
            item["parent_id"] = "g_gone"
    (tmp_path / "groups.json").write_text(
        json.dumps(saved, ensure_ascii=False), encoding="utf-8"
    )

    reloaded = link_download.LinkDownloadManager()
    groups = {group.id: group for group in reloaded.list_groups().groups}
    assert groups[root.id].parent_id is None
    assert groups[child.id].parent_id == root.id


def test_group_endpoints(manager):
    client = TestClient(app)

    created = client.post("/api/download/groups", json={"name": "素材"})
    assert created.status_code == 200
    group = created.json()

    listed = client.get("/api/download/groups")
    assert [item["name"] for item in listed.json()["groups"]] == ["素材"]

    renamed = client.patch(
        f"/api/download/groups/{group['id']}", json={"name": "教程"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "教程"

    duplicate = client.post("/api/download/groups", json={"name": "教程"})
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"]["message"] == "同级已有同名分组"

    assigned = client.patch(
        "/api/download/jobs/dl_1/group", json={"group_id": group["id"]}
    )
    assert assigned.status_code == 200
    assert assigned.json()["group_id"] == group["id"]

    jobs = client.get("/api/download/jobs").json()["jobs"]
    assert {item["id"]: item["group_id"] for item in jobs}["dl_1"] == group["id"]

    child = client.post(
        "/api/download/groups", json={"name": "精选", "parent_id": group["id"]}
    )
    assert child.status_code == 200
    assert child.json()["parent_id"] == group["id"]

    orphan = client.post(
        "/api/download/groups", json={"name": "挂错父级", "parent_id": "g_missing"}
    )
    assert orphan.status_code == 404
    assert orphan.json()["detail"]["message"] == "上级分组不存在"

    deleted = client.delete(f"/api/download/groups/{group['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["moved"] == 1

    # 删掉上级后，下级分组顶上来、文件回到未分组
    listed = client.get("/api/download/groups").json()["groups"]
    assert [item["parent_id"] for item in listed] == [None]

    jobs = client.get("/api/download/jobs").json()["jobs"]
    assert all(item["group_id"] in (None, "") for item in jobs)

    missing = client.delete("/api/download/groups/g_missing")
    assert missing.status_code == 404


def _seed_manager(tmp_path, monkeypatch, jobs, groups, seed_platform_groups=True):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "SOCIAL_GROUPS_PATH", tmp_path / "social_groups.json")
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(
        link_download, "SEED_VIDEO_PLATFORM_GROUPS", seed_platform_groups
    )
    (tmp_path / "jobs.json").write_text(
        json.dumps(jobs, ensure_ascii=False), encoding="utf-8"
    )
    (tmp_path / "groups.json").write_text(
        json.dumps(groups, ensure_ascii=False), encoding="utf-8"
    )
    return link_download.LinkDownloadManager()


def _job(job_id, url, created_at):
    return {
        "id": job_id,
        "filename": f"{job_id}.mp4",
        "status": "completed",
        "url": url,
        "created_at": created_at,
        "finished_at": created_at,
    }


def test_video_jobs_auto_file_into_platform_groups(tmp_path, monkeypatch):
    jobs = [
        _job("dl_qq1", "https://v.qq.com/x/cover/a.html", "2026-10-29T10:00:00"),
        _job("dl_qq2", "https://v.qq.com/x/cover/b.html", "2026-10-29T10:01:00"),
        _job("dl_youku", "https://v.youku.com/v_show/id_XNT.html", "2026-10-29T10:02:00"),
        _job("dl_web", "https://example.com/clip.mp4", "2026-10-29T10:03:00"),
    ]
    groups = [
        {
            "id": "g_youku",
            "name": "优酷",
            "entry": "video",
            "created_at": "2026-10-28T07:26:29",
        }
    ]
    manager = _seed_manager(tmp_path, monkeypatch, jobs, groups)

    by_id = {group.id: group for group in manager.list_groups("video").groups}
    # 支持的平台一进来就有默认分组，不管有没有下载（红果短剧为后加平台）
    assert {group.name for group in by_id.values()} == {
        "优酷",
        "腾讯视频",
        "爱奇艺",
        "芒果TV",
        "咪咕视频",
        "搜狐视频",
        "红果短剧",
    }
    assert all(group.entry == "video" for group in by_id.values())
    stored = manager._jobs
    assert stored["dl_qq1"]["group_id"] == stored["dl_qq2"]["group_id"]
    assert by_id[stored["dl_qq1"]["group_id"]].name == "腾讯视频"
    # 同名平台组直接复用，不再建第二个「优酷」
    assert stored["dl_youku"]["group_id"] == "g_youku"
    assert stored["dl_web"].get("group_id") is None

    saved = json.loads((tmp_path / "jobs.json").read_text(encoding="utf-8"))
    assert {item["id"]: item.get("auto_group") for item in saved} == {
        "dl_qq1": "腾讯视频",
        "dl_qq2": "腾讯视频",
        "dl_youku": "优酷",
        "dl_web": None,
    }


def test_deleted_platform_group_comes_back_without_refiling(tmp_path, monkeypatch):
    jobs = [_job("dl_qq1", "https://v.qq.com/x/cover/a.html", "2026-10-29T10:00:00")]
    manager = _seed_manager(tmp_path, monkeypatch, jobs, [])
    group = next(
        group for group in manager.list_groups("video").groups if group.name == "腾讯视频"
    )
    assert manager.delete_group(group.id) == 1

    reloaded = link_download.LinkDownloadManager()
    names = {group.name for group in reloaded.list_groups("video").groups}
    # 默认分组重启后补回来，但被挪出去的文件不再自动拉回
    assert "腾讯视频" in names
    assert reloaded.list_jobs("video").jobs[0].group_id is None


@pytest.mark.asyncio
async def test_tencent_download_lands_in_platform_group(tmp_path, monkeypatch):
    manager = _seed_manager(tmp_path, monkeypatch, [], [])
    monkeypatch.setattr(manager, "_spawn", lambda _job_id: None)

    job = await manager.start_tencent_player(
        "https://v.qq.com/x/cover/mzc00200/abc.html", "仙逆 第01话"
    )

    groups = {group.id: group for group in manager.list_groups("video").groups}
    assert groups[job.group_id].name == "腾讯视频"
    assert groups[job.group_id].entry == "video"


def _hongguo_job(job_id, title, group_id, created_at="2026-11-26T13:52:00"):
    job = _job(job_id, f"https://www.fqnovelpic.com/hongguo/{job_id}", created_at)
    job.update(
        {
            "entry": "video",
            "title": title,
            "quality": "1080P",
            "group_id": group_id,
            "auto_group": "红果短剧",
        }
    )
    return job


def test_platform_group_is_not_renamed_as_episode_series(tmp_path, monkeypatch):
    """平台分组固定显示平台名；分集进它下面的作品子分组，子分组也只要剧名。"""
    jobs = [
        _hongguo_job("dl_hg1", "困兽之战 第1集", "g_hg"),
        _hongguo_job("dl_hg2", "困兽之战 第2集", "g_hg"),
        _hongguo_job("dl_hg3", "困兽之战 第3集", "g_hg"),
    ]
    groups = [
        {
            "id": "g_hg",
            "name": "红果短剧",
            "entry": "video",
            "created_at": "2026-11-26T13:52:00",
        }
    ]
    manager = _seed_manager(tmp_path, monkeypatch, jobs, groups)

    names = [group.name for group in manager.list_groups("video").groups]
    assert names.count("红果短剧") == 1
    assert "困兽之战" in names
    assert not any("集）" in name for name in names)
    assert manager._groups["g_hg"].get("series_name") is None
    child = next(
        group for group in manager._groups.values() if group.get("name") == "困兽之战"
    )
    assert child.get("parent_id") == "g_hg"
    assert child.get("series_name") == "困兽之战"
    assert {job["group_id"] for job in manager._jobs.values()} == {child["id"]}


def test_platform_group_fragments_merge_back(tmp_path, monkeypatch):
    """被历史版本拆散的『红果短剧（x集）』分组要并回一个，记录一起搬过去。"""
    jobs = [
        _hongguo_job("dl_hg1", "困兽之战 第1集", "g_a"),
        _hongguo_job("dl_hg2", "困兽之战 第2集", "g_b"),
        _hongguo_job("dl_hg3", "大人物之囧途 第1集", "g_c"),
    ]
    groups = [
        {
            "id": "g_a",
            "name": "红果短剧（1-3集）",
            "series_name": "红果短剧",
            "entry": "video",
            "created_at": "2026-11-26T13:52:00",
        },
        {
            "id": "g_b",
            "name": "红果短剧（第1集）",
            "series_name": "红果短剧",
            "entry": "video",
            "created_at": "2026-11-26T13:53:00",
        },
        {
            "id": "g_c",
            "name": "红果短剧",
            "entry": "video",
            "created_at": "2026-11-26T13:54:00",
        },
    ]
    manager = _seed_manager(tmp_path, monkeypatch, jobs, groups)

    hongguo = [group for group in manager.list_groups("video").groups if "红果" in group.name]
    assert len(hongguo) == 1
    assert hongguo[0].name == "红果短剧"
    assert manager._groups[hongguo[0].id].get("platform") == "红果短剧"
    assert manager._groups[hongguo[0].id].get("series_name") is None
    # 归并后的分集再按作品收进子分组
    children = {
        group["name"]: group["id"]
        for group in manager._groups.values()
        if group.get("parent_id") == hongguo[0].id
    }
    assert set(children) == {"困兽之战", "大人物之囧途"}
    assert manager._jobs["dl_hg1"]["group_id"] == children["困兽之战"]
    assert manager._jobs["dl_hg2"]["group_id"] == children["困兽之战"]
    assert manager._jobs["dl_hg3"]["group_id"] == children["大人物之囧途"]


@pytest.mark.asyncio
async def test_next_hongguo_download_reuses_platform_group(tmp_path, monkeypatch):
    """归并后新下的集数仍落在同一个『红果短剧』分组，不会再分裂。"""
    jobs = [_hongguo_job("dl_hg1", "困兽之战 第1集", "g_a")]
    groups = [
        {
            "id": "g_a",
            "name": "红果短剧（第1集）",
            "series_name": "红果短剧",
            "entry": "video",
            "created_at": "2026-11-26T13:52:00",
        }
    ]
    manager = _seed_manager(tmp_path, monkeypatch, jobs, groups)
    monkeypatch.setattr(manager, "_spawn", lambda _job_id: None)

    job = await manager.start_hongguo_player(
        "7000000000000000002", "困兽之战 第2集", work="困兽之战"
    )

    hongguo = [group for group in manager.list_groups("video").groups if "红果" in group.name]
    assert len(hongguo) == 1
    assert hongguo[0].id == "g_a"
    assert manager._groups["g_a"]["name"] == "红果短剧"
    # 第 1、2 集都落在『红果短剧 / 困兽之战』同一子分组里
    assert job.group_id == manager._jobs["dl_hg1"]["group_id"]
    assert manager._groups[job.group_id]["name"] == "困兽之战"
    assert manager._groups[job.group_id]["parent_id"] == "g_a"
    manager._sync_work_group_labels()
    assert manager._groups["g_a"]["name"] == "红果短剧"
    assert manager._groups[job.group_id]["name"] == "困兽之战"

@pytest.mark.asyncio
async def test_hongguo_player_creates_work_subgroup(tmp_path, monkeypatch):
    """平台分组下按作品再分一层：红果短剧 / 困兽之战，多部剧各归各的。"""
    manager = _seed_manager(tmp_path, monkeypatch, [], [])
    monkeypatch.setattr(manager, "_spawn", lambda _job_id: None)

    first = await manager.start_hongguo_player(
        "7000000000000000001", "困兽之战 第1集", work="困兽之战"
    )
    second = await manager.start_hongguo_player(
        "7000000000000000002", "大人物之囧途 第1集", work="大人物之囧途"
    )
    third = await manager.start_hongguo_player(
        "7000000000000000003", "困兽之战 第2集", work="困兽之战"
    )

    platform = next(
        group
        for group in manager._groups.values()
        if group.get("platform") == "红果短剧"
    )
    children = {
        group["name"]: group["id"]
        for group in manager._groups.values()
        if group.get("parent_id") == platform["id"]
    }
    assert set(children) == {"困兽之战", "大人物之囧途"}
    assert first.group_id == third.group_id == children["困兽之战"]
    assert second.group_id == children["大人物之囧途"]


def test_regroup_skips_jobs_user_moved_out(tmp_path, monkeypatch):
    """用户把记录挪到自建分组后，重启不再拉回平台分组下的作品子分组。"""
    jobs = [_hongguo_job("dl_hg1", "困兽之战 第1集", "g_my")]
    groups = [
        {
            "id": "g_hg",
            "name": "红果短剧",
            "entry": "video",
            "created_at": "2026-11-26T13:52:00",
        },
        {
            "id": "g_my",
            "name": "手选",
            "entry": "video",
            "created_at": "2026-11-26T13:53:00",
        },
    ]
    manager = _seed_manager(tmp_path, monkeypatch, jobs, groups)

    assert manager._jobs["dl_hg1"]["group_id"] == "g_my"
    assert not any(
        group.get("name") == "困兽之战" for group in manager._groups.values()
    )
