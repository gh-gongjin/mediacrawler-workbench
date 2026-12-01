"""收藏页「自动追更」口径与创作者行快捷开关的源码守卫。

用户要求：
  1. 把「自动追踪 / 自动跟踪」的中文口径统一改成「自动追更」；
  2. 在左侧创作者列表上加可快捷「自动追更 / 取消追更」的按钮。

这里刻意用源码级断言而不是渲染断言：
- 中文口径回归最容易在 i18n 里被一点点改回去；
- 快捷按钮的页内落点（行内徽标 + 行内错误条）也容易被一个 toast 顺手替掉。
后端 /tracking 接口与 trackingKey / AutoTrackingState 等标识符是代码契约，明确不许跟着改名。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

FRONTENDS = ["webui"]
LOCALES = ["zh-CN", "en-US", "ko-KR"]

OLD_WORDS = ("自动追踪", "自动跟踪", "跟踪")


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _json(relative: str) -> dict:
    return json.loads(_read(relative))


def _all_strings(node) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [value for child in node.values() for value in _all_strings(child)]
    if isinstance(node, list):
        return [value for child in node for value in _all_strings(child)]
    return []


def _tracking(frontend: str, locale: str = "zh-CN") -> dict:
    return _json(f"{frontend}/src/i18n/locales/{locale}/favorites.json")["tracking"]


# ---------------------------------------------------------------- 中文口径


@pytest.mark.parametrize("frontend", FRONTENDS)
def test_zh_cn_tracking_section_drops_old_wording(frontend: str) -> None:
    """tracking 段里所有中文值都不能再出现「跟踪 / 追踪」。"""
    values = _all_strings(_tracking(frontend))
    for value in values:
        for old in OLD_WORDS:
            assert old not in value, f"{frontend} 仍残留「{old}」：{value}"


@pytest.mark.parametrize("frontend", FRONTENDS)
def test_zh_cn_tracking_section_uses_auto_update_wording(frontend: str) -> None:
    tr = _tracking(frontend)
    assert tr["entry"]["label"] == "自动追更"
    assert tr["dialog"]["title"] == "自动追更"
    assert "自动追更" in tr["dialog"]["master"]
    assert "追更" in tr["detail"]["add"]
    assert "追更" in tr["detail"]["stop"]
    assert "自动追更" in tr["detail"]["tracked"]
    assert "自动追更" in tr["detail"]["untracked"]


@pytest.mark.parametrize("frontend", FRONTENDS)
def test_zh_cn_ui_files_drop_old_wording(frontend: str) -> None:
    """中文 UI 文案文件（含硬编码副标题）全量收口。"""
    targets = [
        f"{frontend}/src/i18n/locales/zh-CN/favorites.json",
        f"{frontend}/src/i18n/locales/zh-CN/platformConfig.json",
        f"{frontend}/src/i18n/locales/zh-CN/tasks.json",
        f"{frontend}/src/i18n/index.tsx",
        f"{frontend}/src/components/favorites/FavoritesPage.tsx",
    ]
    for relative in targets:
        source = _read(relative)
        for old in OLD_WORDS:
            assert old not in source, f"{relative} 仍残留「{old}」"


@pytest.mark.parametrize("frontend", FRONTENDS)
def test_zh_cn_card_subtitle_uses_auto_update(frontend: str) -> None:
    source = _read(f"{frontend}/src/components/favorites/FavoritesPage.tsx")
    assert "自动追更" in source


def test_backend_tracking_contract_is_untouched() -> None:
    """改名只动中文 UI，不动 /tracking 接口与代码标识符。"""
    router = _read("server/api/routers/tracking.py")
    assert 'APIRouter(prefix="/tracking"' in router
    assert '@router.get("",' in router
    assert '@router.put("",' in router
    assert "AutoTrackingState" in router
    for frontend in FRONTENDS:
        hook = _read(f"{frontend}/src/hooks/useTracking.ts")
        assert "trackingKey" in hook
        assert "AutoTrackingState" in hook
        assert "['tracking']" in hook


# ------------------------------------------------------------ 快捷追更按钮


ROW_ANCHORS = (
    "tracking.row.follow",
    "tracking.row.unfollow",
    "handleToggleTrack(favorite)",
    "pendingTrackKey",
    "trackError",
)


@pytest.mark.parametrize("frontend", FRONTENDS)
def test_creator_row_has_quick_toggle(frontend: str) -> None:
    source = _read(f"{frontend}/src/components/favorites/FavoritesPage.tsx")
    for anchor in ROW_ANCHORS:
        assert anchor in source, f"{frontend} 创作者行缺少锚点：{anchor}"


@pytest.mark.parametrize("frontend", FRONTENDS)
@pytest.mark.parametrize("locale", LOCALES)
def test_row_action_keys_exist_in_every_locale(frontend: str, locale: str) -> None:
    row = _tracking(frontend, locale)["row"]
    for key in ("follow", "unfollow", "followError"):
        assert row.get(key), f"{frontend}/{locale} 缺少 tracking.row.{key}"


@pytest.mark.parametrize("frontend", FRONTENDS)
def test_toggle_hook_never_uses_toast(frontend: str) -> None:
    """快捷开关的反馈必须落在行上，不许再弹顶部提示条。"""
    source = _read(f"{frontend}/src/hooks/useTracking.ts")
    assert "from 'sonner'" not in source
    # i18n key 名里本来就有 "tracking.toast.notReady"，只禁止真正的调用
    for call in ("toast.success(", "toast.error(", "toast.message("):
        assert call not in source, f"{frontend} 仍在弹提示条：{call}"


@pytest.mark.parametrize("frontend", FRONTENDS)
def test_row_error_has_inline_landing(frontend: str) -> None:
    source = _read(f"{frontend}/src/components/favorites/FavoritesPage.tsx")
    assert "tracking.row.followError" in source
    assert "setTrackError" in source
    assert "text-bad" in source
