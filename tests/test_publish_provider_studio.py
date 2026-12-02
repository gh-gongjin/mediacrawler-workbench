# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2 · Studio 通道：完整 DOM 流程、私密动作、unknown 读回、Cookie 判据。

用鸭子类型的 FakePage 替换 Playwright，不需要真的连 YouTube，也不起浏览器。
真机可达性由 ``smoke()`` 与「10 秒测试视频」验收覆盖（需用户自己的登录态）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from api.services.publish.base import PublishError
from api.services.publish.channels import youtube_studio
from api.services.publish.channels.base import UploadRequest


class FakeElement:
    """模拟 Playwright Locator：first / count / all / fill / click / inner_text。"""

    def __init__(self, page, key, *, text="", href="", present=True, children=None, sub=None):
        self.page = page
        self.key = key
        self.text = text
        self.href = href
        self.present = present
        self.children = children
        self.sub = sub or {}

    @property
    def first(self):
        return self

    def count(self):
        return 1 if self.present else 0

    def all(self):
        return self.children if self.children is not None else [self]

    def locator(self, selector):
        return self.sub.get(selector) or FakeElement(self.page, "missing", present=False)

    def fill(self, value):
        self.page.actions.append(("fill", self.key, value))

    def click(self):
        self.page.actions.append(("click", self.key))
        if self.key == "next":
            self.page.next_clicks += 1
            self.page.sync_visibility()

    def is_visible(self):
        return self.present

    def set_input_files(self, path):
        self.page.actions.append(("file", self.key, path))

    def inner_text(self):
        return self.text

    def get_attribute(self, name):
        return self.href if name == "href" else ""


class FakePage:
    def __init__(self, *, visibility_text="私密", item_id="abcdefghijk",
                 hide_file_input=False, hide_rows=False, title="Studio · YouTube",
                 title_after_polls=0, visibility_after_next=0, hide_draft=False):
        self.actions = []
        self.title_text = title
        self.url_value = youtube_studio.STUDIO_UPLOAD_URL
        self.elements = {}
        self.selector_key = {}
        self.polls = 0
        self.title_after_polls = title_after_polls
        self.visibility_after_next = visibility_after_next
        self.next_clicks = 0
        for key, selectors in youtube_studio.SELECTORS.items():
            hidden = (key == "file_input" and hide_file_input) or (key == "rows" and hide_rows)
            if key == "dialog":
                # 保存之后对话框就关了；假页面直接按「已关闭」建模，
                # 否则 wait_dialog_closed 会真等满 90 秒超时。
                hidden = True
            if key == "draft" and hide_draft:
                hidden = True
            if key == "title" and title_after_polls:
                hidden = True
            if key in ("private", "unlisted") and visibility_after_next:
                hidden = True
            self.elements[selectors[0]] = FakeElement(self, key, present=not hidden)
            for selector in selectors:
                self.selector_key[selector] = key
            for selector in selectors[1:]:
                self.elements[selector] = FakeElement(self, key, present=not hidden)

        row_sub = {
            youtube_studio.SELECTORS["row_title"][0]: FakeElement(self, "row_title", text="测试视频"),
            youtube_studio.SELECTORS["row_visibility"][0]: FakeElement(
                self, "row_visibility", text=visibility_text
            ),
            youtube_studio.SELECTORS["row_link"][0]: FakeElement(
                self, "row_link", href=f"https://studio.youtube.com/video/{item_id}/edit"
            ),
        }
        # 列表页的一行：子元素挂在 sub 上，供 _first(row, ...) 查
        row_proxy = FakeElement(self, "rows", sub=row_sub)
        self.row = row_proxy
        rows_key = youtube_studio.SELECTORS["rows"][0]
        self.elements[rows_key] = FakeElement(self, "rows", children=[row_proxy])

    def locator(self, selector):
        return self.elements.get(selector) or FakeElement(self, "missing", present=False)

    def wait_for_timeout(self, ms):
        """假页面的「等待」：只推进状态，不真的睡眠。"""
        self.polls += 1
        if self.title_after_polls and self.polls >= self.title_after_polls:
            self.reveal("title")

    def reveal(self, key):
        for selector in youtube_studio.SELECTORS[key]:
            element = self.elements.get(selector)
            if element is not None:
                element.present = True

    def sync_visibility(self):
        if self.visibility_after_next and self.next_clicks >= self.visibility_after_next:
            self.reveal("private")
            self.reveal("unlisted")

    def goto(self, url, **kwargs):
        self.actions.append(("goto", url))
        self.url_value = url if isinstance(url, str) else self.url_value

    def title(self):
        return self.title_text

    @property
    def url(self):
        return self.url_value

    def content(self):
        return "<html><body>Studio 上传页模拟</body></html>"


