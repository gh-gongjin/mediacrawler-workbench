export type EbookFormat = 'epub' | 'pdf' | 'txt' | 'md'

export interface EbookProgress {
  cfi: string | null
  page: number | null
  scroll_offset: number | null
  percent: number
  updated_at: string | null
}

export interface EbookItem {
  id: string
  title: string
  author: string
  publisher: string
  description: string
  language: string
  format: EbookFormat
  file_size: number
  file_hash: string
  file_path: string
  cover_path: string
  has_cover: boolean
  cover_url: string
  file_url: string
  download_url: string
  source_type: 'local' | 'url' | 'opds' | 'pan'
  source_url: string
  tags: string[]
  created_at: string
  last_read_at: string | null
  progress: EbookProgress
}

export interface EbookListResponse {
  items: EbookItem[]
  total: number
  page: number
  page_size: number
  formats: Record<string, number>
}

export interface EbookBookmark {
  id: string
  book_id: string
  location: string
  label: string
  excerpt: string
  note: string
  color: string
  created_at: string
}

export interface EbookDownloadTask {
  id: string
  url: string
  title: string
  author: string
  cover_url: string
  source_type: string
  status: 'queued' | 'downloading' | 'completed' | 'failed'
  downloaded_bytes: number
  total_bytes: number
  error: string
  book_id: string | null
  created_at: string
  updated_at: string
}

export interface OpdsSource {
  id: string
  name: string
  url: string
  kind: string
  username: string
  enabled: number
  builtin: number
  created_at: string
}

export interface OpdsDownloadLink {
  format: string
  url: string
  type: string
}

export interface OpdsEntry {
  title: string
  author: string
  summary: string
  cover_url: string
  is_navigation: boolean
  nav_url: string
  downloads: OpdsDownloadLink[]
}

export interface OpdsBrowseResponse {
  title: string
  url: string
  entries: OpdsEntry[]
  links: Record<string, string>
}

export interface EbookSearchSourceStatus {
  source_id: string
  source_name: string
  ok: boolean
  count: number
  elapsed_ms: number
  error: string
}

export interface EbookSearchResultItem {
  title: string
  author: string
  summary: string
  cover_url: string
  downloads: OpdsDownloadLink[]
  source_id: string
  source_name: string
  existing_book_id: string | null
}

export interface EbookSearchResponse {
  query: string
  items: EbookSearchResultItem[]
  total: number
  sources_status: EbookSearchSourceStatus[]
}

export type EbookTranslateEngine = 'auto' | 'm2m100' | 'llm'

export interface EbookTranslateCapabilities {
  m2m100_ready: boolean
  llm_ready: boolean
  default_engine: 'llm' | 'm2m100' | 'none'
  languages: Array<{ code: string; label: string }>
}

export interface EbookTranslateResponse {
  translations: string[]
  engine_used: string
  source_lang: string
  target_lang: string
  cached_hits: number
}

export interface EbookBilingualExportJob {
  id: string
  book_id: string
  title: string
  source_lang: string
  target_lang: string
  engine: EbookTranslateEngine
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
  total_chapters: number
  done_chapters: number
  total_segments: number
  done_segments: number
  progress: number
  output_path: string
  output_filename: string
  output_book_id?: string
  auto_ingest?: boolean
  glossary?: Record<string, string>
  error: string
  download_url: string
  created_at: string
  updated_at: string
}

export interface EbookAiCitation {
  index: number
  chapter: string
  excerpt: string
}

export interface EbookAiSummaryResponse {
  summary: string
  mode: 'page' | 'book'
  book_id: string
}

export interface EbookAiAskResponse {
  answer: string
  citations: EbookAiCitation[]
  total_chunks: number
}
