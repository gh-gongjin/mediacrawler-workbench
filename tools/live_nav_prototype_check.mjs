/* 直播原型菜单归属 · 机械守卫（纯静态，不启服务、不联网）
   用法：node tools/live_nav_prototype_check.mjs
   也可用 --html / --doc 指向副本做变异对照。
   约束来源：docs/10_直播观看与录制能力落地方案.md §17.8 的 I1–I5。 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const argv = process.argv.slice(2);
function arg(name, def) {
  const i = argv.indexOf(name);
  return i >= 0 ? argv[i + 1] : def;
}
function resolveArg(name, def) {
  const v = arg(name, def);
  return path.isAbsolute(v) ? v : path.join(ROOT, v);
}
const quiet = argv.includes('--quiet');
const html = fs.readFileSync(resolveArg('--html', 'docs/prototypes/live-workbench.html'), 'utf8');
const doc = fs.readFileSync(resolveArg('--doc', 'docs/10_直播观看与录制能力落地方案.md'), 'utf8');

const checks = [];
function ok(name, cond, detail) {
  checks.push({ name, pass: !!cond, detail: detail || '' });
}

const lines = html.split(/\r?\n/);
/* 精确匹配：标签文字后紧跟 < 或空白，避免「直播」误命中「直播设置」 */
function navRowExact(label) {
  const needle = '</svg>' + label;
  return lines.find(function (l) {
    if (!l.includes('class="nav-item') || !l.includes(needle)) return false;
    const after = l.slice(l.indexOf(needle) + needle.length, l.indexOf(needle) + needle.length + 1);
    return after === '<' || after === ' ' || after === '';
  });
}
function navView(label) {
  const row = navRowExact(label);
  if (!row) return null;
  const m = row.match(/data-view="([^"]+)"/);
  return m ? m[1] : null;
}
const viewsMatch = html.match(/var PROTOTYPE_VIEWS = (\[[^\]]+\]);/);
const views = viewsMatch ? JSON.parse(viewsMatch[1]) : [];

/* ---- I1：既有菜单不得被原型视图占用 ---- */
['采集设置', '模型设置', '平台配置'].forEach(function (label) {
  const v = navView(label);
  ok('I1 ' + label + ' 用 app- 前缀', v && v.startsWith('app-'), 'data-view=' + v);
  ok('I1 ' + label + ' 不在 PROTOTYPE_VIEWS', v && views.indexOf(v) < 0, 'data-view=' + v);
});
ok('I1 平台配置角标 = 16', /平台配置<span class="nav-count">16<\/span>/.test(html));
ok('I1 采集设置/模型设置保持真实文案', navRowExact('采集设置') && navRowExact('模型设置'));