class FakeContext:
    def __init__(self, names):
        self.names = set(names)
        self.added = []

    def cookies(self):
        return [{"name": name, "value": "v"} for name in self.names]

    def add_cookies(self, pairs):
        self.added = list(pairs)

    @property
    def pages(self):
        return []

    def new_page(self):
        return FakePage()


@pytest.fixture
def yt_cookie(monkeypatch):
    raw = "SAPISID=abc; __Secure-3PAPISID=def; LOGIN_INFO=ghi; SID=jkl"
    monkeypatch.setattr(youtube_studio.platform_auth, "get_cookies", lambda platform, account_id="": raw)
    return raw


@pytest.fixture
def video_file(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"fake-video")
    return path


def _request(path: Path, **kwargs) -> UploadRequest:
    return UploadRequest(
        platform="youtube",
        channel="studio",
        work_id="work:1",
        file_path=str(path),
        title="测试视频",
        **kwargs,
    )


def _use_page(monkeypatch, page):
    monkeypatch.setattr(
        youtube_studio,
        "open_session",
        lambda request: youtube_studio.StudioSession(page),
    )


def test_studio_flow_selects_private_and_saves_not_publish(monkeypatch, yt_cookie, video_file):
    page = FakePage()
    _use_page(monkeypatch, page)

    result = youtube_studio.YoutubeStudioProvider().run(_request(video_file))

    actions = [item[0] + ":" + str(item[1]) for item in page.actions]
    assert any(item.startswith("file:file_input") for item in actions)
    assert ("fill", "title", "测试视频") in page.actions
    assert ("click", "private") in page.actions
    assert ("click", "save") in page.actions
    assert not any(item == ("click", "draft") for item in page.actions)
    assert not any("public" in str(item) for item in page.actions)
    assert result.platform_item_id == "abcdefghijk"
    assert result.platform_url.endswith("abcdefghijk")
    assert result.actual_visibility == "private"
    assert result.verified is True
    assert result.platform_fields["final_action"] == "保存（非公开）"
    assert result.platform_fields["readback_source"] == "studio_video_list_dom"
    assert ("goto", youtube_studio.STUDIO_VIDEOS_URL) in page.actions


def test_studio_missing_visibility_label_is_unknown(monkeypatch, yt_cookie, video_file):
    page = FakePage(visibility_text="")
    _use_page(monkeypatch, page)

    result = youtube_studio.YoutubeStudioProvider().run(_request(video_file))

    assert result.platform_item_id == "abcdefghijk"
    assert result.actual_visibility == "unknown"
    assert result.verified is False
    assert any("手动确认" in item for item in result.warnings)
    assert any("未读到可见性标签" in item for item in result.warnings)


def test_studio_readback_mismatch_warns(monkeypatch, yt_cookie, video_file):
    page = FakePage(visibility_text="公开")
    _use_page(monkeypatch, page)

    result = youtube_studio.YoutubeStudioProvider().run(_request(video_file))

    assert result.actual_visibility == "public"
    assert any("以平台结果为准" in item for item in result.warnings)


def test_studio_missing_item_id_is_not_success(monkeypatch, yt_cookie, video_file):
    page = FakePage(item_id="")
    _use_page(monkeypatch, page)
    # 读回默认要轮询三分钟等转码，这里只关心「没 ID 不算成功」
    monkeypatch.setattr(youtube_studio, "LIST_READY_TIMEOUT_MS", 1)

    with pytest.raises(PublishError) as error:
        youtube_studio.YoutubeStudioProvider().run(_request(video_file))
    # 读到了「私密」标签但没有作品 ID，仍不能当发布成功；且要防重复提交
    assert "没有拿到平台作品 ID" in error.value.message
    assert "重复内容" in error.value.detail


def test_cookie_injection_and_login_by_exact_cookie_name(yt_cookie):
    pairs = youtube_studio.cookie_pairs("")
    assert pairs
    # 必须按域注入：Studio 在 studio.youtube.com 上，只写 www.youtube.com 的
    # host-only Cookie 带不过去，打开就是登录页
    assert {item.get("domain") for item in pairs if "domain" in item} == {
        ".youtube.com",
        ".google.com",
    }
    # Playwright 只接受「url」或「domain + path」二选一，两者同时给会整批失败
    for item in pairs:
        assert ("url" in item) != ("path" in item), item
        assert not ("url" in item and "domain" in item), item
    context = FakeContext([])
    assert youtube_studio.inject_login_cookies(context, "") == len(pairs)
    assert youtube_studio.logged_in(FakeContext(["SAPISID"])) is True
    assert youtube_studio.logged_in(FakeContext(["__Secure-3PAPISID"])) is True
    # AGENTS.md §4：名字相近的游客 cookie 不能算登录
    assert youtube_studio.logged_in(FakeContext(["csrf_session_id", "VISITOR_INFO1_LIVE"])) is False


