import { useTranslation } from 'react-i18next'
import { Check } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { formatNumber } from '@/lib/format'
import { creatorIdOf } from '@/lib/creatorAliases'
import { cn } from '@/lib/utils'
import type { CreatorCandidate } from '@/types/crawler'

export interface CreatorResolveGroup {
  query: string
  candidates: CreatorCandidate[]
}

interface CreatorResolveDialogProps {
  open: boolean
  groups: CreatorResolveGroup[]
  selections: Record<string, string>
  platform?: string
  onOpenChange: (open: boolean) => void
  onSelect: (query: string, creatorId: string) => void
  onConfirm: () => void
}

export function CreatorResolveDialog({
  open,
  groups,
  selections,
  platform = 'dy',
  onOpenChange,
  onSelect,
  onConfirm,
}: CreatorResolveDialogProps) {
  const { t, i18n } = useTranslation('config')
  const allSelected = groups.every((group) => Boolean(selections[group.query]))

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[560px]">
        <DialogHeader>
          <DialogTitle>{t('resolve.title')}</DialogTitle>
          <DialogDescription>{t('resolve.description')}</DialogDescription>
        </DialogHeader>

        <div className="-mx-1 max-h-[360px] space-y-4 overflow-y-auto px-1">
          {groups.map((group) => (
            <div key={group.query}>
              <div className="mb-1.5 flex items-baseline justify-between gap-3">
                <span className="text-[12.5px] font-medium text-ink">「{group.query}」</span>
                <span className="text-[10.5px] text-ink-faint">
                  {t('resolve.matchCount', { count: group.candidates.length })}
                </span>
              </div>
              <div className="space-y-1.5">
                {group.candidates.map((candidate) => {
                  const creatorId = creatorIdOf(candidate)
                  const handle =
                    platform === 'dy'
                      ? t('resolve.douyinId', {
                          id: candidate.unique_id || candidate.short_id || '—',
                        })
                      : platform === 'bili'
                        ? t('resolve.biliId', { id: creatorId })
                        : t('resolve.creatorId', { id: creatorId })
                  const selected = selections[group.query] === creatorId
                  return (
                    <button
                      key={creatorId}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => onSelect(group.query, creatorId)}
                      className={cn(
                        'flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors',
                        selected
                          ? 'border-ink bg-app-surface-3'
                          : 'border-line bg-app-surface hover:border-line-strong',
                      )}
                    >
                      {candidate.avatar ? (
                        <img
                          src={candidate.avatar}
                          alt=""
                          referrerPolicy="no-referrer"
                          className="h-9 w-9 flex-shrink-0 rounded-full border border-line object-cover"
                        />
                      ) : (
                        <span className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full border border-line bg-app-surface-3 text-[13px] font-medium text-ink-muted">
                          {(candidate.nickname || '?').slice(0, 1)}
                        </span>
                      )}
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12.5px] font-medium text-ink">
                          {candidate.nickname || creatorId}
                        </span>
                        <span className="mt-0.5 block truncate text-[10.5px] text-ink-muted">
                          {handle}
                          {' · '}
                          {t('resolve.followers', {
                            value: formatNumber(candidate.follower_count, i18n.language),
                          })}
                          {' · '}
                          {t('resolve.works', {
                            value: formatNumber(candidate.aweme_count, i18n.language),
                          })}
                        </span>
                      </span>
                      {selected && <Check className="h-4 w-4 flex-shrink-0 text-ink" />}
                    </button>
                  )
                })}
              </div>
            </div>
          ))}
        </div>

        <DialogFooter>
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
            {t('resolve.cancel')}
          </Button>
          <Button type="button" onClick={onConfirm} disabled={!allSelected}>
            {allSelected ? t('resolve.confirm') : t('resolve.confirmDisabled')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
