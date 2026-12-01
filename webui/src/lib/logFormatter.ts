const ANSI_PATTERN = /\u001b\[[0-9;]*m/g

// Python logging prefix: "2026-11-04 09:10:21 media-workbench INFO (core.py:213) - "
const PYTHON_LOG_PREFIX =
  /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\s+\S+\s+(?:INFO|WARNING|WARN|ERROR|DEBUG|CRITICAL)\s+\([^)]+\)\s*-\s*/i

// Leading bracket tag(s): "[DouYinCrawler.search] " or "[skip] "
const BRACKET_TAG_PREFIX = /^(?:\[[^\]]+\]\s*)+/

const PLATFORM_NAMES: Record<string, string> = {
  dy: '抖音',
  douyin: '抖音',
  xhs: '小红书',
  xiaohongshu: '小红书',
  bili: '哔哩哔哩',
  bilibili: '哔哩哔哩',
  ks: '快手',
  kuaishou: '快手',
  wb: '微博',
  weibo: '微博',
  tieba: '百度贴吧',
  zhihu: '知乎',
  yt: 'YouTube',
  youtube: 'YouTube',
  ig: 'Instagram',
  instagram: 'Instagram',
  x: 'X (Twitter)',
  twitter: 'X (Twitter)',
  tk: 'TikTok',
  tiktok: 'TikTok',
  rdt: 'Reddit',
  reddit: 'Reddit',
  bsy: 'Bluesky',
  bluesky: 'Bluesky',
  dvt: 'Dev.to',
  devto: 'Dev.to',
  mst: 'Mastodon',
  mastodon: 'Mastodon',
  feed: 'RSS 订阅',
}

const CRAWLER_TYPE_NAMES: Record<string, string> = {
  search: '关键词搜索',
  detail: '指定作品详情',
  creator: '创作者主页',
}

const STOP_REASON_NAMES: Record<string, string> = {
  risk_control: '触发平台风控验证，请稍后重试或重新扫码登录',
  human_verification: '平台要求人机验证，请重新开始采集并在弹出的窗口里拖动滑块完成验证',
  login_required: '平台要求登录验证，请先完成平台登录',
  auth_expired: '平台登录凭证已过期，请重新登录',
  rate_limit: '访问过于频繁触发限流，请稍后再试',
  network_error: '网络连接异常，请检查网络或代理设置',
}

function platformLabel(raw: string): string {
  const key = raw.trim().toLowerCase()
  return PLATFORM_NAMES[key] || raw.trim()
}

function crawlerTypeLabel(raw: string): string {
  const key = raw.trim().toLowerCase()
  return CRAWLER_TYPE_NAMES[key] || raw.trim()
}

export interface FormattedLog {
  skip: boolean
  level: 'info' | 'success' | 'warning' | 'error' | 'debug'
  friendlyText: string
  rawErrorText?: string
}

/**
 * 判断是否为对用户毫无意义的纯底层进程/句柄噪音日志
 */
function isInternalNoise(body: string, rawTag: string): boolean {
  const lower = body.toLowerCase()
  const tagLower = rawTag.toLowerCase()

  // 信号处理器注册、浏览器调试端口、进程目录等底层噪音
  if (
    lower.includes('sigint handler already exists') ||
    lower.includes('sigterm handler already exists') ||
    lower.includes('cleanup handlers registered') ||
    lower.includes('atexit: cleaning up browser process') ||
    lower.includes('received signal') ||
    lower.includes('browser process already exited') ||
    lower.includes('browser process group does not exist') ||
    lower.startsWith('debug port:') ||
    lower.startsWith('headless mode:') ||
    lower.startsWith('browser path:') ||
    lower.startsWith('user data directory:') ||
    lower.startsWith('connecting to existing browser via cdp:') ||
    lower.startsWith('waiting for browser to be ready on port') ||
    lower.startsWith('launching browser:')
  ) {
    return true
  }

  // 把整页原始字典直接打出来的调试噪音
  if (
    lower.startsWith('search notes response:') ||
    lower.startsWith('note details:') ||
    (lower.includes('aweme_list:[') && body.length > 160)
  ) {
    return true
  }

  if (tagLower.includes('cdpbrowsermanager') && lower.includes('handler')) {
    return true
  }

  return false
}

