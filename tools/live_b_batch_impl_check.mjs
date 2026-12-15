// B 批接线机械守卫（docs/10 §28 / §29 / §30）。
// A 组：改动前就该绿的既有不变量；B 组：B 批新契约——§28 的 AcFun / 网易 CC /
// 酷狗，§29 的 YY / 猫耳 FM / 映客 / 克拉克拉 / 微博，§30 的小红书。
// 纯静态读文件，不启服务、不联网。
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '..');
const read = (p) => fs.existsSync(path.join(ROOT, p)) ? fs.readFileSync(path.join(ROOT, p), 'utf8') : '';
const exists = (p) => fs.existsSync(path.join(ROOT, p));

const B_IDS = ['acfun', 'cc', 'kugoulive'];
// §29 的第二批：五家一次跑通，接线形状与 §28 同构
const B2_IDS = ['yy', 'missevan', 'inke', 'kilakila', 'weibo'];
const siteFile = (id) => `server/api/services/live_sites/sites/${id}.py`;
const probeFile = (id) => `tool/probes/adapters/${id}.py`;
const sampleFile = (id) => `tool/probes/samples/${id}.json`;

const signingPy = read('server/api/services/live_sites/signing.py');
const registryPy = read('server/api/services/live_sites/registry.py');
const recipePy = read('server/api/services/live_sites/site_recipe.py');
const siteIdsPy = read('server/api/services/live_sites/site_ids.py');
const acfunPy = read(siteFile('acfun'));
const ccPy = read(siteFile('cc'));
const kugouPy = read(siteFile('kugoulive'));
const probeInitPy = read('tool/probes/adapters/__init__.py');
const acfunProbePy = read(probeFile('acfun'));
const kugouProbePy = read(probeFile('kugoulive'));
const sitesTest = read('tests/test_live_sites_purelive.py');
const probeTest = read('tests/test_live_probe.py');
const doc10 = read('docs/10_直播观看与录制能力落地方案.md');
const doc11 = read('docs/11_直播P0探针证据.md');
const samples = Object.fromEntries(B_IDS.map((id) => [id, read(sampleFile(id))]));
const samples2 = Object.fromEntries(B2_IDS.map((id) => [id, read(sampleFile(id))]));
const yyPy = read(siteFile('yy'));
const kilakilaPy = read(siteFile('kilakila'));

let A = 0, B = 0;
const failed = [];
function ok(group, label, condition) {
  if (condition) { group === 'A' ? A++ : B++; }
  else failed.push(`${group}: ${label}`);
}

// ---------------- A 组：既有不变量（改前全绿） ----------------
ok('A', 'A 批 5 家仍在注册表',
  ['bilibili', 'douyu', 'huya', 'douyin', 'kuaishou'].every((id) => registryPy.includes(`"${id}"`)));
ok('A', 'A 批 5 份样本仍是 media_first_byte',
  ['bilibili', 'douyu', 'huya', 'douyin', 'kuaishou']
    .every((id) => read(sampleFile(id)).includes('"probe_status": "media_first_byte"')));
ok('A', '通用接入骨架仍在（SiteRecipe）', recipePy.includes('class SiteRecipe') && recipePy.includes('def capabilities'));
ok('A', '注册工厂仍是唯一注册点', registryPy.includes('def register_defaults'));
ok('A', '主干零平台分支（不含 if platform ==）',
  !read('server/api/services/live_sites/__init__.py').includes('if platform =='));
ok('A', '三态常量齐全', read('server/api/services/live_sites/base.py').includes('STATUS_UNKNOWN'));
ok('A', '探针样本目录仍受 fixtures 守卫约束',
  read('tool/checks/check_live_fixtures.py').includes('VALID_STATUSES'));
