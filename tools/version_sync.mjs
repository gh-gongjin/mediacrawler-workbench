#!/usr/bin/env node
/**
 * MediaCrawler Workbench 版本号同步工具
 *
 * 版本只有一个真源：仓库根 package.json 的 version。
 * 其余 4 处落点由本脚本写入，任何人都不该手改清单里的版本号。
 *
 * 用法：
 *   node tools/version_sync.mjs                查看各落点当前版本与漂移
 *   node tools/version_sync.mjs --check        仅校验，出现漂移时退出码 1（供 pre-commit / CI 用）
 *   node tools/version_sync.mjs 1.1.0          把 1.1.0 写入全部落点（含真源）
 *   node tools/version_sync.mjs 1.1.0 --dry-run 只打印将要改什么，不落盘
 *   node tools/version_sync.mjs --json         机器可读输出（配合 --check 使用）
 *
 * 规范见 docs/版本与发布规范.md
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const SEMVER = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/

/** 参与同步的落点。顺序即输出顺序，第一项是单一真源。 */
const TARGETS = [
  { id: 'root', file: 'package.json', kind: 'json', role: '单一真源' },
  { id: 'webui', file: 'webui/package.json', kind: 'json', role: '前端' },
  { id: 'windows', file: 'windows_desktop/package.json', kind: 'json', role: 'Windows 桌面端（决定安装包文件名）' },
  { id: 'pyproject', file: 'pyproject.toml', kind: 'toml', section: 'project', role: '后端包元数据' },
  { id: 'backend', file: 'server/api/app_version.py', kind: 'pyconst', role: '运行时报文 /api/health' },
]

/** 独立版本线：不参与同步，只做展示，避免被误改。 */
const INDEPENDENT = []

const JSON_RE = /^([ \t]*)("version"[ \t]*:[ \t]*)("[^"]*")/m
const PYCONST_RE = /^(APP_VERSION[ \t]*=[ \t]*)("[^"]*")/m

function abs(file) {
  return path.join(ROOT, file)
}

function readText(file) {
  return readFileSync(abs(file), 'utf8')
}

/** 截取 TOML 某一段的正文（从段头到下一个段头之前）。 */
function tomlSection(text, section) {
  const header = `[${section}]`
  const start = text.indexOf(header)
  if (start === -1) return null
  const bodyStart = start + header.length
  const next = text.indexOf('\n[', bodyStart)
  return { bodyStart, bodyEnd: next === -1 ? text.length : next + 1 }
}

