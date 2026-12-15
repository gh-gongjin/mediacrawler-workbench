// 直播链路变异电池（W13 起累积，docs/10 §32–§34）。
//
// 用法：node tool/checks/live_mutation_battery.cjs
// 只写 tmp/ 下的影子副本，交付文件零改动。基线必须全绿，每条变异必须让
// 对应 checker 变红，否则说明断言没把住那条不变量（不是「变异太温和」）。
//
// 两条环境口径（踩过坑，别改回去）：
// - 锚点一律是不含换行的单行串（源码是 CRLF，带 \n 的锚点会失配）；
// - 每次 pytest 给一个 **OS temp 下的全新空根**。默认根累积上百个旧
//   pytest-N 目录会被 safe-delete 守卫拦成「测试全过但 exit=1」；把根改到
//   项目内更会出现大量假 F。用官方 PYTEST_DEBUG_TEMPROOT，不要用
//   --basetemp（会让 tmp_path_factory 用例全体 fixture error）。
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..', '..');
const PY = path.join(ROOT, '.venv', 'Scripts', 'python.exe');
const STAMP = new Date().toISOString().replace(/[:.]/g, '-');
const MUT = path.join(ROOT, 'tmp', 'live_mutation_battery', STAMP);

const DIRS = ['tool', 'server', 'tests'];

function copyBase() {
  for (const rel of DIRS) {
    const dst = path.join(MUT, rel);
    fs.mkdirSync(dst, { recursive: true });
    fs.cpSync(path.join(ROOT, rel), dst, { recursive: true });
  }
}

// 带 STAMP：复用固定根会撞上上次电池留下的 pytest-of-zhcx/garbage-*，
// pytest 启动时一次清掉上百个文件，被 safe-delete 拦成「全过但 exit=1」。
const TEMP_BASE = path.join(os.tmpdir(), 'pytest-w15-mutation', STAMP);
fs.mkdirSync(TEMP_BASE, { recursive: true });
let tempSeq = 0;

function run(cmd, args) {
  const tempRoot = path.join(TEMP_BASE, 'r' + (++tempSeq));
  fs.mkdirSync(tempRoot, { recursive: true });
  const r = spawnSync(cmd, args, {
    cwd: MUT,
    encoding: 'utf8',
    timeout: 300000,
    env: { ...process.env, PYTEST_DEBUG_TEMPROOT: tempRoot },
  });
  return {
    code: r.status,
    spawnError: r.error ? r.error.message : '',
    signal: r.signal || '',
    out: (r.stdout || '') + (r.stderr || ''),
  };
}

const PYTEST = (file) => run(PY, ['-m', 'pytest', file, '-q', '-p', 'no:cacheprovider']);
const CHECKERS = {
  sites: () => PYTEST('tests/test_live_sites_purelive.py'),
  recovery: () => PYTEST('tests/test_live_session_recovery.py'),
  health: () => PYTEST('tests/test_live_line_health.py'),
  probe: () => PYTEST('tests/test_live_probe.py'),
  soak: () => PYTEST('tests/test_live_soak.py'),
  wup: () => PYTEST('tests/test_live_huya_wup.py'),
  // 机械守卫也进电池：静态不变量（分层、单一来源、不许退化成纯轮转）
  // 光靠运行时断言抓不到，必须让「改回旧写法」当场变红。
  deps: () => run(PY, ['tool/checks/check_live_deps.py']),
};

const SIGNING = 'server/api/services/live_sites/signing.py';
const HUYA = 'server/api/services/live_sites/sites/huya.py';
const SESSION = 'server/api/services/live_session.py';
const BASE = 'tool/probes/adapters/base.py';
const KS = 'tool/probes/adapters/kuaishou.py';
const SOAK = 'tool/soak/live_soak.py';
const WUP = 'server/api/services/live_sites/wup.py';

