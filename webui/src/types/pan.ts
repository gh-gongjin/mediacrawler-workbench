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
  children_loaded?: boolean
}

export interface PanHistoryEntry {
  id: string
  provider: string
  provider_name: string
  url: string
  code: string
  title: string
  file_count: number
  total_size: number
  parsed_at: number
}

export interface PanHistoryResponse {
  items: PanHistoryEntry[]
}

export interface PanChildrenResponse {
  parse_id: string
  fid: string
  children: PanFileNode[]
}

export interface PanSettings {
  include_date_dir: boolean
  custom_dir: string
  auto_extract_archive: boolean
  auto_clean_archive: boolean
}

export interface PanSubscriptionEntry {
  id: string
  provider: string
  provider_name: string
  url: string
  code: string
  title: string
  known_count: number
  last_synced_at: number
  last_added: number
  created_at: number
}

export interface PanDriveFilesResponse {
  provider: string
  pdir_fid: string
  files: PanFileNode[]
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
