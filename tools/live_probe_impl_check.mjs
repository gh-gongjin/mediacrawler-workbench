/* 平台探针巡检（docs/10 §25）机械守卫：纯静态，不启服务、不联网。
   用法：node tools/live_probe_impl_check.mjs [--root <影子根>] [--quiet]

   两组断言：
   A 既有不变量 —— 改动前后都必须绿，防止「补探针」把开播巡检/三语言改坏；
   B 新能力契约 —— 落地前预期红（这就是离线断言基线），落地后必须全绿。

   静态守卫只能证明「代码里有这段契约」，行为证据由
   tests/test_live_probe_patrol.py + 变异电池 + 真机验证给出，不在这里假装有。 */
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
function ok(group, name, cond, detail) {
  checks.push({ group, name, pass: !!cond, detail: detail || '' });
}
function read(rel) {
  try {
    return fs.readFileSync(path.join(ROOT, rel), 'utf8');
  } catch {
    return '';
  }
}
function has(rel, needles) {
  const text = read(rel);
  return needles.every((n) => text.includes(n));
}

const probePy = read('server/api/services/live_probe_patrol.py');
const patrolPy = read('server/api/services/live_patrol.py');
const statePy = read('server/api/services/live_state.py');
const biliPy = read('server/api/services/live_sites/sites/bilibili.py');
const routerPy = read('server/api/routers/live.py');
const mainPy = read('server/api/main.py');
const conftest = read('tests/conftest.py');
const typesTs = read('webui/src/types/live.ts');
const apiTs = read('webui/src/lib/api.ts');
const hooksTs = read('webui/src/hooks/useLive.ts');
const panelTsx = read('webui/src/components/live/PlatformStatusPanel.tsx');
const doc = read('docs/10_直播观看与录制能力落地方案.md');
const locale = (lang) => {
  const raw = read('webui/src/i18n/locales/' + lang + '/live.json');
  try {
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
};
function flatten(obj, prefix = '') {
  return Object.entries(obj || {}).flatMap(([key, value]) => {
    const full = prefix ? prefix + '.' + key : key;
    return value && typeof value === 'object' ? flatten(value, full) : [full];
  });
}
const keysets = ['zh-CN', 'en-US', 'ko-KR'].map((lang) => flatten(locale(lang)).sort().join('|'));

/* ---------------- A 组：既有不变量（改前就该绿） ---------------- */
ok('A', '开播巡检仍是开播状态巡检', has('server/api/services/live_patrol.py', ['SKIP_GLOBAL_OFF', 'auto_record']));
ok('A', '开播巡检接口未被动', has('server/api/routers/live.py', ['"/patrol"', '"/patrol/run"']));
ok('A', '关注与自动录仍正交', statePy.includes('def set_auto_record') && statePy.includes('watch'));
ok('A', 'types 仍有 LivePatrolSnapshot', typesTs.includes('LivePatrolSnapshot'));
ok('A', 'B站批量接口两个真机坑仍在', biliPy.includes('doseq=True') && biliPy.includes('short_index'));
ok('A', 'conftest 仍关掉开播巡检', conftest.includes('MW_LIVE_PATROL'));
ok('A', 'live.json 三语言键集合一致', keysets[0] !== '' && keysets[0] === keysets[1] && keysets[1] === keysets[2]);

/* ---------------- B 组：新能力契约（基线预期红） ---------------- */
ok('B', '平台探针巡检服务存在', probePy.length > 0);
ok('B', '探针服务有独立间隔与调度开关',
  has('server/api/services/live_probe_patrol.py', ['PROBE_INTERVAL_SECONDS', 'MW_LIVE_PROBE_PATROL']));
ok('B', '探针服务有 tick / 快照 / 启停',
  has('server/api/services/live_probe_patrol.py', ['class LiveProbePatrol', 'async def tick', 'def snapshot', 'def start_scheduler', 'def stop_scheduler']));
ok('B', '探针验证取流解析链路', probePy.includes('get_play_info') && probePy.includes('lines'));
ok('B', '探针只读：不起停会话、不导入会话层',
  probePy.length > 0 && !probePy.includes('import live_session') && !probePy.includes('session_start') && !probePy.includes('session_stop'));
ok('B', '无在播样本明确跳过，不谎报正常', probePy.includes('no_live_sample'));
ok('B', '错误按类型分类并可查', probePy.includes('public_payload') || probePy.includes('error_kind'));
ok('B', '路由挂上探针巡检快照与手动触发',
  has('server/api/routers/live.py', ['"/probe-patrol"', '"/probe-patrol/run"', 'link_check']));
ok('B', '服务生命周期启停探针巡检',
  mainPy.includes('live_probe_patrol.start_scheduler()') && mainPy.includes('live_probe_patrol.stop_scheduler()'));
ok('B', 'conftest 关掉探针后台', conftest.includes('os.environ.setdefault("MW_LIVE_PROBE_PATROL", "0")'));
ok('B', 'types 有探针快照与平台链路字段',
  typesTs.includes('LiveProbePatrolSnapshot') && typesTs.includes('link_check'));
ok('B', 'api 注册探针接口',
  apiTs.includes('getProbePatrol') && apiTs.includes('runProbePatrol'));
const runHookBlock = hooksTs.slice(
  hooksTs.indexOf('export function useRunLiveProbePatrol'),
  hooksTs.indexOf('export function useLiveSessions'),
);
ok('B', 'hooks 接上探针查询与手动触发',
  hooksTs.includes('probePatrol:') && hooksTs.includes('useLiveProbePatrol') && hooksTs.includes('useRunLiveProbePatrol'));
ok('B', '手动检测后同时刷新平台清单',
  runHookBlock.length > 0 && runHookBlock.includes('LIVE_QUERY_KEYS.platforms') && runHookBlock.includes('invalidateQueries'));
ok('B', '探针间隔固定 5 分钟', /PROBE_INTERVAL_SECONDS = 300/.test(probePy));
// 精确匹配调用点：linkCheckRunning 也含 linkCheckRun 子串，
// 只查子串会让「按钮被换成别的文案」照样通过。
ok('B', '平台面板有链路检测按钮与结果落点',
  panelTsx.includes("t('workbench.linkCheckRun')") && panelTsx.includes('link_check') && panelTsx.includes('linkCheckSummary'));
ok('B', '异常筛选纳入链路实测失败',
  panelTsx.includes("item.link_check?.status === 'failed'"));
ok('B', '已接入平台详情状态显示「已接入」', panelTsx.includes("t('common.readyTag')"));
ok('B', '平台行的 link_check 字段有明确类型', typesTs.includes('link_check: LiveLinkCheck'));
ok('B', 'i18n 三语言都有链路巡检文案',
  ['zh-CN', 'en-US', 'ko-KR'].every((_, i) => keysets[i].includes('workbench.linkCheckRun')));
// 只查 '## 25' 会被 '### 25.1' 里的子串骗过去，必须是完整章节标题。
ok('B', '文档记录 §25 平台探针巡检', doc.includes('## 25 平台探针巡检') && doc.includes('平台探针巡检'));

const fails = checks.filter((c) => !c.pass);
const byGroup = ['A', 'B'].map((g) => {
  const list = checks.filter((c) => c.group === g);
  return `${g}: ${list.filter((c) => c.pass).length}/${list.length}`;
}).join('  ');
if (!quiet) {
  for (const c of checks) {
    if (!c.pass) console.log(`FAIL [${c.group}] ${c.name}${c.detail ? ' :: ' + c.detail : ''}`);
  }
}
console.log(`live_probe_impl_check: ${checks.length - fails.length}/${checks.length}  ${byGroup}`);
process.exit(fails.length ? 1 : 0);
