import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FolderOpen, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { videoComposeApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { VideoComposeClipItem } from '@/types/videoCompose'
import { FolderBrowser } from './FolderBrowser'
import { formatClipSpec, formatDuration, resolveMediaUrl, retryThumbOnce } from './utils'

interface ImportFolderDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onImported: (items: VideoComposeClipItem[]) => void
}

export function ImportFolderDialog({ open, onOpenChange, onImported }: ImportFolderDialogProps) {
  const { t } = useTranslation('compose')
  const [view, setView] = useState<'import' | 'browse'>('import')
  const [dir, setDir] = useState('')
  const [scanning, setScanning] = useState(false)
  const [files, setFiles] = useState<VideoComposeClipItem[]>([])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [skipped, setSkipped] = useState(0)
  const [error, setError] = useState('')
  const [scanned, setScanned] = useState(false)

  useEffect(() => {
    if (!open) return
    setView('import')
    setDir('')
    setScanning(false)
    setFiles([])
    setSelected(new Set())
    setSkipped(0)
    setError('')
    setScanned(false)
  }, [open])

  const allSelected = files.length > 0 && selected.size === files.length

  const summary = useMemo(() => {
    if (!scanned) return t('import.notScanned')
    return t('import.summary', { total: files.length, selected: selected.size })
  }, [scanned, files.length, selected.size, t])

  const scan = async (target?: string) => {
    const value = (target ?? dir).trim()
    if (!value) return
    setDir(value)
    setScanning(true)
    setError('')
    try {
      const { data } = await videoComposeApi.scan(value)
      setFiles(data.files)
      setSelected(new Set(data.files.map((item) => item.id)))
      setSkipped(data.skipped)
      setScanned(true)
      if (data.files.length === 0) setError(t('import.empty'))
    } catch (err) {
      setFiles([])
      setSelected(new Set())
      setScanned(true)
      setError(getApiErrorMessage(err))
    } finally {
      setScanning(false)
    }
  }

  const toggle = (id: string) => {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const confirm = () => {
    const pickedFiles = files.filter((item) => selected.has(item.id))
    if (pickedFiles.length === 0) return
    onImported(pickedFiles)
    toast.success(t('import.imported', { count: pickedFiles.length }))
    onOpenChange(false)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={view === 'browse' ? 'max-w-[720px]' : 'max-w-[620px]'}>
        {view === 'browse' ? (
          <FolderBrowser
            title={t('import.browseTitle')}
            description={t('import.browseDesc')}
            initialPath={dir || undefined}
            onBack={() => setView('import')}
            onSelect={(path) => {
              setView('import')
              void scan(path)
            }}
          />
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>{t('import.title')}</DialogTitle>
              <DialogDescription>{t('import.desc')}</DialogDescription>
            </DialogHeader>

            <div className="flex items-center gap-2">
              <input
                value={dir}
                onChange={(event) => setDir(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') void scan()
                }}
                placeholder={t('import.placeholder')}
                autoComplete="off"
                className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-app-surface-2 px-2.5 text-[12px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
              />
              <Button
                variant="outline"
                size="sm"
                className="h-8 flex-none gap-1"
                onClick={() => setView('browse')}
              >
                <FolderOpen className="h-3.5 w-3.5" />
                {t('import.browse')}
              </Button>
              <Button
                size="sm"
                className="h-8 flex-none"
                disabled={!dir.trim() || scanning}
                onClick={() => void scan()}
              >
                {scanning ? t('import.scanning') : t('import.scan')}
              </Button>
            </div>

            <div className="min-h-0">
              {files.length > 0 && (
                <div className="mb-1 flex items-center justify-between px-1 text-[11px] text-ink-muted">
                  <button
                    type="button"
                    className="text-info hover:underline"
                    onClick={() =>
                      setSelected(
                        allSelected ? new Set() : new Set(files.map((item) => item.id)),
                      )
                    }
                  >
                    {allSelected ? t('import.deselectAll') : t('import.selectAll')}
                  </button>
                  <span>{t('import.supported')}</span>
                </div>
              )}
              <div className="max-h-[320px] min-h-[120px] overflow-y-auto rounded-lg border border-line">
                {scanning ? (
                  <div className="flex h-[120px] items-center justify-center gap-2 text-[12px] text-ink-muted">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    {t('import.scanning')}
                  </div>
                ) : files.length === 0 ? (
                  <div className="flex h-[120px] flex-col items-center justify-center gap-1 px-4 text-center">
                    <p className="text-[12px] text-ink-muted">
                      {error || (scanned ? t('import.empty') : t('import.notScanned'))}
                    </p>
                    {scanned && skipped > 0 && (
                      <p className="text-[11px] text-ink-faint">
                        {t('import.skipped', { count: skipped })}
                      </p>
                    )}
                  </div>
                ) : (
                  <div className="flex flex-col divide-y divide-line">
                    {files.map((item) => {
                      const checked = selected.has(item.id)
                      return (
                        <button
                          key={item.id}
                          type="button"
                          onClick={() => toggle(item.id)}
                          className={cn(
                            'flex items-center gap-2.5 px-2.5 py-2 text-left transition-colors hover:bg-app-surface-2',
                            checked && 'bg-info-soft/40',
                          )}
                        >
                          <span
                            className={cn(
                              'flex h-4 w-4 flex-none items-center justify-center rounded border text-[10px]',
                              checked
                                ? 'border-info bg-info text-white'
                                : 'border-line-strong text-transparent',
                            )}
                          >
                            ✓
                          </span>
                          <span className="relative h-[34px] w-[60px] flex-none overflow-hidden rounded bg-app-surface-3">
                            <img
                              src={resolveMediaUrl(
                                item.thumb_url,
                                videoComposeApi.clipThumbUrl('import', item.id),
                              )}
                              alt=""
                              loading="lazy"
                              className="h-full w-full object-cover"
                              onError={(event) =>
                                retryThumbOnce(event, videoComposeApi.clipThumbUrl('import', item.id))
                              }
                            />
                          </span>
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-[12px] text-ink">
                              {item.title}
                            </span>
                            <span className="mt-0.5 block font-mono text-[10.5px] text-ink-faint">
                              {formatDuration(item.duration)} · {formatClipSpec(item)}
                            </span>
                          </span>
                        </button>
                      )
                    })}
                  </div>
                )}
              </div>
            </div>

            <div className="flex items-center justify-between gap-2 text-[11px] text-ink-faint">
              <span>{summary}</span>
              {skipped > 0 && files.length > 0 && (
                <span>{t('import.skipped', { count: skipped })}</span>
              )}
            </div>

            <DialogFooter>
              <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
                {t('import.cancel')}
              </Button>
              <Button size="sm" disabled={selected.size === 0} onClick={confirm}>
                {t('import.confirm', { count: selected.size })}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
