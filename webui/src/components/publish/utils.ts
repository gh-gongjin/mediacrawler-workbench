export function formatSize(bytes: number): string {
  if (!bytes || bytes <= 0) return '—'
  const mb = bytes / (1024 * 1024)
  if (mb >= 1024) return `${(mb / 1024).toFixed(1)} GB`
  if (mb >= 10) return `${Math.round(mb)} MB`
  return `${mb.toFixed(1)} MB`
}

export function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return '—'
  const total = Math.round(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  const mm = String(minutes).padStart(hours > 0 ? 2 : 1, '0')
  const ss = String(secs).padStart(2, '0')
  return hours > 0 ? `${hours}:${mm}:${ss}` : `${mm}:${ss}`
}

export function formatResolution(width: number, height: number): string {
  return width > 0 && height > 0 ? `${width}×${height}` : '—'
}

export function codecLabel(codec: string): string {
  if (!codec) return ''
  if (codec === 'hevc' || codec === 'h265') return 'HEVC'
  if (codec === 'h264' || codec === 'avc1') return 'H.264'
  return codec.toUpperCase()
}

export function needsTranscode(codec: string): boolean {
  return Boolean(codec) && codec !== 'h264' && codec !== 'avc1' && codec !== 'vp9' && codec !== 'av1'
}

export function titleSuggestionCacheKey(title: string, description = '', platform = ''): string {
  return JSON.stringify([title.trim().slice(0, 100), description.slice(0, 1200), platform])
}

export function shouldReuseTitleSuggestions(
  cachedKey: string,
  nextKey: string,
  loading: boolean,
): boolean {
  return !loading && Boolean(cachedKey) && cachedKey === nextKey
}