const CASES = [
  // ---- 虎牙媒体参数：codec / ratio
  { name: 'M01 媒体 query 不再补 codec=264', checker: 'sites', file: SIGNING,
    from: '    query = text if re.search(r"(^|&)codec=", text) else f"{text}&codec={HUYA_MEDIA_CODEC}"',
    to: '    query = text' },
  { name: 'M02 源画质也保留接口带的 ratio', checker: 'sites', file: SIGNING,
    from: '        if not replaced and rate > 0:', to: '        if not replaced:' },
  { name: 'M03 拉流 UA 退回浏览器 UA', checker: 'sites', file: SIGNING,
    from: '    return {"user-agent": HUYA_MEDIA_UA, "origin": HUYA_ORIGIN, "referer": referer}',
    to: '    return {"user-agent": HUYA_PROFILE_UA, "origin": HUYA_ORIGIN, "referer": referer}' },
  { name: 'M04 拉流 Referer 退回站点根', checker: 'sites', file: SIGNING,
    from: '    referer = f"{HUYA_ORIGIN}/{room}" if room else HUYA_ORIGIN + "/"',
    to: '    referer = HUYA_ORIGIN + "/"' },
  { name: 'M05 HLS 线路被写成 .flv 后缀', checker: 'sites', file: SIGNING,
    from: '    suffix = str(line.get("suffix") or ("m3u8" if line.get("format") == "hls" else "flv")).lstrip(".")',
    to: '    suffix = "flv"' },

  // ---- 虎牙状态判定：不猜、也不漏
  { name: 'M06 REPLAY 当成在播', checker: 'sites', file: SIGNING,
    from: '    "REPLAY": "replay",', to: '    "REPLAY": "live",' },
  { name: 'M07 读不懂的 liveStatus 判成 offline', checker: 'sites', file: SIGNING,
    from: '    state = _HUYA_LIVE_STATUS.get(raw_state, "")', to: '    state = _HUYA_LIVE_STATUS.get(raw_state, "offline")' },
  { name: 'M08 不在播也把线路交出去', checker: 'sites', file: SIGNING,
    from: '    lines = _huya_profile_lines(stream) if (state == "live" and stream) else []',
    to: '    lines = _huya_profile_lines(stream) if stream else []' },

  // ---- 虎牙适配器：不许重签、不许只取舍一条
  { name: 'M09 适配器把线路重新签名（真机立刻掉线）', checker: 'sites', file: HUYA,
    from: '            query = signing.huya_media_query(item["anti_code"])',
    to: '            query = signing.huya_media_query(signing.sign_anti_code(item["anti_code"], stream_name=item["stream_name"], uid=item["presenter_uid"], now_ms=self._now_ms()))' },
  { name: 'M10 只取第一条线路（回到 line_at(0) 时代）', checker: 'sites', file: HUYA,
    from: '        for item in parsed["lines"]:', to: '        for item in parsed["lines"][:1]:' },

  // ---- 会话：线路游标 / 健康度（W15）
  { name: 'M11 重连不推游标（原地重试死线）', checker: 'recovery', file: SESSION,
    from: '            record.line_index = choose_line_index(',
    to: '            record.line_index = record.line_index; _ = choose_line_index(' },
  { name: 'M12 游标越界不回绕（直接判无线路）', checker: 'recovery', file: SESSION,
    from: '            record.line_index = 0', to: '            record.line_index = record.lines_total' },
  { name: 'M34 候选只剩下一格（退回纯轮转，健康度白算）', checker: 'health', file: SESSION,
    from: '    order = [(current + step) % total for step in range(1, total)]',
    to: '    order = [(current + 1) % total]' },
  { name: 'M35 熔断过滤被摘掉（坏线继续被轮到）', checker: 'health', file: SESSION,
    from: '    usable = [i for i in order if not _health_of(health, lines[i]).fused]',
    to: '    usable = list(order)' },
  { name: 'M36 指纹带上签名参数（每轮都换身份）', checker: 'health', file: SESSION,
    from: '    raw = f"{getattr(line, \'protocol\', \'\')}|{host}|{getattr(line, \'quality_id\', \'\')}"',
    to: '    raw = str(line.url)' },
  { name: 'M37 签名失败也算线路坏', checker: 'health', file: SESSION,
    from: '    if not retryable or signature_expired:', to: '    if not retryable:' },
  { name: 'M38 跑满一段不清零失败（健康线被误熔断）', checker: 'recovery', file: SESSION,
    from: '                productive=produced >= PRODUCTIVE_RESET_SEGMENTS,',
    to: '                productive=False,' },

  // ---- 会话：无数据看门狗 / 阈值单一来源
  { name: 'M13 卡死原因不留证据', checker: 'recovery', file: SESSION,
    from: '            record.reason = REASON_STALLED', to: '            record.reason = ""' },
  { name: 'M14 看门狗只记原因不踢进程', checker: 'recovery', file: SESSION,
    from: '                handle.terminate()', to: '                pass' },
  { name: 'M15 空目录的推进信号当成「有进展」', checker: 'recovery', file: SESSION,
    from: '        return (-1, 0)', to: '        return (0, 0)' },
  { name: 'M16 卡死不算可重连', checker: 'recovery', file: SESSION,
    from: '            or closed_while_live', to: '            ' },
  { name: 'M19 签名类失败也换线（丢掉一条能用的线）', checker: 'recovery', file: SESSION,
    from: '                avoid_current=not signature_expired,', to: '                avoid_current=True,' },
  { name: 'M31 看门狗阈值写回 60 秒常量', checker: 'recovery', file: SESSION,
    from: '    return seconds * STALL_SEGMENTS', to: '    return 60.0' },

  // ---- 会话：干净 EOF（rc=0 也可能是「被掐」）
  { name: 'M20 干净 EOF 不回查房间（当成流结束收尾）', checker: 'recovery', file: SESSION,
    from: '        if failure is None and not stalled:', to: '        if False:' },
  { name: 'M21 房间已下播也照重连', checker: 'recovery', file: SESSION,
    from: '        return getattr(detail, "status", "") == ROOM_LIVE', to: '        return True' },
  { name: 'M22 状态查询抛错就不再兜住（异常外泄）', checker: 'recovery', file: SESSION,
    from: '        except Exception:  # noqa: BLE001  探一次状态失败不该改变录制结局',
    to: '        except ZeroDivisionError:  # noqa: BLE001' },
  { name: 'M23 预算清零放回 if 里面（用尽那刻再也进不来）', checker: 'recovery', file: SESSION,
    from: '        if retryable and produced >= PRODUCTIVE_RESET_SEGMENTS:',
    to: '        if retryable and record.reconnects < max_reconnect and produced >= PRODUCTIVE_RESET_SEGMENTS:' },
  { name: 'M24 产出按累计最大序号算（每轮都算「有产出」）', checker: 'recovery', file: SESSION,
    from: '        index_before = segment_progress(segment_dir)[0]', to: '        index_before = -1' },
  { name: 'M25 对端关流的原因不留证据', checker: 'recovery', file: SESSION,
    from: '                REASON_UPSTREAM_CLOSED', to: '                ""' },
  { name: 'M29 预算又用总次数（清零后页面数字反而变大）', checker: 'recovery', file: SESSION,
    from: '        if retryable and record.reconnect_streak < max_reconnect:',
    to: '        if retryable and record.reconnects < max_reconnect:' },

  // ---- 验收工具：与生产同口径
  { name: 'M26 工具里「房间还在播」不算可重连', checker: 'soak', file: SOAK,
    from: '    if closed_while_live:', to: '    if False:' },
  { name: 'M27 工具把不可重连的失败也重连', checker: 'soak', file: SOAK,
    from: '    return False, ""', to: '    return True, "unknown"' },
  { name: 'M28 工具的状态回查不看具体值', checker: 'soak', file: SOAK,
    from: '    return getattr(detail, "status", "") == ROOM_LIVE', to: '    return True' },
  { name: 'M30 重连原因汇总把空串也数进去', checker: 'soak', file: SOAK,
    from: '        if kind:', to: '        if True:' },
  { name: 'M32 工具看门狗又抄一份 60 秒常量', checker: 'deps', file: SOAK,
    from: 'STALL_KILL_SEC = stall_timeout(SEGMENT_SECONDS)', to: 'STALL_KILL_SEC = 60.0' },
  { name: 'M33 长跑不按命令行分片时长算阈值', checker: 'soak', file: SOAK,
    from: '    stall_kill_sec = stall_timeout(segment_seconds)', to: '    stall_kill_sec = STALL_KILL_SEC' },
  { name: 'M39 生产与工具不再共用健康度纯函数', checker: 'deps', file: SOAK,
    from: '    note_line_outcome(', to: '    _skip_line_outcome(' },
  { name: 'M43 空线路也当成「能拉」（写空壳）', checker: 'soak', file: SOAK,
    from: '        if play is not None and getattr(play, "lines", None):',
    to: '        if play is not None:' },
  { name: 'M44 候选轮换去掉节流（真机连发招风控）', checker: 'soak', file: SOAK,
    from: 'DISCOVER_ROOM_GAP = 0.8', to: 'DISCOVER_ROOM_GAP = 0' },
  { name: 'M45 候选轮换去掉尝试上限', checker: 'soak', file: SOAK,
    from: 'DISCOVER_MAX_ATTEMPTS = 3', to: 'DISCOVER_MAX_ATTEMPTS = 99' },

  // ---- 快手房间发现 / 候选池（W15）
  { name: 'M17 不看 playUrls（把这一场的 id 当房间号）', checker: 'probe', file: KS,
    edits: [
      { from: '        if not isinstance(item, dict) or not item.get("playUrls"):', to: '        if not isinstance(item, dict):' },
      { from: '        rid = str((author or {}).get("id") or "") if isinstance(author, dict) else ""',
        to: '        rid = str(item.get("id") or "")' },
    ] },
  { name: 'M18 发现接口回非 JSON 时直接抛出去', checker: 'probe', file: KS,
    from: '        except (TypeError, ValueError):', to: '        except ZeroDivisionError:' },
  { name: 'M40 候选池退回单条（首条下播就 no_live_room）', checker: 'probe', file: KS,
    from: 'BOARD_ROOM_LIMIT = 5', to: 'BOARD_ROOM_LIMIT = 1' },
  { name: 'M41 候选池不校验流证据', checker: 'probe', file: KS,
    from: '        if not isinstance(item, dict) or not item.get("playUrls"):',
    to: '        if not isinstance(item, dict):' },
  { name: 'M42 单条发现失败不兜住（炸整批）', checker: 'probe', file: BASE,
    from: '        except Exception:  # noqa: BLE001  单家发现失败不该炸整批',
    to: '        except ZeroDivisionError:  # noqa: BLE001' },

  // ---- 虎牙 WUP native FLV 凭据（W15 / §34）
  { name: 'M46 WUP 包版本退回 2', checker: 'wup', file: WUP,
    from: '        _int(1, WUP_VERSION) + _int(2, 0)', to: '        _int(1, 2) + _int(2, 0)' },
  { name: 'M47 native 身份换成 webh5', checker: 'wup', file: WUP,
    from: 'NATIVE_TARS_UA = "pc_exe&7060000&official"',
    to: 'NATIVE_TARS_UA = "webh5&0.1.0&websocket"' },
  { name: 'M48 iAppId 写成页面 vappid', checker: 'wup', file: WUP,
    from: 'TOKEN_APP_ID = 66', to: 'TOKEN_APP_ID = 10057' },
  { name: 'M49 空 sFlvToken 也照拼线路（写空壳）', checker: 'wup', file: HUYA,
    from: '        if result.code != 0 or not result.token:', to: '        if False:' },
  { name: 'M50 到手即过期的 token 不拦', checker: 'wup', file: HUYA,
    from: '        if invalid_at <= now_s:', to: '        if False:' },
  { name: 'M51 native 凭据也套到 HLS 上', checker: 'wup', file: HUYA,
    from: '            if item["format"] != "flv":', to: '            if False:' },
  { name: 'M52 WUP 非 200 被吞', checker: 'wup', file: WUP,
    from: '    if status != 200:', to: '    if False:' },
  { name: 'M53 native token 不重签（拿模板当凭据）', checker: 'wup', file: HUYA,
    from: '                signed = signing.sign_anti_code(',
    to: '                signed = result.token; _ = signing.sign_anti_code(' },
  { name: 'M54 一条 FLV 都没有也返回成功', checker: 'wup', file: HUYA,
    from: '            raise StreamUnavailable("huya: native 凭据没有产出任何 FLV 线路")',
    to: '            pass' },
  { name: 'M55 凭据窗口取较晚者（可被无限延长）', checker: 'wup', file: WUP,
    from: '        invalid_at = min(invalid_at, bound)',
    to: '        invalid_at = max(invalid_at, bound)' },
  { name: 'M56 空 streamName 也照发 WUP', checker: 'wup', file: WUP,
    from: '    if not stream_name:', to: '    if False:' },
  { name: 'M57 签名层另抄一份凭据窗口', checker: 'wup', file: SIGNING,
    from: '    return wup.token_invalid_at(token, expire_time, received_at)',
    to: '    return received_at + 300.0' },

  // ---- 验收工具的 native 凭据开关（W15 / §34）
  { name: 'M58 native 静默回落成默认凭据（报告骗人）', checker: 'soak', file: SOAK,
    from: '    if credential_family == CREDENTIAL_NATIVE:', to: '    if False:' },
  { name: 'M59 候选解析不带凭据族', checker: 'soak', file: SOAK,
    from: '                play_info_call(site, room, credential_family), RESOLVE_TIMEOUT',
    to: '                site.get_play_info(room), RESOLVE_TIMEOUT' },
  { name: 'M60 报告不记凭据族', checker: 'soak', file: SOAK,
    from: '            "credential_family": self.credential_family,',
    to: '            "credential_family": "",' },
  { name: 'M61 重连丢了凭据族', checker: 'deps', file: SOAK,
    from: '                    play_info_call(site, room, credential_family), RESOLVE_TIMEOUT',
    to: '                    site.get_play_info(room), RESOLVE_TIMEOUT' },
  { name: 'M62 CLI 没把凭据族传进批次', checker: 'deps', file: SOAK,
    from: '            args.credential_family,', to: '            "",' },
];