def test_host_prefixed_cookies_are_injected_by_url_only(monkeypatch):
    # __Host- 前缀的 Cookie 不能带 Domain，只能挂在具体主机上
    raw = "__Host-1PLSID=abc; SAPISID=xyz"
    monkeypatch.setattr(
        youtube_studio.platform_auth, "get_cookies", lambda platform, account_id="": raw
    )

    pairs = youtube_studio.cookie_pairs("")

    assert {item["name"] for item in pairs} == {"__Host-1PLSID", "SAPISID"}
    host_pairs = [item for item in pairs if item["name"] == "__Host-1PLSID"]
    assert host_pairs and all("url" in item and "domain" not in item for item in host_pairs)
    domain_pairs = [item for item in pairs if item["name"] == "SAPISID"]
    assert domain_pairs and all("domain" in item and "url" not in item for item in domain_pairs)


def test_studio_public_and_resume_are_rejected(video_file, yt_cookie):
    with pytest.raises(PublishError) as public:
        youtube_studio.YoutubeStudioProvider().precheck(
            _request(video_file, requested_visibility="public")
        )
    assert "公开" in public.value.message

    with pytest.raises(PublishError) as resume:
        youtube_studio.YoutubeStudioProvider().run(
            _request(video_file, upload_session_uri="http://127.0.0.1/session")
        )
    assert "断点续传" in resume.value.message


def test_studio_without_cookie_asks_for_platform_config(monkeypatch, video_file):
    monkeypatch.setattr(
        youtube_studio.platform_auth, "get_cookies", lambda platform, account_id="": ""
    )
    with pytest.raises(PublishError) as error:
        youtube_studio.YoutubeStudioProvider().precheck(_request(video_file))
    assert "平台配置" in error.value.message


def test_error_message_reads_scene_and_does_not_guess(monkeypatch, yt_cookie, video_file):
    page = FakePage(hide_file_input=True)
    _use_page(monkeypatch, page)

    with pytest.raises(PublishError) as error:
        youtube_studio.YoutubeStudioProvider().run(_request(video_file))
    detail = error.value.detail
    assert "页面标题" in detail
    assert "文件输入框" in detail
    assert "Studio · YouTube" in detail
    # 不许把「找不到元素」猜成风控结论
    assert "验证码" not in detail
    assert "被判成自动化" not in detail


def test_upload_url_must_use_youtube_redirect_entry():
    # studio.youtube.com/channel/videos/upload 缺频道 ID，Studio 会渲染
    # 「糟糕，出了点问题」错误页且没有文件输入框；必须走 www.youtube.com/upload，
    # 它重定向到 /channel/<真实 ID>/videos/upload 并自动弹出上传对话框。
    assert youtube_studio.STUDIO_UPLOAD_URL == "https://www.youtube.com/upload"
    assert not youtube_studio.STUDIO_UPLOAD_URL.startswith("https://studio.youtube.com/")


class _DialogPage:
    """只关心 wait_for_selector 的假页面。"""

    def __init__(self, appears: bool):
        self.appears = appears
        self.waits = []

    def wait_for_selector(self, selector, state=None, timeout=None):
        self.waits.append((selector, state, timeout))
        if not self.appears:
            raise TimeoutError("timeout")


def test_wait_upload_dialog_polls_for_file_input():
    page = _DialogPage(appears=True)
    assert youtube_studio._wait_upload_dialog(page, timeout_ms=1234) is True
    assert page.waits == [
        (youtube_studio.SELECTORS["file_input"][0], "attached", 1234)
    ]


def test_wait_upload_dialog_reports_false_on_timeout():
    # 超时不能抛给上层，由 open_session 读现场后给出可读文案
    assert youtube_studio._wait_upload_dialog(_DialogPage(appears=False), timeout_ms=10) is False


# ------------------------------------------------- 新版 Studio 四步对话框回归


