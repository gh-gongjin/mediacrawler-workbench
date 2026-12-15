# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""P0 机械守卫二：依赖方向与「不伪造取流」（docs/10 §3.3 / §5.1 / §13）。

- 运行时主干不得 import 探针或具体平台适配器；
- 主干不得写按平台 id 硬编码的分支判断；
- 探针只读 ``site_ids`` 清单常量，不碰运行时状态/设置；
- 报告落盘前必须过脱敏校验；三家必须真实发请求并产出线路（旧「零请求」口径已证伪）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "server") not in sys.path:
    sys.path.insert(0, str(ROOT / "server"))

from api.services.live_sites.site_ids import P0_MEDIA_FIRST_BYTE, PROBE_BATCH_A  # noqa: E402
from tool.probes.adapters import PROBE_ADAPTERS  # noqa: E402

TRUNK = [
    ROOT / "server" / "api" / "routers" / "live.py",
    ROOT / "server" / "api" / "services" / "live_state.py",
    ROOT / "server" / "api" / "services" / "live_settings.py",
    ROOT / "server" / "api" / "services" / "live_sites" / "registry.py",
    ROOT / "server" / "api" / "services" / "live_sites" / "site_ids.py",
    ROOT / "server" / "api" / "services" / "live_relay.py",
    ROOT / "server" / "api" / "services" / "live_session.py",
    ROOT / "server" / "api" / "services" / "live_errors.py",
]
PROBE_FILES = list((ROOT / "tool" / "probes").rglob("*.py"))

passed = 0
failed: list[str] = []


