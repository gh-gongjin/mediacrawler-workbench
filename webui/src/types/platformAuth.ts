export type PlatformAuthGroup = 'domestic' | 'foreign' | 'video_site' | 'pan'

export type PlatformAuthState = 'missing' | 'saved' | 'incomplete' | 'expired' | 'not_required'

export type PlatformAuthCookieCheck = '' | 'ok' | 'incomplete' | 'missing' | 'unknown' | 'expired'

/** 读接口的真实可用性：cookie 有效也可能被平台静默拒绝（抖音 200 + 空 body）。 */
export type PlatformAuthApiCheck = '' | 'ok' | 'blocked' | 'unknown'

export interface PlatformAuthEntry {
  platform: string
  group: PlatformAuthGroup
  domain: string
  supports_cookie: boolean
  supports_scan: boolean
  /** 扫码方式：qrcode 出二维码让用户扫；browser 由用户在窗口里手动登录 */
  scan_mode?: 'qrcode' | 'browser'
  /** 视频站的登录方式：浏览器会话 / 无需登录 */
  login_method?: 'cookie' | 'browser' | 'none'
  supports_browser_login?: boolean
  login_url?: string
  configured: boolean
  state: PlatformAuthState
  source: string
  account_id: string
  name: string
  is_default: boolean
  account: string
  updated_at: string
  checked_at: string
  cookie_check: PlatformAuthCookieCheck
  profile_logged_in: boolean | null
  api_check?: PlatformAuthApiCheck
  api_checked_at?: string
  api_reason?: string
  expired_reason?: string
  cookie_names: string[]
  cookie_length: number
  cookie_preview: string
  default_account_id?: string
  account_count?: number
  accounts?: PlatformAuthEntry[]
}

export type ScanLoginStatus = 'starting' | 'waiting' | 'saved' | 'failed' | 'cancelled'

export interface ScanLoginSession {
  session_id: string
  platform: string
  account_id?: string
  status: ScanLoginStatus
  qr_image: string
  message: string
  created_at: string
}