function apply(c) {
  const target = path.join(MUT, c.file);
  const original = fs.readFileSync(target, 'utf8');
  const edits = c.edits || [{ from: c.from, to: c.to }];
  let text = original;
  for (const e of edits) {
    if (!text.includes(e.from)) {
      throw new Error(`变异锚点不存在: ${c.name} -> ${e.from.slice(0, 60)}`);
    }
    text = text.replace(e.from, e.to);
  }
  fs.writeFileSync(target, text, 'utf8');
  return () => fs.writeFileSync(target, original, 'utf8');
}

function main() {
  fs.rmSync(MUT, { recursive: true, force: true });
  copyBase();

  const base = {};
  for (const key of Object.keys(CHECKERS)) {
    base[key] = CHECKERS[key]();
    if (base[key].code !== 0) {
      console.log(`基线 ${key} 不是绿的，变异电池无意义：`);
      console.log(`  code=${base[key].code} signal=${base[key].signal} spawnError=${base[key].spawnError}`);
      console.log(`  out=${JSON.stringify(base[key].out.slice(-1500))}`);
      return 1;
    }
  }
  console.log('基线全绿：' + Object.keys(CHECKERS).join(' / '));

  let caught = 0;
  const missed = [];
  for (const c of CASES) {
    let restore;
    try {
      restore = apply(c);
      const result = CHECKERS[c.checker]();
      if (result.code !== 0) {
        caught += 1;
        console.log(`caught   ${c.name}`);
      } else {
        missed.push(c.name);
        console.log(`MISSED   ${c.name}  [checker=${c.checker} 仍绿]`);
      }
    } catch (error) {
      missed.push(c.name + ' (锚点缺失/语法错)');
      console.log(`ERROR    ${c.name}  ${error.message}`);
    } finally {
      if (restore) restore();
    }
  }

  console.log(`\nLive mutation battery: ${caught}/${CASES.length} caught`);
  if (missed.length) {
    console.log('未被抓到: ' + missed.join(' | '));
    return 1;
  }
  return 0;
}

process.exit(main());