def ok(condition: bool, label: str) -> None:
    global passed
    if condition:
        passed += 1
    else:
        failed.append(label)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def main() -> int:
    trunk_text = [read(p) for p in TRUNK]
    for path, text in zip(TRUNK, trunk_text):
        name = path.name
        ok("tool.probes" not in text and "PROBE_ADAPTERS" not in text, f"{name}: 主干不得 import 探针")
        ok(not re.search(r"\bif platform ==", text), f"{name}: 主干不得按平台 id 写分支")

    probe_cli = read(ROOT / "tool" / "probes" / "live_probe.py")
    ok("PROBE_BATCH_A" in probe_cli, "探针清单必须来自 site_ids 单一来源")
    # 必须是行首真实调用：注释掉的 `# redact_report(report)` 不能算数
    redact_call = re.search(r"^\s*redact_report\(report\)\s*$", probe_cli, re.M)
    ok(redact_call is not None, "报告落盘前必须过脱敏校验")
    ok(
        bool(redact_call) and redact_call.start() < probe_cli.index("out_path.write_text"),
        "脱敏校验必须发生在写文件之前",
    )
    ok("subprocess.run" not in probe_cli and "requests.get" not in probe_cli, "探针不得用同步阻塞调用")

    base = read(ROOT / "tool" / "probes" / "adapters" / "base.py")
    ok('"url": self.url' not in base, "ProbeOutcome 不得导出 url")
    ok("PlayCandidate" in base and "只在内存" in base, "PlayCandidate 需明确只在内存")

    # 2026-11-11：旧归因（CDN 被权限策略拒绝）已证伪——是拿未重签的
    # anticode 裸请求。虎牙现在必须真实发请求并重签 fm 模板。
    huya = read(ROOT / "tool" / "probes" / "adapters" / "huya.py")
    ok("def sign_anti_code(" in huya, "虎牙必须重签 anticode 的 fm 模板")
    ok("def rotate_uid(" in huya, "虎牙必须实现 uid 循环左移")
    ok('"network_requests": 0' not in huya and "STATUS_BLOCKED_BY_POLICY" not in huya,
       "虎牙不得再固定返回权限拒绝或零请求")
    ok("def candidates(" in huya and "return lines" in huya, "虎牙必须真实产出播放线路")

    for text in [read(p) for p in PROBE_FILES]:
        ok("live_state" not in text and "live_settings" not in text, "探针不得碰运行时状态/设置服务")

    keys = tuple(sorted(PROBE_ADAPTERS))
    # 探针适配器集合 = A 批 ∪ 已跑到首字节的平台（B 批逐家接，接一家多一个）
    ok(
        keys == tuple(sorted(set(PROBE_BATCH_A) | set(P0_MEDIA_FIRST_BYTE))),
        "适配器注册表键集合必须等于 A 批 ∪ 首字节平台",
    )
    for name, cls in PROBE_ADAPTERS.items():
        ok(cls.id == name, f"适配器 {name} 的 id 与注册表键不一致")

    # A 批三家已按参照链路跑到媒体首字节：必须真实产出线路，不许再写死受阻。
    for name in ("huya", "douyin", "douyu"):
        module = read(ROOT / "tool" / "probes" / "adapters" / f"{name}.py")
        ok("def candidates(" in module and "return lines" in module,
           f"{name}: 必须实现真实取流并产出线路")
        ok("def diagnose(" not in module, f"{name}: 不得再固定返回受阻诊断")
    douyu = read(ROOT / "tool" / "probes" / "adapters" / "douyu.py")
    ok("cdnsWithName" in douyu and "getEncryption" in douyu,
       "斗鱼必须走 getEncryption 签名与多 CDN 线路")
    douyin = read(ROOT / "tool" / "probes" / "adapters" / "douyin.py")
    ok("anonymous_cookie" in douyin and "signed_url" in douyin,
       "抖音必须走匿名 ttwid 与签名请求")

    # ---- P1：中继 / 会话 / 素材的边界
    relay_src = read(ROOT / "server" / "api" / "services" / "live_relay.py")
    session_src = read(ROOT / "server" / "api" / "services" / "live_session.py")
    library_src = read(ROOT / "server" / "api" / "routers" / "library.py")
    router_src = read(ROOT / "server" / "api" / "routers" / "live.py")

    for path, text in zip(TRUNK, trunk_text):
        # registry 是唯一允许把适配器接进来的地方（它就是工厂表），其余主干一律不许
        if path.name == "registry.py":
            ok(
                "def register_defaults" in text
                and text.index("def register_defaults") < text.index("from .sites"),
                "registry.py: 只在 register_defaults 里导入适配器",
            )
            continue
        ok(
            "live_sites.sites" not in text and "from .sites" not in text,
            f"{path.name}: 主干不得 import 具体平台适配器",
        )

    # 中继不能变成开放代理：不接受 url 入参、对象名必须白名单
    ok(
        "url: str = Query" not in relay_src and "url: str | None = Query" not in relay_src,
        "中继不得接受 url 查询参数",
    )
    ok("_ALLOWED_EXTS" in relay_src and "_NAME_RE" in relay_src, "中继对象名必须白名单校验")
    ok('".." in name' in relay_src, "中继必须显式挡掉路径穿越")

    # 录制全链路只 -c copy：argv 构建里不许出现重编码参数，spawn 前必须再过一道断言
    ok('"-c",' in session_src and '"copy"' in session_src, "录制必须 -c copy")
    ok("BANNED_CODEC_ARGS" in session_src and "assert_copy_only(" in session_src, "录制必须自检重编码参数")
    argv_builder = session_src.split("def build_segment_argv", 1)[-1].split("def build_merge_argv", 1)[0]
    ok(
        not any(token in argv_builder for token in ('"-crf"', '"-preset"', '"libx264"')),
        "argv 构建不得带重编码参数",
    )
    ok("shell=True" not in session_src and "os.system" not in session_src, "录制不得拼 shell")

    # ---- P2 观看链路：播放数据必须来自「正在录的那份分片」
    #
    # 分片时间戳一旦被 reset，每段都从 ~0 重新计时：分片能单独解码、列表也正常，
    # 但播放器播完第一段就卡住（真实踩过，ffprobe 一眼可见 start_time 全是 1.41）。
    # 断言带引号的 argv token：注释里可以出现这个参数名做说明，真加参数才变红
    ok(
        '"-reset_timestamps"' not in argv_builder,
        "分片时间戳必须连续，不得 -reset_timestamps（否则播放器串不成时间轴）",
    )
    ok(
        '"-segment_list_flags"' in argv_builder and '"+live"' in argv_builder,
        "播放列表必须是 live 滑窗，否则列表只增不减、播放器从最旧片段起播",
    )
    ok(
        '"m3u8"' in argv_builder and "PLAYLIST_WINDOW" in argv_builder,
        "录制必须顺带产出 m3u8 播放列表（播放端零额外进程）",
    )
    ok("local_playlist(" in relay_src, "中继必须能读本地分片播放列表")
    ok(
        "_token_for_local(" in relay_src
        and "output.append(self._token_for_local(" in relay_src,
        "本地播放列表必须把分片改写成 token，不得照抄文件名",
    )
    ok(
        "_SEGMENT_FILE_RE = re.compile(" in relay_src and "seg_\\d{5}" in relay_src,
        "本地播放列表只认 ffmpeg 自己的分片命名",
    )
    ok("LOCAL_PREFIX" in relay_src, "本地分片必须登记为 token 对象，与远程对象同一套白名单")
    ok(
        "local_playlist(sid)" in router_src or "local_playlist(" in router_src,
        "HLS 端点必须优先取本地分片播放列表",
    )
    ok('"/ws/live"' in router_src, "必须提供 /ws/live 快照推送")
    ok(
        "WebSocket" in router_src and "websocket.receive_text()" in router_src,
        "/ws/live 必须能感知客户端断开",
    )
    ok(
        "flv_direct" not in router_src,
        "FLV 会话也必须能播，不得再返回 flv_direct",
    )

    # 改配额不得 kill 在跑会话：apply_settings 里不许出现 terminate/kill
    apply_block = re.search(r"def apply_settings\(.*?\n(?=\n    #|\n    def )", session_src, re.S)
    ok(apply_block is not None, "会话管理器必须有 apply_settings")
    if apply_block:
        ok(
            "terminate" not in apply_block.group(0) and "kill" not in apply_block.group(0),
            "改配额不得打断在跑会话",
        )

    # 素材必须写 creator_hash / author / published_at（§14-5）
    live_material_block = re.search(r"def _live_materials\(.*?\n(?=def )", library_src, re.S)
    ok(live_material_block is not None, "素材库必须有 _live_materials()")
    if live_material_block:
        block = live_material_block.group(0)
        for field in ('"creator_hash"', '"author"', '"published_at"', '"source": SOURCE_LIVE'):
            ok(field in block, f"直播素材必须写入 {field}")
        ok(
            "is_usable_media(" in block,
            "直播素材必须按成品体积判定落盘（8 字节空壳不算）",
        )

    # ---- P1 真机踩过的四个坑，逐个钉死，防止回归
    #
    # 1) 内部房间主键 vs 平台房间号：混用会让适配器拿 uuid 去请求平台接口
    ok(
        "room_key" in session_src and 'room.get("room_id")' in session_src,
        "会话必须区分内部 room_key 与平台房间号 room_id",
    )
    # 2) concat 失败会留下 8 字节空 mp4；成品必须校验体积，且先写 .part 再 rename
    ok(
        "is_usable_media" in session_src and "MIN_MEDIA_BYTES" in session_src,
        "成品必须校验体积，空壳 mp4 不算成功",
    )
    min_bytes = re.search(r"MIN_MEDIA_BYTES\s*=\s*(\d+)", session_src)
    ok(
        min_bytes is not None and int(min_bytes.group(1)) >= 1024,
        "成品体积下限必须 >= 1024 字节（0 等于不设防）",
    )
    ok(
        'with_name(output_path.stem + ".part.mp4")' in session_src
        and "os.replace(temp_path, output_path)" in session_src,
        "成品先写 .part 再 rename，避免失败时留下空壳",
    )
    # 3) 快手页面的 userName 是系统公告（「快手平台帐号」），不能当主播名
    kuaishou_src = read(ROOT / "server" / "api" / "services" / "live_sites" / "sites" / "kuaishou.py")
    ok(
        "_USER_NAME_RE" not in kuaishou_src and "_AUTHOR_RE" in kuaishou_src,
        "快手主播名必须取 playList 的 author 对象，不能取公告 userName",
    )
    # 4) source=live 是跨端改动，后端 query 白名单也得有
    ok(
        "|live)" in library_src and 'SOURCE_LIVE = "live"' in library_src,
        "素材查询的 source 白名单必须包含 live",
    )

    # 5) 只看不录：默认值、终态、不入库、环形回收四条都得在代码里
    ok(
        re.search(r"^\s{4}record: bool = False", session_src, re.M) is not None,
        "会话的 record 标志必须默认 False（默认只看不录）",
    )
    ok(
        re.search(r"async def start\(\s*self,[^)]*record: bool = False", session_src, re.S) is not None,
        "start() 的 record 参数必须默认 False，不能靠调用方自觉",
    )
    ok(
        'STATUS_WATCHED = "watched"' in session_src,
        "只看不录要有独立终态 watched，不能混进 completed",
    )
    ok(
        "if record.record and record.segments > 0" in session_src,
        "定稿（concat + 入库）必须以 record 为前提",
    )
    keep = re.search(r"WATCH_KEEP_SEGMENTS\s*=\s*PLAYLIST_WINDOW\s*\+\s*(\d+)", session_src)
    ok(
        keep is not None,
        "环形缓冲保留数必须由播放列表窗口推导（写死数字会和窗口脱节）",
    )
    ok(
        "start_number = next_segment_number(segment_dir)" in session_src,
        "续号必须按最大序号 + 1，环形缓冲下按片数续号会让序号倒退",
    )
    ok(
        "if root.parent != base:" in session_src,
        "清分片目录前必须校验它在 runtime/live_segments 下，越界一律不动",
    )
    ok(
        '"recording": recording' in session_src and '"watching":' in session_src,
        "counts 必须把 recording / watching 拆开，否则观看会被算成录制",
    )
    # 看门狗阈值不许再退化成「两处各写一个 60.0」：生产与工具必须共用推导函数，
    # 且工具的长跑要按命令行分片时长算，不能用模块级默认值。
    soak_src = read(ROOT / "tool" / "soak" / "live_soak.py")
    ok(
        "STALL_TIMEOUT = stall_timeout(SEGMENT_SECONDS)" in session_src
        and "def stall_timeout(" in session_src,
        "生产看门狗阈值必须由分片时长推导，禁止写死 60.0",
    )
    ok(
        "stall_timeout," in soak_src
        and "STALL_KILL_SEC = stall_timeout(SEGMENT_SECONDS)" in soak_src
        and "stall_kill_sec = stall_timeout(segment_seconds)" in soak_src,
        "验收工具必须复用同一个 stall_timeout，且长跑按 --segment-seconds 计算",
    )
    ok(
        re.search(r"STALL_KILL_SEC\s*=\s*60\.0|STALL_TIMEOUT\s*=\s*60\.0", session_src + soak_src)
        is None,
        "源码里不许再出现写死的 60.0 看门狗常量",
    )
    # 线路游标不能退化回纯轮转：生产与工具必须共用同一对健康度纯函数。
    ok(
        "def choose_line_index(" in session_src and "def note_line_outcome(" in session_src,
        "选线与健康度更新必须有可离线断言的纯函数",
    )
    ok(
        "choose_line_index(" in session_src
        and "note_line_outcome(" in session_src
        and "choose_line_index(" in soak_src
        and "note_line_outcome(" in soak_src,
        "生产与验收工具都必须走健康度选线，不许一边打分一边纯轮转",
    )
    ok(
        "(line_index + 1) %" not in session_src + soak_src,
        "源码里不许残留 (line_index + 1) % 的纯轮转写法",
    )
    # 虎牙 native FLV 凭据（WUP）：线格式与身份常量必须留在运行时同一层，
    # 空凭据 / 过期凭据 / 坏包一律抛错；默认主路径不许被悄悄换成 native。
    wup_src = read(ROOT / "server" / "api" / "services" / "live_sites" / "wup.py")
    signing_src = read(ROOT / "server" / "api" / "services" / "live_sites" / "signing.py")
    huya_src = read(ROOT / "server" / "api" / "services" / "live_sites" / "sites" / "huya.py")
    ok(
        "def cdn_token_request(" in wup_src
        and "def parse_cdn_token_response(" in wup_src
        and "def token_invalid_at(" in wup_src,
        "WUP 编解码与凭据窗口必须是可离线断言的纯函数",
    )
    ok(
        "from . import wup" in signing_src
        and "HUYA_NATIVE_TARS_UA = wup.NATIVE_TARS_UA" in signing_src
        and "HUYA_TOKEN_APP_ID = wup.TOKEN_APP_ID" in signing_src,
        "签名层不许另抄一份 native 身份常量，必须引用 WUP 模块",
    )
    ok(
        "if status >= 500:" in wup_src and "if status != 200:" in wup_src
        and "raise ValueError" in wup_src,
        "WUP 非 200 / 坏包必须抛错，不能吞掉继续拼线路",
    )
    ok(
        "async def get_native_play_info(" in huya_src
        and "async def get_play_info(" in huya_src
        and huya_src.count("signing.sign_anti_code(") == 1,
        "native 凭据是独立方法：默认主路径不重签，只有 native 才重签",
    )
    ok(
        "if result.code != 0 or not result.token:" in huya_src
        and "if invalid_at <= now_s:" in huya_src
        and "raise StreamUnavailable" in huya_src,
        "空 token 与到手即过期的 token 必须抛 StreamUnavailable，不能出空壳线路",
    )
    ok(
        'if item["format"] != "flv":' in huya_src
        and "native 凭据没有产出任何 FLV 线路" in huya_src,
        "native 凭据只服务 FLV；一条线路都没产出时必须抛错",
    )
    ok(
        "invalid_at = min(invalid_at, bound)" in wup_src
        and "TOKEN_WS_WINDOW_SEC = 300" in wup_src,
        "凭据窗口取 wsTime+300 与 iExpireTime 的较早者，不许延长",
    )
    # 验收工具的 native 凭据开关必须贯穿「首播解析 → 重连 → 报告 → CLI」：
    # 少传一处就会出现「报告写着 native，实际录的是默认凭据」。
    ok(
        "def play_info_call(" in soak_src
        and "get_native_play_info" in soak_src
        and "没有 native 凭据实现" in soak_src,
        "native 凭据必须有独立入口，不支持的平台要炸而不是静默回落",
    )
    ok(
        soak_src.count("play_info_call(site, room, credential_family)") == 2
        and '"credential_family": self.credential_family' in soak_src
        and soak_src.count("args.credential_family") == 2,
        "首播解析与重连都要带凭据族，报告与 CLI 也要如实记下来",
    )
    # 「不替用户录满盘」这条现在落在房间级：全局 auto_record 是总闸（默认可用），
    # 每个房间的 auto_record 默认 False 才是真正的保护。
    state_src = read(ROOT / "server" / "api" / "services" / "live_state.py")
    ok(
        re.search(r"auto_record:\s*bool\s*=\s*False", state_src) is not None,
        "房间级自动录默认关：默认开着等于替用户决定录满盘",
    )
    ok(
        re.search(r"watch:\s*bool\s*=\s*True", state_src) is not None,
        "关注与自动录必须是两个字段，不能再共用一个（历史上就是这么错位的）",
    )
    patrol_src = read(ROOT / "server" / "api" / "services" / "live_patrol.py")
    ok(
        'session_start(room, "", True, True)' in patrol_src,
        "巡检起会话必须显式 record=True / auto=True，不能靠默认值",
    )
    ok(
        'active.get("auto")' in patrol_src,
        "关播只允许停巡检自己起的会话，用户手动开的不能被动",
    )
    bili_src = read(
        ROOT / "server" / "api" / "services" / "live_sites" / "sites" / "bilibili.py"
    )
    ok(
        "API_ROOM_BASE" in bili_src and "async def get_room_status_batch" in bili_src,
        "B站必须实现批量开播态查询，否则巡检只能逐个 +0.6s（20 房间一轮 12 秒）",
    )
    ok(
        "doseq=True" in bili_src and "short_index" in bili_src,
        "批量接口要么用重复参数，且短号必须按 short_id 反查",
    )
    ok(
        "by_room_ids 不是对象" in bili_src,
        "接口结构变了必须抛错退回逐个，不能静默把全部房间判 unknown",
    )
    ok(
        '"refresh_mode": mode' in patrol_src and "STATUS_UNKNOWN" in patrol_src,
        "巡检快照要能分辨批量/逐个，且缺失房间必须填 unknown",
    )

    for item in failed:
        print(f"FAIL  {item}")
    print(f"live-deps asserts: {passed}/{passed + len(failed)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
