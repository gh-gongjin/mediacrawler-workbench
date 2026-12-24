import { BookOpen, Loader2, RefreshCw, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  proxySourceImageUrl,
  type PrivateFavoriteItem,
} from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'
import { getPluginKindLabel, normalizePluginKind } from './types'

interface PrivateFavoritesTabProps {
  totalCount: number
  filteredFavorites: PrivateFavoriteItem[]
  favoriteGroups: string[]
  favoriteGroupFilter: string
  onFavoriteGroupFilterChange: (group: string) => void
  checkingUpdates: boolean
  blurCovers: boolean
  onCheckUpdates: () => void
  onUpdateGroup: (fav: PrivateFavoriteItem, group: string) => void
  onReadFavorite: (fav: PrivateFavoriteItem) => void
  onRemoveFavorite: (fav: PrivateFavoriteItem) => void
}

export function PrivateFavoritesTab({
  totalCount,
  filteredFavorites,
  favoriteGroups,
  favoriteGroupFilter,
  onFavoriteGroupFilterChange,
  checkingUpdates,
  blurCovers,
  onCheckUpdates,
  onUpdateGroup,
  onReadFavorite,
  onRemoveFavorite,
}: PrivateFavoritesTabProps) {
  return (
    <div className="space-y-4 rounded-lg border border-line bg-app-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-[13.5px] font-semibold text-ink">私密独立收藏夹</div>
          <div className="text-[11.5px] text-ink-muted">
            与主站收藏完全隔离，支持一键检查新章节追更及「加密备份」打包导出。
          </div>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={checkingUpdates || totalCount === 0}
          onClick={onCheckUpdates}
        >
          {checkingUpdates ? (
            <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
          ) : (
            <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
          )}
          检查更新
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={() => onFavoriteGroupFilterChange('all')}
          className={cn(
            'h-7 rounded px-2.5 text-[11.5px] font-medium',
            favoriteGroupFilter === 'all'
              ? 'bg-ink text-app-surface'
              : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
          )}
        >
          全部 ({totalCount})
        </button>
        {favoriteGroups.map((grp) => (
          <button
            key={grp}
            type="button"
            onClick={() => onFavoriteGroupFilterChange(grp)}
            className={cn(
              'h-7 rounded px-2.5 text-[11.5px] font-medium',
              favoriteGroupFilter === grp
                ? 'bg-ink text-app-surface'
                : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
            )}
          >
            {grp}
          </button>
        ))}
      </div>

      {filteredFavorites.length === 0 ? (
        <div className="rounded-md border border-line bg-app-surface-2 p-6 text-center text-[12px] text-ink-muted">
          当前分组暂无私密收藏条目。
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {filteredFavorites.map((fav) => (
            <div
              key={`${fav.source_id}:${fav.item_id}`}
              className="flex flex-col overflow-hidden rounded-lg border border-line bg-app-surface-2"
            >
              <div className="relative flex h-36 items-center justify-center overflow-hidden bg-app-surface-3">
                {fav.cover ? (
                  <img
                    src={proxySourceImageUrl(fav.source_id, fav.cover)}
                    alt={fav.title}
                    referrerPolicy="no-referrer"
                    className={cn(
                      'h-full w-full object-cover',
                      blurCovers && 'scale-105 blur-lg brightness-75',
                    )}
                  />
                ) : normalizePluginKind(fav.kind) === 'novel' ? (
                  <div
                    className={cn(
                      'flex h-full w-full items-center justify-center bg-app-surface-3 px-6 text-center',
                      blurCovers && 'blur-md',
                    )}
                  >
                    <div className="flex h-24 w-20 flex-col items-center justify-center gap-1 rounded-sm border border-line border-l-4 bg-app-surface px-2 shadow-sm">
                      <BookOpen className="h-4 w-4 text-ink-muted" />
                      <span className="line-clamp-3 text-[10px] leading-tight font-medium text-ink-secondary">
                        {fav.title}
                      </span>
                    </div>
                  </div>
                ) : (
                  <span className="text-[11.5px] text-ink-faint">无封面</span>
                )}
                <div className="absolute left-2 top-2 flex items-center gap-1">
                  <span className="rounded bg-black/65 px-1.5 py-0.5 text-[10.5px] text-white">
                    {getPluginKindLabel(fav.kind || 'gallery')}
                  </span>
                  {(fav.unread_updates ?? 0) > 0 && (
                    <span className="rounded bg-warn-soft px-1.5 py-0.5 text-[10.5px] font-semibold text-warn">
                      +{fav.unread_updates} 新章节
                    </span>
                  )}
                </div>
                <span className="absolute bottom-2 right-2 rounded bg-app-surface/90 px-1.5 py-0.5 text-[10.5px] text-ink">
                  {fav.source_name}
                </span>
              </div>
              <div className="flex flex-1 flex-col gap-2 p-3">
                <div className="line-clamp-2 text-[13px] font-semibold text-ink">{fav.title}</div>
                <Select
                  value={fav.group || '默认'}
                  onValueChange={(grp) => onUpdateGroup(fav, grp)}
                >
                  <SelectTrigger className="h-7 w-full bg-app-surface text-[11px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {favoriteGroups.map((grp) => (
                      <SelectItem key={grp} value={grp} className="text-[11.5px]">
                        分组：{grp}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <div className="mt-auto flex items-center gap-1.5 pt-1">
                  <Button
                    size="sm"
                    onClick={() => onReadFavorite(fav)}
                    className="flex-1 bg-ink text-app-surface hover:bg-ink/90"
                  >
                    阅读
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => onRemoveFavorite(fav)}>
                    <Trash2 className="h-3.5 w-3.5 text-bad" />
                  </Button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
