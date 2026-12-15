// P0 三家按参照实现接线的机械守卫（docs/10 §26）。
// A 组：改动前就该全绿的既有不变量；B 组：改动前应当全红的新契约。
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '..');
const read = (p) => fs.existsSync(path.join(ROOT, p)) ? fs.readFileSync(path.join(ROOT, p), 'utf8') : '';
const exists = (p) => fs.existsSync(path.join(ROOT, p));

const basePy = read('tool/probes/adapters/base.py');
const transportPy = read('tool/probes/transport.py');
const registryPy = read('tool/probes/adapters/__init__.py');
const douyuPy = read('tool/probes/adapters/douyu.py');
const huyaPy = read('tool/probes/adapters/huya.py');
const douyinPy = read('tool/probes/adapters/douyin.py');
const douyinSignPy = read('tool/probes/adapters/douyin_sign.py');
const biliPy = read('tool/probes/adapters/bilibili.py');
const ksPy = read('tool/probes/adapters/kuaishou.py');
const cliPy = read('tool/probes/live_probe.py');
const fixturesPy = read('tool/checks/check_live_fixtures.py');
const probeTest = read('tests/test_live_probe.py');
const doc10 = read('docs/10_直播观看与录制能力落地方案.md');
const doc11 = read('docs/11_直播P0探针证据.md');
const recipePy = read('server/api/services/live_sites/site_recipe.py');
const siteRegistry = read('server/api/services/live_sites/registry.py');
const samples = {
  douyu: read('tool/probes/samples/douyu.json'),
  huya: read('tool/probes/samples/huya.json'),
  douyin: read('tool/probes/samples/douyin.json'),
};

let A = 0, B = 0;
const failed = [];
function ok(group, label, condition) {
  if (condition) { group === 'A' ? A++ : B++; }
  else failed.push(`${group}: ${label}`);
}

// ---------------- A 组：既有不变量（改前全绿） ----------------
ok('A', 'A 批注册表仍是 5 个平台',
  ['bilibili', 'douyu', 'huya', 'douyin', 'kuaishou'].every((id) => registryPy.includes(`"${id}"`)));
ok('A', 'B站 base_url 自带问号的拼接规则仍在',
  biliPy.includes('base_url') && biliPy.includes('sep = ""') && biliPy.includes('extra.startswith("?")'));
ok('A', '快手 \\u002F 还原仍在', ksPy.includes('\\u002F'));
ok('A', '脱敏助手仍在', basePy.includes('def assert_no_secrets(') && basePy.includes('def redact_report('));
ok('A', '首字节判定仍在', basePy.includes('def is_media_magic('));
ok('A', '播放地址只在内存', basePy.includes('class PlayCandidate') && basePy.includes('只在内存'));
ok('A', 'CLI 落盘前强制脱敏', cliPy.includes('redact_report(report)'));
ok('A', 'fixtures 守卫仍在', fixturesPy.includes('VALID_STATUSES') && fixturesPy.includes('REQUIRED_REDACTION'));
ok('A', '5 份样本齐', ['bilibili', 'douyu', 'huya', 'douyin', 'kuaishou']
  .every((id) => exists(`tool/probes/samples/${id}.json`)));
ok('A', 'stream 只读前 4096 字节', transportPy.includes('FIRST_BYTE_LIMIT') && transportPy.includes('def stream('));

// ---------------- B 组：新契约（改前全红） ----------------
ok('B', 'Transport 协议新增 post', /def post\(/.test(basePy));
ok('B', 'HttpxTransport 实现 post', /def post\(/.test(transportPy));
ok('B', 'Response 能取到 set-cookie', transportPy.includes('get_list("set-cookie")') || transportPy.includes("get_list('set-cookie')"));

ok('B', '斗鱼实现 getEncryption 取描述符', douyuPy.includes('getEncryption'));
ok('B', '斗鱼实现 auth 签名纯函数', /def (build_auth|sign_auth|douyu_auth)\(/.test(douyuPy));
ok('B', '斗鱼实现 11 字段签名表单', /def (signed_form|build_signed_form)\(/.test(douyuPy)
  && ['enc_data', 'tt', 'did', 'auth', 'cdn', 'rate', 'hevc', 'fa', 'ive', 'ver', 'iar']
    .every((key) => douyuPy.includes(`"${key}"`)));
ok('B', '斗鱼不再固定返回 auth_required', !douyuPy.includes('STATUS_AUTH_REQUIRED'));
ok('B', '斗鱼真正产出播放线路', douyuPy.includes('return lines'));

ok('B', '虎牙实现 fm 模板重签', /def sign_anti_code\(/.test(huyaPy));
ok('B', '虎牙实现 rotate_uid', /def rotate_uid\(/.test(huyaPy));
ok('B', '虎牙不再固定返回 blocked_by_policy', !huyaPy.includes('STATUS_BLOCKED_BY_POLICY'));
ok('B', '虎牙真正产出播放线路', huyaPy.includes('return lines'));

ok('B', '抖音实现匿名 ttwid', douyinPy.includes('ttwid'));
ok('B', '抖音实现 a_bogus 签名',
  /def a_bogus\(/.test(douyinSignPy) && /def signed_url\(/.test(douyinSignPy)
  && douyinSignPy.includes('def sm3(') && douyinPy.includes('from .douyin_sign import signed_url'));
ok('B', '抖音实现 enter 接口', douyinPy.includes('/webcast/room/web/enter/'));
ok('B', '抖音不再固定返回 anonymous_no_stream', !douyinPy.includes('STATUS_ANONYMOUS_NO_STREAM'));
ok('B', '抖音真正产出播放线路', douyinPy.includes('return lines'));

ok('B', 'fixtures 守卫纳入新状态', fixturesPy.includes('network_error') && fixturesPy.includes('parse_failed'));
ok('B', 'CLI 不再留下虎牙旧口径', !cliPy.includes('虎牙按用户选择不重试'));
ok('B', '三家样本状态已按真机结果更新',
  !samples.douyu.includes('"auth_required"') && !samples.huya.includes('"blocked_by_policy"')
  && !samples.douyin.includes('"anonymous_no_stream"'));
ok('B', '离线断言覆盖三家新链路',
  probeTest.includes('test_douyu_signed_form') && probeTest.includes('test_huya_sign_anti_code')
  && probeTest.includes('test_douyin_signed_url'));
ok('B', 'docs/10 记录 §26 三家按参照口径重接', /^## 26 /m.test(doc10));
ok('B', 'docs/11 证据文档更新三家链路', doc11.includes('getEncryption') && doc11.includes('signAntiCode'));

// 后续平台统一按参照方式接：通用骨架 + 正式适配器注册
ok('B', '新增 PureLive 式通用接入骨架', recipePy.includes('class SiteRecipe') && recipePy.includes('capabilities'));
ok('B', '三家正式适配器落进 live_sites/sites',
  ['douyu', 'huya', 'douyin'].every((id) => exists(`server/api/services/live_sites/sites/${id}.py`)));
ok('B', '注册表挂上三家',
  ['douyu', 'huya', 'douyin'].every((id) => siteRegistry.includes(`"${id}"`)));

const total = A + B + failed.length;
console.log(`A(既有不变量) ${A} 绿`);
console.log(`B(新契约)     ${B}/${B + failed.filter((x) => x.startsWith('B:')).length} 绿`);
for (const line of failed) console.log(`  FAIL ${line}`);
process.exit(failed.length ? 1 : 0);
