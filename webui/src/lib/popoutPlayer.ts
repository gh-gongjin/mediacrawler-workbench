/**
 * 桌面壳的「独立播放器窗口」入口。
 *
 * 网页里的 Dialog 是 DOM，物理上画不出浏览器窗口，双屏时自然拖不过去。
 * 桌面端由 preload 注入 mediaPlayer，主进程会开一个真正的 BrowserWindow，
 * 用户拖 OS 标题栏就能在任意显示器之间移动。浏览器访问时没有这个 bridge，
 * 入口按钮自动隐藏，退化成原来的页内弹窗。
 */
export type PopoutPayload = { src: string; title?: string; poster?: string }

export function canPopoutPlayer(): boolean {
  return typeof window !== 'undefined' && typeof window.mediaPlayer?.open === 'function'
}

export function isPopoutPlayerWindow(): boolean {
  return (
    typeof window !== 'undefined' &&
    new URLSearchParams(window.location.search).get('popout') === 'player'
  )
}

/** 片源来自 URL query，只允许同源相对路径与 http(s)，别把任意 scheme 塞进 video src */
export function safeMediaSrc(raw: string): string {
  if (!raw) return ''
  if (raw.startsWith('/') && !raw.startsWith('//')) return raw
  try {
    const url = new URL(raw, window.location.href)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : ''
  } catch {
    return ''
  }
}

export function readPopoutPlayerParams(): { src: string; title: string; poster: string } {
  const params = new URLSearchParams(window.location.search)
  return {
    src: safeMediaSrc(params.get('src') ?? ''),
    title: params.get('title') ?? '',
    poster: safeMediaSrc(params.get('poster') ?? ''),
  }
}
