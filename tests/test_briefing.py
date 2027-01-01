# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""AI 简报（情报雷达）核心单元测试与 API 测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import paths  # noqa: E402
from api.routers.briefing import router as briefing_router  # noqa: E402
from api.services import knowledge_store, model_settings  # noqa: E402
from api.services.briefing import delivery, pipeline, sources, store  # noqa: E402


@pytest.fixture()
def isolated_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    runtime = tmp_path / ".runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)
    store._DB_INITIALIZED_PATH = None
    return runtime


def test_default_domestic_first_seeding(isolated_runtime: Path) -> None:
    srcs = store.list_sources()
    assert len(srcs) >= 10
    domestic = [s for s in srcs if s["region"] == "domestic"]
    overseas = [s for s in srcs if s["region"] == "overseas"]
    assert len(domestic) > len(overseas)
    assert srcs[0]["region"] == "domestic"
    profiles = store.list_profiles()
    assert any(p["id"] == "domestic_hot" and p["is_default"] for p in profiles)


def test_rss_atom_and_opml_parsing() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>测试源</title>
      <item>
        <title>AI Agent 最新进展</title>
        <link>https://example.com/post-1</link>
        <description><![CDATA[<p>这是一段<b>摘要</b>内容。</p>]]></description>
        <pubDate>Mon, 01 Dec 2026 08:00:00 GMT</pubDate>
      </item>
    </channel></rss>"""
    src = {"id": "rss_1", "name": "36氪", "region": "domestic"}
    items = sources.parse_rss_xml(rss_xml, src, limit=10)
    assert len(items) == 1
    assert items[0]["title"] == "AI Agent 最新进展"
    assert items[0]["summary"] == "这是一段 摘要 内容。"

    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>Atom 新闻</title>
        <link href="https://example.com/atom-1"/>
        <summary>Atom 正文摘要</summary>
      </entry>
    </feed>"""
    atom_items = sources.parse_rss_xml(atom_xml, src, limit=10)
    assert len(atom_items) == 1
    assert atom_items[0]["url"] == "https://example.com/atom-1"

    opml_xml = """<opml version="2.0"><body>
      <outline text="少数派" xmlUrl="https://sspai.com/feed" />
      <outline text="重复项" xmlUrl="https://sspai.com/feed" />
      <outline text="HN" xmlUrl="https://news.ycombinator.com/rss" />
    </body></opml>"""
    parsed = sources.parse_opml(opml_xml)
    assert len(parsed) == 2
    assert parsed[0]["region"] == "domestic"
    assert parsed[1]["region"] == "overseas"


def test_webhook_payloads_and_signing() -> None:
    feishu = delivery.build_feishu_payload("今日简报", "**测试内容**", secret="sec123")
    assert feishu["msg_type"] == "interactive"
    assert "sign" in feishu and "timestamp" in feishu

    dt_url, dt_payload = delivery.build_dingtalk_request(
        "https://oapi.dingtalk.com/robot/send?access_token=abc",
        "今日简报",
        "正文",
        secret="dt_sec",
    )
    assert "timestamp=" in dt_url and "sign=" in dt_url
    assert dt_payload["msgtype"] == "markdown"

    long_body = "测" * 2000
    wecom = delivery.build_wecom_payload("超长简报", long_body)
    assert wecom["msgtype"] == "markdown"
    assert len(wecom["markdown"]["content"].encode("utf-8")) <= 4096


@pytest.mark.asyncio
async def test_pipeline_end_to_end_cluster_and_rescue(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 只绑定 2 个测试信源
    store.update_profile(
        "domestic_hot",
        {
            "source_ids": ["shiliu_hot_wb", "shiliu_hot_zhihu"],
            "min_score": 6.5,
            "max_items": 5,
            "channel_ids": [],
        },
    )

    async def fake_fetch_source(src: dict):
        if src["id"] == "shiliu_hot_wb":
            return (
                [
                    {
                        "source_id": src["id"],
                        "source_name": "微博热搜榜",
                        "source_type": "shiliu_hot",
                        "region": "domestic",
                        "title": "大模型推理成本再次下降 50%",
                        "url": "https://example.com/wb-1",
                        "summary": "榜单第 1 位",
                        "author": "",
                        "published_at": "",
                        "metrics": {},
                    },
                    {
                        "source_id": src["id"],
                        "source_name": "微博热搜榜",
                        "source_type": "shiliu_hot",
                        "region": "domestic",
                        "title": "某明星机场穿搭",
                        "url": "https://example.com/wb-2",
                        "summary": "榜单第 12 位",
                        "author": "",
                        "published_at": "",
                        "metrics": {},
                    },
                    {
                        "source_id": src["id"],
                        "source_name": "微博热搜榜",
                        "source_type": "shiliu_hot",
                        "region": "domestic",
                        "title": "点击参与抽奖送手机",
                        "url": "https://example.com/wb-3",
                        "summary": "屏蔽词测试",
                        "author": "",
                        "published_at": "",
                        "metrics": {},
                    },
                ],
                "",
            )
        return (
            [
                {
                    "source_id": src["id"],
                    "source_name": "知乎热榜",
                    "source_type": "shiliu_hot",
                    "region": "domestic",
                    "title": "如何看待大模型推理成本下降 50%",
                    "url": "https://example.com/zhihu-1",
                    "summary": "知乎热度 1200 万",
                    "author": "",
                    "published_at": "",
                    "metrics": {},
                }
            ],
            "",
        )

    async def fake_chat(config, messages, **kwargs):
        sys_msg = messages[0]["content"]
        user_data = json.loads(messages[1]["content"])
        if "评分引擎" in sys_msg:
            results = []
            for it in user_data["items"]:
                if "推理成本" in it["title"]:
                    results.append(
                        {
                            "id": it["id"],
                            "score": 9.1 if it["source"] == "微博热搜榜" else 8.4,
                            "reason": "高价值行业变化",
                            "cluster_key": "llm-cost-drop",
                        }
                    )
                else:
                    results.append(
                        {
                            "id": it["id"],
                            "score": 3.0,
                            "reason": "纯娱乐八卦",
                            "cluster_key": "ent",
                        }
                    )
            return json.dumps({"results": results}, ensure_ascii=False)
        if "总编" in sys_msg:
            return json.dumps(
                {
                    "title": "测试每日简报",
                    "overview": "今日重点关注大模型推理成本大幅下降。",
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "items": [
                    {
                        "audit_id": it["audit_id"],
                        "headline": it["title"],
                        "summary": "多平台热议推理成本下降 50%，多家头部厂商同步调价并开放更高并发额度。",
                        "key_points": [
                            "多家模型厂商宣布推理单价下调一半",
                            "开源量化与投机解码方案加快落地",
                        ],
                        "why_it_matters": "显著降低 AI 应用落地门槛，加速中小团队商业化。",
                        "angle": "分析对中小团队产品化的机会与定价策略变化。",
                        "tags": ["AI", "降本"],
                    }
                    for it in user_data["items"]
                ],
            },
            ensure_ascii=False,
        )

    async def fake_search_web(query: str, max_results: int = 3):
        return [
            {
                "title": "大模型推理价格战升级报道",
                "url": "https://news.example.com/llm-cost",
                "snippet": "多家云厂商宣布新一轮推理成本优化方案。",
            }
        ]

    async def fake_enrich_article(url: str, max_chars: int = 1200):
        return "行业分析指出，算力调度与量化技术推动单位 Token 成本显著下降。"

    monkeypatch.setattr(sources, "fetch_source", fake_fetch_source)
    monkeypatch.setattr(sources, "search_web_context", fake_search_web)
    monkeypatch.setattr(sources, "enrich_article", fake_enrich_article)
    monkeypatch.setattr(
        model_settings,
        "resolve_settings",
        lambda override=None: {"provider": "deepseek", "api_key": "test-key", "base_url": "http://x", "model": "m"},
    )
    monkeypatch.setattr(model_settings, "chat", fake_chat)

    run = await pipeline.pipeline_manager.execute_sync("domestic_hot", enable_enrich=True)
    assert run["status"] == "completed"
    assert run["stats"]["raw_count"] == 4
    assert run["stats"]["merged_count"] == 1
    assert run["stats"]["kept_count"] == 1
    assert run["stats"]["enriched_count"] == 1

    briefing = store.get_briefing(run["stats"]["briefing_id"])
    assert briefing is not None
    assert len(briefing["items"]) == 1
    assert set(briefing["items"][0]["merged_sources"]) == {"微博热搜榜", "知乎热榜"}
    assert len(briefing["items"][0]["key_points"]) == 2
    assert briefing["items"][0]["references"][0]["url"] == "https://news.example.com/llm-cost"
    assert "测试每日简报" in briefing["markdown"]
    assert "核心要点" in briefing["markdown"]

    # 测试一键捞回被低分淘汰的条目
    dropped = next(a for a in run["audit_items"] if a["decision"] == "dropped_low_score")
    updated = pipeline.rescue_audit_item(run["id"], dropped["id"])
    assert len(updated["items"]) == 2
    assert any(it["audit_id"] == dropped["id"] for it in updated["items"])


def test_router_crud_and_to_pool(isolated_runtime: Path) -> None:
    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)

    # 1. 信源列表与 OPML 导入
    resp = client.get("/api/briefing/sources", params={"region": "domestic"})
    assert resp.status_code == 200
    assert len(resp.json()["items"]) >= 7

    # 2. 渠道 CRUD（不泄漏 secret）
    ch_resp = client.post(
        "/api/briefing/channels",
        json={
            "name": "测试飞书群",
            "type": "feishu",
            "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/test",
            "secret": "top-secret",
        },
    )
    assert ch_resp.status_code == 200
    ch = ch_resp.json()["item"]
    assert ch["has_secret"] is True
    assert "secret" not in ch

    # 3. 简报一键入知识库选题池
    saved = store.save_briefing(
        {
            "run_id": "run_test",
            "profile_id": "domestic_hot",
            "profile_name": "全网热点与自媒体选题",
            "title": "测试简报",
            "overview": "速览",
            "items": [{"audit_id": "a1", "title": "选题 A", "headline": "选题 A"}],
            "markdown": "# 测试简报",
        }
    )
    pool_resp = client.post(
        f"/api/briefing/briefings/{saved['id']}/to-pool",
        json={
            "title": "选题 A",
            "summary": "摘要内容",
            "url": "https://example.com/a",
            "source_name": "知乎热榜",
            "angle": "从实战角度拆解",
            "tags": ["AI"],
            "fingerprint": "fp_test_1",
        },
    )
    assert pool_resp.status_code == 200
    assert pool_resp.json()["ok"] is True
    pool = knowledge_store.list_pool()
    assert any(p["title"] == "选题 A" for p in pool)


