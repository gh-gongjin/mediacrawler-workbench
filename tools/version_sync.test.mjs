/**
 * 版本号同步工具的离线断言。
 * 跑法：node --test tools/version_sync.test.mjs
 *
 * 在临时目录里复制一份脚本再跑：脚本的 ROOT 由自身位置推出，
 * 造「某个落点版本漂移」「某个文件里没有版本号」这些场景只能改假仓库。
 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { closeSync, cpSync, mkdirSync, mkdtempSync, openSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const SCRIPT = path.join(path.dirname(fileURLToPath(import.meta.url)), 'version_sync.mjs')

function put(file, content, root, { crlf = false } = {}) {
  const full = path.join(root, file)
  mkdirSync(path.dirname(full), { recursive: true })
  const text = crlf ? content.replace(/\n/g, '\r\n') : content
  writeFileSync(full, text, 'utf8')
}

function json(version) {
  return `{\n  "name": "fake",\n  "version": "${version}"\n}\n`
}

function makeRepo({ versions = {}, crlf = false, omitVersionIn = [] } = {}) {
  const root = mkdtempSync(path.join(tmpdir(), 'vsync-'))
  mkdirSync(path.join(root, 'tools'), { recursive: true })
  cpSync(SCRIPT, path.join(root, 'tools', 'version_sync.mjs'))

  const pick = (key) => versions[key] ?? '1.1.0'
  for (const [key, file] of [
    ['root', 'package.json'],
    ['webui', 'webui/package.json'],
    ['windows', 'windows_desktop/package.json'],
  ]) {
    put(file, omitVersionIn.includes(key) ? '{ "name": "no-version" }\n' : json(pick(key)), root, { crlf })
  }
  put('pyproject.toml', `[project]\nname = "fake"\nversion = "${pick('pyproject')}"\n\n[build-system]\nrequires = []\n`, root, { crlf })
  put('server/api/app_version.py', `APP_VERSION = "${pick('backend')}"\n`, root, { crlf })
  return root
}

function runRepo(root, args) {
  const out = path.join(root, '.stdout.log')
  const err = path.join(root, '.stderr.log')
  const fo = openSync(out, 'w')
  const fe = openSync(err, 'w')
  let result
  try {
    result = spawnSync(process.execPath, [path.join(root, 'tools', 'version_sync.mjs'), ...args], {
      cwd: root,
      stdio: ['ignore', fo, fe],
    })
  } finally {
    closeSync(fo)
    closeSync(fe)
  }
  return {
    status: result.status,
    stdout: readFileSync(out, 'utf8'),
    stderr: readFileSync(err, 'utf8'),
  }
}

function cleanup(root) {
  rmSync(root, { recursive: true, force: true })
}

test('全部落点一致时 --check 退出码 0 且 drift 为空', () => {
  const root = makeRepo()
  try {
    const { status, stdout } = runRepo(root, ['--check', '--json'])
    const payload = JSON.parse(stdout)
    assert.equal(status, 0)
    assert.deepEqual(payload.drift, [])
    assert.deepEqual(payload.missing, [])
    assert.equal(payload.source, '1.1.0')
  } finally {
    cleanup(root)
  }
})

test('某个落点版本漂移时，--check 退出码 1 且指名到文件', () => {
  const root = makeRepo({ versions: { windows: '1.0.9' } })
  try {
    const { status, stdout } = runRepo(root, ['--check', '--json'])
    const payload = JSON.parse(stdout)
    assert.equal(status, 1)
    assert.deepEqual(payload.drift, ['windows_desktop/package.json'])
  } finally {
    cleanup(root)
  }
})

test('文件在但里面没有版本号，算漂移而不是缺失', () => {
  const root = makeRepo({ omitVersionIn: ['webui'] })
  try {
    const { status, stdout } = runRepo(root, ['--check', '--json'])
    const payload = JSON.parse(stdout)
    assert.equal(status, 1)
    assert.deepEqual(payload.drift, ['webui/package.json'])
  } finally {
    cleanup(root)
  }
})

test('写版本会覆盖全部落点，且 CRLF 行尾不被改掉', () => {
  const root = makeRepo({ crlf: true })
  try {
    const { status, stdout } = runRepo(root, ['1.2.0', '--json'])
    const payload = JSON.parse(stdout)
    assert.equal(status, 0)
    assert.deepEqual(payload.changed.map((c) => c.file).sort(), [
      'package.json',
      'pyproject.toml',
      'server/api/app_version.py',
      'webui/package.json',
      'windows_desktop/package.json',
    ])

    const rootPkg = readFileSync(path.join(root, 'package.json'), 'utf8')
    assert.match(rootPkg, /"version": "1\.2\.0"/)
    assert.match(rootPkg, /\r\n/, 'CRLF 不能被换成 LF')
    assert.match(readFileSync(path.join(root, 'pyproject.toml'), 'utf8'), /version = "1\.2\.0"/)
    assert.match(readFileSync(path.join(root, 'server/api/app_version.py'), 'utf8'), /APP_VERSION = "1\.2\.0"/)
    assert.match(readFileSync(path.join(root, 'windows_desktop/package.json'), 'utf8'), /"version": "1\.2\.0"/)
  } finally {
    cleanup(root)
  }
})

test('--dry-run 只算不写', () => {
  const root = makeRepo()
  try {
    const before = readFileSync(path.join(root, 'package.json'), 'utf8')
    const { status, stdout } = runRepo(root, ['1.3.0', '--dry-run', '--json'])
    const payload = JSON.parse(stdout)
    assert.equal(status, 0)
    assert.equal(payload.dryRun, true)
    assert.ok(payload.changed.length > 0)
    assert.equal(readFileSync(path.join(root, 'package.json'), 'utf8'), before)
  } finally {
    cleanup(root)
  }
})

test('真源缺失时直接报错退出码 2', () => {
  const root = makeRepo()
  try {
    rmSync(path.join(root, 'package.json'))
    const { status, stderr } = runRepo(root, ['--check'])
    assert.equal(status, 2)
    assert.match(stderr, /找不到真源 package\.json/)
  } finally {
    cleanup(root)
  }
})

test('非法版本号退出码 2', () => {
  const root = makeRepo()
  try {
    const { status, stderr } = runRepo(root, ['1.2'])
    assert.equal(status, 2)
    assert.match(stderr, /版本号格式不对/)
  } finally {
    cleanup(root)
  }
})
