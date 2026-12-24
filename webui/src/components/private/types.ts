export interface SearchResultItem {
  id: string
  title: string
  author?: string
  cover?: string
  kind?: string
  tags?: string[]
  pages?: string[]
  sourceId: string
  sourceName: string
  metadataOnly?: boolean
}

export const PLUGIN_KIND_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'gallery', label: '图集 / 漫画' },
  { value: 'video', label: '视频' },
  { value: 'audio', label: '音声 (ASMR)' },
  { value: 'novel', label: '小说' },
  { value: 'game', label: '网页游戏' },
  { value: 'tavern', label: '角色卡' },
]

const PLUGIN_KIND_LABEL_MAP: Record<string, string> = Object.fromEntries(
  PLUGIN_KIND_OPTIONS.map((o) => [o.value, o.label]),
)

export function normalizePluginKind(kind?: string): string {
  const clean = String(kind || '').trim().toLowerCase()
  return clean || 'gallery'
}

export function getPluginKindLabel(kind?: string): string {
  const clean = String(kind || '').trim().toLowerCase()
  if (!clean) return '未声明'
  return PLUGIN_KIND_LABEL_MAP[clean] || clean
}