/* ---- I2：只有两个新入口可切视图；platforms 保持「直播」高亮 ---- */
ok('I2 侧栏「直播设置」存在且绑定 settings', navView('直播设置') === 'settings', 'data-view=' + navView('直播设置'));
ok('I2 侧栏「直播」绑定 live', navView('直播') === 'live', 'data-view=' + navView('直播'));
const switchable = lines
  .filter(function (l) { return l.includes('class="nav-item') && /data-view="([^"]+)"/.test(l); })
  .map(function (l) { return l.match(/data-view="([^"]+)"/)[1]; })
  .filter(function (v) { return views.indexOf(v) >= 0; });
ok('I2 侧栏可切视图恰为 live / settings',
  JSON.stringify(switchable) === JSON.stringify(['live', 'settings']), JSON.stringify(switchable));
ok('I2 PROTOTYPE_VIEWS 恰为三个视图',
  JSON.stringify(views) === JSON.stringify(['live', 'platforms', 'settings']), JSON.stringify(views));
ok('I2 platforms 视图把侧栏映射回 live',
  /var navTarget = view === "platforms" \? "live" : view;/.test(html));

/* ---- I3：独立设置页文案 ---- */
ok('I3 第三视图 h1 = 直播设置', /<h1>直播设置<\/h1>/.test(html));
ok('I3 不出现旧标题「采集设置 · 直播录制」', !html.includes('采集设置 · 直播录制'));
ok('I3 下载通道为只读对照', /下载通道（只读对照）/.test(html));
ok('I3 设置页说明独立入口', /侧栏「系统 → 直播设置」独立入口/.test(html));
ok('I3 顶部页签第 3 项 = 直播设置', /<button data-view="settings">直播设置<\/button>/.test(html));
ok('I3 平台页不占用平台配置菜单', /不占用既有「平台配置」菜单/.test(html));
ok('I3 提示文案说明既有菜单保持原义', /既有菜单保持原义/.test(html));

/* ---- 结构完整性 ---- */
['view-live', 'view-platforms', 'view-settings'].forEach(function (id) {
  ok('结构 section#' + id, html.includes('id="' + id + '"'));
});
const ids = new Set(Array.from(html.matchAll(/\bid="([^"]+)"/g), function (m) { return m[1]; }));
const refs = Array.from(html.matchAll(/\$\("([^"]+)"\)/g), function (m) { return m[1]; });
const missing = Array.from(new Set(refs)).filter(function (x) { return !ids.has(x) && x !== 'patrol-note'; });
ok('结构 JS 的 $() 引用全部命中', missing.length === 0,
  'ids=' + ids.size + ' refs=' + new Set(refs).size + ' missing=' + missing.join(','));
ok('结构 零外部 http(s) 资源', (html.match(/(?:src|href)="https?:/g) || []).length === 0);
const staticHtml = html.replace(/<script[\s\S]*?<\/script>/g, '');
ok('结构 静态 div 标签配对',
  (staticHtml.match(/<div\b/g) || []).length === (staticHtml.match(/<\/div>/g) || []).length);
ok('结构 静态 section 标签配对',
  (staticHtml.match(/<section\b/g) || []).length === (staticHtml.match(/<\/section>/g) || []).length);

/* ---- 文档同步 ---- */
ok('文档 §17.8 存在', /### 17\.8 菜单归属更正/.test(doc));
ok('文档 新增键 nav.liveSettings', doc.includes('nav.liveSettings'));
ok('文档 AppTab 15 → 17', /AppTab` 从 15 增至 \*\*17\*\*/.test(doc));
ok('文档 LiveSettingsPage 独立页', doc.includes('LiveSettingsPage.tsx'));
ok('文档 SettingsPage 不新增直播分区', /不再新增第 5 个「直播录制」分区/.test(doc));
ok('文档 旧落点已移除',
  !doc.includes('| 修改 | `webui/src/components/settings/SettingsPage.tsx` | §2.6 新增「直播录制」分区 |'));
ok('文档 §11 验收含独立入口与防回归', /独立入口[\s\S]{0,200}防回归/.test(doc));
ok('文档 平台状态面板不改平台配置页', /不改「平台配置」页/.test(doc));
ok('文档 §17.7 保留差异已更正', /都不占用「平台配置」与「采集设置」/.test(doc));
ok('文档 确认门禁记录用户更正', /已由用户更正（2026-11-10）/.test(doc));
ok('文档 登记机械守卫命令', doc.includes('node tools/live_nav_prototype_check.mjs'));

const failed = checks.filter(function (c) { return !c.pass; });
if (!quiet) {
  checks.forEach(function (c) {
    console.log((c.pass ? 'PASS ' : 'FAIL ') + c.name + (c.detail ? '  [' + c.detail + ']' : ''));
  });
}
console.log((quiet ? '' : '\n') + 'live-nav asserts: ' + (checks.length - failed.length) + '/' + checks.length + ' passed');
if (failed.length) {
  console.log('FAILED: ' + failed.map(function (c) { return c.name; }).join(' | '));
  process.exit(1);
}
