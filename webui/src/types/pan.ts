import type { LinkDownloadJob } from './download'

export interface PanProvider {
  key: string
  name: string
  /** 登录态在 platform_auth 里的平台键：pan_quark / pan_uc */
  platform: string
}

export interface PanProviderListResponse {
  providers: PanProvider[]
}

export interface PanFileNode {
  fid: string
  name: string
  is_dir: boolean
  size: number
  token: string
  updated_at: number
  children: PanFileNode[]
}

export interface PanShareResult {
  parse_id: string
  provider: string
  provider_name: string
  platform: string
  title: string
  file_count: number
  total_size: number
  truncated: boolean
  files: PanFileNode[]
  notice: string
}

export interface PanDownloadResponse {
  jobs: LinkDownloadJob[]
}