@pytest.mark.asyncio
async def test_multi_model_pool_and_per_stage_briefing_models(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        model_settings,
        "_store_path",
        lambda: isolated_runtime / "model_settings.json",
    )
    # 1. 保存默认快模型
    s1 = model_settings.save_settings(
        {
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-fast",
        }
    )
    assert len(s1["saved_models"]) == 1
    fast_id = s1["saved_models"][0]["id"]

    # 2. 加入强模型到多模型池（不覆盖全局默认）
    s2 = model_settings.upsert_saved_model(
        {
            "provider": "anthropic",
            "base_url": "https://api.anthropic.com/v1",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-strong",
            "activate": False,
        }
    )
    assert s2["model"] == "deepseek-chat"
    assert len(s2["saved_models"]) == 2
    strong_id = next(m["id"] for m in s2["saved_models"] if m["model"] == "claude-sonnet-4-6")

    # 3. 验证按 ID 解析
    assert model_settings.resolve_model_by_id(fast_id)["model"] == "deepseek-chat"
    assert model_settings.resolve_model_by_id(strong_id)["model"] == "claude-sonnet-4-6"

    # 4. 验证简报流水线分阶段调用不同模型
    store.update_profile(
        "domestic_hot",
        {
            "source_ids": ["shiliu_hot_wb"],
            "score_model_id": fast_id,
            "compose_model_id": strong_id,
        },
    )
    used_models: list[str] = []

    async def fake_fetch(src: dict):
        return (
            [
                {
                    "source_id": src["id"],
                    "source_name": "微博热搜榜",
                    "source_type": "shiliu_hot",
                    "region": "domestic",
                    "title": "开源大模型新进展",
                    "url": "https://example.com/1",
                    "summary": "榜单第 1 位",
                    "author": "",
                    "published_at": "",
                    "metrics": {},
                }
            ],
            "",
        )

    async def fake_chat(config, messages, **kwargs):
        used_models.append(config["model"])
        sys_msg = messages[0]["content"]
        user_data = json.loads(messages[1]["content"])
        if "评分引擎" in sys_msg:
            return json.dumps(
                {"results": [{"id": user_data["items"][0]["id"], "score": 8.5, "reason": "重要", "cluster_key": "llm"}]},
                ensure_ascii=False,
            )
        if "总编" in sys_msg:
            return json.dumps({"title": "双模型简报", "overview": "速览"}, ensure_ascii=False)
        return json.dumps(
            {
                "items": [
                    {
                        "audit_id": user_data["items"][0]["audit_id"],
                        "headline": "开源大模型新进展",
                        "summary": "详情内容",
                        "key_points": ["要点1"],
                        "why_it_matters": "影响",
                        "angle": "切入点",
                        "tags": ["AI"],
                    }
                ]
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(sources, "fetch_source", fake_fetch)
    monkeypatch.setattr(model_settings, "chat", fake_chat)

    run = await pipeline.pipeline_manager.execute_sync("domestic_hot", enable_enrich=False)
    assert run["status"] == "completed"
    assert run["stats"]["score_model"] == "deepseek-chat"
    assert run["stats"]["compose_model"] == "claude-sonnet-4-6"
    assert used_models[0] == "deepseek-chat"
    assert used_models[1] == "claude-sonnet-4-6"


def test_telegram_and_reddit_parsing() -> None:
    tg_html = """
    <div class="tgme_widget_message_wrap">
      <div class="tgme_widget_message_text">Hello Telegram AI News!</div>
      <a class="tgme_widget_message_date" href="https://t.me/durov/123"><time datetime="2026-12-26T08:00:00+00:00"></time></a>
      <span class="tgme_widget_message_views">12.5K</span>
    </div>
    """
    tg_items = sources.parse_telegram_html(
        tg_html, {"id": "tg_1", "name": "TG", "region": "overseas", "config": {"channel": "durov"}}, limit=10
    )
    assert len(tg_items) == 1
    assert tg_items[0]["url"] == "https://t.me/durov/123"
    assert tg_items[0]["metrics"]["views"] == "12.5K"

    reddit_json = {
        "data": {
            "children": [
                {
                    "data": {
                        "title": "New local quantization breakthrough",
                        "permalink": "/r/LocalLLaMA/comments/abc/test/",
                        "url": "/r/LocalLLaMA/comments/abc/test/",
                        "selftext": "Big speedup on consumer GPUs.",
                        "score": 420,
                        "num_comments": 55,
                        "author": "alice",
                        "subreddit": "LocalLLaMA",
                        "created_utc": 1766700000,
                    }
                }
            ]
        }
    }
    rd_items = sources.parse_reddit_json(
        reddit_json, {"id": "rd_1", "name": "Reddit", "region": "overseas"}, limit=10
    )
    assert len(rd_items) == 1
    assert rd_items[0]["url"] == "https://www.reddit.com/r/LocalLLaMA/comments/abc/test/"
    assert "420" in rd_items[0]["summary"]


@pytest.mark.asyncio
async def test_phase2_radar_audio_bilingual_and_feedback(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    from api.services import keyword_radar
    from api.services.briefing import audio_briefing

    # 1. 拾流关键词雷达桥接
    db_file = isolated_runtime / "content_index.sqlite3"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        "CREATE TABLE notes (platform TEXT, note_id TEXT, author_lc TEXT, title TEXT, url TEXT, likes INTEGER, comments INTEGER, published_at INTEGER, sort_ts INTEGER)"
    )
    conn.execute(
        "INSERT INTO notes VALUES ('dy', 'n1', 'bot', 'AI 视频工具实测', 'https://example.com/dy1', 99, 10, 1766700000, 1766700000)"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(
        keyword_radar,
        "list_rules",
        lambda: [{"id": "r1", "keyword": "AI", "platforms": ["dy"], "enabled": True}],
    )
    radar_items, err = await sources.fetch_shiliu_radar(
        {"id": "shiliu_radar_feed", "name": "拾流关键词雷达命中", "region": "domestic", "config": {"limit": 10}}
    )
    assert err == ""
    assert len(radar_items) == 1
    assert radar_items[0]["title"] == "AI 视频工具实测"

    # 2. 保存一期简报
    saved = store.save_briefing(
        {
            "run_id": "run_p2",
            "profile_id": "domestic_hot",
            "profile_name": "全网热点与自媒体选题",
            "title": "AI 简报第 2 期",
            "overview": "今天 AI 视频领域出现重要更新。",
            "items": [
                {
                    "audit_id": "a1",
                    "fingerprint": "fp_p2",
                    "title": "AI 视频新突破",
                    "headline": "AI 视频新突破",
                    "summary": "生成速度提升一倍。",
                    "why_it_matters": "降低创作成本。",
                    "angle": "实测对比。",
                }
            ],
            "markdown": "# AI 简报第 2 期",
        }
    )

    # 3. 语音晨报（单人播音 + 双人播客）
    async def fake_synth(text: str, voice: str, rate: str) -> bytes:
        return b"ID3FAKE" + voice.encode("utf-8")

    async def fake_chat(config, messages, **kwargs):
        sys_msg = messages[0]["content"]
        if "播客编导" in sys_msg:
            return json.dumps(
                {
                    "turns": [
                        {"speaker": "host_a", "text": "大家好我是晓晓"},
                        {"speaker": "host_b", "text": "大家好我是云希，今天聊 AI 视频新突破"},
                    ]
                },
                ensure_ascii=False,
            )
        if "bilingual" in sys_msg:
            return json.dumps(
                {
                    "title_en": "AI Briefing Issue 2",
                    "overview_en": "Major update in AI video today.",
                    "items": [
                        {
                            "audit_id": "a1",
                            "headline_en": "Breakthrough in AI Video",
                            "summary_en": "Generation speed doubled.",
                            "why_it_matters_en": "Lowers production cost.",
                            "angle_en": "Hands-on comparison.",
                        }
                    ],
                },
                ensure_ascii=False,
            )
        return "早上好，欢迎收听今天的 AI 简报。"

    monkeypatch.setattr(audio_briefing, "_synthesize_chunk", fake_synth)
    monkeypatch.setattr(
        model_settings,
        "resolve_settings",
        lambda override=None: {"provider": "deepseek", "api_key": "k", "base_url": "http://x", "model": "m"},
    )
    monkeypatch.setattr(model_settings, "chat", fake_chat)

    meta = await audio_briefing.generate_audio_briefing(saved["id"], style="podcast")
    assert meta["style"] == "podcast"
    assert len(meta["turns"]) == 2
    assert store.audio_file_path(saved["id"]).is_file()

    # 4. 一键双语翻译
    bi = await pipeline.translate_briefing_bilingual(saved["id"])
    assert bi["language"] == "bilingual"
    assert bi["overview_en"] == "Major update in AI video today."
    assert bi["items"][0]["headline_en"] == "Breakthrough in AI Video"

    # 5. API：音频流 + 偏好记忆 CRUD
    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)

    aud_resp = client.get(f"/api/briefing/briefings/{saved['id']}/audio")
    assert aud_resp.status_code == 200
    assert aud_resp.headers["content-type"].startswith("audio/mpeg")

    fb = store.add_feedback(briefing_id=saved["id"], item_fingerprint="fp1", title="AI 视频新突破", action="like")
    fb_list = client.get("/api/briefing/feedback").json()["items"]
    assert any(x["id"] == fb["id"] for x in fb_list)
    assert client.delete(f"/api/briefing/feedback/{fb['id']}").status_code == 200


@pytest.mark.asyncio
async def test_phase3_poster_social_copy_and_profile_io(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from api.services.briefing import poster

    saved = store.save_briefing(
        {
            "run_id": "run_p3",
            "profile_id": "domestic_hot",
            "profile_name": "全网热点与自媒体选题",
            "title": "拾流Pro 每日 AI 简报 · 2026-12-26",
            "overview": "今天重点关注 AI 视频生成与多模型协同工作流。",
            "items": [
                {
                    "audit_id": "a1",
                    "fingerprint": "fp_p3",
                    "source_name": "微博热搜榜",
                    "merged_sources": ["微博热搜榜", "知乎热榜"],
                    "score": 9.2,
                    "title": "AI 短片制作进入 3 小时时代",
                    "headline": "AI 短片制作进入 3 小时时代",
                    "summary": "多位独立创作者实测新工具链，显著缩短成片周期。",
                    "key_points": ["生成效率提升 3 倍", "成本降至传统方案 10%"],
                }
            ],
            "markdown": "# 测试简报",
        }
    )

    # 1. 高清 PNG 长图生成
    meta = poster.generate_briefing_poster(saved["id"])
    assert meta["width"] == 1080
    assert meta["height"] > 400
    assert meta["bytes"] > 1000
    assert store.poster_file_path(saved["id"]).is_file()

    # 2. 社媒图文文案（走模板兜底或 mock LLM）
    async def fake_chat(config, messages, **kwargs):
        return json.dumps(
            {
                "title": "AI 短片 3 小时出片太离谱了！",
                "body": "今天全网都在聊这件事...",
                "tags": ["AI视频", "效率工具"],
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(
        model_settings,
        "resolve_settings",
        lambda override=None: {"provider": "deepseek", "api_key": "k", "base_url": "http://x", "model": "m"},
    )
    monkeypatch.setattr(model_settings, "chat", fake_chat)

    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)

    p_resp = client.get(f"/api/briefing/briefings/{saved['id']}/poster")
    assert p_resp.status_code == 200
    assert p_resp.headers["content-type"] == "image/png"

    sc_resp = client.post(f"/api/briefing/briefings/{saved['id']}/social-copy", json={"platform": "xhs"})
    assert sc_resp.status_code == 200
    assert sc_resp.json()["platform"] == "xhs"
    assert "AI 短片" in sc_resp.json()["title"]

    # 3. 档案导出与 Horizon Markdown 导入
    exp = client.get("/api/briefing/profiles/domestic_hot/export")
    assert exp.status_code == 200
    assert exp.json()["name"] == "全网热点与自媒体选题"

    md_text = "# 独立开发出海日报\nmin_score: 7.5\nmax_items: 8\n\n重点关注独立开发者与 SaaS 产品增长。"
    imp_md = client.post("/api/briefing/profiles/import", json={"content": md_text})
    assert imp_md.status_code == 200
    assert imp_md.json()["item"]["name"] == "独立开发出海日报"
    assert imp_md.json()["item"]["min_score"] == 7.5
    assert imp_md.json()["item"]["max_items"] == 8

    imp_json = client.post("/api/briefing/profiles/import", json={"content": json.dumps(exp.json(), ensure_ascii=False)})
    assert imp_json.status_code == 200


def test_recover_stale_runs_and_cancel(isolated_runtime: Path) -> None:
    run1 = store.create_run("domestic_hot", "全网热点")
    run2 = store.create_run("ai_tech", "AI 雷达")
    assert run1["status"] == "running"

    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)

    cancel_resp = client.post(f"/api/briefing/runs/{run1['id']}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["run"]["status"] == "failed"
    assert cancel_resp.json()["run"]["stage"] == "cancelled"

    recovered = store.recover_stale_runs()
    assert recovered == 1
    assert store.get_run(run2["id"])["status"] == "failed"
    assert "重启" in store.get_run(run2["id"])["stage_detail"]


def test_delete_briefing_cleans_disk_artifacts(isolated_runtime: Path) -> None:
    saved = store.save_briefing(
        {
            "run_id": "r_del",
            "profile_id": "domestic_hot",
            "profile_name": "测试档案",
            "title": "待删除简报",
            "overview": "测试产物清理",
            "items": [],
            "markdown": "# 待删除简报",
        }
    )
    bid = saved["id"]
    md_path = store.briefings_md_dir() / f"{bid}.md"
    audio_path = store.audio_file_path(bid)
    meta_path = store.audio_meta_path(bid)
    poster_path = store.poster_file_path(bid)
    for p in (md_path, audio_path, meta_path, poster_path):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"dummy")

    assert store.delete_briefing(bid) is True
    assert store.get_briefing(bid) is None
    for p in (md_path, audio_path, meta_path, poster_path):
        assert not p.exists()


def test_list_briefings_summary_only_and_search(isolated_runtime: Path) -> None:
    store.save_briefing(
        {
            "run_id": "r1",
            "profile_id": "domestic_hot",
            "profile_name": "热点",
            "title": "DeepSeek 新模型发布",
            "overview": "推理成本大幅下降",
            "items": [{"audit_id": "a1", "title": "DeepSeek"}],
            "markdown": "# DeepSeek\n推理成本大幅下降",
        }
    )
    store.save_briefing(
        {
            "run_id": "r2",
            "profile_id": "biz_finance",
            "profile_name": "财经",
            "title": "新能源车销量创纪录",
            "overview": "供应链格局变化",
            "items": [{"audit_id": "a2", "title": "EV"}],
            "markdown": "# 新能源车",
        }
    )

    summaries = store.list_briefings(summary_only=True)
    assert len(summaries) == 2
    assert summaries[0]["items"] == []
    assert summaries[0]["markdown"] == ""
    assert summaries[0]["item_count"] == 1

    hits = store.list_briefings(summary_only=True, q="DeepSeek")
    assert len(hits) == 1
    assert hits[0]["title"] == "DeepSeek 新模型发布"

    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)
    resp = client.get("/api/briefing/briefings", params={"summary_only": "true", "q": "新能源"})
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1
    assert resp.json()["items"][0]["items"] == []


def test_profile_isolated_feedback_and_source_prefs(isolated_runtime: Path) -> None:
    brf_a = store.save_briefing(
        {"run_id": "ra", "profile_id": "ai_tech", "profile_name": "AI", "title": "A", "items": [], "markdown": "# A"}
    )
    store.add_feedback(
        briefing_id=brf_a["id"], item_fingerprint="fp1", title="开源模型量化", action="like", source_name="36氪"
    )
    store.add_feedback(
        briefing_id=brf_a["id"], item_fingerprint="fp2", title="端侧推理提速", action="like", source_name="36氪"
    )
    store.add_feedback(
        briefing_id="", profile_id="biz_finance", item_fingerprint="fp3", title="娱乐八卦", action="dislike", source_name="贴吧"
    )
    store.add_feedback(
        briefing_id="", profile_id="biz_finance", item_fingerprint="fp4", title="网红带货", action="dislike", source_name="贴吧"
    )

    ai_fb = store.list_recent_feedback(profile_id="ai_tech")
    assert "开源模型量化" in ai_fb["likes"]
    assert "娱乐八卦" not in ai_fb["dislikes"]
    assert "36氪" in ai_fb["preferred_sources"]
    assert "贴吧" not in ai_fb["muted_sources"]

    biz_fb = store.list_recent_feedback(profile_id="biz_finance")
    assert "娱乐八卦" in biz_fb["dislikes"]
    assert "开源模型量化" not in biz_fb["likes"]
    assert "贴吧" in biz_fb["muted_sources"]


@pytest.mark.asyncio
async def test_enrich_cache_and_ssrf_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    sources.clear_enrich_cache()

    # SSRF 校验：RSS 与 Webhook 均拒绝内网地址
    rss_items, rss_err = await sources.fetch_rss(
        {"id": "s_bad", "name": "BadRSS", "type": "rss", "config": {"url": "http://127.0.0.1:8080/internal"}}
    )
    assert rss_items == []
    assert "安全校验失败" in rss_err

    wh_res = await delivery.send_to_channel(
        {"id": "", "name": "BadHook", "type": "feishu", "webhook_url": "http://127.0.0.1:9000/hook"},
        "标题",
        "正文",
    )
    assert wh_res["ok"] is False
    assert "安全校验失败" in wh_res["message"]

    # Enrich 6 小时缓存命中
    calls = {"count": 0}

    async def fake_enrich_article(url: str, max_chars: int = 1200) -> str:
        calls["count"] += 1
        return "这是一篇足够长的测试正文内容，" * 20

    monkeypatch.setattr(sources, "enrich_article", fake_enrich_article)
    sample = {"title": "缓存测试", "url": "https://news.example.com/cache-test", "summary": ""}
    first = await sources.enrich_item(sample)
    second = await sources.enrich_item(sample)
    assert calls["count"] == 1
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["enriched_text"] == first["enriched_text"]


@pytest.mark.asyncio
async def test_bilingual_batched_translation_and_ai_rescue_and_weekly_digest(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime
    from api.services.briefing import scheduler

    # 1. 调度频率 weekdays / weekly_mon
    monday = datetime(2026, 12, 28, 9, 30)  # Monday
    saturday = datetime(2026, 12, 26, 9, 30)  # Saturday
    prof_wd = {"schedule_enabled": True, "schedule_time": "09:00", "schedule_days": "weekdays", "last_scheduled_date": ""}
    prof_mon = {"schedule_enabled": True, "schedule_time": "09:00", "schedule_days": "weekly_mon", "last_scheduled_date": ""}
    assert scheduler._is_due(prof_wd, monday) is True
    assert scheduler._is_due(prof_wd, saturday) is False
    assert scheduler._is_due(prof_mon, monday) is True
    assert scheduler._is_due(prof_mon, datetime(2026, 12, 29, 9, 30)) is False

    # 2. 分批双语翻译（6 条 > COMPOSE_BATCH_SIZE=4）
    items = [
        {"audit_id": f"a{i}", "fingerprint": f"fp_{i}", "title": f"标题 {i}", "headline": f"标题 {i}", "summary": f"摘要 {i}", "merged_sources": ["微博"], "score": 8.0 + i * 0.1}
        for i in range(6)
    ]
    run = store.create_run("domestic_hot", "全网热点")
    saved = store.save_briefing(
        {
            "run_id": run["id"],
            "profile_id": "domestic_hot",
            "profile_name": "全网热点",
            "title": "测试简报",
            "overview": "今日概览",
            "items": items,
            "markdown": "# 测试简报",
        }
    )
    store.save_audit_items(
        run["id"],
        [
            {
                "id": "drop_ai",
                "source_id": "shiliu_hot_wb",
                "source_name": "微博热搜榜",
                "source_type": "shiliu_hot",
                "region": "domestic",
                "title": "被淘汰但值得补写的话题",
                "url": "https://example.com/rescued",
                "summary": "原始短摘要",
                "fingerprint": "fp_drop_ai",
                "score": 6.1,
                "decision": "dropped_low_score",
                "reason": "低于阈值",
                "cluster_key": "",
                "merged_sources": ["微博热搜榜"],
                "enriched_text": "",
                "created_at": store.now_iso(),
            }
        ],
    )

    chat_calls = {"batch": 0}

    async def fake_chat(config, messages, **kwargs):
        sys_prompt = messages[0]["content"]
        payload = json.loads(messages[1]["content"])
        if "Translate the briefing title and overview" in sys_prompt:
            return json.dumps({"title_en": "Test Briefing", "overview_en": "Daily Overview"})
        if "Translate every item faithfully" in sys_prompt:
            chat_calls["batch"] += 1
            return json.dumps(
                {
                    "items": [
                        {
                            "audit_id": it["audit_id"],
                            "headline_en": f"EN {it['audit_id']}",
                            "summary_en": f"Summary {it['audit_id']}",
                        }
                        for it in payload["items"]
                    ]
                }
            )
        if "周报总标题" in sys_prompt:
            return json.dumps({"title": "本周 AI 与热点周报", "overview": "本周呈现三大趋势..."})
        return json.dumps(
            {
                "items": [
                    {
                        "audit_id": it["audit_id"],
                        "headline": f"AI 精编：{it['title']}",
                        "summary": "补写后的完整详情",
                        "key_points": ["要点一", "要点二"],
                        "why_it_matters": "具备长期趋势意义",
                        "angle": "可做对比评测选题",
                        "tags": ["补写", "趋势"],
                    }
                    for it in payload["items"]
                ]
            }
        )

    async def fake_enrich(item):
        return {"enriched_text": "补充背景信息", "references": [{"title": "参考源", "url": "https://ref.example.com"}], "cached": False}

    monkeypatch.setattr(
        model_settings,
        "resolve_settings",
        lambda override=None: {"provider": "deepseek", "api_key": "k", "base_url": "http://x", "model": "m"},
    )
    monkeypatch.setattr(model_settings, "chat", fake_chat)
    monkeypatch.setattr(sources, "enrich_item", fake_enrich)

    tr = await pipeline.translate_briefing_bilingual(saved["id"])
    assert chat_calls["batch"] == 2  # 6 条按 4 条分批 = 2 批
    assert tr["title_en"] == "Test Briefing"
    assert all(it.get("headline_en") for it in tr["items"])

    # 3. AI 补写捞回并同步 seen_fingerprints
    rescued = await pipeline.rescue_audit_item_with_ai(run["id"], "drop_ai")
    rescued_card = next(x for x in rescued["items"] if x["audit_id"] == "drop_ai")
    assert rescued_card["headline"].startswith("AI 精编：")
    assert rescued_card["key_points"] == ["要点一", "要点二"]
    assert "fp_drop_ai" in store.load_recent_seen_fingerprints(24)

    # 4. 7 天周报生成接口
    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)
    wk = client.post("/api/briefing/briefings/weekly-digest", json={"profile_id": "domestic_hot", "days": 7})
    assert wk.status_code == 200
    assert wk.json()["briefing"]["title"] == "本周 AI 与热点周报"
    assert len(wk.json()["briefing"]["items"]) == 7


def test_briefing_video_pipeline_and_publish_integration(
    isolated_runtime: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image
    from api.services.briefing import video_briefing
    from api.services.publish import works as publish_works

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "DATA_DIR", data_dir)

    saved = store.save_briefing(
        {
            "run_id": "r_vid",
            "profile_id": "ai_tech",
            "profile_name": "AI 雷达",
            "title": "大模型推理成本再降 50%",
            "overview": "开源生态持续提速。",
            "items": [
                {
                    "audit_id": "a1",
                    "fingerprint": "fp_v1",
                    "title": "开源新框架发布",
                    "headline": "开源新框架发布，速度翻倍",
                    "summary": "实测吞吐提升 2 倍，显存占用降低 40%。",
                    "key_points": ["吞吐翻倍", "显存省 40%"],
                    "why_it_matters": "中小团队部署门槛大幅下降。",
                    "source_name": "Hacker News",
                    "score": 9.2,
                    "tags": ["开源", "推理"],
                }
            ],
            "markdown": "# 大模型推理成本再降 50%",
        }
    )
    bid = saved["id"]

    # 1. 脚本兜底与 ASS 字幕生成
    script = video_briefing._fallback_video_script(saved, saved["items"])
    assert len(script["scenes"]) == 3  # hook + 1 item + outro
    ass_text = video_briefing._build_ass_subtitles(
        [
            {
                "start": 0.0,
                "duration": 5.0,
                "narration": script["scenes"][0]["narration"],
                "boundaries": [
                    {"type": "SentenceBoundary", "start": 0.0, "end": 4.5, "text": "3 秒看完今天最重要的情报。"}
                ],
            }
        ],
        "tech_dark",
    )
    assert "PlayResX: 1080" in ass_text
    assert "PlayResY: 1920" in ass_text
    assert "Dialogue: 0," in ass_text

    # 2. 3 套主题封面与分镜帧尺寸校验（1080x1920）
    for theme_id in video_briefing.THEMES:
        cover_out = tmp_path / f"cover_{theme_id}.png"
        frame_out = tmp_path / f"frame_{theme_id}.png"
        video_briefing.render_cover_image(script["cover_title"], script["cover_subtitle"], theme_id, cover_out)
        video_briefing.render_scene_frame(script["scenes"][1], 1, 3, theme_id, frame_out)
        with Image.open(cover_out) as im:
            assert im.size == (1080, 1920)
        with Image.open(frame_out) as im:
            assert im.size == (1080, 1920)

    # 3. 成片落盘后自动进入发布中心 works 列表并支持 work_file 解析
    mp4 = video_briefing.video_file_path(bid)
    cover = video_briefing.cover_file_path(bid)
    meta_file = video_briefing.video_meta_path(bid)
    mp4.parent.mkdir(parents=True, exist_ok=True)
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    video_briefing.render_cover_image(script["cover_title"], script["cover_subtitle"], "tech_dark", cover)
    meta = {
        "briefing_id": bid,
        "work_id": video_briefing.briefing_work_id(bid),
        "theme": "tech_dark",
        "duration": 42.5,
        "width": 1080,
        "height": 1920,
        "bytes": mp4.stat().st_size,
        "douyin_title": script["douyin_title"],
        "douyin_desc": script["douyin_desc"],
        "douyin_tags": script["douyin_tags"],
        "scene_count": 3,
    }
    meta_file.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    pairs = publish_works._briefing_work_pairs()
    assert any(item["id"] == f"bv_{bid}" and item["ratio"] == "tall" for item, _p, _s in pairs)
    resolved = publish_works.work_file(f"bv_{bid}")
    assert resolved == mp4

    # 4. 视频状态、流式预览与封面接口
    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)

    jobs_resp = client.get("/api/briefing/video/jobs")
    assert jobs_resp.status_code == 200
    assert isinstance(jobs_resp.json()["items"], list)

    st = client.get(f"/api/briefing/briefings/{bid}/video/status")
    assert st.status_code == 200
    assert st.json()["status"] == "completed"
    assert st.json()["meta"]["work_id"] == f"bv_{bid}"

    vf = client.get(f"/api/briefing/briefings/{bid}/video/file")
    assert vf.status_code == 200
    assert vf.headers["content-type"] == "video/mp4"

    cf = client.get(f"/api/briefing/briefings/{bid}/video/cover")
    assert cf.status_code == 200
    assert cf.headers["content-type"] == "image/png"

    # 5. 删除简报时联动清理视频、封面与元数据文件
    assert store.delete_briefing(bid) is True
    assert not mp4.exists()
    assert not cover.exists()
    assert not meta_file.exists()


def test_briefing_video_real_ffmpeg_render(tmp_path: Path) -> None:
    import subprocess
    from media_downloader.ffmpeg import ffmpeg_path
    from api.services.briefing import video_briefing

    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        pytest.skip("本机未安装 FFmpeg")

    work_dir = tmp_path / "render"
    work_dir.mkdir(parents=True, exist_ok=True)
    frames: list[Path] = []
    audios: list[Path] = []
    durations = [1.5, 1.5]
    scenes = [
        {"kind": "hook", "badge": "开场", "headline": "测试第一镜", "bullets": ["要点一", "要点二"], "narration": "这是第一镜测试。", "source": "测试", "score": None},
        {"kind": "outro", "badge": "结尾", "headline": "测试第二镜", "bullets": ["欢迎关注"], "narration": "这是第二镜测试。", "source": "测试", "score": None},
    ]
    for idx, (sc, dur) in enumerate(zip(scenes, durations)):
        fp = work_dir / f"frame_{idx}.png"
        ap = work_dir / f"scene_{idx}.mp3"
        video_briefing.render_scene_frame(sc, idx, len(scenes), "tech_dark", fp)
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                "-t", str(dur), "-c:a", "libmp3lame", str(ap),
            ],
            check=True,
            timeout=15,
        )
        frames.append(fp)
        audios.append(ap)

    ass_path = work_dir / "subs.ass"
    ass_path.write_text(
        video_briefing._build_ass_subtitles(
            [
                {"start": 0.0, "duration": 1.5, "narration": "这是第一镜测试。", "boundaries": []},
                {"start": 1.2, "duration": 1.5, "narration": "这是第二镜测试。", "boundaries": []},
            ],
            "tech_dark",
        ),
        encoding="utf-8",
    )
    out_mp4 = tmp_path / "out.mp4"
    video_briefing._render_video_ffmpeg(work_dir, frames, audios, durations, ass_path, out_mp4)
    assert out_mp4.is_file()
    assert out_mp4.stat().st_size > 10_000
    probed = video_briefing._probe_audio_duration(out_mp4)
    assert 2.0 <= probed <= 3.5