def test_waits_for_metadata_form_before_filling(monkeypatch, yt_cookie, video_file):
    """选完文件后标题框要几秒才挂上，必须等，不能立刻 fill。

    真机实测（2026-11-13）：``set_input_files`` 返回时 ``ytcp-uploads-dialog``
    已在、文件输入框 1 个，但 ``#title-textarea`` 还要 3~6 秒才渲染；以前立刻
    fill 就必然报「填写title失败」，现场看文件输入框却是好的。
    """
    page = FakePage(title_after_polls=4)
    _use_page(monkeypatch, page)

    result = youtube_studio.YoutubeStudioProvider().run(_request(video_file))

    assert page.polls >= 4
    assert ("fill", "title", "测试视频") in page.actions
    assert result.platform_item_id == "abcdefghijk"


def test_reaches_visibility_step_by_clicking_next(monkeypatch, yt_cookie, video_file):
    """新版对话框是四步，可见性单选只有最后一步才渲染。"""
    page = FakePage(visibility_after_next=3)
    _use_page(monkeypatch, page)

    youtube_studio.YoutubeStudioProvider().run(_request(video_file))

    next_clicks = [item for item in page.actions if item == ("click", "next")]
    assert len(next_clicks) == 3
    assert page.actions.index(("click", "next")) < page.actions.index(("click", "private"))
    assert page.actions.index(("click", "private")) < page.actions.index(("click", "save"))


def test_kids_question_is_answered_and_reported(monkeypatch, yt_cookie, video_file):
    """必填的儿童内容声明要作答，但必须作为警示回给用户，不能悄悄点过去。"""
    page = FakePage()
    _use_page(monkeypatch, page)

    result = youtube_studio.YoutubeStudioProvider().run(_request(video_file))

    assert ("click", "kids_not") in page.actions
    assert any("儿童内容声明" in item for item in result.warnings)


def test_draft_without_draft_button_saves_as_private(monkeypatch, yt_cookie, video_file):
    """新版 Studio 取消了「存草稿」：草稿诉求退回私享保存，并如实告知。"""
    page = FakePage(hide_draft=True)
    _use_page(monkeypatch, page)

    result = youtube_studio.YoutubeStudioProvider().run(
        _request(video_file, requested_visibility="draft")
    )

    assert ("click", "save") in page.actions
    assert not any(item == ("click", "draft") for item in page.actions)
    assert result.platform_fields["final_action"] == "保存（非公开）"
    assert any("存草稿" in item for item in result.warnings)


def test_missing_metadata_form_reports_scene(monkeypatch, yt_cookie, video_file):
    """标题框始终不出现时给可读文案，而不是抛 Playwright 的原始异常。"""
    page = FakePage(title_after_polls=10_000)
    _use_page(monkeypatch, page)
    # 默认超时 60 秒，测试里直接判「等不到」，避免真的空转
    monkeypatch.setattr(youtube_studio, "wait_metadata_form", lambda page, timeout_ms=None: False)

    with pytest.raises(PublishError) as error:
        youtube_studio.YoutubeStudioProvider().run(_request(video_file))
    assert "详细信息表单没有出现" in error.value.message
    assert "文件输入框" in error.value.detail


def test_channel_page_url_needs_real_channel_id():
    """列表页必须带真实频道 ID；拿不到就返回空串，不许猜。"""

    class _Page:
        def __init__(self, url):
            self.url = url

    real = (
        "https://studio.youtube.com/channel/UCG25LSCtPw828sRRjXLZphw/videos/upload?d=ud"
    )
    assert (
        youtube_studio.channel_page_url(_Page(real), "videos")
        == "https://studio.youtube.com/channel/UCG25LSCtPw828sRRjXLZphw/videos"
    )
    # 没有频道 ID 的地址（就是上一轮读回失败的那个）只能用兜底常量
    assert youtube_studio.channel_page_url(_Page(youtube_studio.STUDIO_UPLOAD_URL), "videos") == ""


def test_row_visibility_reads_plain_text_when_label_gone():
    """新版列表没有 #privacy-status，可见性只是行里的纯文本。"""

    class _Row:
        def __init__(self, text):
            self.text = text

        def locator(self, selector):
            raise AssertionError("不该再去查节点")

        def inner_text(self):
            return self.text

    row = _Row("0:29 像相逢已是上上签 添加说明 — 私享 2026年11月13日 0 0")
    assert youtube_studio._row_visibility_text(row) == "私享"
    assert youtube_studio._row_visibility_text(_Row("0:12 video 编辑草稿")) == "草稿"
    assert youtube_studio._row_visibility_text(_Row("没有任何标签")) == ""


