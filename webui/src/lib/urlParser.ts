export interface ParsedId {
  id: string
  type: 'video' | 'creator' | 'unknown'
  original: string
  isValid: boolean
}

// URL patterns for different platforms
const platformPatterns: Record<string, {
  video: RegExp[]
  creator: RegExp[]
}> = {
  xhs: {
    video: [
      /xiaohongshu\.com\/explore\/([a-zA-Z0-9]+)/,
      /xiaohongshu\.com\/discovery\/item\/([a-zA-Z0-9]+)/,
      /xhslink\.com\/([a-zA-Z0-9]+)/,
    ],
    creator: [
      /xiaohongshu\.com\/user\/profile\/([a-zA-Z0-9]+)/,
    ],
  },
  dy: {
    video: [
      /douyin\.com\/video\/(\d+)/,
      /douyin\.com\/note\/(\d+)/,
      /douyin\.com\/slides\/(\d+)/,
      /iesdouyin\.com\/share\/note\/(\d+)/,
      /v\.douyin\.com\/([a-zA-Z0-9]+)/,
      /iesdouyin\.com\/share\/video\/(\d+)/,
    ],
    creator: [
      /douyin\.com\/user\/([a-zA-Z0-9_-]+)/,
    ],
  },
  tt: {
    video: [
      /toutiao\.com\/article\/(\d{10,25})/,
      /toutiao\.com\/video\/(\d{10,25})/,
      /toutiao\.com\/group\/(\d{10,25})/,
      /toutiao\.com\/w\/(\d{10,25})/,
    ],
    creator: [
      /toutiao\.com\/c\/user\/token\/([a-zA-Z0-9_=-]+)/,
      /toutiao\.com\/c\/user\/(\d{5,25})/,
    ],
  },
  bili: {
    video: [
      /bilibili\.com\/video\/(BV[a-zA-Z0-9]+)/,
      /bilibili\.com\/video\/(av\d+)/,
      /b23\.tv\/([a-zA-Z0-9]+)/,
    ],
    creator: [
      /space\.bilibili\.com\/(\d+)/,
    ],
  },
  wb: {
    video: [
      /weibo\.com\/\d+\/([a-zA-Z0-9]+)/,
      /m\.weibo\.cn\/status\/(\d+)/,
    ],
    creator: [
      /weibo\.com\/u\/(\d+)/,
      /weibo\.com\/([a-zA-Z0-9]+)$/,
    ],
  },
  ks: {
    video: [
      /kuaishou\.com\/short-video\/([a-zA-Z0-9_-]+)/,
      /v\.kuaishou\.com\/([a-zA-Z0-9]+)/,
    ],
    creator: [
      /kuaishou\.com\/profile\/([a-zA-Z0-9_-]+)/,
    ],
  },
  zhihu: {
    video: [
      /zhihu\.com\/question\/\d+\/answer\/(\d+)/,
      /zhuanlan\.zhihu\.com\/p\/(\d+)/,
      /zhihu\.com\/zvideo\/(\d+)/,
    ],
    creator: [
      /zhihu\.com\/people\/([A-Za-z0-9_-]+)/,
    ],
  },
  yt: {
    video: [
      /youtube\.com\/watch\?(?:.*&)?v=([a-zA-Z0-9_-]{11})/,
      /youtu\.be\/([a-zA-Z0-9_-]{11})/,
      /youtube\.com\/(?:shorts|live|embed)\/([a-zA-Z0-9_-]{11})/,
    ],
    creator: [
      /youtube\.com\/channel\/(UC[a-zA-Z0-9_-]{22})/,
      /youtube\.com\/@([a-zA-Z0-9_.-]+)/,
      /youtube\.com\/(?:c|user)\/([a-zA-Z0-9_.-]+)/,
    ],
  },
  rdt: {
    video: [
      /reddit\.com\/(?:r\/[^/]+\/)?comments\/([a-z0-9]{4,10})/,
      /redd\.it\/([a-z0-9]{4,10})/,
    ],
    // 创作者由 matchRedditCreator 单独解析，因为要保留版块与用户的区别
    creator: [],
  },
  bsy: {
    // Bluesky 的作品地址与账号地址同域，交给 matchBluesky 单独解析
    video: [],
    creator: [],
  },
  dvt: {
    // Dev.to 的文章地址与主页同域，交给 matchDevTo 单独解析
    video: [],
    creator: [],
  },
  mst: {
    // Mastodon 每个实例都是自己的域名，交给 matchMastodon 单独解析
    video: [],
    creator: [],
  },
  feed: {
    // RSS 订阅源地址本身就是条目来源，交给 matchFeed 单独解析
    video: [],
    creator: [],
  },
  ig: {
    // Instagram 的作品地址与主页同域，交给 matchInstagram 单独解析
    video: [],
    creator: [],
  },
  x: {
    // X 的作品地址与主页同域，交给 matchX 单独解析
    video: [],
    creator: [],
  },
  tk: {
    // TikTok 的作品地址与主页同域，交给 matchTikTok 单独解析
    video: [],
    creator: [],
  },
  fb: {
    // Facebook 的作品地址与主页同域，交给 matchFacebook 单独解析
    video: [],
    creator: [],
  },
}

