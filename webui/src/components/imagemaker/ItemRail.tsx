import { ImagePlus, Loader2, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { imageMakerApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import type { ImageMakerItem } from '@/types/imageMaker'

interface Props {
  items: ImageMakerItem[]
  selectedId: string
  preparingId: string
  loading: boolean
  onSelect: (itemId: string) => void
  onDelete: (itemId: string) => void
  onPick: () => void
}

export function ItemRail({
  items,
  selectedId,
  preparingId,
  loading,
  onSelect,
  onDelete,
  onPick,
}: Props) {
  const { t } = useTranslation('imageMaker')
  return (
    <aside className="flex w-[212px] flex-none flex-col border-r border-line bg-app-surface-3">
      <div className="flex flex-none items-center justify-between px-3.5 pb-1.5 pt-3">
        <h2 className="text-[12.5px] font-semibold text-ink">{t('listTitle')}</h2>
        <span className="font-mono text-[10.5px] text-ink-faint">
          {t('listCount', { count: items.length })}
        </span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {items.length === 0 && !loading && (
          <div className="mx-1 mt-2 rounded-xl border border-dashed border-line-strong px-3 py-6 text-center">
            <ImagePlus className="mx-auto h-5 w-5 text-ink-faint" />
            <p className="mt-2 text-[11.5px] font-medium text-ink-secondary">{t('listEmpty')}</p>
            <p className="mt-1 text-[10.5px] leading-[1.6] text-ink-faint">{t('listEmptyHint')}</p>
            <Button size="sm" variant="outline" className="mt-3 h-7 text-[11.5px]" onClick={onPick}>
              {t('pick')}
            </Button>
          </div>
        )}

        {items.map((item) => {
          const active = item.id === selectedId
          const preparing = item.id === preparingId
          return (
            <div key={item.id} className="group relative mb-1">
              <button
                type="button"
                onClick={() => onSelect(item.id)}
                className={cn(
                  'flex w-full items-center gap-2 rounded-lg border py-1.5 pl-1.5 pr-6 text-left transition-colors',
                  active
                    ? 'border-line-strong bg-app-surface shadow-sm'
                    : 'border-transparent hover:bg-ink/[0.04]',
                )}
              >
                <span className="relative h-10 w-10 flex-none overflow-hidden rounded-md border border-line bg-app-surface-2">
                  <img
                    src={imageMakerApi.itemFileUrl(
                      item.id,
                      'base',
                      item.image_stamp || item.updated_at,
                    )}
                    alt=""
                    className="h-full w-full object-cover"
                    draggable={false}
                  />
                  {preparing && (
                    <span className="absolute inset-0 flex items-center justify-center bg-app-surface/70">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-info" />
                    </span>
                  )}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[12px] font-medium text-ink">
                    {item.name}
                  </span>
                  <span className="mt-0.5 flex items-center gap-1 text-[10.5px] text-ink-faint">
                    {preparing ? (
                      t('preparing')
                    ) : (
                      <>
                        <span>{t('listLines', { count: item.lines.length })}</span>
                        {!item.prepared && (
                          <>
                            <span aria-hidden="true">·</span>
                            <span className="text-warn">{t('prepareFailed')}</span>
                          </>
                        )}
                      </>
                    )}
                  </span>
                </span>
              </button>
              <button
                type="button"
                title={t('delete')}
                aria-label={t('delete')}
                onClick={() => onDelete(item.id)}
                className={cn(
                  'absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded text-ink-faint transition-opacity hover:bg-bad-soft hover:text-bad focus-visible:opacity-100',
                  active ? 'opacity-100' : 'opacity-0 group-hover:opacity-100',
                )}
              >
                <Trash2 className="h-3 w-3" />
              </button>
            </div>
          )
        })}
      </div>

      <p className="flex-none border-t border-line px-3.5 py-2 text-[10.5px] leading-[1.6] text-ink-faint">
        {t('listFoot')}
      </p>
    </aside>
  )
}