def test_draft_row_reports_draft_instead_of_generic_error(monkeypatch, yt_cookie, video_file):
    """作品退化成草稿时要说清是草稿，别只报「没拿到作品 ID」。"""
    page = FakePage(item_id="", visibility_text="草稿")
    _use_page(monkeypatch, page)
    monkeypatch.setattr(youtube_studio, "LIST_READY_TIMEOUT_MS", 1)

    with pytest.raises(PublishError) as error:
        youtube_studio.YoutubeStudioProvider().run(_request(video_file))
    assert "仍是草稿" in error.value.message
    assert "内容页确认" in error.value.detail


def test_dialog_close_is_awaited_before_readback(monkeypatch, yt_cookie, video_file):
    """保存后要先等对话框关闭再跳列表页，否则上传会被掐断成草稿。"""
    page = FakePage()
    _use_page(monkeypatch, page)

    youtube_studio.YoutubeStudioProvider().run(_request(video_file))

    assert page.actions.index(("click", "save")) < page.actions.index(
        ("goto", youtube_studio.STUDIO_VIDEOS_URL)
    )


class _TextPage:
    """只用一个会变的对话框文本模拟「上传中 → 上传完毕」。"""

    def __init__(self, texts):
        self.texts = list(texts)
        self.polls = 0

    def locator(self, selector):
        return _TextElement(self)

    def wait_for_timeout(self, ms):
        if self.polls < len(self.texts) - 1:
            self.polls += 1


class _TextElement:
    def __init__(self, page):
        self.page = page

    @property
    def first(self):
        return self

    def count(self):
        return 1

    def inner_text(self):
        return self.page.texts[self.page.polls]

    def is_visible(self):
        return True


def test_wait_upload_finished_until_upload_done():
    """上传中不能点保存，否则作品只会剩个草稿。"""
    page = _TextPage(["文件 正在上传 42%", "文件 正在上传 98%", "文件 上传完毕 处理中"])
    assert youtube_studio.wait_upload_finished(page, timeout_ms=5000) is True
    assert page.polls == 2


def test_wait_upload_finished_times_out_without_blocking_forever():
    page = _TextPage(["正在上传 12%"] * 3)
    assert youtube_studio.wait_upload_finished(page, timeout_ms=1) is False


def test_wait_upload_finished_does_not_treat_blank_hints_as_done():
    """对话框在、但既没有「正在上传」也没有「上传完毕」时不能当已完成。

    2026-11-14 那条 118MB 的视频就是在这里被提前放行：第 4 步「公开范围」
    重渲染的瞬间读到的是别的文案，旧逻辑直接 return True，保存后只剩草稿。
    """
    page = _TextPage(["公开范围 私密 不公开 公开 保存"] * 3)
    assert youtube_studio.wait_upload_finished(page, timeout_ms=1) is False


def test_upload_and_dialog_windows_scale_with_file_size(tmp_path):
    """118MB 只给 180 秒 / 90 秒必然不够：窗口要按文件大小放宽，并封顶。"""
    big = tmp_path / "big.mp4"
    big.write_bytes(b"0" * (100 * 1024 * 1024))

    class _Req:
        path = big

    assert youtube_studio._upload_timeout_ms(_Req()) > youtube_studio.UPLOAD_FINISH_TIMEOUT_MS
    assert (
        youtube_studio._dialog_close_timeout_ms(_Req())
        > youtube_studio.DIALOG_CLOSE_TIMEOUT_MS
    )
    assert youtube_studio._upload_timeout_ms(_Req()) <= youtube_studio.UPLOAD_FINISH_MAX_MS
    assert youtube_studio._dialog_close_timeout_ms(_Req()) <= youtube_studio.DIALOG_CLOSE_MAX_MS


def test_stuck_dialog_reads_in_new_tab_and_never_navigates_upload_page(
    monkeypatch, yt_cookie, video_file
):
    """保存后对话框没关时，绝不能在原页面跳列表把上传掐断。"""
    page = FakePage()
    _use_page(monkeypatch, page)
    monkeypatch.setattr(
        youtube_studio, "wait_dialog_closed", lambda target, timeout_ms=None: False
    )
    readback = FakePage(item_id="", visibility_text="草稿")
    monkeypatch.setattr(youtube_studio, "_new_tab", lambda target: readback)

    with pytest.raises(PublishError) as error:
        youtube_studio.YoutubeStudioProvider().run(_request(video_file))

    assert "上传还没有收尾" in error.value.message
    assert "uploadStatus" not in error.value.message
    assert not [item for item in page.actions if item[0] == "goto"]
    assert [item for item in readback.actions if item[0] == "goto"]