// Mastodon 的地址都带实例域名：动态是 instance/@账号/数字ID，主页是 instance/@账号
function matchMastodon(text: string): ParsedId | null {
  const statusMatch = text.match(
    /^(?:https?:\/\/)?([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\/(?:@([A-Za-z0-9_]{1,30})\/(\d{1,30})|users\/([A-Za-z0-9_]{1,30})\/statuses\/(\d{1,30}))\/?$/i,
  )
  if (statusMatch) {
    const statusId = statusMatch[3] || statusMatch[5]
    return { id: statusId, type: 'video', original: text, isValid: true }
  }
  const profileMatch = text.match(
    /^(?:https?:\/\/)?([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\/(?:@([A-Za-z0-9_]{1,30})|users\/([A-Za-z0-9_]{1,30}))\/?$/i,
  )
  if (profileMatch) {
    const instance = profileMatch[1].toLowerCase()
    const username = profileMatch[2] || profileMatch[3]
    return {
      id: `${username}@${instance}`,
      type: 'creator',
      original: text,
      isValid: true,
    }
  }
  // 裸账号：user@实例域名，或不带实例的用户名（走默认实例）
  const bareMatch = text.match(
    /^@?([A-Za-z0-9_]{1,30})(?:@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+))?$/,
  )
  if (bareMatch) {
    return {
      id: bareMatch[2] ? `${bareMatch[1]}@${bareMatch[2].toLowerCase()}` : bareMatch[1],
      type: 'creator',
      original: text,
      isValid: true,
    }
  }
  return null
}

// Dev.to 的账号名是裸字符串，文章页是 /账号/短码，两者要分开
function matchDevTo(text: string): ParsedId | null {
  const articleMatch = text.match(
    /^(?:https?:\/\/)?(?:[a-z0-9-]+\.)*dev\.to\/([A-Za-z0-9_-]+)\/([A-Za-z0-9-]+)\/?$/i,
  )
  if (articleMatch) {
    return { id: articleMatch[2], type: 'video', original: text, isValid: true }
  }
  const profileMatch = text.match(
    /^(?:https?:\/\/)?(?:[a-z0-9-]+\.)*dev\.to\/([A-Za-z0-9_-]+)\/?$/i,
  )
  if (profileMatch) {
    return { id: profileMatch[1], type: 'creator', original: text, isValid: true }
  }
  // 裸用户名：以字母或下划线开头，纯数字留给文章 ID
  const bareMatch = text.match(/^@?([A-Za-z_][A-Za-z0-9_-]{0,38})$/)
  if (bareMatch) {
    return { id: bareMatch[1], type: 'creator', original: text, isValid: true }
  }
  return null
}

// Bluesky 的作品页与主页页长得很像：profile/<handle> 是账号，profile/<handle>/post/<rkey> 是作品
function matchBluesky(text: string): ParsedId | null {
  const postMatch = text.match(
    /^(?:https?:\/\/)?(?:[a-z0-9-]+\.)*bsky\.(?:app|social)\/profile\/([A-Za-z0-9._-]+)\/post\/([A-Za-z0-9._:~-]+)\/?$/i,
  )
  if (postMatch) {
    return { id: postMatch[2], type: 'video', original: text, isValid: true }
  }
  const profileMatch = text.match(
    /^(?:https?:\/\/)?(?:[a-z0-9-]+\.)*bsky\.(?:app|social)\/profile\/([A-Za-z0-9._-]+)\/?$/i,
  )
  if (profileMatch) {
    return { id: profileMatch[1], type: 'creator', original: text, isValid: true }
  }
  const didMatch = text.match(/^(did:[a-z]+:[A-Za-z0-9._:%-]+)$/i)
  if (didMatch) {
    return { id: didMatch[1], type: 'creator', original: text, isValid: true }
  }
  return null
}

// Reddit 的创作者要分清版块和用户，统一归一成 r/名字 或 u/名字
function matchRedditCreator(text: string): string {
  const fromUrl = text.match(
    /^(?:https?:\/\/)?(?:[a-z0-9-]+\.)*reddit\.com\/(r|user|u)\/([A-Za-z0-9_-]{2,21})\/?$/i,
  )
  if (fromUrl) {
    const kind = fromUrl[1].toLowerCase() === 'r' ? 'r' : 'u'
    return `${kind}/${fromUrl[2]}`
  }
  const short = text.match(/^\/?([ru])\/([A-Za-z0-9_-]{2,21})$/i)
  if (short) {
    return `${short[1].toLowerCase()}/${short[2]}`
  }
  return ''
}

// RSS 订阅源：地址本身就是条目来源，不用再拆 ID
function matchFeed(text: string): ParsedId | null {
  if (!/^https?:\/\/[^\s]+$/i.test(text)) return null
  return { id: text, type: 'creator', original: text, isValid: true }
}

// Instagram：作品是 /p/ 或 /reel/ 后的 shortcode，主页是 /用户名（要避开保留路径）
function matchInstagram(text: string): ParsedId | null {
  const postMatch = text.match(
    /^(?:https?:\/\/)?(?:www\.)?instagram\.com\/(?:p|reel|reels|tv)\/([A-Za-z0-9_-]{5,20})\/?/i,
  )
  if (postMatch) {
    return { id: postMatch[1], type: 'video', original: text, isValid: true }
  }
  const profileMatch = text.match(
    /^(?:https?:\/\/)?(?:www\.)?instagram\.com\/(?!p\/|reel\/|reels\/|tv\/|explore\/|accounts\/|direct\/|stories\/)([A-Za-z0-9._]{1,30})\/?$/i,
  )
  if (profileMatch) {
    return { id: profileMatch[1], type: 'creator', original: text, isValid: true }
  }
  // 裸用户名：可以带 @，但不能是纯数字
  const bareMatch = text.match(/^@?([A-Za-z0-9._]{1,30})$/)
  if (bareMatch && /[A-Za-z_.]/.test(bareMatch[1])) {
    return { id: bareMatch[1], type: 'creator', original: text, isValid: true }
  }
  return null
}

// X：作品是 /<用户名>/status/<ID>（含 /i/status），主页是 /<用户名>（要避开保留路径）
function matchX(text: string): ParsedId | null {
  const postMatch = text.match(
    /^(?:https?:\/\/)?(?:www\.|mobile\.)?(?:x|twitter)\.com\/(?:[A-Za-z0-9_]{1,15}|i(?:\/web)?)\/status(?:es)?\/(\d{6,25})/i,
  )
  if (postMatch) {
    return { id: postMatch[1], type: 'video', original: text, isValid: true }
  }
  const userIdMatch = text.match(
    /^(?:https?:\/\/)?(?:www\.|mobile\.)?(?:x|twitter)\.com\/i\/user\/(\d{6,25})\/?$/i,
  )
  if (userIdMatch) {
    return { id: userIdMatch[1], type: 'creator', original: text, isValid: true }
  }
  const profileMatch = text.match(
    /^(?:https?:\/\/)?(?:www\.|mobile\.)?(?:x|twitter)\.com\/(?!home\/|explore\/|search\/|notifications\/|messages\/|settings\/|compose\/|login\/|logout\/|signup\/|i\/|intent\/|intents\/|share\/|hashtag\/|tos\/|privacy\/|account\/|about\/|download\/)([A-Za-z0-9_]{1,15})\/?$/i,
  )
  if (profileMatch) {
    return { id: profileMatch[1], type: 'creator', original: text, isValid: true }
  }
  // 裸用户名：可以带 @，但不能是纯数字（纯数字留给推文 / 用户 ID）
  const bareMatch = text.match(/^@?([A-Za-z0-9_]{1,15})$/)
  if (bareMatch && /[A-Za-z_]/.test(bareMatch[1])) {
    return { id: bareMatch[1], type: 'creator', original: text, isValid: true }
  }
  return null
}

// TikTok：作品是 /@用户名/video/<ID>，主页是 /@用户名（要避开保留路径）
function matchTikTok(text: string): ParsedId | null {
  const postMatch = text.match(
    /^(?:https?:\/\/)?(?:www\.)?tiktok\.com\/(?:@[A-Za-z0-9._]{1,24}\/)?video\/(\d{6,25})\/?/i,
  )
  if (postMatch) {
    return { id: postMatch[1], type: 'video', original: text, isValid: true }
  }
  // 短链要先在浏览器里打开再复制完整地址，这里不解析
  if (/^(?:https?:\/\/)?(?:vm|vt)\.tiktok\.com\//i.test(text)) {
    return null
  }
  const profileMatch = text.match(
    /^(?:https?:\/\/)?(?:www\.)?tiktok\.com\/@([A-Za-z0-9._]{1,24})\/?$/i,
  )
  if (profileMatch) {
    return { id: profileMatch[1], type: 'creator', original: text, isValid: true }
  }
  // 裸用户名：可以带 @，但不能是纯数字（纯数字留给视频 ID）
  const bareMatch = text.match(/^@?([A-Za-z0-9._]{1,24})$/)
  if (bareMatch && /[A-Za-z_.]/.test(bareMatch[1])) {
    return { id: bareMatch[1], type: 'creator', original: text, isValid: true }
  }
  return null
}

// Facebook 的作品链接有多种形态（posts / videos / watch / reel / photo / permalink），
// 主页是 /<名字>，两者都在 facebook.com 下，所以单独解析
const FACEBOOK_POST_SEGMENTS = new Set([
  'posts',
  'videos',
  'video',
  'reel',
  'reels',
  'photo',
  'photos',
])

const FACEBOOK_RESERVED_SEGMENTS = new Set([
  'login',
  'logout',
  'signup',
  'share',
  'help',
  'settings',
  'notifications',
  'messages',
  'watch',
  'search',
  'marketplace',
  'groups',
  'events',
  'friends',
  'home',
  'feed',
  'pages',
  'gaming',
  'video',
  'videos',
  'reel',
  'reels',
  'photo',
  'photos',
  'permalink.php',
  'profile.php',
  'story.php',
  'policies',
  'privacy',
  'terms',
  'ads',
  'jobs',
  'about',
  'contact',
  'legal',
  'safety',
  'directory',
  'business',
  'meta',
])

function matchFacebook(text: string): ParsedId | null {
  const urlMatch = text.match(
    /^(?:https?:\/\/)?(?:www\.|m\.|mbasic\.)?(?:facebook\.com|fb\.com|fb\.watch)\/([^\s?#]*)(?:\?([^\s#]*))?/i,
  )
  if (!urlMatch) {
    // 裸名字：主页标识，可以带 @，不能是纯数字（纯数字留给作品 ID）
    const bareMatch = text.match(/^@?([A-Za-z0-9._-]{1,80})$/)
    if (
      bareMatch &&
      /[A-Za-z._-]/.test(bareMatch[1]) &&
      !FACEBOOK_RESERVED_SEGMENTS.has(bareMatch[1].toLowerCase())
    ) {
      return { id: bareMatch[1], type: 'creator', original: text, isValid: true }
    }
    return null
  }

  const segments = (urlMatch[1] || '').split('/').filter(Boolean)
  const params = new URLSearchParams(urlMatch[2] || '')
  const first = (segments[0] || '').toLowerCase()

  // profile.php?id= 是主页
  if (first === 'profile.php') {
    const pageId = params.get('id') || ''
    if (!/^\d{1,25}$/.test(pageId)) return null
    return { id: pageId, type: 'creator', original: text, isValid: true }
  }

  // permalink.php / story.php 靠查询参数带作品 ID
  if (first === 'permalink.php' || first === 'story.php') {
    const postId = params.get('story_fbid') || params.get('fbid') || params.get('v') || ''
    if (!postId) return null
    return { id: postId, type: 'video', original: text, isValid: true }
  }

  // watch/?v= 是单个作品
  if (first === 'watch') {
    const postId = params.get('v') || ''
    if (!postId) return null
    return { id: postId, type: 'video', original: text, isValid: true }
  }

  // /<名字>/posts/<作品ID> 这类；段后面没跟 ID 时是主页的动态列表
  const postIndex = segments.findIndex((segment) =>
    FACEBOOK_POST_SEGMENTS.has(segment.toLowerCase()),
  )
  if (postIndex >= 0 && segments.length > postIndex + 1) {
    const postId =
      segments[postIndex + 1] ||
      params.get('v') ||
      params.get('fbid') ||
      params.get('story_fbid') ||
      ''
    if (!postId) return null
    return { id: postId, type: 'video', original: text, isValid: true }
  }

  // 剩下的当作主页
  const page = segments[0] || ''
  if (!page || FACEBOOK_RESERVED_SEGMENTS.has(page.toLowerCase())) return null
  if (!/^[A-Za-z0-9._-]{1,80}$/.test(page)) return null
  return { id: page, type: 'creator', original: text, isValid: true }
}

export function parseUrl(input: string, platform: string): ParsedId {
  const trimmed = input.trim()

  // TikTok 的作品与主页同域，先单独判一次
  if (platform === 'tk') {
    const tiktok = matchTikTok(trimmed)
    if (tiktok) {
      return tiktok
    }
  }

  // 订阅源地址直接当成一个来源条目
  if (platform === 'feed') {
    const feed = matchFeed(trimmed)
    if (feed) {
      return feed
    }
  }

  // X 的作品与主页同域，先单独判一次
  if (platform === 'x') {
    const x = matchX(trimmed)
    if (x) {
      return x
    }
  }

  // Instagram 的作品与主页同域，先单独判一次
  if (platform === 'ig') {
    const instagram = matchInstagram(trimmed)
    if (instagram) {
      return instagram
    }
  }

  // Facebook 的作品与主页同域，先单独判一次
  if (platform === 'fb') {
    const facebook = matchFacebook(trimmed)
    if (facebook) {
      return facebook
    }
  }

  // Dev.to 的账号名可以是一段裸字符串，先单独判一次
  if (platform === 'dvt') {
    const devto = matchDevTo(trimmed)
    if (devto) {
      return devto
    }
  }

  // Mastodon 的账号同样可能是裸字符串，先单独判一次
  if (platform === 'mst') {
    const mastodon = matchMastodon(trimmed)
    if (mastodon) {
      return mastodon
    }
  }

  // If it's just an ID (no URL structure), return as unknown type
  if (!trimmed.includes('/') && !trimmed.includes('.')) {
    return {
      id: trimmed,
      type: 'unknown',
      original: trimmed,
      isValid: trimmed.length > 0,
    }
  }

  const patterns = platformPatterns[platform]
  if (!patterns) {
    return {
      id: trimmed,
      type: 'unknown',
      original: trimmed,
      isValid: false,
    }
  }

  // Try video patterns
  for (const pattern of patterns.video) {
    const match = trimmed.match(pattern)
    if (match && match[1]) {
      return {
        id: match[1],
        type: 'video',
        original: trimmed,
        isValid: true,
      }
    }
  }

  // Bluesky 的作品页与主页页同域，先单独判一次
  if (platform === 'bsy') {
    const bluesky = matchBluesky(trimmed)
    if (bluesky) {
      return bluesky
    }
  }

  // Reddit 的创作者分版块与用户，先归一成 r/名字 或 u/名字
  if (platform === 'rdt') {
    const reddit = matchRedditCreator(trimmed)
    if (reddit) {
      return {
        id: reddit,
        type: 'creator',
        original: trimmed,
        isValid: true,
      }
    }
  }

  // Try creator patterns
  for (const pattern of patterns.creator) {
    const match = trimmed.match(pattern)
    if (match && match[1]) {
      return {
        id: match[1],
        type: 'creator',
        original: trimmed,
        isValid: true,
      }
    }
  }

  // Fallback: try to extract any ID-like segment
  const urlMatch = trimmed.match(/([a-zA-Z0-9_-]{6,})/)
  if (urlMatch) {
    return {
      id: urlMatch[1],
      type: 'unknown',
      original: trimmed,
      isValid: false,
    }
  }

  return {
    id: trimmed,
    type: 'unknown',
    original: trimmed,
    isValid: false,
  }
}

export function parseMultipleUrls(input: string, platform: string): ParsedId[] {
  if (!input.trim()) return []

  const items = input
    .split(/[,\n]+/)
    .map(s => s.trim())
    .filter(Boolean)

  return items.map(item => parseUrl(item, platform))
}

export function splitCreatorEntries(input: string): string[] {
  return input
    .split(/[,\n，]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

// Platforms whose creator input accepts a nickname and looks up the account.
export const RESOLVABLE_CREATOR_PLATFORMS = ['dy', 'bili', 'tt'] as const

export function canResolveCreator(platform: string): boolean {
  return (RESOLVABLE_CREATOR_PLATFORMS as readonly string[]).includes(platform)
}

export function creatorProfileUrl(platform: string, creatorId: string): string {
  const id = creatorId.trim()
  if (!id) return ''
  if (platform === 'dy') return `https://www.douyin.com/user/${id}`
  if (platform === 'tt') {
    if (/^\d{5,25}$/.test(id)) return `https://www.toutiao.com/c/user/${id}/`
    if (!/^[a-zA-Z0-9_=-]{30,}$/.test(id)) return ''
    return `https://www.toutiao.com/c/user/token/${id}/`
  }
  if (platform === 'bili') return `https://space.bilibili.com/${id}`
  if (platform === 'zhihu') return `https://www.zhihu.com/people/${id}`
  if (platform === 'bsy') {
    if (/^did:[a-z]+:/i.test(id)) return ''
    return `https://bsky.app/profile/${id}`
  }
  if (platform === 'rdt') {
    const match = id.match(/^([ru])\/([A-Za-z0-9_-]{2,21})$/i)
    if (!match) return ''
    return match[1].toLowerCase() === 'r'
      ? `https://www.reddit.com/r/${match[2]}`
      : `https://www.reddit.com/user/${match[2]}`
  }
  if (platform === 'dvt') {
    if (!/^[A-Za-z0-9_-]{1,39}$/.test(id)) return ''
    return `https://dev.to/${id}`
  }
  if (platform === 'mst') {
    const match = id.match(/^([A-Za-z0-9_]{1,30})(?:@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+))?$/)
    if (!match) return ''
    const instance = match[2] || 'mastodon.social'
    return `https://${instance}/@${match[1]}`
  }
  if (platform === 'ig') {
    if (!/^[A-Za-z0-9._]{1,30}$/.test(id)) return ''
    return `https://www.instagram.com/${id}/`
  }
  if (platform === 'x') {
    if (/^\d{6,25}$/.test(id)) return `https://x.com/i/user/${id}`
    if (!/^[A-Za-z0-9_]{1,15}$/.test(id)) return ''
    return `https://x.com/${id}`
  }
  if (platform === 'tk') {
    if (!/^[A-Za-z0-9._]{1,24}$/.test(id)) return ''
    return `https://www.tiktok.com/@${id}`
  }
  if (platform === 'fb') {
    if (/^\d{1,25}$/.test(id)) return `https://www.facebook.com/profile.php?id=${id}`
    if (!/^[A-Za-z0-9._-]{1,80}$/.test(id)) return ''
    return `https://www.facebook.com/${id}`
  }
  return ''
}

// Already points at a concrete account, so it needs no nickname lookup.
export function isCreatorResolved(platform: string, value: string): boolean {
  const text = value.trim()
  if (!text) return false
  if (platform === 'dy') {
    if (text.startsWith('MS4wLjABAAAA')) return true
    return /douyin\.com\/user\/[a-zA-Z0-9_-]+/.test(text)
  }
  if (platform === 'bili') {
    return /^\d+$/.test(text) || /space\.bilibili\.com\/\d+/.test(text)
  }
  if (platform === 'tt') {
    if (/^[a-zA-Z0-9_=-]{30,}$/.test(text)) return true
    if (/^\d{5,25}$/.test(text)) return true
    return /toutiao\.com\/c\/user\/(token\/)?[a-zA-Z0-9_=-]+/.test(text)
  }
  return false
}

// Whether a saved favorites id already points at one account of that platform.
export function isAccountId(platform: string, value: string): boolean {
  const text = value.trim()
  if (!text) return false
  if (platform === 'dy') return text.startsWith('MS4wLjABAAAA')
  if (platform === 'tt') return /^[a-zA-Z0-9_=-]{30,}$/.test(text) || /^\d{5,25}$/.test(text)
  if (platform === 'bili') return /^\d+$/.test(text)
  if (platform === 'zhihu') return /^[A-Za-z0-9_-]{6,64}$/.test(text)
  if (platform === 'ig') return /^[A-Za-z0-9._]{1,30}$/.test(text)
  if (platform === 'x') return /^@?[A-Za-z0-9_]{1,15}$/.test(text) || /^\d{6,25}$/.test(text)
  if (platform === 'tk') return /^@?[A-Za-z0-9._]{1,24}$/.test(text) && /[A-Za-z_.]/.test(text)
  if (platform === 'fb') return /^@?[A-Za-z0-9._-]{1,80}$/.test(text) && /[A-Za-z._-]/.test(text)
  return false
}

// Stable favorites key: URLs and ids of the same creator collapse to one id.
export function toCreatorFavoriteId(platform: string, value: string): string {
  const text = value.trim()
  if (!text) return ''
  if (platform === 'dy' && text.startsWith('MS4wLjABAAAA')) return text
  const parsed = parseUrl(text, platform)
  return parsed.isValid ? parsed.id : text
}

// Value fed back into the creator input when a favorite chip is clicked.
export function creatorEntryValue(
  platform: string,
  favorite: { creator_id: string; source?: string },
): string {
  const source = (favorite.source || '').trim()
  if (source) return source
  return creatorProfileUrl(platform, favorite.creator_id) || favorite.creator_id
}

// Creator inputs that need a nickname lookup before crawling.
export function getUnresolvedCreators(platform: string, input: string): string[] {
  if (!canResolveCreator(platform)) return []
  const seen = new Set<string>()
  return splitCreatorEntries(input).filter((item) => {
    if (isCreatorResolved(platform, item) || seen.has(item)) return false
    seen.add(item)
    return true
  })
}