function findVersion(target, text) {
  if (target.kind === 'json') {
    const m = text.match(JSON_RE)
    return m ? { raw: m[3], index: m.index } : null
  }
  if (target.kind === 'pyconst') {
    const m = text.match(PYCONST_RE)
    return m ? { raw: m[2], index: m.index } : null
  }
  if (target.kind === 'toml') {
    const section = tomlSection(text, target.section)
    if (!section) return null
    const body = text.slice(section.bodyStart, section.bodyEnd)
    const m = body.match(/^version[ \t]*=[ \t]*("[^"]*")/m)
    if (!m) return null
    return { raw: m[1], index: section.bodyStart + m.index }
  }
  throw new Error(`未知的落点类型：${target.kind}`)
}

/**
 * 读一处落点。三种状态必须分开，别混成一个 null：
 * - `missing: true`        文件在本分支根本不存在（如没带 macOS 工程）→ 跳过，不算漂移
 * - `missing: false` + null 文件在、但里面找不到版本号 → 漂移（写版本的人漏了或脚本坏了）
 * - 有值                    正常
 */
function inspect(target) {
  if (!existsSync(abs(target.file))) return { version: null, missing: true }
  const found = findVersion(target, readText(target.file))
  return { version: found ? found.raw.slice(1, -1) : null, missing: false }
}

function currentVersion(target) {
  return inspect(target).version
}

/** 只替换版本字面量本身，其余字节（含 CRLF 行尾、缩进、注释）原样保留。 */
function rewrite(target, version) {
  const text = readText(target.file)
  const found = findVersion(target, text)
  if (!found) throw new Error(`在 ${target.file} 里找不到版本号`)
  const raw = found.raw
  const replaced = text.slice(0, found.index) + text.slice(found.index).replace(raw, `"${version}"`)
  if (replaced === text) return false
  writeFileSync(abs(target.file), replaced, 'utf8')
  return true
}

function readIndependent(entry) {
  try {
    const found = findVersion({ kind: entry.kind, file: entry.file }, readText(entry.file))
    return found ? found.raw.slice(1, -1) : null
  } catch {
    return null
  }
}

function collect() {
  return TARGETS.map((t) => ({ ...t, ...inspect(t) }))
}

function main(argv) {
  const args = argv.slice(2)
  const asJson = args.includes('--json')
  const dryRun = args.includes('--dry-run')
  const check = args.includes('--check')
  const target = args.find((a) => !a.startsWith('-'))

  if (target && !SEMVER.test(target)) {
    console.error(`版本号格式不对：${target}（要 MAJOR.MINOR.PATCH，如 1.1.0）`)
    return 2
  }

  const sourceInfo = inspect(TARGETS[0])
  if (sourceInfo.missing) {
    console.error(`找不到真源 ${TARGETS[0].file}，是不是没在仓库根目录运行？`)
    return 2
  }
  const source = sourceInfo.version

  if (target) {
    const changed = []
    const missing = []
    for (const t of TARGETS) {
      const info = inspect(t)
      if (info.missing) {
        missing.push(t.file)
        continue
      }
      if (info.version === target) continue
      changed.push({ file: t.file, from: info.version, to: target })
      if (!dryRun) rewrite(t, target)
    }
    if (asJson) {
      console.log(JSON.stringify({ version: target, dryRun, changed, missing }, null, 2))
    } else if (changed.length === 0) {
      console.log(`已经是 ${target}，${TARGETS.length - missing.length} 处落点无需改动。`)
    } else {
      console.log(`${dryRun ? '（演练）' : ''}版本号 → ${target}，改动 ${changed.length} 处：`)
      for (const c of changed) console.log(`  ${c.from ?? '(缺失)'} → ${c.to}  ${c.file}`)
      if (!dryRun) console.log('\n下一步：node tools/version_sync.mjs --check 复核；CHANGELOG 补版本头。')
    }
    if (missing.length > 0 && !asJson) {
      console.log(`\n本分支不存在的落点已跳过（${missing.length} 处）：${missing.join('、')}`)
    }
    return 0
  }

  const rows = collect()
  const drift = rows.filter((r) => !r.missing && r.version !== source)
  const missingRows = rows.filter((r) => r.missing)

  if (asJson) {
    console.log(
      JSON.stringify(
        { source, drift: drift.map((d) => d.file), missing: missingRows.map((m) => m.file), targets: rows },
        null,
        2
      )
    )
  } else {
    console.log(`应用版本（真源 ${TARGETS[0].file}）：${source ?? '(未定义)'}\n`)
    for (const r of rows) {
      const mark = r.missing ? '缺失' : r.version === source ? 'ok  ' : '漂移'
      const value = r.missing ? '—' : String(r.version ?? '(无版本号)')
      const note = r.missing ? '   ← 本分支无此落点' : ''
      console.log(`  ${mark} ${value.padEnd(8)} ${r.file}${note}`)
      console.log(`       ${r.role}`)
    }
    console.log('\n独立版本线（不参与同步）：')
    for (const e of INDEPENDENT) {
      console.log(`  ${String(readIndependent(e) ?? '(缺失)').padEnd(8)} ${e.file}  ${e.note}`)
    }
    if (drift.length > 0) {
      console.log(`\n有 ${drift.length} 处与真源不一致：node tools/version_sync.mjs ${source} 可一键对齐。`)
    }
  }

  if (drift.length > 0) {
    if (check) return 1
  } else if (!asJson) {
    const skipped = missingRows.length > 0 ? `（跳过 ${missingRows.length} 处本分支不存在的落点）` : ''
    console.log(`版本号一致：${source}${skipped}`)
  }
  return 0
}

process.exitCode = main(process.argv)