def test_ass_keyword_highlight_and_bg_media_frame(tmp_path: Path) -> None:
    from PIL import Image
    from api.services.briefing import video_briefing

    highlighted = video_briefing._highlight_ass_keywords("补贴高达1.3万，发布《新规》涨42%")
    assert r"{\c&H0000D7FF&\b1}1.3万{\r}" in highlighted
    assert r"{\c&H0000D7FF&\b1}《新规》{\r}" in highlighted
    assert r"{\c&H0000D7FF&\b1}42%{\r}" in highlighted

    bg = tmp_path / "bg.jpg"
    Image.new("RGB", (640, 360), (40, 90, 160)).save(bg, format="JPEG")
    out_png = tmp_path / "frame_bg.png"
    video_briefing.render_scene_frame(
        {
            "badge": "重点 01",
            "headline": "新能源最高补1.3万",
            "key_stat": "最高补1.3万",
            "bullets": ["报废更新补12%", "置换更新补8%"],
            "source": "测试源",
            "score": 8.4,
        },
        0,
        3,
        "finance_gold",
        out_png,
        bg_image_path=bg,
    )
    assert out_png.is_file()
    with Image.open(out_png) as img:
        assert img.size == (1080, 1920)


def test_digital_human_config_masking_and_router(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routers.briefing import router as briefing_router
    from api.services.briefing import digital_human

    monkeypatch.setattr(
        digital_human,
        "config_path",
        lambda: isolated_runtime / "briefing_digital_human.json",
    )

    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)

    r0 = client.get("/api/briefing/video/avatar-config")
    assert r0.status_code == 200
    assert r0.json()["has_api_key"] is False

    r1 = client.put(
        "/api/briefing/video/avatar-config",
        json={
            "provider": "heygen",
            "api_key": "hg_secret_1234567890",
            "avatar_id": "av_test_01",
            "layout": "pip_rounded",
        },
    )
    assert r1.status_code == 200
    body = r1.json()
    assert body["provider"] == "heygen"
    assert body["has_api_key"] is True
    assert "hg_secret_1234567890" not in body["api_key_masked"]
    assert body["endpoint_url"] == digital_human.DEFAULT_HEYGEN_ENDPOINT
    assert body["layout"] == "pip_rounded"

    # 更新其他字段且 api_key 留空时应保留原密钥
    r2 = client.put(
        "/api/briefing/video/avatar-config",
        json={"api_key": "", "avatar_id": "av_test_02"},
    )
    assert r2.status_code == 200
    assert r2.json()["has_api_key"] is True
    assert r2.json()["avatar_id"] == "av_test_02"
    assert digital_human.load_config()["api_key"] == "hg_secret_1234567890"


