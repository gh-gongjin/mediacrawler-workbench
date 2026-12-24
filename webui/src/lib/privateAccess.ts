import { isAxiosError } from 'axios'

const PRIVATE_TOKEN_STORAGE_KEY = 'mwb_private_access_token'
let cachedToken: string | null = null

/**
 * 捕获「手机看」入口链接里的 ?pt=<token>：
 * - 写入 sessionStorage 并在后续 API 请求里通过 X-MWB-Private-Token 携带，
 *   即使浏览器拒绝 Cookie 也能通过私密模块门禁；
 * - 同时从地址栏移除 pt，避免被截图或复制泄露。
 */
export function getPrivateAccessToken(): string {
  if (cachedToken !== null) return cachedToken
  let token = ''
  try {
    const url = new URL(window.location.href)
    const pt = (url.searchParams.get('pt') || '').trim()
    if (pt) {
      token = pt
      sessionStorage.setItem(PRIVATE_TOKEN_STORAGE_KEY, pt)
      url.searchParams.delete('pt')
      window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
    } else {
      token = (sessionStorage.getItem(PRIVATE_TOKEN_STORAGE_KEY) || '').trim()
    }
  } catch {
    token = ''
  }
  cachedToken = token
  return token
}

export function isPrivateApiUrl(rawUrl: string): boolean {
  const path = rawUrl.split('?')[0]
  return (
    path.startsWith('/gallery') ||
    path.startsWith('/sources') ||
    path.includes('/api/gallery') ||
    path.includes('/api/sources')
  )
}

/** 判断 401 是否来自私密模块门禁（而不是云端账号登录态）。 */
export function isPrivateAccessError(error: unknown): boolean {
  if (!isAxiosError(error)) return false
  if (error.response?.status !== 401) return false
  const data = error.response?.data as { code?: unknown; detail?: unknown } | undefined
  if (!data) return false
  if (data.code === 'PRIVATE_ACCESS_REQUIRED') return true
  if (
    data.detail &&
    typeof data.detail === 'object' &&
    (data.detail as { code?: unknown }).code === 'PRIVATE_ACCESS_REQUIRED'
  ) {
    return true
  }
  return false
}