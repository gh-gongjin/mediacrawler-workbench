import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowLeft,
  ArrowUp,
  ChevronRight,
  Clock,
  Database,
  Download,
  Folder,
  HardDrive,
  Home,
  Loader2,
  Monitor,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { videoComposeApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { VideoComposeFolderList } from '@/types/videoCompose'

const RECENT_KEY = 'mw.compose.recentFolders'
const RECENT_LIMIT = 6

function readRecent(): string[] {
  try {
    const raw = window.localStorage.getItem(RECENT_KEY)
    const parsed = JSON.parse(raw || '[]')
    return Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === 'string').slice(0, RECENT_LIMIT)
      : []
  } catch {
    return []
  }
}

function rememberRecent(path: string): void {
  const next = [path, ...readRecent().filter((item) => item !== path)].slice(0, RECENT_LIMIT)
  try {
    window.localStorage.setItem(RECENT_KEY, JSON.stringify(next))
  } catch {
    // 存不了就只在本次会话里用，不影响选择
  }
}

interface FolderBrowserProps {
  title: string
  description: string
  initialPath?: string
  onSelect: (path: string) => void
  onBack: () => void
}

export function FolderBrowser({
  title,
  description,
  initialPath,
  onSelect,
  onBack,
}: FolderBrowserProps) {
  const { t } = useTranslation('compose')
  const [listing, setListing] = useState<VideoComposeFolderList | null>(null)
  const [pathInput, setPathInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [recent, setRecent] = useState<string[]>([])
  const requestRef = useRef(0)

  const load = useCallback(async (target?: string) => {
    const requestId = ++requestRef.current
    setLoading(true)
    setError('')
    try {
      const { data } = await videoComposeApi.folders(target)
      if (requestRef.current !== requestId) return
      setListing(data)
      setPathInput(data.current)
    } catch (err) {
      if (requestRef.current !== requestId) return
      setError(getApiErrorMessage(err))
      if (!target) return
      // 指定路径读不了时退回默认目录：左侧常用位置和磁盘列表仍可用，不至于卡在空界面
      try {
        const { data } = await videoComposeApi.folders()
        if (requestRef.current !== requestId) return
        setListing(data)
        setPathInput(data.current)
      } catch {
        // 默认目录也读不了就只留错误提示
      }
    } finally {
      if (requestRef.current === requestId) setLoading(false)
    }
  }, [])

  useEffect(() => {
    setRecent(readRecent())
    void load(initialPath)
  }, [initialPath, load])

  const placeLabel = (key: string) => {
    if (key === 'home') return t('browser.home')
    if (key === 'desktop') return t('browser.desktop')
    if (key === 'downloads') return t('browser.downloads')
    if (key === 'data') return t('browser.data')
    return key
  }

  const placeIcon = (key: string) => {
    if (key === 'desktop') return Monitor
    if (key === 'downloads') return Download
    if (key === 'data') return Database
    return Home
  }

  const choose = () => {
    if (!listing?.current) return
    rememberRecent(listing.current)
    setRecent(readRecent())
    onSelect(listing.current)
  }

  return (
    <div className="flex min-h-0 flex-col gap-3">
      <DialogHeader>
        <div className="flex items-start gap-2">
          <button
            type="button"
            onClick={onBack}
            aria-label={t('browser.back')}
            title={t('browser.back')}
            className="mt-0.5 flex h-7 w-7 flex-none items-center justify-center rounded-md border border-line text-ink-muted transition-colors hover:bg-app-surface-2 hover:text-ink"
          >
            <ArrowLeft className="h-4 w-4" />
          </button>
          <div className="min-w-0 flex-1">
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{description}</DialogDescription>
          </div>
        </div>
      </DialogHeader>

      <div className="flex min-h-0 gap-3">
        <aside className="max-h-[320px] w-[148px] shrink-0 overflow-y-auto rounded-lg border border-line bg-app-surface-2 p-1.5">
          <p className="px-1.5 pb-1 text-[10.5px] font-medium uppercase tracking-wide text-ink-faint">
            {t('browser.places')}
          </p>
          {(listing?.places ?? []).map((place) => {
            const Icon = placeIcon(place.key)
            return (
              <button
                key={`${place.key}:${place.path}`}
                type="button"
                title={place.path}
                onClick={() => void load(place.path)}
                className={cn(
                  'flex w-full items-center gap-1.5 rounded-md px-1.5 py-1.5 text-left text-[11.5px] transition-colors',
                  listing?.current === place.path
                    ? 'bg-app-surface-3 text-ink'
                    : 'text-ink-muted hover:bg-app-surface-3 hover:text-ink',
                )}
              >
                <Icon className="h-3.5 w-3.5 flex-none" />
                <span className="truncate">{placeLabel(place.key)}</span>
              </button>
            )
          })}

          {recent.length > 0 && (
            <>
              <p className="px-1.5 pb-1 pt-2 text-[10.5px] font-medium uppercase tracking-wide text-ink-faint">
                {t('browser.recent')}
              </p>
              {recent.map((path) => (
                <button
                  key={path}
                  type="button"
                  title={path}
                  onClick={() => void load(path)}
                  className={cn(
                    'flex w-full items-center gap-1.5 rounded-md px-1.5 py-1.5 text-left text-[11.5px] transition-colors',
                    listing?.current === path
                      ? 'bg-app-surface-3 text-ink'
                      : 'text-ink-muted hover:bg-app-surface-3 hover:text-ink',
                  )}
                >
                  <Clock className="h-3.5 w-3.5 flex-none" />
                  <span className="truncate">{path}</span>
                </button>
              ))}
            </>
          )}

          <p className="px-1.5 pb-1 pt-2 text-[10.5px] font-medium uppercase tracking-wide text-ink-faint">
            {t('browser.thisPc')}
          </p>
          {(listing?.roots ?? []).map((root) => (
            <button
              key={`${root.name}:${root.path}`}
              type="button"
              title={root.path}
              onClick={() => void load(root.path)}
              className={cn(
                'flex w-full items-center gap-1.5 rounded-md px-1.5 py-1.5 text-left text-[11.5px] transition-colors',
                listing?.current === root.path
                  ? 'bg-app-surface-3 text-ink'
                  : 'text-ink-muted hover:bg-app-surface-3 hover:text-ink',
              )}
            >
              <HardDrive className="h-3.5 w-3.5 flex-none" />
              <span className="truncate">{root.name}</span>
            </button>
          ))}
        </aside>

        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <div className="flex items-center gap-0.5 overflow-x-auto whitespace-nowrap text-[11px] text-ink-muted">
            {(listing?.segments ?? []).map((segment, index) => (
              <span key={segment.path} className="flex flex-none items-center gap-0.5">
                {index > 0 && <ChevronRight className="h-3 w-3 text-ink-faint" />}
                <button
                  type="button"
                  onClick={() => void load(segment.path)}
                  className={cn(
                    'rounded px-1 py-0.5 transition-colors hover:bg-app-surface-2 hover:text-ink',
                    index === (listing?.segments.length ?? 0) - 1 && 'text-ink',
                  )}
                >
                  {segment.name}
                </button>
              </span>
            ))}
          </div>

          <div className="flex items-center gap-1.5">
            <Button
              variant="outline"
              size="sm"
              className="h-8 flex-none gap-1"
              disabled={!listing?.parent || loading}
              title={t('browser.up')}
              onClick={() => listing?.parent && void load(listing.parent)}
            >
              <ArrowUp className="h-3.5 w-3.5" />
            </Button>
            <input
              value={pathInput}
              onChange={(event) => setPathInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') void load(pathInput)
              }}
              placeholder={t('browser.pathPlaceholder')}
              autoComplete="off"
              spellCheck={false}
              className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-app-surface-2 px-2.5 font-mono text-[11.5px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
            />
            <Button
              size="sm"
              className="h-8 flex-none"
              disabled={!pathInput.trim() || loading}
              onClick={() => void load(pathInput)}
            >
              {t('browser.go')}
            </Button>
          </div>

          {error && <p className="text-[11.5px] text-bad">{error}</p>}

          <div className="min-h-[180px] max-h-[260px] flex-1 overflow-y-auto rounded-lg border border-line">
            {loading && !listing ? (
              <div className="flex h-[180px] items-center justify-center gap-2 text-[12px] text-ink-muted">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                {t('browser.loading')}
              </div>
            ) : listing?.entries.length ? (
              <div className={cn('flex flex-col', loading && 'opacity-60')}>
                {listing.entries.map((entry) => (
                  <button
                    key={entry.path}
                    type="button"
                    onClick={() => void load(entry.path)}
                    className="flex items-center gap-2 border-b border-line/60 px-2.5 py-2 text-left transition-colors last:border-b-0 hover:bg-app-surface-2"
                  >
                    <Folder className="h-4 w-4 flex-none text-ink-faint" />
                    <span className="min-w-0 flex-1 truncate text-[12px] text-ink">
                      {entry.name}
                    </span>
                    <ChevronRight className="h-3.5 w-3.5 flex-none text-ink-faint" />
                  </button>
                ))}
              </div>
            ) : (
              <div className="flex h-[180px] items-center justify-center px-4 text-center text-[12px] text-ink-muted">
                {error ? t('browser.error') : t('browser.empty')}
              </div>
            )}
          </div>

          {listing?.truncated && (
            <p className="text-[10.5px] text-ink-faint">
              {t('browser.truncated', { count: listing.entries.length })}
            </p>
          )}
        </div>
      </div>

      <div className="flex items-center justify-between gap-3 border-t border-line pt-3">
        <span
          className="min-w-0 flex-1 truncate font-mono text-[11px] text-ink-muted"
          title={listing?.current || ''}
        >
          {listing?.current || '—'}
        </span>
        <div className="flex flex-none gap-2">
          <Button variant="outline" size="sm" onClick={onBack}>
            {t('browser.cancel')}
          </Button>
          <Button size="sm" disabled={!listing?.current} onClick={choose}>
            {t('browser.use')}
          </Button>
        </div>
      </div>
    </div>
  )
}