def test_bvid_extract_cinematic_portrait_landscape_and_multishot(tmp_path: Path) -> None:
    import shutil
    import subprocess
    from PIL import Image
    from api.services.briefing import video_briefing

    assert video_briefing._extract_bvid("https://www.bilibili.com/video/BV1sg2kzbErV?p=1") == "BV1sg2kzbErV"
    assert video_briefing._extract_bvid("https://www.douyin.com/hot/2846057") == ""

    portrait = tmp_path / "p.jpg"
    landscape = tmp_path / "l.jpg"
    Image.new("RGB", (600, 900), (30, 120, 200)).save(portrait, format="JPEG")
    Image.new("RGB", (1280, 720), (200, 90, 40)).save(landscape, format="JPEG")

    fp0 = tmp_path / "shot0.png"
    fp1 = tmp_path / "shot1.png"
    fp2 = tmp_path / "shot2.png"
    sc = {
        "badge": "01 · 重点",
        "headline": "以旧换新政策落地",
        "key_stat": "最高补1.3万",
        "bullets": ["报废更新补12%", "置换更新补8%"],
        "source": "抖音热点榜",
    }
    video_briefing.render_scene_frame(sc, 0, 2, "tech_dark", fp0, bg_image_path=landscape, shot_index=0)
    video_briefing.render_scene_frame(sc, 0, 2, "tech_dark", fp1, bg_image_path=portrait, shot_index=1)
    video_briefing.render_scene_frame(sc, 1, 2, "tech_dark", fp2, bg_image_path=landscape, shot_index=0)

    for fp in (fp0, fp1, fp2):
        assert fp.is_file()
        with Image.open(fp) as im:
            assert im.size == (1080, 1920)

    # 3 个视觉短镜对应 2 段音频 + smoothleft/fade 交替转场
    ffmpeg = video_briefing.ffmpeg_path()
    if not ffmpeg:
        pytest.skip("FFmpeg unavailable")
    work = tmp_path / "work"
    work.mkdir()
    local_frames = []
    for i, src in enumerate((fp0, fp1, fp2)):
        dst = work / f"frame_{i}.png"
        shutil.copy2(src, dst)
        local_frames.append(dst)
    audios = []
    for i in range(2):
        ap = work / f"a_{i}.mp3"
        subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1.5", "-c:a", "libmp3lame", str(ap)],
            check=True,
            timeout=15,
        )
        audios.append(ap)
    ass_path = work / "subs.ass"
    ass_path.write_text(
        video_briefing._build_ass_subtitles(
            [
                {"start": 0.0, "duration": 1.5, "narration": "第一段最高补1.3万。", "boundaries": []},
                {"start": 1.2, "duration": 1.5, "narration": "第二段置换更新补8%。", "boundaries": []},
            ],
            "tech_dark",
        ),
        encoding="utf-8",
    )
    out_mp4 = tmp_path / "multishot.mp4"
    video_briefing._render_video_ffmpeg(work, local_frames, audios, [1.0, 1.0, 1.3], ass_path, out_mp4)
    assert out_mp4.is_file() and out_mp4.stat().st_size > 10_000