ok('A', 'docs/10 §26 / §27 仍在', /^## 26 /m.test(doc10) && /^## 27 /m.test(doc10));

// ---------------- B 组：B 批新契约 ----------------
ok('B', 'B 批三家都注册了适配器',
  B_IDS.every((id) => registryPy.includes(`registry.register("${id}"`)));
ok('B', 'B 批三家都有接入骨架清单',
  B_IDS.every((id) => recipePy.includes(`"${id}": SiteRecipe(`)));
ok('B', 'B 批三家都有运行时适配器文件', B_IDS.every((id) => exists(siteFile(id))));
ok('B', 'B 批三家都有探针适配器文件', B_IDS.every((id) => exists(probeFile(id))));
ok('B', 'B 批三家都有脱敏样本', B_IDS.every((id) => exists(sampleFile(id))));
ok('B', 'B 批三家样本都是 media_first_byte',
  B_IDS.every((id) => samples[id].includes('"probe_status": "media_first_byte"')));
ok('B', '探针注册表挂上三家',
  B_IDS.every((id) => probeInitPy.includes(`"${id}":`)));

// P0 清单顺序必须与 PLATFORM_SPECS 一致（registry.implemented_ids 按清单返回）
const specsOrder = [...read('server/api/services/live_sites/site_ids.py')
  .matchAll(/^    \("([a-z0-9]+)", "/gm)].map((m) => m[1]);
const p0Block = siteIdsPy.match(/P0_MEDIA_FIRST_BYTE: tuple\[str, \.\.\.\] = \(\n([\s\S]*?)\n\)/);
const p0Order = p0Block ? [...p0Block[1].matchAll(/"([a-z0-9]+)"/g)].map((m) => m[1]) : [];
ok('B', 'P0 清单按 PLATFORM_SPECS 顺序排列',
  p0Order.length >= 8 && JSON.stringify(p0Order) === JSON.stringify(specsOrder.filter((id) => p0Order.includes(id))));

// AcFun：匿名会话 + result 11 重登 + hidden 过滤 + 空线路抛错
ok('B', 'AcFun 先取匿名会话再 startPlay',
  acfunPy.includes('ACFUN_VISITOR_API') && acfunPy.includes('acfun.api.visitor_st'));
ok('B', 'AcFun 会话带 _did 设备号', acfunPy.includes('_did=') && /def acfun_device_id\(/.test(signingPy));
ok('B', 'AcFun 设备号是 web_ + 16 位小写字母数字',
  signingPy.includes('"web_" +') && signingPy.includes('_ACFUN_DID_ALPHABET')
  && signingPy.includes('for _ in range(16)'));
ok('B', 'AcFun result 11 丢缓存重登一次',
  acfunPy.includes('if result == "11"') && acfunPy.includes('force=True'));
ok('B', 'AcFun 丢掉 hidden 线路', signingPy.includes('rep.get("hidden") is True'));
ok('B', 'AcFun 空线路抛 StreamUnavailable',
  acfunPy.includes('raise StreamUnavailable("acfun: startPlay 未给出可用线路")'));

// 网易 CC：三段式 + 状态只认 1/0 + 线路去重 + 档位未确认
ok('B', 'CC 走 anchor → channel 两跳',
  ccPy.includes('CC_ANCHOR_LIVES_API') && ccPy.includes('CC_CHANNEL_API'));
ok('B', 'CC 状态只认 1 在播 / 0 关播', signingPy.includes('return {"status": "", "reason": "live/channel 没有该房间"}')
  && signingPy.includes('elif str(status) == "0":'));
ok('B', 'CC 无 channel 时判 unknown 不猜关播', ccPy.includes('STATUS_UNKNOWN') && ccPy.includes('证据不足'));
ok('B', 'CC 两条地址去重', signingPy.includes('if not url or url in seen:'));
ok('B', 'CC 档位未确认如实标记', ccPy.includes('quality_unconfirmed=bool(quality_id)'));

// 酷狗：状态硬证据 + status!=1 空线路 + 先 FLV 后 HLS + 字段名正确
ok('B', '酷狗 liveType=-1 判关播', signingPy.includes('if str(live_type) == "-1":'));
ok('B', '酷狗有 liveSessionId 判在播', signingPy.includes('elif session:'));
ok('B', '酷狗主播名取 nickName 而不是 nick',
  signingPy.includes('info.get("nickName")') && !/info\.get\("nick"\)/.test(signingPy));
ok('B', '酷狗标题取 publicMesg（无独立标题字段）', signingPy.includes('info.get("publicMesg")'));
ok('B', '酷狗 streamaddr status!=1 返回空线路',
  signingPy.includes('if not isinstance(data, dict) or str(data.get("status")) != "1":'));
ok('B', '酷狗先 FLV 后 HLS', signingPy.includes('for flv_only in (True, False):'));
ok('B', '酷狗发现房间要确认在播',
  kugouProbePy.includes('room_is_live') && kugouProbePy.includes('return rid if room_is_live(info) else ""'));

// 离线断言覆盖三家
ok('B', '离线断言覆盖 AcFun / CC / 酷狗',
  sitesTest.includes('def test_acfun') && sitesTest.includes('def test_cc_')
  && sitesTest.includes('def test_kugoulive_') && sitesTest.includes('def test_kugou_pure_functions'));
ok('B', '探针层断言覆盖酷狗发现逻辑', probeTest.includes('def test_kugoulive_probe_confirms_room_is_live_before_probing'));
ok('B', '探针层无重复测试定义（同名会互相覆盖）',
  ['test_acfun_probe_opens_visitor_session_before_start_play',
    'test_acfun_probe_reports_parse_failed_without_touching_media']
    .every((name) => (probeTest.match(new RegExp(`def ${name}\\(`, 'g')) || []).length === 1));

// 文档落点
ok('B', 'docs/10 记录 §28 B 批接线', /^## 28 /m.test(doc10) && doc10.includes('### 28.5 酷狗直播'));
ok('B', 'docs/11 记录 B 批已接平台', doc11.includes('AcFun') && doc11.includes('酷狗直播'));
ok('B', 'docs/10 写清酷狗无独立标题字段', doc10.includes('没有独立的房间标题字段'));

// ---------------- §29：第二批五家（YY / 猫耳 / 映客 / 克拉克拉 / 微博） ----------------
ok('B', '§29 五家都注册了适配器',
  B2_IDS.every((id) => registryPy.includes(`registry.register("${id}"`)));
ok('B', '§29 五家都有接入骨架清单',
  B2_IDS.every((id) => recipePy.includes(`"${id}": SiteRecipe(`)));
ok('B', '§29 五家都有运行时适配器文件', B2_IDS.every((id) => exists(siteFile(id))));
ok('B', '§29 五家都有探针适配器文件', B2_IDS.every((id) => exists(probeFile(id))));
ok('B', '§29 五家都有脱敏样本', B2_IDS.every((id) => exists(sampleFile(id))));
ok('B', '§29 五家样本都是 media_first_byte',
  B2_IDS.every((id) => samples2[id].includes('"probe_status": "media_first_byte"')));
ok('B', '探针注册表挂上 §29 五家',
  B2_IDS.every((id) => probeInitPy.includes(`"${id}":`)));
ok('B', 'P0 清单扩到 16 家',
  p0Order.length === 16 && B2_IDS.every((id) => p0Order.includes(id)) && p0Order.includes('xiaohongshu'));

// YY：JSON 原文正文 + data:null 读房间页 + 回落 HLS 标未确认
ok('B', 'YY stream-manager 走 JSON 原文通道',
  yyPy.includes('content=json.dumps') && !yyPy.includes('data=json.dumps'));
ok('B', 'YY 正文声明 text/plain',
  signingPy.includes('"Content-Type": "text/plain;charset=UTF-8"'));
ok('B', 'YY data:null 时读房间页而不是猜关播',
  yyPy.includes('await self._room_page(room_id)') && signingPy.includes('yycom_404'));
ok('B', 'YY 房间页 404 / 无 pageInfo 判 unknown',
  signingPy.includes('return {"status": "", "reason": "房间页是 404 页，频道不存在"}')
  && signingPy.includes('return {"status": "", "reason": "房间页没有 pageInfo"}'));
ok('B', 'YY 回落手机 HLS 时标档位未确认',
  yyPy.includes('quality_unconfirmed=True') && yyPy.includes('YY_MOBILE_HLS'));

// 猫耳：状态只认 open 1/0 + FLV 先行 + 媒体域名白名单
ok('B', '猫耳 status.open 只认 1 在播 / 0 关播',
  signingPy.includes('elif opened == 0:') && signingPy.includes('status = "live"'));
ok('B', '猫耳先 FLV 后 HLS',
  signingPy.includes('for protocol, key in (("flv", "flv_pull_url"), ("hls", "hls_pull_url"))'));
ok('B', '猫耳媒体地址限定 *.bilivideo.com',
  signingPy.includes('MISSEVAN_MEDIA_HOST_SUFFIX = ".bilivideo.com"')
  && signingPy.includes('parsed.hostname.endswith(MISSEVAN_MEDIA_HOST_SUFFIX)'));

// 微博：回放不算在播 + 受限如实说明 + 标题还原 HTML 实体
ok('B', '微博 status 3（回放）与 5（结束）都算不在播',
  signingPy.includes('elif state in (3, 5):'));
ok('B', '微博 play_switch=0 如实说明拿不到地址',
  signingPy.includes('access == "disabled"') && signingPy.includes('play_switch=0'));
ok('B', '微博 watch_limit 非 0 视为观看受限',
  signingPy.includes('elif limit != 0:') && signingPy.includes('watch_limit={limit}'));
ok('B', '微博标题还原 HTML 实体',
  signingPy.includes('html_module.unescape'));

// 映客：只有 1099999920 算关播 + 原画在前 + liveid 校验
ok('B', '映客只有 1099999920 才算关播',
  signingPy.includes('if code == INKE_NO_LIVE_CODE:'));
ok('B', '映客即构原画排在网宿 H.264 前',
  signingPy.includes('("/flv", _inke_pull_url(live.get("stream_multi_addr")')
  || signingPy.includes('_inke_pull_url(live.get("stream_multi_addr")'));
ok('B', '映客线路地址必须属于本场直播',
  signingPy.includes('f"/inkemain/{live_id}_0_en.flv"') && signingPy.includes('f"/live/{live_id}_t.flv"'));

// 克拉克拉：路由字段判空播 + 5201/5966 + auth_key + 付费不播
ok('B', '克拉克拉 liveCard 只有路由字段即没在播',
  signingPy.includes('_KILAKILA_ROUTING_KEYS') && signingPy.includes('set(card) <= _KILAKILA_ROUTING_KEYS'));
ok('B', '克拉克拉区分「没有这场」与「历史回放」',
  signingPy.includes('if code == KILAKILA_NO_ROOM_CODE:') && signingPy.includes('if code == KILAKILA_REPLAY_CODE:'));
ok('B', '克拉克拉线路必须带 auth_key',
  signingPy.includes('if not match or not match.group(1):'));
ok('B', '克拉克拉付费直播不播放',
  kilakilaPy.includes('付费直播，拿不到线路'));

// 离线断言与文档落点
ok('B', '离线断言覆盖 §29 五家',
  ['def test_yy_', 'def test_missevan_', 'def test_weibo_', 'def test_inke_', 'def test_kilakila_']
    .every((name) => sitesTest.includes(name)));
ok('B', '探针层断言覆盖 §29 五家',
  ['test_missevan_probe', 'test_weibo_probe', 'test_inke_probe', 'test_kilakila_probe', 'test_yy_probe']
    .every((name) => probeTest.includes(name)));
ok('B', 'docs/10 记录 §29 与踩坑',
  /^## 29 /m.test(doc10) && doc10.includes('### 29.4 这轮踩到的坑')
  && doc10.includes('### 29.5 变异与回归'));
// 只认「累计 N/N」这种累计口径，避开表格里无关的变异条数（如 `tmp/live_p0_mutation.cjs` 15/15）。
// 累计口径的断言统一放在 §30 末尾（16/16），这里不再重复钉 §29 时的 15/15。

// ---------------- §30：小红书（分享页 hydration，没有公开目录） ----------------
const xhsPy = read(siteFile('xiaohongshu'));
const xhsProbePy = read(probeFile('xiaohongshu'));
ok('B', '§30 小红书注册了适配器', registryPy.includes('registry.register("xiaohongshu"'));
ok('B', '§30 小红书有接入骨架清单', recipePy.includes('"xiaohongshu": SiteRecipe('));
ok('B', '§30 小红书有运行时适配器 / 探针 / 样本',
  exists(siteFile('xiaohongshu')) && exists(probeFile('xiaohongshu')) && exists(sampleFile('xiaohongshu')));
ok('B', '§30 小红书样本是 media_first_byte',
  read(sampleFile('xiaohongshu')).includes('"probe_status": "media_first_byte"'));
ok('B', '探针注册表挂上小红书', probeInitPy.includes('"xiaohongshu":'));
// 页面解析：hydration 标记 + 裸 undefined 只换字符串外 + 状态自洽
ok('B', '小红书解析 hydration 的 __INITIAL_STATE__',
  signingPy.includes('XHS_STATE_MARKER = "window.__INITIAL_STATE__="')
  && signingPy.includes('def xhs_live_stream('));
ok('B', '小红书只把字符串外的裸 undefined 换成 null',
  signingPy.includes('def _xhs_strip_undefined(') && signingPy.includes('elif source.startswith("undefined", index):'));
ok('B', '小红书 status 与 liveStatus 必须自洽',
  signingPy.includes('if code == 2 and live_status != "success":')
  && signingPy.includes('if code == 3 and live_status != "end":'));
ok('B', '小红书「未找到直播间」不当关播',
  signingPy.includes('return {"status": "", "reason": message or "分享页 pageStatus=error"}'));
ok('B', '小红书受限 / 观看条件不明都不给线路',
  signingPy.includes('def _xhs_restriction(') && signingPy.includes('elif access == "":')
  && xhsPy.includes('raise StreamUnavailable(f"xiaohongshu: {reason}")'));
ok('B', '小红书线路限定 *.xhscdn.com 且路径是本场',
  signingPy.includes('XHS_MEDIA_HOST_SUFFIX = ".xhscdn.com"')
  && signingPy.includes('if parsed.path not in (f"/live/{room_id}.flv", f"/live/{room_id}.m3u8"):'));
ok('B', '小红书同一编码内 FLV 先于 HLS',
  signingPy.includes('order = {("h264", "flv"): 0, ("h264", "hls"): 1, ("h265", "flv"): 2, ("h265", "hls"): 3}'));
ok('B', '小红书探针按移动 UA 取页（桌面页是 pending）',
  xhsProbePy.includes('HEADERS = {**DEFAULT_HEADERS, "Referer": ORIGIN + "/", "User-Agent": UA}'));
ok('B', '离线断言与探针断言覆盖小红书',
  sitesTest.includes('def test_xiaohongshu_') && probeTest.includes('test_xiaohongshu_probe'));
ok('B', 'docs/10 记录 §30 与踩坑',
  /^## 30 /m.test(doc10) && doc10.includes('### 30.4 这轮踩到的坑'));
ok('B', 'docs/11 记到 16/16',
  doc11.includes('累计 16/16。') && doc11.includes('累计 16/16）'));

// ---- §31 长跑 + 并发验收（W12）
const soakPy = read('tool/soak/live_soak.py');
const soakTest = read('tests/test_live_soak.py');
const liveProbePy = read('tool/probes/live_probe.py');
const probeBasePy = read('tool/probes/adapters/base.py');
ok('B', '长跑验收在 tool/soak，不塞进探针包',
  exists('tool/soak/live_soak.py') && !exists('tool/probes/live_soak.py'));
ok('B', '长跑复用生产录制参数与合并逻辑',
  soakPy.includes('build_segment_argv(') && soakPy.includes('LiveRecorder')
  && soakPy.includes('next_segment_number('));
ok('B', '长跑按生产口径重连（live_errors 分类 + reconnect_max）',
  soakPy.includes('from api.services.live_errors import primary as classify_log')
  && soakPy.includes('reconnect_max'));
ok('B', '覆盖率按墙钟算，不拿 PTS 时长顶替',
  soakPy.includes('result.coverage_sec = round(ordered[-1][0] - started, 1)')
  && soakPy.includes('interruptions'));
ok('B', '长跑报告落盘前过脱敏闸门',
  soakPy.includes('redact_report(report)'));
ok('B', '分片只认生产命名',
  soakPy.includes('_SEGMENT_NAME_RE = re.compile(r"^seg_(\\d{5})\\.ts$")'));
ok('B', '批次遇到没有适配器的平台如实标注而不是崩',
  probeBasePy.includes('STATUS_NOT_IMPLEMENTED')
  && liveProbePy.includes('PROBE_ADAPTERS.get(platform)'));
ok('B', '离线断言把长跑口径钉住',
  soakTest.includes('def test_judge_uses_wall_clock_coverage_not_pts_duration')
  && soakTest.includes('def test_ready_segments_skips_zero_byte_files'));
ok('B', 'docs/10 记录 §31 与工具位置',
  /^## 31 /m.test(doc10) && doc10.includes('tool/soak/live_soak.py'));

const total = A + B + failed.length;
console.log(`A(既有不变量) ${A} 绿`);
console.log(`B(新契约)     ${B}/${B + failed.filter((x) => x.startsWith('B:')).length} 绿`);
for (const line of failed) console.log(`  FAIL ${line}`);
if (failed.length) process.exitCode = 1;
void total;
