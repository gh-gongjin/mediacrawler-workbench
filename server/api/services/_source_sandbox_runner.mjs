// Copyright (c) 2026 龚进
// Licensed under the MIT License.
// Isolated VM runner for user-supplied source plugins. Supports both native
// CommonJS plugins and `Park.register(...)` source scripts via a lightweight
// compatibility adapter. All network calls are routed over JSON-RPC to Python.

import crypto from 'node:crypto'
import fs from 'node:fs'
import readline from 'node:readline'
import vm from 'node:vm'

const [, , pluginPath, action, paramsJson] = process.argv

if (!pluginPath || !action) {
  process.stdout.write(JSON.stringify({ type: 'error', error: 'Missing pluginPath or action' }) + '\n')
  process.exit(1)
}

// Defense in depth: even if a plugin escapes the vm context and reaches the
// host `process` object, block every known gateway back to Node built-ins so
// the OS permission model (fs / child_process denied) cannot be sidestepped
// through network/dns modules or process spawning.
for (const name of ['getBuiltinModule', 'binding', '_linkedBinding', 'dlopen', 'kill', 'abort']) {
  if (name in process) {
    try {
      Object.defineProperty(process, name, {
        value: () => {
          throw new Error(`Blocked in plugin sandbox: process.${name}`)
        },
        writable: false,
        configurable: false,
      })
    } catch {
      // Property not redefinable on this Node version
    }
  }
}
try {
  delete process.mainModule
} catch {
  // ignore
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity })
const pending = new Map()
let nextReqId = 1

rl.on('line', (line) => {
  if (!line.trim()) return
  try {
    const msg = JSON.parse(line)
    if (msg.type === 'rpc_result' && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id)
      pending.delete(msg.id)
      if (msg.error) reject(new Error(msg.error))
      else resolve(msg.result)
    }
  } catch {
    // Ignore malformed host lines
  }
})

function rpcCall(method, args) {
  const id = nextReqId++
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject })
    process.stdout.write(JSON.stringify({ type: 'rpc', id, method, args }) + '\n')
  })
}

const sandboxConsole = { log: () => {}, warn: () => {}, error: () => {} }

const hostBridge = Object.freeze({
  httpGet: (url, headers = {}) => rpcCall('http_get', { url: String(url || ''), headers }),
  httpPost: (url, body = '', headers = {}) =>
    rpcCall('http_post', { url: String(url || ''), body, headers }),
})