/**
 * 将正常/进度类日志翻译为用户易懂的中文描述
 */
function translateNormalMessage(body: string): string {
  let m: RegExpMatchArray | null

  // 1. 启动命令
  m = body.match(/^Starting crawler:\s*(.+)$/i)
  if (m) {
    const cmd = m[1]
    const platMatch = cmd.match(/--platform\s+(\S+)/)
    const typeMatch = cmd.match(/--type\s+(\S+)/)
    const kwMatch = cmd.match(/--keywords\s+([^\s-]+)/)
    const plat = platMatch ? platformLabel(platMatch[1]) : '目标平台'
    const ctype = typeMatch ? crawlerTypeLabel(typeMatch[1]) : '数据采集'
    const kw = kwMatch ? `（关键词：${kwMatch[1]}）` : ''
    return `正在准备启动【${plat}】${ctype}任务${kw}…`
  }

  // 2. 启动成功
  m = body.match(/^Crawler started on platform:\s*([^,]+),\s*type:\s*(.+)$/i)
  if (m) {
    return `【${platformLabel(m[1])}】${crawlerTypeLabel(m[2])}任务已启动，正在连接平台服务…`
  }

  // 3. 采集完成
  if (/^Crawler completed successfully$/i.test(body)) {
    return '本次采集任务已全部完成'
  }
  if (/Crawler finished\s*\.*/i.test(body)) {
    return '平台数据抓取流程已执行完毕'
  }
  if (/^Crawler process terminated$/i.test(body)) {
    return '采集任务已停止'
  }

  // 4. 浏览器环境与登录态
  if (
    /Launching browser using (?:CDP|standard) mode/i.test(body) ||
    /使用(?:CDP|标准)模式启动浏览器/i.test(body)
  ) {
    return '正在启动内置浏览器采集环境…'
  }
  if (/Browser is ready on port/i.test(body) || /Successfully connected to existing browser/i.test(body)) {
    return '内置浏览器环境已就绪'
  }
  if (/Closing browser process/i.test(body) || /Browser process closed/i.test(body)) {
    return '正在关闭内置浏览器环境'
  }
  if (/Begin (?:pong|to check login state)/i.test(body)) {
    return '正在校验平台登录状态…'
  }
  if (
    /Use cache login state get web interface successfull!/i.test(body) ||
    /Login status confirmed/i.test(body) ||
    /Login state result:\s*True/i.test(body)
  ) {
    return '平台登录状态校验通过'
  }
  if (/Login state result:\s*False/i.test(body)) {
    return '当前未检测到有效登录状态，准备进行登录验证'
  }
  if (/Begin login .* by qrcode/i.test(body) || /find_login_qrcode/i.test(body)) {
    return '正在获取登录二维码，请准备扫码登录…'
  }
  if (/waiting for scan code login/i.test(body)) {
    return '等待扫码登录中，请在弹出的窗口中完成扫码…'
  }
  if (/Begin login .* by cookie/i.test(body)) {
    return '正在使用已保存的 Cookie 凭证登录平台…'
  }
  if (/Login successful/i.test(body)) {
    return '平台登录成功，即将开始采集数据'
  }

  // 5. 搜索与翻页
  if (/^Begin search .* keywords$/i.test(body)) {
    return '开始按关键词搜索平台内容…'
  }
  m = body.match(/^Current (?:search )?keyword:\s*(.+)$/i)
  if (m) {
    return `正在搜索关键词「${m[1].trim()}」`
  }
  m = body.match(/^search\s+\S+\s+keyword:\s*([^,]+),\s*page:\s*(\d+)/i)
  if (m) {
    return `正在抓取关键词「${m[1].trim()}」第 ${m[2]} 页的内容…`
  }
  m = body.match(/^Skip(?:\s+page)?[:\s]+(\d+)/i)
  if (m) {
    return `已跳过第 ${m[1]} 页`
  }
  if (/^No more content!?$/i.test(body)) {
    return '已到达最后一页，没有更多内容了'
  }

  // 6. 作品详情、短链解析与创作者
  if (/^Parsing video URLs/i.test(body)) {
    return '正在解析输入的作品链接…'
  }
  m = body.match(/^Resolving short (?:URL|link):\s*(.+)$/i)
  if (m) {
    return `正在解析短链接：${m[1].trim()}`
  }
  m = body.match(/^(?:Resolved to|Short link resolved to aweme ID|Parsed aweme ID):\s*(.+)$/i)
  if (m) {
    return `作品链接解析成功（ID: ${m[1].trim()}）`
  }
  m = body.match(/^Parse (?:note|creator) url info:/i)
  if (m) {
    return '已解析目标链接信息'
  }
  m = body.match(/^Begin get note detail,\s*note_id:\s*(\S+)/i)
  if (m) {
    return `正在获取作品详情（ID: ${m[1]}）…`
  }
  if (/^Begin get .* creators$/i.test(body)) {
    return '开始获取创作者主页信息与作品列表…'
  }
  m = body.match(/get sec_user_id:\S+\s+video len\s*:\s*(\d+)/i)
  if (m) {
    return `已获取到创作者本页作品，共 ${m[1]} 条`
  }

  // 7. 评论与休眠礼貌等待
  if (/Crawling comment mode is not enabled/i.test(body)) {
    return '本次任务未开启评论采集，已跳过评论抓取'
  }
  m = body.match(/^(?:aweme_id|note_id|video_id):\s*(\S+)\s+comments have all been obtained/i)
  if (m) {
    return `作品（ID: ${m[1]}）的评论已采集完成`
  }
  m = body.match(/^Sleeping for\s+([\d.]+)\s+seconds after page\s+(\d+)/i)
  if (m) {
    return `第 ${m[2]} 页抓取完成，礼貌等待 ${m[1]} 秒后继续下一页…`
  }
  m = body.match(/^Sleeping for\s+([\d.]+)\s+seconds after fetching/i)
  if (m) {
    return `当前作品抓取完成，礼貌等待 ${m[1]} 秒后继续…`
  }

  // 8. 词云与存储
  if (/No comments data found/i.test(body) || /No valid comment content found/i.test(body)) {
    return '暂无可用于生成词云的评论内容'
  }
  m = body.match(/Generating wordcloud from\s+(\d+)\s+comments/i)
  if (m) {
    return `正在根据 ${m[1]} 条评论生成词云图…`
  }
  if (/Wordcloud generated successfully/i.test(body)) {
    return '评论词云图已生成完成'
  }
  if (/Skipping word cloud generation/i.test(body)) {
    return '词云生成任务正在进行中，跳过重复生成'
  }

  return body
}

