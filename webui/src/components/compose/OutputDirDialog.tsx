import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FolderOpen } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { FolderBrowser } from './FolderBrowser'

interface OutputDirDialogProps {
  open: boolean
  value: string
  defaultDir: string
  onOpenChange: (open: boolean) => void
  onApply: (dir: string) => Promise<void> | void
}

export function OutputDirDialog({
  open,
  value,
  defaultDir,
  onOpenChange,
  onApply,
}: OutputDirDialogProps) {
  const { t } = useTranslation('compose')
  const [view, setView] = useState<'main' | 'browse'>('main')
  const [draft, setDraft] = useState(value)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setView('main')
    setDraft(value)
  }, [open, value])

  const quickDirs = Array.from(new Set([defaultDir, value].filter(Boolean)))

  const apply = async () => {
    const target = draft.trim()
    if (!target) return
    setSaving(true)
    try {
      await onApply(target)
      onOpenChange(false)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={view === 'browse' ? 'max-w-[720px]' : 'max-w-[520px]'}>
        {view === 'browse' ? (
          <FolderBrowser
            title={t('settings.dirTitle')}
            description={t('settings.dirDesc')}
            initialPath={draft.trim() || defaultDir || undefined}
            onBack={() => setView('main')}
            onSelect={(path) => {
              setDraft(path)
              setView('main')
            }}
          />
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>{t('settings.dirTitle')}</DialogTitle>
              <DialogDescription>{t('settings.dirDesc')}</DialogDescription>
            </DialogHeader>

            <div className="flex items-center gap-2">
              <input
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') void apply()
                }}
                placeholder={t('settings.dirPlaceholder')}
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
                {t('settings.pick')}
              </Button>
            </div>

            {quickDirs.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {quickDirs.map((dir) => (
                  <button
                    key={dir}
                    type="button"
                    onClick={() => setDraft(dir)}
                    className={cn(
                      'max-w-full truncate rounded-full border px-2.5 py-[3px] font-mono text-[10.5px] transition-colors',
                      draft.trim() === dir
                        ? 'border-ink bg-ink text-app-surface'
                        : 'border-line bg-app-surface-2 text-ink-muted hover:border-line-strong hover:text-ink',
                    )}
                  >
                    {dir}
                  </button>
                ))}
              </div>
            )}

            <DialogFooter>
              <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
                {t('settings.cancel')}
              </Button>
              <Button size="sm" disabled={!draft.trim() || saving} onClick={() => void apply()}>
                {t('settings.apply')}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