// --- Lightweight MIT-written Park compatibility adapter ---
function unescapeHtml(str) {
  return String(str || '')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&#x([0-9a-fA-F]+);/g, (_, hex) => String.fromCodePoint(parseInt(hex, 16)))
    .replace(/&#(\d+);/g, (_, dec) => String.fromCodePoint(parseInt(dec, 10)))
}

function stripTags(str) {
  return unescapeHtml(String(str || '').replace(/<[^>]+>/g, ' ')).replace(/\s+/g, ' ').trim()
}

const VOID_TAGS = new Set([
  'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
  'link', 'meta', 'param', 'source', 'track', 'wbr',
])

function parseAttrs(attrText) {
  const attrs = Object.create(null)
  const re = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g
  let m
  while ((m = re.exec(attrText)) !== null) {
    const key = m[1].toLowerCase()
    const val = m[2] !== undefined ? m[2] : m[3] !== undefined ? m[3] : m[4] !== undefined ? m[4] : ''
    attrs[key] = unescapeHtml(val)
  }
  return attrs
}

function parseSimpleSelector(part) {
  let s = part.trim()
  if (!s) return null
  const spec = { tag: '', id: '', classes: [], attrs: [], pseudo: [] }

  // Extract attribute selectors FIRST so colons inside values (e.g. [property="og:title"], [href^="https://"])
  // are never mistaken for pseudo-classes.
  s = s.replace(/\[\s*([^\s=~|^$*\]]+)\s*(?:([*^$~|]?=)\s*(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\s*\]/g, (_, name, op, v1, v2, v3) => {
    spec.attrs.push({
      name: name.toLowerCase(),
      op: op || '',
      value: v1 ?? v2 ?? (v3 !== undefined ? v3.trim() : ''),
    })
    return ''
  })

  // Strip pseudo-classes like :first-child / :last-child
  s = s.replace(/:([a-zA-Z-]+)(?:\([^)]*\))?/g, (_, p) => {
    spec.pseudo.push(p.toLowerCase())
    return ''
  })

  // Extract tag prefix
  const tagMatch = /^([a-zA-Z0-9_:-]+|\*)/.exec(s)
  if (tagMatch) {
    spec.tag = tagMatch[1].toLowerCase()
    s = s.slice(tagMatch[0].length)
  }

  // Extract #id and .class tokens
  const tokenRe = /([#.])([^\s#.]+)/g
  let tm
  while ((tm = tokenRe.exec(s)) !== null) {
    if (tm[1] === '#') spec.id = tm[2]
    else if (tm[1] === '.') spec.classes.push(tm[2])
  }
  return spec
}

function matchesSimpleSelector(node, spec) {
  if (!node || !node.tagName || !spec) return false
  if (spec.tag && spec.tag !== '*' && node.tagName !== spec.tag) return false
  if (spec.id && (node._attrs.id || '') !== spec.id) return false
  if (spec.classes.length) {
    const nodeClasses = String(node._attrs.class || '').split(/\s+/).filter(Boolean)
    for (const cls of spec.classes) {
      if (!nodeClasses.includes(cls)) return false
    }
  }
  for (const attr of spec.attrs) {
    if (!(attr.name in node._attrs)) return false
    const actual = String(node._attrs[attr.name] ?? '')
    if (!attr.op) continue
    if (attr.op === '=' && actual !== attr.value) return false
    if (attr.op === '*=' && !actual.includes(attr.value)) return false
    if (attr.op === '^=' && !actual.startsWith(attr.value)) return false
    if (attr.op === '$=' && !actual.endsWith(attr.value)) return false
    if (attr.op === '~=' && !actual.split(/\s+/).includes(attr.value)) return false
    if (attr.op === '|=' && actual !== attr.value && !actual.startsWith(`${attr.value}-`)) return false
  }
  for (const p of spec.pseudo) {
    const siblings = node.parent ? node.parent.children : []
    if (p === 'first-child' && siblings[0] !== node) return false
    if (p === 'last-child' && siblings[siblings.length - 1] !== node) return false
  }
  return true
}

function parseSelectorChain(selector) {
  // Split into alternating simple selectors and combinators (' ' or '>')
  const tokens = []
  let buf = ''
  let bracketDepth = 0
  let parenDepth = 0
  for (let i = 0; i < selector.length; i++) {
    const ch = selector[i]
    if (ch === '[') bracketDepth++
    else if (ch === ']') bracketDepth = Math.max(0, bracketDepth - 1)
    else if (ch === '(') parenDepth++
    else if (ch === ')') parenDepth = Math.max(0, parenDepth - 1)

    if (bracketDepth === 0 && parenDepth === 0 && (ch === '>' || /\s/.test(ch))) {
      if (buf.trim()) {
        tokens.push({ type: 'sel', spec: parseSimpleSelector(buf.trim()) })
        buf = ''
      }
      if (ch === '>') {
        if (tokens.length && tokens[tokens.length - 1].type === 'comb') {
          tokens[tokens.length - 1].comb = '>'
        } else {
          tokens.push({ type: 'comb', comb: '>' })
        }
      } else if (tokens.length && tokens[tokens.length - 1].type === 'sel') {
        tokens.push({ type: 'comb', comb: ' ' })
      }
    } else {
      buf += ch
    }
  }
  if (buf.trim()) {
    tokens.push({ type: 'sel', spec: parseSimpleSelector(buf.trim()) })
  }
  while (tokens.length && tokens[tokens.length - 1].type === 'comb') tokens.pop()
  return tokens
}

function matchesChain(node, tokens, root) {
  if (!tokens.length) return false
  const last = tokens[tokens.length - 1]
  if (last.type !== 'sel' || !matchesSimpleSelector(node, last.spec)) return false

  function matchFrom(idx, curNode) {
    if (idx < 0) return true
    const comb = tokens[idx]?.comb || ' '
    const targetSpec = tokens[idx - 1]?.spec
    if (!targetSpec) return true
    if (comb === '>') {
      const p = curNode.parent
      if (!p || p === root) return false
      return matchesSimpleSelector(p, targetSpec) && matchFrom(idx - 2, p)
    }
    let p = curNode.parent
    while (p && p !== root) {
      if (matchesSimpleSelector(p, targetSpec) && matchFrom(idx - 2, p)) return true
      p = p.parent
    }
    return false
  }

  return matchFrom(tokens.length - 2, node)
}

function createElementNode(tagName, attrs, rawSource, innerStart, innerEnd, parent) {
  const node = {
    tagName,
    _attrs: attrs || Object.create(null),
    parent: parent || null,
    children: [],
    _rawSource: rawSource,
    _innerStart: innerStart,
    _innerEnd: innerEnd,
    get nodeName() {
      return String(this.tagName || '').toUpperCase()
    },
    get parentNode() {
      return this.parent
    },
    get parentElement() {
      return this.parent && this.parent.tagName !== '#document' ? this.parent : null
    },
    get firstElementChild() {
      return this.children[0] || null
    },
    get lastElementChild() {
      return this.children[this.children.length - 1] || null
    },
    get nextElementSibling() {
      const siblings = this.parent?.children
      if (!Array.isArray(siblings)) return null
      const idx = siblings.indexOf(this)
      return idx >= 0 && idx + 1 < siblings.length ? siblings[idx + 1] : null
    },
    get previousElementSibling() {
      const siblings = this.parent?.children
      if (!Array.isArray(siblings)) return null
      const idx = siblings.indexOf(this)
      return idx > 0 ? siblings[idx - 1] : null
    },
    get id() {
      return this._attrs.id || ''
    },
    get className() {
      return this._attrs.class || ''
    },
    get classList() {
      const list = () => String(this._attrs.class || '').split(/\s+/).filter(Boolean)
      return {
        contains: (cls) => list().includes(String(cls || '')),
        add: (...cls) => {
          const set = new Set(list())
          for (const c of cls) if (c) set.add(String(c))
          this._attrs.class = Array.from(set).join(' ')
        },
        remove: (...cls) => {
          const drop = new Set(cls.map(String))
          this._attrs.class = list().filter((c) => !drop.has(c)).join(' ')
        },
        toString: () => String(this._attrs.class || ''),
      }
    },
    get innerHTML() {
      if (this._innerStart < 0 || this._innerEnd < this._innerStart) return ''
      if (this._hasRemovedDescendant && this.children.length >= 0) {
        return this.children.map((c) => c.outerHTML).join('')
      }
      return this._rawSource.slice(this._innerStart, this._innerEnd)
    },
    get outerHTML() {
      const attrsStr = Object.entries(this._attrs)
        .map(([k, v]) => ` ${k}="${String(v).replace(/"/g, '&quot;')}"`)
        .join('')
      if (VOID_TAGS.has(this.tagName)) return `<${this.tagName}${attrsStr}>`
      return `<${this.tagName}${attrsStr}>${this.innerHTML}</${this.tagName}>`
    },
    get textContent() {
      if (this._removed) return ''
      if (this._hasRemovedDescendant) {
        return this.children.map((c) => c.textContent).filter(Boolean).join(' ').replace(/\s+/g, ' ').trim()
      }
      return stripTags(this.innerHTML)
    },
    get text() {
      return this.textContent
    },
    getAttribute(attr) {
      const k = String(attr || '').toLowerCase()
      return k in this._attrs ? this._attrs[k] : null
    },
    hasAttribute(attr) {
      return String(attr || '').toLowerCase() in this._attrs
    },
    matches(sel) {
      const selectorText = String(sel || '').trim()
      if (!selectorText) return false
      const chains = selectorText
        .split(',')
        .map((s) => parseSelectorChain(s.trim()))
        .filter((c) => c.length > 0)
      return chains.some((chain) => matchesChain(this, chain, null))
    },
    closest(sel) {
      let cur = this
      while (cur && cur.tagName !== '#document') {
        if (cur.matches(sel)) return cur
        cur = cur.parent
      }
      return null
    },
    remove() {
      let anc = this.parent
      if (anc && Array.isArray(anc.children)) {
        const idx = anc.children.indexOf(this)
        if (idx >= 0) anc.children.splice(idx, 1)
      }
      while (anc) {
        anc._hasRemovedDescendant = true
        anc = anc.parent
      }
      this.parent = null
      this._removed = true
    },
    cloneNode(deep = false) {
      const cloned = createElementNode(
        this.tagName,
        { ...this._attrs },
        this._rawSource,
        this._innerStart,
        this._innerEnd,
        null,
      )
      if (deep) {
        cloned.children = this.children.map((ch) => {
          const c = ch.cloneNode(true)
          c.parent = cloned
          return c
        })
      }
      return cloned
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null
    },
    querySelectorAll(sel) {
      const selectorText = String(sel || '').trim()
      if (!selectorText) return []
      const chains = selectorText
        .split(',')
        .map((s) => parseSelectorChain(s.trim()))
        .filter((c) => c.length > 0)
      if (!chains.length) return []

      const out = []
      const walk = (el) => {
        for (const child of el.children) {
          if (out.length >= 500) return
          if (chains.some((chain) => matchesChain(child, chain, this))) {
            out.push(child)
          }
          walk(child)
        }
      }
      walk(this)
      return out
    },
  }
  return node
}

function makeMiniNode(htmlStr) {
  const raw = String(htmlStr || '')
  const root = createElementNode('#document', Object.create(null), raw, 0, raw.length, null)
  const stack = [root]
  const tagRe = /<!--[\s\S]*?-->|<!DOCTYPE[^>]*>|<(\/)?([a-zA-Z][a-zA-Z0-9_:-]*)((?:\s+[^<>]*?)?)(\/)?>/gi
  let m
  while ((m = tagRe.exec(raw)) !== null) {
    if (!m[2]) continue // comment or doctype
    const isClose = Boolean(m[1])
    const tag = m[2].toLowerCase()
    const attrPart = m[3] || ''
    const isSelfClosing = Boolean(m[4]) || VOID_TAGS.has(tag)

    if (!isClose) {
      const parent = stack[stack.length - 1]
      const innerStart = tagRe.lastIndex
      const el = createElementNode(tag, parseAttrs(attrPart), raw, innerStart, innerStart, parent)
      parent.children.push(el)
      if (!isSelfClosing) {
        if (tag === 'script' || tag === 'style') {
          const closeRe = new RegExp(`</${tag}\\s*>`, 'i')
          const tail = raw.slice(innerStart)
          const cm = closeRe.exec(tail)
          if (cm) {
            el._innerEnd = innerStart + cm.index
            tagRe.lastIndex = innerStart + cm.index + cm[0].length
          } else {
            el._innerEnd = raw.length
            tagRe.lastIndex = raw.length
          }
        } else {
          stack.push(el)
        }
      }
    } else {
      for (let i = stack.length - 1; i >= 1; i--) {
        if (stack[i].tagName === tag) {
          for (let j = stack.length - 1; j >= i; j--) {
            stack[j]._innerEnd = m.index
          }
          stack.length = i
          break
        }
      }
    }
  }
  for (let i = stack.length - 1; i >= 1; i--) {
    stack[i]._innerEnd = raw.length
  }
  return root
}

function mapParkKind(type) {
  const t = String(type || '').toLowerCase()
  if (t === 'comic' || t === 'image' || t === 'gallery') return 'gallery'
  if (t === 'video' || t === 'anime' || t === 'jav') return 'video'
  if (t === 'voice' || t === 'asmr' || t === 'audio') return 'audio'
  if (t === 'novel' || t === 'book') return 'novel'
  return t || 'gallery'
}

let registeredParkDef = null
const memoryStore = new Map()

function createParkHttp(def) {
  const defaultHeaders = def?.network?.headers || {}
  const networkMode = String(def?.network?.mode || 'native').toLowerCase()
  async function request(opts) {
    const req = typeof opts === 'string' ? { url: opts } : { ...(opts || {}) }
    const res = await rpcCall('http_request', {
      url: String(req.url || ''),
      method: String(req.method || 'GET').toUpperCase(),
      params: req.params || null,
      headers: { ...defaultHeaders, ...(req.headers || {}) },
      body: req.json !== undefined ? JSON.stringify(req.json) : req.body ?? null,
      bodyBase64: req.bodyBase64 ?? null,
      multipart: req.multipart ?? null,
      isJson: req.json !== undefined,
      networkMode,
    })
    const bodyText = String(res?.body ?? res?.text ?? '')
    const statusNum = Number(res?.status || 0)
    return {
      status: statusNum,
      ok: statusNum >= 200 && statusNum < 400,
      headers: res?.headers || {},
      url: String(res?.url || req.url || ''),
      body: bodyText,
      text: bodyText,
      json() {
        return JSON.parse(bodyText)
      },
    }
  }
  function checkStatus(res) {
    if (!res || typeof res !== 'object') {
      throw ParkCompat.error('HTTP', 'Empty HTTP response')
    }
    const status = Number(res.status || 0)
    if (status < 200 || status >= 400) {
      throw ParkCompat.error('HTTP', `HTTP ${status}`, { status, url: res.url || '' })
    }
    return res
  }
  function ensureOk(opts, extraOpts) {
    // Hentai-Park plugins frequently call `source.http.ensureOk(await source.http.get(url))` synchronously.
    if (opts && typeof opts === 'object' && typeof opts.status === 'number' && !opts.method) {
      return checkStatus(opts)
    }
    const merged = typeof opts === 'string' ? { ...(extraOpts || {}), url: opts } : { ...(opts || {}) }
    return request(merged).then(checkStatus)
  }
  return {
    request,
    ensureOk,
    get: (url, opts = {}) => request({ ...opts, url, method: 'GET' }),
    post: (url, opts = {}) => request({ ...opts, url, method: 'POST' }),
    text: async (url, opts = {}) => (await ensureOk({ ...opts, url, method: opts.method || 'GET' })).body,
    json: async (url, opts = {}) => (await ensureOk({ ...opts, url, method: opts.method || 'GET' })).json(),
  }
}

const cookieStore = new Map()

function buildDefaultPrefs(def) {
  const prefs = {
    site: '',
    blockAI: false,
    nsfw: true,
    language: '',
    genre: '',
    content: '',
    apiDomain: '',
    managedAccount: {},
  }
  if (Array.isArray(def?.settings)) {
    for (const s of def.settings) {
      if (s?.key && s.default !== undefined && prefs[s.key] === undefined) {
        prefs[s.key] = s.default
      }
    }
  }
  return prefs
}

const ParkCompat = {
  register(def) {
    registeredParkDef = def
    if (def && typeof def === 'object') {
      const defaultCfg = buildDefaultPrefs(def)
      def.http = createParkHttp(def)
      def.prefs = def.prefs || defaultCfg
      def.config = def.config && typeof def.config === 'object' ? { ...defaultCfg, ...def.config } : defaultCfg
      def.wait = (ms) => new Promise((r) => setTimeout(r, Math.min(Number(ms) || 0, 2000)))
      if (typeof def.log !== 'function') {
        const noopLog = () => {}
        noopLog.info = () => {}
        noopLog.warn = () => {}
        noopLog.error = () => {}
        noopLog.debug = () => {}
        def.log = noopLog
      }
      def.origins = Array.isArray(def.origins) ? def.origins : Array.isArray(def.domains) ? def.domains : []
      def.store = {
        get: (k, fallback = null) => (memoryStore.has(k) ? memoryStore.get(k) : fallback),
        set: (k, v) => {
          memoryStore.set(k, v)
        },
        remove: (k) => {
          memoryStore.delete(k)
        },
        delete: (k) => {
          memoryStore.delete(k)
        },
        has: (k) => memoryStore.has(k),
        clear: () => {
          memoryStore.clear()
        },
        keys: () => Array.from(memoryStore.keys()),
        flush: () => Promise.resolve(),
      }
      def.cookies = {
        get: async (k) => cookieStore.get(k) ?? null,
        set: async (k, v) => {
          cookieStore.set(k, v)
        },
        getAll: async () => Object.fromEntries(cookieStore.entries()),
      }
    }
  },
  store: {
    get: async (k, fallback = null) => (memoryStore.has(k) ? memoryStore.get(k) : fallback),
    set: async (k, v) => {
      memoryStore.set(k, v)
    },
    remove: async (k) => {
      memoryStore.delete(k)
    },
    delete: async (k) => {
      memoryStore.delete(k)
    },
    has: async (k) => memoryStore.has(k),
    clear: async () => {
      memoryStore.clear()
    },
    keys: async () => Array.from(memoryStore.keys()),
    flush: async () => {},
  },
  rateLimiter: () => async (fn) => (typeof fn === 'function' ? await fn() : undefined),
  http: {
    rateLimiter: () => async (fn) => (typeof fn === 'function' ? await fn() : undefined),
  },
  xml: {
    parse: (s) => {
      const doc = makeMiniNode(s)
      doc.body = doc
      return doc
    },
  },
  error(code, message, extra) {
    let text = String(message || code || 'ParkError')
    if (extra && typeof extra === 'object') {
      const merged =
        extra.params && typeof extra.params === 'object' ? { ...extra, ...extra.params } : extra
      text = text.replace(/\{([a-zA-Z0-9_]+)\}/g, (full, k) => {
        if (merged[k] !== undefined && merged[k] !== null) return String(merged[k])
        if (k === 'value0' && merged.status !== undefined) return String(merged.status)
        if (k === 'status' && merged.value0 !== undefined) return String(merged.value0)
        return full
      })
    }
    const err = new Error(text)
    err.code = code || 'PARSE'
    if (extra && typeof extra === 'object') Object.assign(err, extra)
    return err
  },
  url: {
    parse(value, base, allowedHosts) {
      const raw = String(value || '').trim()
      if (!raw) return null
      try {
        const u = base ? new URL(raw, String(base)) : new URL(raw)
        if (u.protocol !== 'http:' && u.protocol !== 'https:') return null
        if (Array.isArray(allowedHosts) && allowedHosts.length > 0) {
          const host = u.hostname.toLowerCase()
          const ok = allowedHosts.some((d) => {
            const clean = String(d || '').trim().toLowerCase().replace(/^\.+/, '')
            return clean && (host === clean || host.endsWith(`.${clean}`))
          })
          if (!ok) return null
        }
        return u
      } catch {
        return null
      }
    },
    site(source, value) {
      const base =
        String(source?.homepage || source?.BASE || '').trim() ||
        (Array.isArray(source?.domains) && source.domains[0] ? `https://${source.domains[0]}` : '')
      const allowed = Array.isArray(source?.domains) ? source.domains : []
      return ParkCompat.url.parse(value, base || undefined, allowed)
    },
    response(source, res, fallbackUrl) {
      const candidate = res?.url || fallbackUrl || ''
      return ParkCompat.url.site(source, candidate) || ParkCompat.url.parse(candidate)
    },
  },
  comments: {
    text: (s) => stripTags(s),
    html: (s) => stripTags(s),
    url: (value, base) => {
      const u = ParkCompat.url.parse(value, base)
      return u ? u.href : ''
    },
  },
  html: {
    unescape: unescapeHtml,
    strip: (s) => stripTags(s),
    attr: (node, name) =>
      node && typeof node.getAttribute === 'function' ? String(node.getAttribute(name) ?? '') : '',
    text: (node) => (typeof node === 'string' ? stripTags(node) : String(node?.textContent || '').trim()),
    parse: (s) => {
      const doc = makeMiniNode(s)
      doc.body = doc.querySelector('body') || doc
      return doc
    },
    paragraphs: (node) => {
      if (!node) return []
      const rawHtml =
        typeof node === 'string'
          ? node
          : typeof node.innerHTML === 'string'
            ? node.innerHTML
            : String(node.textContent || '')
      if (!rawHtml) return []
      const withBreaks = rawHtml
        .replace(/<script[\s\S]*?<\/script>/gi, '\n')
        .replace(/<style[\s\S]*?<\/style>/gi, '\n')
        .replace(/<br\s*\/?>/gi, '\n')
        .replace(/<\/(?:p|div|li|h[1-6]|blockquote|section|article|tr)>/gi, '\n')
        .replace(/<[^>]+>/g, '')
      return unescapeHtml(withBreaks)
        .replace(/\r\n?/g, '\n')
        .split(/\n+/)
        .map((x) => x.replace(/[ \t\u00a0]+/g, ' ').trim())
        .filter(Boolean)
    },
  },
  utils: {
    toInt: (v, fallback = 0) => {
      const n = parseInt(String(v ?? '').replace(/,/g, ''), 10)
      return Number.isFinite(n) ? n : fallback
    },
    toFloat: (v, fallback = 0) => {
      const n = parseFloat(String(v ?? '').replace(/,/g, ''))
      return Number.isFinite(n) ? n : fallback
    },
    parseCount: (v) => {
      const s = String(v ?? '').trim().replace(/,/g, '')
      if (!s) return null
      const m = /([\d.]+)\s*([kKmMwW万亿]?)/.exec(s)
      if (!m) return null
      const base = parseFloat(m[1])
      if (!Number.isFinite(base)) return null
      const unit = m[2].toLowerCase()
      const mult = unit === 'k' ? 1e3 : unit === 'm' ? 1e6 : unit === 'w' || unit === '万' ? 1e4 : unit === '亿' ? 1e8 : 1
      return Math.round(base * mult)
    },
    formatDate: (v) => {
      if (v === undefined || v === null || v === '') return ''
      const num = Number(v)
      const d = Number.isFinite(num)
        ? new Date(num > 1e12 ? num : num * 1000)
        : new Date(String(v))
      if (Number.isNaN(d.getTime())) return String(v)
      return d.toISOString().slice(0, 10)
    },
    lruMap: (limit = 50) => {
      const max = Math.max(1, Number(limit) || 50)
      const map = new Map()
      return {
        get(k) {
          if (!map.has(k)) return undefined
          const val = map.get(k)
          map.delete(k)
          map.set(k, val)
          return val
        },
        set(k, val) {
          if (map.has(k)) map.delete(k)
          map.set(k, val)
          if (map.size > max) {
            const first = map.keys().next().value
            map.delete(first)
          }
          return this
        },
        has: (k) => map.has(k),
        delete: (k) => map.delete(k),
        clear: () => map.clear(),
        get size() {
          return map.size
        },
      }
    },
    mapLimit: async (items, limit, fn) => {
      const list = Array.isArray(items) ? items : []
      const concurrency = Math.max(1, Number(limit) || 3)
      const out = new Array(list.length)
      let nextIdx = 0
      async function worker() {
        while (nextIdx < list.length) {
          const i = nextIdx++
          out[i] = await fn(list[i], i)
        }
      }
      await Promise.all(Array.from({ length: Math.min(concurrency, list.length) }, worker))
      return out
    },
    rateLimiter: () => async (fn) => (typeof fn === 'function' ? await fn() : undefined),
  },
  crypto: {
    md5: (s) =>
      Array.isArray(s)
        ? s.map((item) => crypto.createHash('md5').update(String(item)).digest('hex'))
        : crypto.createHash('md5').update(String(s)).digest('hex'),
    md5Hex: (s) =>
      Array.isArray(s)
        ? s.map((item) => crypto.createHash('md5').update(String(item)).digest('hex'))
        : crypto.createHash('md5').update(String(s)).digest('hex'),
    sha256: (s) =>
      Array.isArray(s)
        ? s.map((item) => crypto.createHash('sha256').update(String(item)).digest('hex'))
        : crypto.createHash('sha256').update(String(s)).digest('hex'),
    sha256Hex: (s) =>
      Array.isArray(s)
        ? s.map((item) => crypto.createHash('sha256').update(String(item)).digest('hex'))
        : crypto.createHash('sha256').update(String(s)).digest('hex'),
    hmacSha256Hex: (key, data) =>
      crypto.createHmac('sha256', String(key)).update(String(data)).digest('hex'),
    uuid: () => crypto.randomUUID(),
    randomBytes: (n) => new Uint8Array(crypto.randomBytes(Math.max(1, Number(n) || 16))),
    digestBytes: (alg, data) => {
      const norm = String(alg || 'sha256').toLowerCase().replace(/[^a-z0-9]/g, '')
      const buf = typeof data === 'string' ? Buffer.from(data, 'utf8') : Buffer.from(data || [])
      return new Uint8Array(crypto.createHash(norm).update(buf).digest())
    },
    aesEcbDecrypt: (cipherBytes, keyBytes) => {
      const toHexOrBytes = (v) =>
        typeof v === 'string'
          ? /^[0-9a-fA-F]+$/.test(v) && v.length % 2 === 0
            ? Buffer.from(v, 'hex')
            : Buffer.from(v, 'utf8')
          : Buffer.from(v || [])
      const key = toHexOrBytes(keyBytes)
      const alg = key.length === 16 ? 'aes-128-ecb' : key.length === 24 ? 'aes-192-ecb' : 'aes-256-ecb'
      const decipher = crypto.createDecipheriv(alg, key, null)
      return new Uint8Array(Buffer.concat([decipher.update(toHexOrBytes(cipherBytes)), decipher.final()]))
    },
    aesGcmEncrypt: (plainBytes, keyBytes, ivBytes, aad) => {
      const toHexOrBytes = (v) =>
        typeof v === 'string'
          ? /^[0-9a-fA-F]+$/.test(v) && v.length % 2 === 0
            ? Buffer.from(v, 'hex')
            : Buffer.from(v, 'utf8')
          : Buffer.from(v || [])
      const key = toHexOrBytes(keyBytes)
      const alg = key.length === 16 ? 'aes-128-gcm' : key.length === 24 ? 'aes-192-gcm' : 'aes-256-gcm'
      const cipher = crypto.createCipheriv(alg, key, toHexOrBytes(ivBytes))
      if (aad !== undefined && aad !== null && aad !== '') {
        cipher.setAAD(typeof aad === 'string' ? Buffer.from(aad, 'utf8') : Buffer.from(aad))
      }
      const enc = Buffer.concat([cipher.update(toHexOrBytes(plainBytes)), cipher.final()])
      return new Uint8Array(Buffer.concat([enc, cipher.getAuthTag()]))
    },
    aesGcmDecrypt: (cipherWithTag, keyBytes, ivBytes, aad) => {
      const toHexOrBytes = (v) =>
        typeof v === 'string'
          ? /^[0-9a-fA-F]+$/.test(v) && v.length % 2 === 0
            ? Buffer.from(v, 'hex')
            : Buffer.from(v, 'utf8')
          : Buffer.from(v || [])
      const buf = toHexOrBytes(cipherWithTag)
      const key = toHexOrBytes(keyBytes)
      const alg = key.length === 16 ? 'aes-128-gcm' : key.length === 24 ? 'aes-192-gcm' : 'aes-256-gcm'
      const decipher = crypto.createDecipheriv(alg, key, toHexOrBytes(ivBytes))
      if (aad !== undefined && aad !== null && aad !== '') {
        decipher.setAAD(typeof aad === 'string' ? Buffer.from(aad, 'utf8') : Buffer.from(aad))
      }
      decipher.setAuthTag(buf.subarray(buf.length - 16))
      return new Uint8Array(Buffer.concat([decipher.update(buf.subarray(0, buf.length - 16)), decipher.final()]))
    },
    base64Encode: (s) => Buffer.from(String(s), 'utf8').toString('base64'),
    base64Decode: (s) => Buffer.from(String(s), 'base64').toString('utf8'),
  },
  net: {
    rateLimiter: () => async (fn) => (typeof fn === 'function' ? await fn() : undefined),
  },
  enableUpdateSubscriptions: (def) => def,
  createVoiceArchive: (opts) => {
    const base = String(opts?.base || '').replace(/\/+$/, '')
    const feedMap = (opts && typeof opts.feeds === 'object' && opts.feeds) || { all: '/' }
    const AUDIO_RE = /\.(mp3|m4a|aac|wav|flac|ogg|opus|wma|mp4|webm)$/i
    const IMG_RE = /\.(jpg|jpeg|png|webp|gif)$/i
    const joinPath = (dir, name) => `${String(dir || '').replace(/\/+$/, '')}/${String(name || '').replace(/^\/+/, '')}`

    async function listDir(http, dirPath, perPage = 60) {
      const res = await http.post(`${base}/api/fs/list`, {
        json: { path: dirPath || '/', password: '', page: 1, per_page: perPage, refresh: false },
      })
      http.ensureOk(res)
      const payload = res.json()
      if (payload && typeof payload.code === 'number' && payload.code !== 200) {
        throw ParkCompat.error('AUTH', String(payload.message || `目录访问受限 (code ${payload.code})`))
      }
      return Array.isArray(payload?.data?.content) ? payload.data.content : []
    }

    async function getFileMeta(http, filePath) {
      const res = await http.post(`${base}/api/fs/get`, {
        json: { path: filePath || '/', password: '' },
      })
      http.ensureOk(res)
      const payload = res.json()
      if (payload && typeof payload.code === 'number' && payload.code !== 200) {
        throw ParkCompat.error('AUTH', String(payload.message || `文件访问受限 (code ${payload.code})`))
      }
      return payload?.data || {}
    }

    return {
      async feed(key, req = {}) {
        const path = feedMap[key] || feedMap.all || '/'
        const page = Number(req?.page || 1)
        const res = await this.http.post(`${base}/api/fs/list`, {
          json: { path, password: '', page, per_page: 24, refresh: false },
        })
        this.http.ensureOk(res)
        const payload = res.json()
        const rows = Array.isArray(payload?.data?.content) ? payload.data.content : []
        return {
          items: rows.map((row) => ({
            id: joinPath(path, row.name),
            title: String(row.name || '未命名'),
            cover: String(row.thumb || ''),
            tags: row.is_dir ? ['目录'] : ['音频'],
          })),
        }
      },
      async search(req = {}) {
        const keyword = String(req?.keyword || '').trim()
        const page = Number(req?.page || 1)
        if (!keyword) return this.feed(this.defaultFeed || 'all', { page })
        const res = await this.http.post(`${base}/api/fs/search`, {
          json: { parent: '/', keywords: keyword, scope: 0, page, per_page: 24, password: '' },
        })
        this.http.ensureOk(res)
        const payload = res.json()
        const rows = Array.isArray(payload?.data?.content) ? payload.data.content : []
        return {
          items: rows.map((row) => ({
            id: joinPath(row.parent || '', row.name),
            title: String(row.name || '未命名'),
            cover: String(row.thumb || ''),
            tags: row.is_dir ? ['目录'] : ['音频'],
          })),
        }
      },
      async detail(id) {
        const path = String(id || '/')
        const baseName = path.split('/').filter(Boolean).pop() || path
        if (AUDIO_RE.test(path)) {
          const data = await getFileMeta(this.http, path)
          return {
            id: path,
            title: String(data.name || baseName),
            cover: String(data.thumb || ''),
            audioUrl: String(data.raw_url || ''),
          }
        }
        const rows = await listDir(this.http, path, 80)
        const episodes = []
        let cover = ''
        const subDirs = []
        for (const row of rows) {
          const full = joinPath(path, row.name)
          if (row.is_dir) {
            subDirs.push({ name: String(row.name || ''), path: full })
            if (!cover && row.thumb) cover = String(row.thumb)
          } else if (AUDIO_RE.test(String(row.name || ''))) {
            episodes.push({ id: full, title: String(row.name || full) })
          } else if (!cover && IMG_RE.test(String(row.name || '')) && row.thumb) {
            cover = String(row.thumb)
          }
        }
        // If this folder only has album subfolders, expand the first 2 in parallel so tracks load quickly.
        if (episodes.length === 0 && subDirs.length > 0) {
          const subLists = await Promise.all(
            subDirs.slice(0, 2).map(async (sub) => {
              try {
                return { sub, rows: await listDir(this.http, sub.path, 40) }
              } catch {
                return { sub, rows: [] }
              }
            }),
          )
          for (const { sub, rows: subRows } of subLists) {
            for (const row of subRows) {
              if (!row.is_dir && AUDIO_RE.test(String(row.name || ''))) {
                episodes.push({
                  id: joinPath(sub.path, row.name),
                  title: `${sub.name} / ${row.name}`,
                })
              } else if (!cover && row.thumb) {
                cover = String(row.thumb)
              }
            }
          }
        }
        return {
          id: path,
          title: baseName,
          cover,
          description: subDirs.length ? `包含 ${subDirs.length} 个子目录，已展开 ${episodes.length} 条可播放音轨` : `共 ${episodes.length} 条可播放音轨`,
          episodes,
        }
      },
      async media(filePath) {
        const path = String(filePath || '')
        if (!path) return { url: '' }
        const data = await getFileMeta(this.http, path)
        return { audioUrl: String(data.raw_url || '') }
      },
    }
  },
  createDomainResolver: (opts) => {
    const initial =
      String(opts?.initialOrigin || '').trim() ||
      (Array.isArray(opts?.defaults) ? String(opts.defaults[0] || '').trim() : '')
    let currentOrigin = initial
    const fallbackHttp = createParkHttp({})
    const resolveOrigin = async (httpClient) => {
      if (currentOrigin) return currentOrigin
      if (typeof opts?.discover === 'function') {
        try {
          const found = await opts.discover(httpClient || fallbackHttp)
          if (Array.isArray(found) && found[0]) {
            currentOrigin = String(found[0]).trim()
          }
        } catch {
          // ignore discover failure
        }
      }
      return currentOrigin
    }
    return {
      resolve: async (httpClient) => resolveOrigin(httpClient),
      candidates: () => (Array.isArray(opts?.defaults) ? opts.defaults : currentOrigin ? [currentOrigin] : []),
      request: async (sourceOrPath, pathOrOpts, extra) => {
        if (sourceOrPath && typeof sourceOrPath === 'object' && sourceOrPath.http) {
          const srcHttp = sourceOrPath.http
          const origin = (await resolveOrigin(srcHttp)) || initial
          const rawPath = String(pathOrOpts || '')
          const fullUrl = /^https?:\/\//i.test(rawPath)
            ? rawPath
            : origin
              ? `${origin.replace(/\/+$/, '')}/${rawPath.replace(/^\/+/, '')}`
              : rawPath
          const reqOpts = { ...(extra || {}), url: fullUrl }
          const response = await srcHttp.request(reqOpts)
          return { response, origin }
        }
        const req =
          typeof sourceOrPath === 'string'
            ? { ...(pathOrOpts || {}), url: sourceOrPath }
            : { ...(sourceOrPath || {}) }
        if (req.url && !/^https?:\/\//i.test(req.url) && currentOrigin) {
          req.url = `${currentOrigin.replace(/\/+$/, '')}/${String(req.url).replace(/^\/+/, '')}`
        }
        return fallbackHttp.ensureOk(req)
      },
    }
  },
}

const moduleObj = { exports: {} }
const context = vm.createContext(
  {
    module: moduleObj,
    exports: moduleObj.exports,
    host: hostBridge,
    Park: ParkCompat,
    console: sandboxConsole,
    JSON,
    Math,
    Date,
    URL,
    URLSearchParams,
    TextEncoder,
    TextDecoder,
    atob,
    btoa,
    setTimeout,
    clearTimeout,
  },
  { name: 'source-plugin-sandbox' },
)

function normalizeParkItems(rawItems, def) {
  if (!Array.isArray(rawItems)) return []
  return rawItems.map((it) => {
    const flatTags = []
    if (Array.isArray(it.tags)) {
      for (const t of it.tags) {
        if (typeof t === 'string') flatTags.push(t)
        else if (t && Array.isArray(t.tags)) {
          for (const sub of t.tags) {
            if (sub?.name) flatTags.push(String(sub.name))
          }
        } else if (t?.name) {
          flatTags.push(String(t.name))
        }
      }
    }
    return {
      id: String(it.id ?? ''),
      title: String(it.title ?? '未命名'),
      author: Array.isArray(it.authors) ? it.authors.join(', ') : it.author || '',
      cover: String(it.cover || ''),
      kind: mapParkKind(def?.type),
      tags: flatTags,
      url: String(it.url || ''),
    }
  })
}

async function main() {
  const code = fs.readFileSync(pluginPath, 'utf-8')
  const script = new vm.Script(code, { filename: pluginPath })
  script.runInContext(context, { timeout: 5000 })

  // 1) Park.register(...) plugin
  if (registeredParkDef) {
    const def = registeredParkDef
    if (action === '__manifest__') {
      const manifest = {
        id: def.key || '',
        name: def.name || def.key || '',
        version: def.version || '0.0.1',
        kind: mapParkKind(def.type),
        description: typeof def.description === 'string' ? def.description.trim() : '',
        category: typeof def.category === 'string' ? def.category.trim() : '',
        domains: Array.isArray(def.domains) ? def.domains : [],
        linkPatterns: Array.isArray(def.linkPatterns) ? def.linkPatterns : [],
        idPattern: typeof def.idPattern === 'string' ? def.idPattern : '',
        imageHeaders:
          def.imageHeaders && typeof def.imageHeaders === 'object' ? def.imageHeaders : {},
        imageDecrypt:
          def.imageDecrypt && typeof def.imageDecrypt === 'object' ? def.imageDecrypt : null,
        homepage: typeof def.homepage === 'string' ? def.homepage : '',
        metadataOnly: Boolean(def.metadataOnly),
        networkMode: String(def?.network?.mode || 'native').toLowerCase(),
        hasMedia: Boolean(
          typeof def.videos === 'function' ||
            typeof def.audios === 'function' ||
            typeof def.media === 'function' ||
            typeof def.play === 'function' ||
            typeof def.video === 'function' ||
            typeof def.audio === 'function',
        ),
        hasReverseSearch: typeof def.reverseSearch === 'function',
        hasComments: typeof def.comments === 'function',
        hasSearch: Boolean(
          typeof def.search === 'function' ||
            typeof def.feed === 'function' ||
            typeof def.ranking === 'function' ||
            typeof def.metadataSearch === 'function',
        ),
        feeds: Array.isArray(def.feeds)
          ? def.feeds
              .filter((f) => f && typeof f.key === 'string' && f.key.trim())
              .map((f) => ({
                key: String(f.key).trim(),
                label: String(f.label || f.name || f.key).trim(),
              }))
          : [],
        defaultFeed: typeof def.defaultFeed === 'string' ? def.defaultFeed.trim() : '',
        format: 'park',
      }
      process.stdout.write(JSON.stringify({ type: 'done', result: manifest }) + '\n')
      process.exit(0)
    }

    if (typeof def.init === 'function') {
      await def.init()
    }

    const params = paramsJson ? JSON.parse(paramsJson) : {}
    if (action === 'search') {
      const keyword = String(params.query || '').trim()
      const page = Number(params.page || 1)
      const reqCtx = {
        keyword,
        page,
        filters: params.filters || {},
        common: {},
        prefs: def.prefs || buildDefaultPrefs(def),
      }
      const requestedFeedKey = String(params.feedKey || '').trim()
      const feedKey =
        requestedFeedKey || def.defaultFeed || (Array.isArray(def.feeds) && def.feeds[0]?.key) || ''
      let res
      if (keyword && typeof def.search === 'function') {
        res = await def.search(reqCtx)
      } else if (typeof def.feed === 'function' && feedKey) {
        res = await def.feed(feedKey, { page, options: {}, common: {}, prefs: reqCtx.prefs })
      } else if (typeof def.search === 'function') {
        res = await def.search(reqCtx)
      } else if (typeof def.ranking === 'function' && Array.isArray(def.rankings) && def.rankings[0]?.key) {
        res = await def.ranking(def.rankings[0].key, { page, options: {}, common: {}, prefs: reqCtx.prefs })
      } else if (typeof def.metadataSearch === 'function') {
        res = await def.metadataSearch({ keyword, page, prefs: reqCtx.prefs })
      } else if (typeof def.reverseSearch === 'function') {
        res = { items: [] }
      } else {
        throw new Error('Park plugin does not implement search or feed')
      }
      const items = normalizeParkItems(res?.items || [], def)
      process.stdout.write(JSON.stringify({ type: 'done', result: { items, page } }) + '\n')
      process.exit(0)
    }

    if (action === 'detail') {
      const detailFn =
        typeof def.detail === 'function'
          ? def.detail
          : typeof def.metadataDetail === 'function'
            ? def.metadataDetail
            : null
      if (!detailFn) {
        throw new Error('Park plugin does not implement detail')
      }
      const d = await detailFn.call(def, params.id)
      const pages = []
      if (Array.isArray(d?.pages)) {
        for (const p of d.pages) {
          if (typeof p === 'string') pages.push(p)
          else if (p?.url) pages.push(String(p.url))
        }
      } else if (Array.isArray(d?.images)) {
        for (const p of d.images) {
          if (typeof p === 'string') pages.push(p)
          else if (p?.url) pages.push(String(p.url))
        }
      } else if (Array.isArray(d?.thumbnails) && d.thumbnails.length > 0) {
        for (const p of d.thumbnails) {
          if (typeof p === 'string') pages.push(p)
          else if (p?.url) pages.push(String(p.url))
        }
      } else if (d?.cover) {
        pages.push(String(d.cover))
      }
      const flatTags = []
      if (Array.isArray(d?.tags)) {
        for (const t of d.tags) {
          if (typeof t === 'string') flatTags.push(t)
          else if (t && Array.isArray(t.tags)) {
            for (const sub of t.tags) {
              if (sub?.name) flatTags.push(String(sub.name))
            }
          } else if (t?.name) flatTags.push(String(t.name))
        }
      }
      const inferStreamKind = (u) => {
        const lower = String(u || '').toLowerCase()
        if (lower.includes('.m3u8')) return 'hls'
        if (
          ['voice', 'asmr', 'audio'].includes(String(def.type || '').toLowerCase()) ||
          /\.(mp3|m4a|ogg|wav|flac)(\?|$)/i.test(lower)
        ) {
          return 'audio'
        }
        return 'video'
      }
      const mediaStreams = []
      const pushStream = (label, url) => {
        const u = String(url || '').trim()
        if (!u || mediaStreams.some((s) => s.url === u)) return
        mediaStreams.push({ label: String(label || '默认线路'), url: u, kind: inferStreamKind(u) })
      }
      if (d?.videoUrl) pushStream('视频直链', d.videoUrl)
      if (d?.audioUrl) pushStream('音频直链', d.audioUrl)
      if (d?.streamUrl) pushStream('播放流', d.streamUrl)
      for (const arr of [d?.streams, d?.tracks, d?.sources]) {
        if (Array.isArray(arr)) {
          for (const s of arr) {
            if (typeof s === 'string') pushStream('线路', s)
            else if (s?.url || s?.src) pushStream(s.label || s.name || s.quality || '线路', s.url || s.src)
          }
        }
      }
      const defTypeLower = String(def.type || d?.mediaKind || '').toLowerCase()
      const isMediaLikeType = ['video', 'voice', 'asmr', 'audio', 'multi'].includes(defTypeLower)
      const episodes = []
      const epSources = isMediaLikeType ? [d?.episodes, d?.chapters, d?.tracks] : [d?.episodes, d?.tracks]
      for (const arr of epSources) {
        if (Array.isArray(arr) && !episodes.length) {
          arr.forEach((ep, idx) => {
            if (typeof ep === 'string') {
              episodes.push({ id: ep, title: `第 ${idx + 1} 集` })
            } else if (ep && typeof ep === 'object') {
              episodes.push({
                id: String(ep.id ?? ep.chapterId ?? idx + 1),
                title: String(ep.title || ep.name || `第 ${idx + 1} 集`),
                ...(ep.url || ep.src ? { url: String(ep.url || ep.src) } : {}),
              })
            }
          })
        }
      }
      const gameUrl = String(d?.gameUrl || d?.playUrl || '')
      process.stdout.write(
        JSON.stringify({
          type: 'done',
          result: {
            ...d,
            pages,
            flatTags,
            mediaStreams,
            episodes,
            gameUrl,
            metadataOnly: Boolean(def.metadataOnly),
            hasMedia: Boolean(
              typeof def.videos === 'function' ||
                typeof def.audios === 'function' ||
                typeof def.media === 'function' ||
                typeof def.play === 'function' ||
                typeof def.video === 'function' ||
                typeof def.audio === 'function' ||
                typeof def.voiceDirectory === 'function' ||
                typeof def.voiceResource === 'function',
            ),
            hasComments: typeof def.comments === 'function',
            hasTextChapter: typeof def.textChapter === 'function',
            hasChapter: typeof def.chapter === 'function',
            hasResolveImage: typeof def.resolveImage === 'function',
            hasOnlineGame: typeof def.onlineGame === 'function',
            hasGameResources: typeof def.gameResources === 'function',
            hasResolveGameResource: typeof def.resolveGameResource === 'function',
            hasTavernAsset: typeof def.tavernAsset === 'function',
          },
        }) + '\n',
      )
      process.exit(0)
    }

    if (action === 'chapter') {
      if (typeof def.chapter !== 'function') {
        throw new Error('Plugin does not implement chapter')
      }
      const res =
        params.chapterId !== undefined && params.chapterId !== ''
          ? await def.chapter.call(def, params.id, params.chapterId)
          : await def.chapter.call(def, params.id)
      const rawPages = Array.isArray(res)
        ? res
        : Array.isArray(res?.pages)
          ? res.pages
          : Array.isArray(res?.images)
            ? res.images
            : []
      const pageItems = rawPages.map((p, idx) => {
        if (typeof p === 'string') {
          return { index: idx, url: p, token: '' }
        }
        return {
          index: idx,
          url: String(p?.url || p?.src || ''),
          token: p?.token !== undefined && p?.token !== null ? String(p.token) : '',
          ...(p?.width ? { width: Number(p.width) } : {}),
          ...(p?.height ? { height: Number(p.height) } : {}),
        }
      })
      const pages = pageItems.map((p) => p.url).filter(Boolean)
      process.stdout.write(
        JSON.stringify({
          type: 'done',
          result: {
            pages,
            pageItems,
            totalPages: pageItems.length,
            hasResolveImage: typeof def.resolveImage === 'function',
          },
        }) + '\n',
      )
      process.exit(0)
    }

    if (action === 'resolveImage') {
      if (typeof def.resolveImage !== 'function') {
        throw new Error('Plugin does not implement resolveImage')
      }
      const idx = Number(params.index ?? 0)
      const res = await def.resolveImage.call(def, {
        id: params.id,
        chapterId: params.chapterId ?? params.id,
        index: idx,
        token: params.token !== undefined && params.token !== '' ? String(params.token) : String(idx),
        retry: Number(params.retry ?? 0),
      })
      const url = typeof res === 'string' ? res : String(res?.url || res?.src || '')
      process.stdout.write(
        JSON.stringify({
          type: 'done',
          result: {
            url,
            headers: res && typeof res === 'object' && res.headers ? res.headers : {},
          },
        }) + '\n',
      )
      process.exit(0)
    }

    if (action === 'onlineGame') {
      if (typeof def.onlineGame !== 'function') {
        throw new Error('Plugin does not implement onlineGame')
      }
      const normalizeOnlineGameUrl = (raw) => {
        const str = String(raw || '').trim()
        if (!str) return ''
        try {
          const parsed = new URL(str)
          if (
            parsed.hostname.includes('_') &&
            parsed.hostname.toLowerCase().endsWith('.fgn.cdn.serverable.com')
          ) {
            parsed.hostname = 'fgn.cdn.serverable.com'
            return parsed.href
          }
          return str
        } catch {
          return str
        }
      }
      const res = await def.onlineGame.call(def, params.id)
      const rawUrl = typeof res === 'string' ? res : String(res?.url || res?.playUrl || '')
      const url = normalizeOnlineGameUrl(rawUrl)
      const player =
        typeof res === 'object' && res ? normalizeOnlineGameUrl(res.player || '') : ''
      process.stdout.write(
        JSON.stringify({
          type: 'done',
          result: {
            kind: String(res?.kind || 'html'),
            url,
            ...(player ? { player } : {}),
          },
        }) + '\n',
      )
      process.exit(0)
    }

    if (action === 'tavernAsset') {
      if (typeof def.tavernAsset !== 'function') {
        throw new Error('Plugin does not implement tavernAsset')
      }
      const res = await def.tavernAsset.call(def, params.id)
      process.stdout.write(
        JSON.stringify({
          type: 'done',
          result: res ?? {},
        }) + '\n',
      )
      process.exit(0)
    }

    if (action === 'gameResources') {
      if (typeof def.gameResources !== 'function') {
        throw new Error('Plugin does not implement gameResources')
      }
      const raw = await def.gameResources.call(def, params.id)
      const list = Array.isArray(raw) ? raw : Array.isArray(raw?.items) ? raw.items : []
      const items = list.map((r, idx) => {
        const rawChannels = Array.isArray(r?.channels) ? r.channels : []
        const channels = rawChannels.map((ch, cidx) => ({
          id: String(ch?.id ?? cidx),
          label: String(ch?.label || ch?.name || ch?.provider || `线路 ${cidx + 1}`),
          kind: String(ch?.kind || 'external'),
          url: String(ch?.url || ''),
          size: String(ch?.size || ''),
        }))
        return {
          id: String(r?.id ?? idx),
          title: String(r?.title || r?.name || `资源 ${idx + 1}`),
          version: String(r?.version || ''),
          size: String(r?.size || ''),
          platforms: Array.isArray(r?.platforms) ? r.platforms.map(String) : [],
          languages: Array.isArray(r?.languages) ? r.languages.map(String) : [],
          notes: String(r?.notes || r?.remark || ''),
          status: String(r?.status || ''),
          channels,
        }
      })
      process.stdout.write(
        JSON.stringify({
          type: 'done',
          result: { items },
        }) + '\n',
      )
      process.exit(0)
    }

    if (action === 'resolveGameResource') {
      if (typeof def.resolveGameResource !== 'function') {
        throw new Error('Plugin does not implement resolveGameResource')
      }
      const res = await def.resolveGameResource.call(def, params.id, params.resourceId, params.channelId)
      const urls = Array.isArray(res?.urls)
        ? res.urls.map(String).filter(Boolean)
        : res?.url
          ? [String(res.url)]
          : []
      process.stdout.write(
        JSON.stringify({
          type: 'done',
          result: {
            url: urls[0] || String(res?.url || ''),
            urls,
            kind: String(res?.kind || 'external'),
            extractionCode: String(res?.extractionCode || res?.code || res?.password || ''),
            archivePassword: String(res?.archivePassword || res?.extractPassword || ''),
          },
        }) + '\n',
      )
      process.exit(0)
    }

    if (action === 'textChapter') {
      const textFn = def.textChapter || def.chapter
      if (typeof textFn !== 'function') {
        throw new Error('Plugin does not implement textChapter')
      }
      const res = await textFn.call(def, params.id, params.chapterId || undefined)
      let paragraphs = []
      if (typeof res === 'string') {
        paragraphs = res.split(/\r?\n+/).map((s) => s.trim()).filter(Boolean)
      } else if (Array.isArray(res?.paragraphs)) {
        paragraphs = res.paragraphs.map((s) => String(s || '').trim()).filter(Boolean)
      } else if (typeof res?.text === 'string' || typeof res?.content === 'string' || typeof res?.body === 'string') {
        const rawText = String(res.text || res.content || res.body || '')
        paragraphs = rawText.split(/\r?\n+/).map((s) => s.trim()).filter(Boolean)
      }
      process.stdout.write(
        JSON.stringify({
          type: 'done',
          result: {
            title: String(res?.title || ''),
            paragraphs,
            text: paragraphs.join('\n\n'),
          },
        }) + '\n',
      )
      process.exit(0)
    }

    if (action === 'comments') {
      if (typeof def.comments !== 'function') {
        process.stdout.write(JSON.stringify({ type: 'done', result: { items: [], hasNext: false } }) + '\n')
        process.exit(0)
      }
      const res = await def.comments(params.id, { page: Number(params.page || 1) })
      process.stdout.write(JSON.stringify({ type: 'done', result: res ?? { items: [], hasNext: false } }) + '\n')
      process.exit(0)
    }

    if (action === 'reverseSearch') {
      if (typeof def.reverseSearch !== 'function') {
        throw new Error('Plugin does not implement reverseSearch')
      }
      const res = await def.reverseSearch({
        base64: String(params.base64 || ''),
        mimeType: String(params.mimeType || 'image/jpeg'),
        fileName: String(params.fileName || 'query.jpg'),
      })
      process.stdout.write(JSON.stringify({ type: 'done', result: res ?? { items: [] } }) + '\n')
      process.exit(0)
    }

    if (action === 'media') {
      const workId = String(params.id || '')
      const epId = String(params.episodeId || params.chapterId || params.trackId || '')
      const isAudioType = ['voice', 'asmr', 'audio'].includes(String(def.type || '').toLowerCase())
      const streams = []
      const addUrl = (label, u, forcedKind = '', streamHeaders = null) => {
        const s = String(u || '').trim()
        if (s && !streams.some((x) => x.url === s)) {
          const lower = s.toLowerCase()
          const kind =
            forcedKind ||
            (lower.includes('.m3u8') || lower.includes('/hls/')
              ? 'hls'
              : isAudioType || /\.(mp3|m4a|ogg|wav|flac)(\?|$)/i.test(lower)
                ? 'audio'
                : 'video')
          const cleanHeaders =
            streamHeaders && typeof streamHeaders === 'object'
              ? Object.fromEntries(
                  Object.entries(streamHeaders)
                    .filter(([k, v]) => k && v !== undefined && v !== null)
                    .map(([k, v]) => [String(k), String(v)]),
                )
              : undefined
          streams.push({
            label: label || '默认线路',
            url: s,
            kind,
            ...(cleanHeaders && Object.keys(cleanHeaders).length > 0 ? { headers: cleanHeaders } : {}),
          })
        }
      }
      const collectFromMediaResult = (res, fallbackLabel = '线路') => {
        if (typeof res === 'string') {
          addUrl(fallbackLabel, res)
        } else if (Array.isArray(res)) {
          for (const s of res) {
            if (typeof s === 'string') addUrl(fallbackLabel, s)
            else if (s?.url || s?.src) {
              addUrl(
                s.label || s.name || (s.quality ? `${s.quality}P` : fallbackLabel),
                s.url || s.src,
                s.format === 'hls' ? 'hls' : '',
                s.headers || null,
              )
            }
          }
        } else if (res && typeof res === 'object') {
          if (res.url) addUrl(fallbackLabel, res.url, '', res.headers || null)
          if (res.videoUrl) addUrl('视频直链', res.videoUrl, '', res.headers || null)
          if (res.audioUrl) addUrl('音频直链', res.audioUrl, '', res.headers || null)
          for (const arr of [res.streams, res.sources, res.videos, res.audios]) {
            if (Array.isArray(arr)) {
              for (const s of arr) {
                if (typeof s === 'string') addUrl(fallbackLabel, s)
                else if (s?.url || s?.src) {
                  addUrl(
                    s.label || s.name || (s.quality ? `${s.quality}P` : fallbackLabel),
                    s.url || s.src,
                    s.format === 'hls' ? 'hls' : '',
                    s.headers || res.headers || null,
                  )
                }
              }
            }
          }
        }
      }

      if (typeof def.voiceDirectory === 'function' && !epId) {
        try {
          const dir = await def.voiceDirectory.call(def, workId, workId, {})
          const items = Array.isArray(dir?.items) ? dir.items : Array.isArray(dir) ? dir : []
          const playable = items.filter((it) => it && (it.type === 'audio' || it.type === 'video' || !it.type))
          const voiceEpisodes = playable.map((tr, idx) => ({
            id: String(tr.id || idx + 1),
            title: String(tr.name || `音轨 ${idx + 1}`),
          }))
          const firstTrack = playable[0]
          if (firstTrack) {
            let resolved = false
            if (typeof def.videos === 'function') {
              try {
                const r = await def.videos.call(def, workId, firstTrack.id)
                const before = streams.length
                collectFromMediaResult(r, String(firstTrack.name || '音轨 1'))
                resolved = streams.length > before
              } catch (_) {}
            }
            if (!resolved && typeof def.voiceResource === 'function') {
              try {
                const r = await def.voiceResource.call(def, workId, firstTrack.id)
                const u = typeof r === 'string' ? r : String(r?.url || r?.src || '')
                if (u) addUrl(String(firstTrack.name || r?.name || '音轨 1'), u, firstTrack.type === 'video' ? 'video' : '')
              } catch (_) {}
            }
          }
          if (streams.length > 0) {
            process.stdout.write(
              JSON.stringify({
                type: 'done',
                result: { url: streams[0]?.url || '', streams, episodes: voiceEpisodes, pages: [] },
              }) + '\n',
            )
            process.exit(0)
          }
        } catch (_) {
          // fall through to standard mediaFn
        }
      }

      const mediaFn =
        def.videos || def.audios || def.media || def.play || def.episode || def.video || def.audio
      if (typeof mediaFn === 'function') {
        const res = epId
          ? await mediaFn.call(def, workId || epId, epId)
          : await mediaFn.call(def, params.id ?? params)
        collectFromMediaResult(res, '默认线路')
        const pages = Array.isArray(res?.pages)
          ? res.pages.map((p) => (typeof p === 'string' ? p : String(p?.url || ''))).filter(Boolean)
          : []
        process.stdout.write(
          JSON.stringify({
            type: 'done',
            result: { url: streams[0]?.url || '', streams, pages },
          }) + '\n',
        )
        process.exit(0)
      }
      if (typeof def.voiceResource === 'function' && epId) {
        const r = await def.voiceResource.call(def, workId, epId)
        const u = typeof r === 'string' ? r : String(r?.url || r?.src || '')
        if (u) addUrl(String(r?.name || '默认音轨'), u)
        process.stdout.write(
          JSON.stringify({
            type: 'done',
            result: { url: streams[0]?.url || '', streams, pages: [] },
          }) + '\n',
        )
        process.exit(0)
      }
    }

    const fn = def[action]
    if (typeof fn !== 'function') {
      throw new Error(`Park plugin does not implement action: ${action}`)
    }
    const val = await fn.call(def, params)
    process.stdout.write(JSON.stringify({ type: 'done', result: val ?? null }) + '\n')
    process.exit(0)
  }

  // 2) Native CommonJS plugin
  const plugin = moduleObj.exports?.default || moduleObj.exports
  if (!plugin || typeof plugin !== 'object') {
    throw new Error('Plugin must export an object via module.exports or call Park.register(...)')
  }

  if (action === '__manifest__') {
    const manifest = plugin.manifest || {}
    process.stdout.write(JSON.stringify({ type: 'done', result: manifest }) + '\n')
    process.exit(0)
  }

  const fn = plugin[action]
  if (typeof fn !== 'function') {
    throw new Error(`Plugin does not implement action: ${action}`)
  }

  const params = paramsJson ? JSON.parse(paramsJson) : {}
  const result = await fn(params, hostBridge)
  process.stdout.write(JSON.stringify({ type: 'done', result: result ?? null }) + '\n')
  process.exit(0)
}

main().catch((err) => {
  process.stdout.write(
    JSON.stringify({ type: 'error', error: err?.message || String(err) }) + '\n',
  )
  process.exit(1)
})