/**
 * 将警告日志翻译为用户易懂的橘黄色提示信息
 */
function translateWarningMessage(body: string): string {
  let m: RegExpMatchArray | null

  if (/^Stopping crawler process/i.test(body)) {
    return '正在停止采集任务，请稍候…'
  }
  if (/Process not responding, sending SIGKILL/i.test(body)) {
    return '采集进程未及时响应，正在强制结束进程…'
  }
  m = body.match(/^Crawler exited with code:\s*(-?\d+)/i)
  if (m) {
    return `采集进程已退出（状态码：${m[1]}），若未采全可尝试重新运行`
  }
  m = body.match(/Retrying .* in\s+([\d.]+)s.*\(Attempt\s+(\d+)\/(\d+)\)/i)
  if (m) {
    return `网络请求暂时波动，将在 ${m[1]} 秒后进行第 ${m[2]}/${m[3]} 次自动重试…`
  }
  m = body.match(/触发限流，等待\s*([\d.]+)s\s*后重试/i)
  if (m) {
    return `访问较快触发平台限流保护，等待 ${m[1]} 秒后自动继续…`
  }
  if (/Could not find 'cursor' in response/i.test(body) || /'is_end' .* not in cursor/i.test(body)) {
    return '该作品暂无更多评论分页数据，已自动结束评论翻页'
  }
  m = body.match(/Failed to get note detail,\s*Id:\s*([^,]+),\s*跳过继续/i)
  if (m) {
    return `作品（ID: ${m[1].trim()}）详情暂时无法获取，已自动跳过并继续后续采集`
  }
  m = body.match(/Note not found:\s*([^,]+)/i)
  if (m) {
    return `未找到该作品（ID: ${m[1].trim()}），可能已被作者删除或隐藏`
  }
  if (/Failed to update progress file/i.test(body) || /Failed to prepare crawl progress file/i.test(body)) {
    return '本地进度缓存更新延迟，不影响实际采集数据落盘'
  }
  if (/CAPTCHA appeared/i.test(body)) {
    return '平台出现了人机验证，请在弹出的浏览器窗口中手动完成验证'
  }
  if (/Unexpected status code:\s*(\d+)/i.test(body)) {
    m = body.match(/Unexpected status code:\s*(\d+)/i)
    return `解析链接时平台返回了非预期状态码（HTTP ${m ? m[1] : ''}），正在尝试兼容处理`
  }

  return body
}