def test_rss_malformed_xml_sanitization_and_fallback() -> None:
    from api.services.briefing import sources as src_mod

    # 36Kr 常见的裸 & 与非法控制字符
    bad_xml = (
        "\ufeffgarbage<rss><channel><item>"
        "<title>AI & Robotics 2027 新趋势\x07</title>"
        "<link>https://example.com/a?x=1&y=2</link>"
        "<description><![CDATA[<p>正文摘要</p>]]></description>"
        "</item></channel></rss>"
    )
    items = src_mod.parse_rss_xml(bad_xml, {"id": "rss_36kr", "name": "36氪快讯", "region": "domestic"})
    assert len(items) == 1
    assert "AI & Robotics" in items[0]["title"]
    assert items[0]["url"] == "https://example.com/a?x=1&y=2"


def test_weighted_ranking_prevents_low_score_multisource_from_topping() -> None:
    from api.services.briefing import pipeline

    kept = [
        {"id": "1", "title": "某地供水谣言被处罚", "source_name": "抖音", "score": 6.8, "cluster_key": "water-rumor"},
        {"id": "2", "title": "某地供水注入有害物质系谣言", "source_name": "头条", "score": 6.5, "cluster_key": "water-rumor"},
        {"id": "3", "title": "安理会古巴问题紧急会议", "source_name": "头条", "score": 8.8, "cluster_key": "un-cuba"},
    ]
    final_items, merged_items, _ = pipeline._cluster_and_cap(kept, max_items=10)
    assert len(merged_items) == 1
    assert final_items[0]["id"] == "3"  # 8.8 高分头条稳居第一，不被 6.8+0.35=7.15 的双源谣言压过


