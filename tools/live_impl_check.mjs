/* 直播实现层机械守卫（纯静态，不启服务、不联网）。
   用法：node tools/live_impl_check.mjs [--root <影子根>] [--quiet]
   约束来源：docs/10 §12 / §17.8 I4 / §18。 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const TOOLS_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const argv = process.argv.slice(2);
function arg(name, def) {
  const i = argv.indexOf(name);
  return i >= 0 ? argv[i + 1] : def;
}
const ROOT = path.resolve(arg('--root', TOOLS_ROOT));
const quiet = argv.includes('--quiet');
const checks = [];
function ok(name, cond, detail) {
  checks.push({ name, pass: !!cond, detail: detail || '' });
}
function read(rel) {
  try {
    return fs.readFileSync(path.join(ROOT, rel), 'utf8');
  } catch {
    return '';
  }
}

const nav = read('webui/src/lib/nav.ts');
const rail = read('webui/src/components/layout/NavRail.tsx');
const app = read('webui/src/App.tsx');
const settingsPage = read('webui/src/components/settings/SettingsPage.tsx');
const stepper = read('webui/src/components/ui/stepper.tsx');
const api = read('webui/src/lib/api.ts');
const hooks = read('webui/src/hooks/useLive.ts');
const i18nIndex = read('webui/src/i18n/index.ts');
const siteIds = read('server/api/services/live_sites/site_ids.py');
const registrySrc = read('server/api/services/live_sites/registry.py');
const state = read('server/api/services/live_state.py');
const patrolPy = read('server/api/services/live_patrol.py');
const biliPy = read('server/api/services/live_sites/sites/bilibili.py');
const routerPy = read('server/api/routers/live.py');
const routerInit = read('server/api/routers/__init__.py');
const mainPy = read('server/api/main.py');
const doc = read('docs/10_直播观看与录制能力落地方案.md');
const prototype = read('docs/prototypes/live-workbench.html');

/* ---- 菜单与路由（I4） ---- */
const tabBlock = nav.match(/export const APP_TABS: AppTab\[\] = \[([\s\S]*?)\]/);
const tabCount = tabBlock ? (tabBlock[1].match(/'[^']+'/g) || []).length : 0;
ok('AppTab 含 live / live-settings', /\| 'live'/.test(nav) && /\| 'live-settings'/.test(nav));
ok('APP_TABS 恰为 17 项（原 15 + 直播 2）', tabCount === 17, 'count=' + tabCount);
ok('NavRail 采集组有「直播」', rail.includes("tab: 'live',"));
ok('NavRail 系统组末尾有「直播设置」', rail.includes("tab: 'live-settings',"));
ok('平台配置在直播设置之前', rail.indexOf("tab: 'platform-config'") < rail.indexOf("tab: 'live-settings'"));
ok('App.tsx 两个 lazy 页面', /const LivePage = lazy\(/.test(app) && /const LiveSettingsPage = lazy\(/.test(app));
ok('App.tsx 两个渲染分支', /tab === 'live' &&/.test(app) && /tab === 'live-settings' &&/.test(app));
ok('LivePage 有独立设置页入口', /onGoLiveSettings=\{\(\) => handleTabChange\('live-settings'\)\}/.test(app));
ok('三语言 nav.live / nav.liveSettings', ['zh-CN', 'en-US', 'ko-KR'].every((lang) => {
  const raw = read('webui/src/i18n/locales/' + lang + '/common.json');
  if (!raw) return false;
  const j = JSON.parse(raw);
  return j.nav && j.nav.live && j.nav.liveSettings;
}));
ok('i18n 注册 live namespace', ['zhLive', 'enLive', 'koLive'].every((key) => i18nIndex.includes(key)));

/* ---- 共享 Stepper，不复制实现 ---- */
ok('SettingsPage 不再自带 Stepper', !settingsPage.includes('function Stepper'));
ok('SettingsPage 引用共享 Stepper', settingsPage.includes("import { Stepper } from '@/components/ui/stepper'"));
ok('SettingsPage 不新增直播录制分区（I4）', !settingsPage.includes('直播录制'));
ok('共享 Stepper 已导出', stepper.includes('export function Stepper'));

/* ---- 三语言页面文案 ---- */
function flatten(obj, prefix = '') {
  return Object.entries(obj).flatMap(([key, value]) => {
    const full = prefix ? prefix + '.' + key : key;
    return value && typeof value === 'object' ? flatten(value, full) : [full];
  });
}
const localeKeys = ['zh-CN', 'en-US', 'ko-KR'].map((lang) => {
  const raw = read('webui/src/i18n/locales/' + lang + '/live.json');
  return raw ? flatten(JSON.parse(raw)).sort().join('|') : '';
});
ok('live.json 三语言键集合一致', localeKeys[0] !== '' && localeKeys[0] === localeKeys[1] && localeKeys[1] === localeKeys[2]);
ok('live.json 含关键文案键', ['settings.title', 'workbench.title', 'common.p0Pending'].every((key) => localeKeys[0].includes(key)));

/* ---- API 契约 ---- */
ok('api.ts 注册 liveApi', api.includes('export const liveApi = {'));
ok('liveApi 覆盖 settings/platforms/rooms/sessions', ['getSettings', 'getPlatforms', 'getRooms', 'getSessions'].every((m) => api.includes(m + ':')));
ok('hooks 解包 AxiosResponse', (hooks.match(/const \{ data \} = await liveApi\./g) || []).length >= 4);

/* ---- 后端契约与「不伪造」红线 ---- */
const specRows = (siteIds.match(/^\s*\("[a-z0-9]+", /gm) || []).length;
ok('平台清单恰 35 项', specRows === 35, 'rows=' + specRows);
ok('分组 18 / 16 / 1', (siteIds.match(/GROUP_DOMESTIC\)/g) || []).length === 18 && (siteIds.match(/GROUP_OVERSEAS\)/g) || []).length === 16 && (siteIds.match(/GROUP_IPTV\)/g) || []).length === 1);
ok('注册表只注册 P0 验证过的平台', registrySrc.includes('def register_defaults') && registrySrc.includes('P0_MEDIA_FIRST_BYTE') === false && siteIds.includes('P0_MEDIA_FIRST_BYTE'));
ok('主干无 if platform == 分支', [routerPy, state, read('server/api/services/live_sites/registry.py'), read('server/api/services/live_sites/site_ids.py'), read('server/api/services/live_relay.py'), read('server/api/services/live_session.py'), read('server/api/services/live_errors.py')].every((s) => !/if platform ==/.test(s)));
ok('HLS 端点走中继而非返回 501', routerPy.includes('live_relay.relay') && !routerPy.includes('status_code=501'));
ok('HLS 端点不接受 url 入参', !/def local_hls\([^)]*url/.test(routerPy));
ok('start_session 委托给会话管理器', routerPy.includes('live_session.start') && !routerPy.includes('"code": "p0_pending"'));
ok('会话管理器按配额派发且不打断在跑', read('server/api/services/live_session.py').includes('def apply_settings') && read('server/api/services/live_session.py').includes('ACTIVE_STATES'));
ok('录制只 -c copy', read('server/api/services/live_session.py').includes('BANNED_CODEC_ARGS'));
ok('房间状态为 pending_p0', state.includes('STATUS_PENDING_P0 = "pending_p0"'));

/* ---- P2 观看链路：页内播放器与推送 ---- */
const livePlayer = read('webui/src/components/live/LivePlayer.tsx');
const liveStream = read('webui/src/hooks/useLiveStream.ts');
ok('LivePage 挂载真实播放器', read('webui/src/components/live/LivePage.tsx').includes('<LivePlayer'));
ok('播放器用 hls.js', livePlayer.includes("from 'hls.js'") && livePlayer.includes('Hls.isSupported()') && livePlayer.includes('new Hls(') && livePlayer.includes('attachMedia('));
ok('播放器取同源中继地址', livePlayer.includes('/live/hls/') && livePlayer.includes('index.m3u8'));
ok('播放器不含上游直连地址', !/https?:\/\/[^'"\s]*(flv|m3u8)/.test(livePlayer));
ok('播放器贴 live edge', livePlayer.includes('liveSyncDurationCount'));
ok('Safari 原生 HLS 兜底', livePlayer.includes("application/vnd.apple.mpegurl"));
ok('useLiveStream 订阅 /ws/live', liveStream.includes("'/ws/live'"));
ok('useLiveStream 有退避重连', liveStream.includes('RECONNECT_MAX_MS') && liveStream.includes('scheduleReconnect'));
ok('WS 帧形状与 /sessions 一致（全量快照）', liveStream.includes("frame.type !== 'live_snapshot'") && liveStream.includes('setQueryData(LIVE_QUERY_KEYS.sessions'));
ok('推送连上后停轮询', read('webui/src/hooks/useLive.ts').includes('streamConnected ? false : 5_000'));
ok('不再残留 P2 占位文案', !['zh-CN', 'en-US', 'ko-KR'].some((lang) => read('webui/src/i18n/locales/' + lang + '/live.json').includes('playerFlvDirect')));
ok('hls.js 已入依赖', read('webui/package.json').includes('"hls.js"'));

/* ---- 只看不录（默认）：录制必须是显式开关 ---- */
const sessionPy = read('server/api/services/live_session.py');
const livePage = read('webui/src/components/live/LivePage.tsx');
const liveTypes = read('webui/src/types/live.ts');
const liveApiSrc = read('webui/src/lib/api.ts');
ok('会话 record 标志默认 False', /\brecord: bool = False/.test(sessionPy));
ok('start() 的 record 参数默认 False', /async def start\(\s*self,\s*room: Dict\[str, Any\],\s*quality_id: str = "",\s*record: bool = False/.test(sessionPy));
ok('路由 StartSessionRequest.record 默认 False', /\brecord: bool = False/.test(routerPy));
ok('路由把 record 透传给会话', /live_session\.start\(\s*room, request\.quality_id or "", record=bool\(request\.record\)/.test(routerPy));
ok('watched 是终态', sessionPy.includes('STATUS_WATCHED = "watched"') && /TERMINAL_STATES = frozenset\(\s*\{[^}]*STATUS_WATCHED/.test(sessionPy));
ok('只看不录不 concat：定稿分支以 record 为前提', /if record\.record and record\.segments > 0/.test(sessionPy));
ok('只看不录收尾清分片目录', /if not record\.record and record\.segment_dir and record\.status in TERMINAL_STATES:\s*\n\s*await self\._discard_watch_segments/.test(sessionPy));
ok('环形回收只删 seg_%05d.ts', sessionPy.includes('_SEGMENT_NAME_RE = re.compile(r"^seg_\\d{5}\\.ts$")') && /def reclaim_watch_segments/.test(sessionPy));
ok('保留片数大于播放列表窗口', /WATCH_KEEP_SEGMENTS = PLAYLIST_WINDOW \+ 3/.test(sessionPy));
ok('续号按最大序号 + 1', /start_number = next_segment_number\(segment_dir\)/.test(sessionPy) && !/start_number = len\(list\(segment_dir\.glob/.test(sessionPy));
ok('清理只动 runtime/live_segments/<sid>', /if root\.parent != base:/.test(sessionPy));
ok('counts 拆分 recording / watching', sessionPy.includes('"recording": recording') && sessionPy.includes('"watching": len(active) - recording'));
// 守的是「房间级默认不录」，不是全局总闸：总闸默认 True 表示功能可用，
// 房间级 auto_record 默认 False 才保证不会替用户录任何东西。
ok('房间级自动录默认关', /auto_record: bool = False/.test(state));
ok('关注与自动录是两个字段', /watch: bool = True/.test(state) && /auto_record: bool = False/.test(state));
ok('旧数据迁移把旧值当关注', /return bool\(item\.get\("auto_record", True\)\), False/.test(state));
ok('开自动录不改关注状态', !/room\.auto_record = bool\(enabled\)\s*\n\s*if room\.auto_record:\s*\n\s*room\.watch = True/.test(state));
ok('巡检入参不看 watch', !/if room\.watch and room\.auto_record/.test(state));
ok('巡检以 record=True auto=True 起会话', /session_start\(room, "", True, True\)/.test(patrolPy));
ok('巡检只停自动起的会话', /active\.get\("auto"\)/.test(patrolPy));
ok('巡检已挂到服务生命周期', /live_patrol\.start_scheduler\(\)/.test(mainPy) && /live_patrol\.stop_scheduler\(\)/.test(mainPy));
ok('巡检在测试环境可关', /MW_LIVE_PATROL/.test(patrolPy));
ok('路由暴露巡检状态与手动触发', /@router\.get\("\/patrol"\)/.test(routerPy) && /@router\.post\("\/patrol\/run"\)/.test(routerPy));
ok('前端自动录开关接独立接口', /\/auto-record`, \{ enabled \}/.test(read('webui/src/lib/api.ts')));
ok('前端关注筛选含自动录房间', /roomFilter === 'watch'\) return room\.watch \|\| room\.auto_record/.test(livePage));
ok('前端起播开关默认关', livePage.includes('const [recordNext, setRecordNext] = useState(false)'));
ok('前端把 record 传进起播请求', livePage.includes('record: recordNext'));
ok('前端开关会话中禁用', /disabled=\{Boolean\(selectedSession\)/.test(livePage));
ok('api.startSession 带 record 默认 false', /startSession: \(roomId: string, qualityId\?: string, record = false\)/.test(liveApiSrc));
ok('LiveSession 类型含 record', /export interface LiveSession[\s\S]{0,400}?record: boolean/.test(liveTypes));
ok('前端认 watched 终态', liveTypes.includes("'watched'"));
ok('三语言都有只看不录文案', ['zh-CN', 'en-US', 'ko-KR'].every((lang) => {
  const raw = read('webui/src/i18n/locales/' + lang + '/live.json');
  if (!raw) return false;
  const j = JSON.parse(raw);
  return Boolean(j.workbench && j.workbench.recordSwitch && j.workbench.recordOff && j.workbench.sessionWatchOnly && j.workbench.statWatching);
}));

ok('路由已注册到 main.py（注释掉不算）', routerInit.includes('from .live import router as live_router') && /^\s*app\.include_router\(live_router, prefix="\/api"\)/m.test(mainPy));

/* ---- 批量开播态巡检（§24） ---- */
ok('B站用现役批量接口 getRoomBaseInfo', /API_ROOM_BASE\s*=\s*"[^"]*getRoomBaseInfo"/.test(biliPy));
ok('B站实现了 RoomRefresher 要求的批量方法', /async def get_room_status_batch/.test(biliPy));
ok('批量 room_ids 用重复参数而非逗号串', /urlencode\(params, doseq=True\)/.test(biliPy) && /"room_ids": chunk/.test(biliPy));
ok('短号按 short_id 反查（否则短号房永远 unknown）', /short_index/.test(biliPy));
ok('批量请求分批，URL 不会无限长', /ROOM_BATCH_SIZE/.test(biliPy) && /range\(0, len\(ordered\), ROOM_BATCH_SIZE\)/.test(biliPy));
ok('接口结构变了要抛错退回逐个，不许静默全 unknown', /by_room_ids 不是对象/.test(biliPy) && /raise ApiChanged/.test(biliPy));
ok('巡检上报走没走批量', /"refresh_mode": mode/.test(patrolPy));
ok('巡检单独统计 unknown，不混进 failed', /"unknown": sum\(1 for s in statuses\.values\(\) if s == STATUS_UNKNOWN\)/.test(patrolPy));
ok('巡检给批量缺失房间填 unknown 而非 offline', /status = str\(raw\.get\(rid\) or STATUS_UNKNOWN\)/.test(patrolPy));
ok('页面能看出批量/逐个', /patrolModeBatch/.test(livePage) && /refresh_mode/.test(livePage));

/* ---- 文档与原型同步 ---- */
ok('方案登记 §18 实现进度', doc.includes('## 18 实现进度'));
ok('方案登记实现守卫命令', doc.includes('node tools/live_impl_check.mjs'));
ok('原型菜单归属未被改坏', prototype.includes('data-view="app-platform-config"') && prototype.includes('>直播设置<'));

const failed = checks.filter((c) => !c.pass);
if (!quiet) {
  checks.forEach((c) => console.log((c.pass ? 'PASS ' : 'FAIL ') + c.name + (c.detail ? '  [' + c.detail + ']' : '')));
}
console.log((quiet ? '' : '\n') + 'live-impl asserts: ' + (checks.length - failed.length) + '/' + checks.length + ' passed');
if (failed.length) {
  console.log('FAILED: ' + failed.map((c) => c.name).join(' | '));
  process.exit(1);
}