/**
 * 将错误日志拆分为：用户看得懂的中文原因 + 括号内的真实原始错误日志
 */
function translateErrorMessage(cleanedFullLine: string, body: string): {
  friendlyText: string
  rawErrorText: string
} {
  let m: RegExpMatchArray | null

  // 如果已经是「中文说明（原始错误）」格式，直接拆分复用
  const existingParen = body.match(/^([^()（）]{4,})[（(](.+)[）)]$/)
  if (existingParen && /[\u4e00-\u9fa5]/.test(existingParen[1])) {
    return {
      friendlyText: existingParen[1].trim(),
      rawErrorText: existingParen[2].trim(),
    }
  }

  m = body.match(/^Crawler finished with reason:\s*(.+)$/i)
  if (m) {
    const code = m[1].trim()
    const reasonText = STOP_REASON_NAMES[code] || `采集因异常原因中断：${code}`
    return {
      friendlyText: reasonText,
      rawErrorText: cleanedFullLine,
    }
  }

  if (body.includes('账号也许被风控了') || /account blocked|risk_control|风控/i.test(body)) {
    m = body.match(/keyword:\s*(\S+)\s+failed/i)
    const target = m ? `搜索关键词「${m[1]}」失败，` : '数据采集请求受阻，'
    return {
      friendlyText: `${target}当前账号或网络可能触发了平台风控验证，建议暂停片刻或在平台配置中重新登录`,
      rawErrorText: cleanedFullLine,
    }
  }

  if (/AuthExpired|登录.*过期|login.*expired|login_required/i.test(body)) {
    return {
      friendlyText: '平台登录状态已失效或需要重新验证，请重新扫码或更新 Cookie 后再试',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/Failed to decode JSON from response/i.test(body)) {
    const statusMatch = body.match(/status_code:\s*(\d+)/i)
    const statusHint = statusMatch ? `（状态码 ${statusMatch[1]}）` : ''
    return {
      friendlyText: `平台接口返回数据异常${statusHint}，可能遇到了访问频次限制或临时验证拦截`,
      rawErrorText: cleanedFullLine,
    }
  }

  if (/Max retries reached .* Skipping comments/i.test(body) || /get comments failed/i.test(body)) {
    return {
      friendlyText: '多次重试后仍无法获取该作品的评论列表，已跳过该作品评论',
      rawErrorText: cleanedFullLine,
    }
  }

  if (
    /unavailable:/i.test(body) ||
    /have not fund note detail/i.test(body) ||
    /Get (?:aweme|note) detail error/i.test(body)
  ) {
    return {
      friendlyText: '获取作品详情失败，该作品可能已被删除、设为私密或暂时受限',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/Failed to resolve short (?:link|URL)/i.test(body) || /Failed to parse (?:video|creator) URL/i.test(body)) {
    return {
      friendlyText: '作品或创作者链接解析失败，请检查输入的分享链接是否完整有效',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/_ensure_subtitles|字幕下载失败|字幕下载未完成|Unable to download video subtitles/i.test(body)) {
    return {
      friendlyText: '平台字幕下载失败（视频已保存），可稍后重试或改用本地字幕生成',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/媒体下载异常|download.*error|download.*failed/i.test(body)) {
    return {
      friendlyText: '媒体文件下载失败，可能是源地址失效或网络中断',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/Failed to launch browser|CDP browser launch failed|Browser failed to be ready/i.test(body)) {
    return {
      friendlyText: '启动内置浏览器失败，请检查本机 Chrome/Edge 浏览器是否可用或被安全软件拦截',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/Pong .* failed/i.test(body) || /login .* failed/i.test(body)) {
    return {
      friendlyText: '平台登录校验未通过，正在尝试重新发起登录流程',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/Timeout|timed out/i.test(body)) {
    return {
      friendlyText: '请求平台接口超时，请检查当前网络连接或代理设置是否顺畅',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/ConnectError|Connection refused|ProxyError|SSLError|Network/i.test(body)) {
    return {
      friendlyText: '网络连接异常，无法连接到目标平台服务器，请检查网络或代理配置',
      rawErrorText: cleanedFullLine,
    }
  }

  if (/Failed to start crawler/i.test(body)) {
    return {
      friendlyText: '启动采集任务失败，请检查运行环境配置',
      rawErrorText: cleanedFullLine,
    }
  }

  // 如果原本就是纯中文错误说明，直接展示中文并附上原始日志
  if (/[\u4e00-\u9fa5]/.test(body) && body === cleanedFullLine) {
    return {
      friendlyText: body,
      rawErrorText: '',
    }
  }

  return {
    friendlyText: '采集过程中遇到异常，系统已记录详细错误信息',
    rawErrorText: cleanedFullLine,
  }
}

export function formatLogEntry(log: {
  id: number
  timestamp: string
  level: string
  message: string
}): FormattedLog {
  const noAnsi = (log.message || '').replace(ANSI_PATTERN, '').trim()
  const withoutPyPrefix = noAnsi.replace(PYTHON_LOG_PREFIX, '').trim()
  const tagMatch = withoutPyPrefix.match(BRACKET_TAG_PREFIX)
  const rawTag = tagMatch ? tagMatch[0].trim() : ''
  const body = withoutPyPrefix.replace(BRACKET_TAG_PREFIX, '').trim() || withoutPyPrefix

  let level = (log.level || 'info').toLowerCase() as FormattedLog['level']
  if (!['info', 'success', 'warning', 'error', 'debug'].includes(level)) {
    level = 'info'
  }

  // CAPTCHA 出现时升级为 warning 提醒用户
  if (/CAPTCHA appeared/i.test(body) && level === 'info') {
    level = 'warning'
  }

  if (level !== 'error' && isInternalNoise(body, rawTag)) {
    return {
      skip: true,
      level,
      friendlyText: '',
    }
  }

  if (level === 'error') {
    const { friendlyText, rawErrorText } = translateErrorMessage(withoutPyPrefix, body)
    return {
      skip: false,
      level: 'error',
      friendlyText,
      rawErrorText: rawErrorText && rawErrorText !== friendlyText ? rawErrorText : undefined,
    }
  }

  if (level === 'warning') {
    return {
      skip: false,
      level: 'warning',
      friendlyText: translateWarningMessage(body),
    }
  }

  return {
    skip: false,
    level,
    friendlyText: translateNormalMessage(body),
  }
}