def test_fuzzy_seen_titles_and_mute_keyword_api(isolated_runtime: Path) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routers.briefing import router as briefing_router

    store.mark_fingerprints_seen(
        [{"fingerprint": "fp_old_1", "title": "2027年国补政策落地以旧换新转向精准化", "url": "https://example.com/1"}]
    )
    titles = store.load_recent_seen_titles(48)
    assert "2027年国补政策落地以旧换新转向精准化" in titles

    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)

    resp = client.post("/api/briefing/profiles/domestic_hot/mute-keyword", json={"keyword": "辟谣"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert "辟谣" in resp.json()["profile"]["blocked_keywords"]


def test_video_studio_config_masking_and_routes(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routers.briefing import router as briefing_router
    from api.services.briefing import video_studio_config

    monkeypatch.setattr(video_studio_config, "config_path", lambda: isolated_runtime / "video_studio.json")
    monkeypatch.setattr(video_studio_config, "bgm_dir", lambda: isolated_runtime / "bgm")

    app = FastAPI()
    app.include_router(briefing_router, prefix="/api")
    client = TestClient(app)

    r0 = client.get("/api/briefing/video/studio-config")
    assert r0.status_code == 200
    assert r0.json()["has_pexels_key"] is False
    assert r0.json()["tts_provider"] == "edge"

    r1 = client.put(
        "/api/briefing/video/studio-config",
        json={
            "pexels_api_key": "px_secret_1234567890",
            "tts_provider": "minimax",
            "tts_api_key": "mm_secret_9876543210",
            "tts_voice_id": "male-qn-jingying",
            "bgm_style": "tech_drive",
        },
    )
    assert r1.status_code == 200
    body = r1.json()
    assert body["has_pexels_key"] is True
    assert "px_secret_1234567890" not in body["pexels_key_masked"]
    assert body["has_tts_key"] is True
    assert "mm_secret_9876543210" not in body["tts_key_masked"]
    assert body["bgm_style"] == "tech_drive"

    # 留空 key 更新其他字段时保留原密钥
    r2 = client.put("/api/briefing/video/studio-config", json={"tts_api_key": "", "bgm_style": "news_pulse"})
    assert r2.status_code == 200
    assert r2.json()["has_tts_key"] is True
    assert video_studio_config.load_config()["tts_api_key"] == "mm_secret_9876543210"


@pytest.mark.asyncio
async def test_video_tts_fallback_and_speed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from api.services.briefing import video_tts

    assert video_tts._rate_to_speed("+10%") == 1.1
    assert video_tts._rate_to_speed("+20%") == 1.2
    assert video_tts._rate_to_speed("+0%") == 1.0
    assert video_tts._rate_to_speed("+90%") == 1.5
    assert video_tts._rate_to_speed("-50%") == 0.75

    async def boom_minimax(*args, **kwargs):
        raise RuntimeError("quota exhausted")

    async def fake_edge(text: str, voice: str, rate: str, out_mp3: Path):
        out_mp3.write_bytes(b"ID3FALLBACK" * 64)
        return 2.5, [{"start": 0.0, "end": 2.5, "text": text, "type": "SentenceBoundary"}]

    monkeypatch.setattr(video_tts, "_synthesize_minimax", boom_minimax)
    monkeypatch.setattr(video_tts, "_synthesize_edge_tts", fake_edge)

    dur, bounds, actual, warn = await video_tts.synthesize_speech(
        "测试云端配音降级",
        voice="zh-CN-XiaoxiaoNeural",
        rate="+10%",
        out_mp3=tmp_path / "t.mp3",
        studio_cfg={"tts_provider": "minimax", "tts_api_key": "fake_key"},
    )
    assert actual == "edge"
    assert dur == 2.5
    assert len(bounds) == 1
    assert "降级为 Edge-TTS" in warn


def test_video_media_visual_query_and_clean_photo() -> None:
    from PIL import Image
    from api.services.briefing import video_media

    assert video_media.infer_visual_query({"visual_query": "stock market chart"}) == "stock market chart"
    assert "diplomacy" in video_media.infer_visual_query({"headline": "安理会古巴问题紧急会议"})
    assert "technology" in video_media.infer_visual_query({"headline": "开源大模型算力新突破"})
    assert "electric car" in video_media.infer_visual_query({"headline": "小米SU7测评争议"})

    clean_img = Image.new("RGB", (800, 1200), (45, 95, 160))
    # 给顶部和底部加一点非纯色纹理，避免被误判为纯黑/纯白边框
    clean_img.putpixel((10, 2), (120, 140, 180))
    clean_img.putpixel((10, 1196), (120, 140, 180))
    assert video_media.is_clean_photo(clean_img, "https://images.pexels.com/photos/123.jpeg") is True
    assert video_media.is_clean_photo(clean_img, "https://p3.douyinpic.com/img/foo.jpeg") is False
    assert video_media.is_clean_photo(Image.new("RGB", (320, 240), (100, 100, 100)), "https://example.com/a.jpg") is False
    # 极端上下纯黑边手机截屏特征拦截
    letterbox = Image.new("RGB", (720, 1280), (0, 0, 0))
    assert video_media.is_clean_photo(letterbox, "https://example.com/shot.jpg") is False


def test_video_v2_overlay_bgm_and_layered_ffmpeg(tmp_path: Path) -> None:
    import subprocess
    from PIL import Image
    from api.services.briefing import video_briefing

    # 1. single_deep 默认 5 镜脚本 + visual_query
    script = video_briefing._fallback_video_script(
        {"title": "测试简报", "date_str": "2026-12-31"},
        [
            {
                "headline": "新能源补贴最高1.3万",
                "summary": "2027年以旧换新补贴细则公布，报废更新补12%。",
                "key_points": ["报废更新补12%", "置换更新补8%"],
                "why_it_matters": "直接影响下半年换车决策",
                "source_name": "测试源",
                "score": 8.6,
            }
        ],
        script_mode="single_deep",
    )
    assert len(script["scenes"]) == 5
    assert all(sc.get("visual_query") for sc in script["scenes"])

    # 2. 透明 RGBA 前景叠加层 + 纯底图
    ov_png = tmp_path / "ov.png"
    bg_jpg = tmp_path / "bg.jpg"
    video_briefing.render_scene_overlay_png(script["scenes"][0], 0, 5, "tech_dark", ov_png)
    video_briefing.render_scene_bg_image("tech_dark", bg_jpg, bg_image_path=None, variant=0)
    with Image.open(ov_png) as ov:
        assert ov.mode == "RGBA"
        assert ov.size == (1080, 1920)
        # 中央画面区域应保持高度透明，让动态背景透出
        assert ov.getpixel((540, 760))[3] < 20

    # 3. 爆款快切短句 ASS 字幕（含弹入动效）
    ass_text = video_briefing._build_ass_subtitles(
        [{"start": 0.0, "duration": 3.0, "narration": "刚出来的消息，补贴最高1.3万，你换不换车？", "boundaries": []}],
        "tech_dark",
    )
    assert r"\fscx108\fscy108" in ass_text
    assert "64," in ass_text

    # 4. 多轨律动 BGM WAV 合成
    wav_path = tmp_path / "loop.wav"
    video_briefing._synthesize_rhythmic_bgm_wav(wav_path, style="news_pulse", loop_sec=4.0)
    assert wav_path.is_file() and wav_path.stat().st_size > 100_000

    # 5. 分层合成 + 侧链闪避端到端 FFmpeg 冒烟
    ffmpeg = video_briefing.ffmpeg_path()
    if not ffmpeg:
        pytest.skip("FFmpeg unavailable")
    work = tmp_path / "v2_render"
    work.mkdir()
    local_bg = work / "bg_0.jpg"
    local_ov = work / "ov_0.png"
    local_bg.write_bytes(bg_jpg.read_bytes())
    local_ov.write_bytes(ov_png.read_bytes())
    ap = work / "scene_0.mp3"
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "2.0", "-c:a", "libmp3lame", str(ap)],
        check=True,
        timeout=15,
    )
    ass_path = work / "subs.ass"
    ass_path.write_text(ass_text, encoding="utf-8")
    out_mp4 = tmp_path / "v2_out.mp4"
    video_briefing._render_video_ffmpeg(
        work,
        [],
        [ap],
        [2.0],
        ass_path,
        out_mp4,
        enable_bgm=True,
        bgm_style="tech_drive",
        visual_items=[{"kind": "image", "path": local_bg, "overlay_path": local_ov, "duration": 2.0}],
    )
    assert out_mp4.is_file() and out_mp4.stat().st_size > 10_000







