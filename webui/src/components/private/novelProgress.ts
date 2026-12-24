import { galleryApi } from '@/lib/workbenchExtensionsApi'

export interface SavedNovelProgress {
  chapterIndex: number
  scrollRatio: number
  updatedAt: number
  contentLength?: number
}

const PROGRESS_KEY = 'mwb_private_novel_progress_v1'

export function isNovelProgressStale(
  saved: SavedNovelProgress | null,
  currentLength?: number,
): boolean {
  if (!saved?.contentLength || !currentLength || currentLength <= 0) return false
  return Math.abs(currentLength - saved.contentLength) > Math.max(500, saved.contentLength * 0.15)
}

export function getSavedNovelProgress(key?: string): SavedNovelProgress | null {
  if (!key) return null
  try {
    const raw = localStorage.getItem(PROGRESS_KEY)
    if (!raw) return null
    const map = JSON.parse(raw) as Record<string, SavedNovelProgress>
    const hit = map[key]
    if (!hit || typeof hit.scrollRatio !== 'number') return null
    return {
      chapterIndex: Number.isFinite(hit.chapterIndex) ? hit.chapterIndex : 0,
      scrollRatio: Math.min(1, Math.max(0, hit.scrollRatio)),
      updatedAt: Number(hit.updatedAt) || 0,
      contentLength: typeof hit.contentLength === 'number' ? hit.contentLength : undefined,
    }
  } catch {
    return null
  }
}

export function persistNovelProgress(
  key: string,
  chapterIndex: number,
  scrollRatio: number,
  totalChapters = 1,
  contentLength?: number,
): void {
  if (!key) return
  const safeRatio = Math.min(1, Math.max(0, scrollRatio))
  try {
    const raw = localStorage.getItem(PROGRESS_KEY)
    const map = raw ? (JSON.parse(raw) as Record<string, SavedNovelProgress>) : {}
    map[key] = {
      chapterIndex,
      scrollRatio: safeRatio,
      updatedAt: Date.now(),
      ...(typeof contentLength === 'number' && contentLength > 0 ? { contentLength } : {}),
    }
    const entries = Object.entries(map)
    if (entries.length > 200) {
      entries.sort((a, b) => (b[1]?.updatedAt || 0) - (a[1]?.updatedAt || 0))
      const trimmed = Object.fromEntries(entries.slice(0, 200))
      localStorage.setItem(PROGRESS_KEY, JSON.stringify(trimmed))
    } else {
      localStorage.setItem(PROGRESS_KEY, JSON.stringify(map))
    }
  } catch {
    // ignore storage errors
  }
  void galleryApi
    .saveProgress(key, {
      page: chapterIndex,
      total_pages: Math.max(1, totalChapters),
      mode: 'single',
      chapter_index: chapterIndex,
      scroll_ratio: safeRatio,
    })
    .catch(() => {})
}
