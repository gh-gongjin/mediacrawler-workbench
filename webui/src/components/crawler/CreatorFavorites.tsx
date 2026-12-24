import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { toast } from 'sonner'
import { Download, ListVideo, Loader2, Star, Tag, Upload, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { crawlerApi, creatorApi } from '@/lib/api'
import { creatorIdOf } from '@/lib/creatorAliases'
import {
  canResolveCreator,
  creatorEntryValue,
  creatorProfileUrl,
  isCreatorResolved,
  splitCreatorEntries,
  toCreatorFavoriteId,
} from '@/lib/urlParser'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CreatorCandidate, CreatorFavorite } from '@/types/crawler'
import { CreatorPostsDialog } from './CreatorPostsDialog'

function pickExactCandidate(
  candidates: CreatorCandidate[],
  query: string,
): CreatorCandidate | null {
  const key = query.trim().toLowerCase()
  return (
    candidates.find((item) =>
      [item.nickname, item.unique_id, item.short_id].some(
        (value) => (value || '').trim().toLowerCase() === key,
      ),
    ) ?? null
  )
}

interface CreatorFavoritesProps {
  disabled: boolean
}

export function CreatorFavorites({ disabled }: CreatorFavoritesProps) {
  const { t } = useTranslation('config')
  const queryClient = useQueryClient()
  const platform = useCrawlerStore((state) => state.config.platform)
  const creatorIds = useCrawlerStore((state) => state.config.creator_ids)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)

  const [saving, setSaving] = useState(false)
  const [postsFavorite, setPostsFavorite] = useState<CreatorFavorite | null>(null)
  const [activeTag, setActiveTag] = useState<string>('all')
  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const [importTag, setImportTag] = useState('')
  const [importing, setImporting] = useState(false)
  const [editingTagsFor, setEditingTagsFor] = useState<CreatorFavorite | null>(null)
  const [tagDraft, setTagDraft] = useState('')

  const { data: favorites = [] } = useQuery({
    queryKey: ['creatorFavorites', platform],
    queryFn: async () => {
      const { data } = await creatorApi.listFavorites(platform)
      return data.favorites
    },
    staleTime: 15000,
  })

  const entries = splitCreatorEntries(creatorIds)

  const handleSave = async () => {
    if (entries.length === 0) {
      toast.info(t('favorites.saveNone'))
      return
    }
    setSaving(true)
    try {
      const pending = Array.from(
        new Set(
          canResolveCreator(platform)
            ? entries.filter((entry) => !isCreatorResolved(platform, entry))
            : [],
        ),
      )
      const resolved = new Map<string, CreatorCandidate>()
      let resolveError: string | undefined
      if (pending.length > 0) {
        try {
          const { data } = await crawlerApi.resolveCreators(pending, platform)
          for (const result of data.results) {
            const exact = pickExactCandidate(result.candidates, result.query)
            if (exact && creatorIdOf(exact)) resolved.set(result.query, exact)
            else if (!resolveError) resolveError = result.error ?? undefined
          }
        } catch (error) {
          if (isAxiosError(error) && typeof error.response?.data?.detail === 'string') {
            resolveError = error.response.data.detail
          }
        }
      }

      let saved = 0
      let converted = 0
      const unresolved: string[] = []
      for (const entry of entries) {
        const candidate = resolved.get(entry)
        const creatorId = candidate
          ? creatorIdOf(candidate)
          : toCreatorFavoriteId(platform, entry)
        if (!creatorId) continue
        const isSecUid =
          platform === 'dy' && creatorId.startsWith('MS4wLjABAAAA')
        const source = candidate
          ? creatorProfileUrl(platform, creatorId)
          : isSecUid
            ? creatorProfileUrl(platform, creatorId)
            : entry
        await creatorApi.saveFavorite({
          platform,
          creator_id: creatorId,
          nickname: candidate?.nickname ?? '',
          unique_id: candidate?.unique_id ?? '',
          avatar: candidate?.avatar ?? '',
          source,
        })
        if (candidate) {
          converted += 1
          if (entry !== creatorId) {
            await creatorApi
              .deleteFavorite(platform, entry)
              .catch(() => undefined)
          }
        } else if (
          canResolveCreator(platform) &&
          !isCreatorResolved(platform, entry)
        ) {
          unresolved.push(entry)
        }
        saved += 1
      }
      if (saved > 0) {
        toast.success(
          converted > 0
            ? t('favorites.savedConverted', { count: saved, converted })
            : t('favorites.saved', { count: saved }),
        )
        if (unresolved.length > 0) {
          toast.warning(
            t('favorites.convertFailed', {
              count: unresolved.length,
              names: unresolved.join('、'),
            }),
            { description: resolveError },
          )
        }
        await queryClient.invalidateQueries({
          queryKey: ['creatorFavorites', platform],
        })
      }
    } catch {
      toast.error(t('favorites.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleInsert = (favorite: CreatorFavorite) => {
    const value = creatorEntryValue(platform, favorite)
    const existingIds = new Set(
      entries.map((entry) => toCreatorFavoriteId(platform, entry)),
    )
    if (existingIds.has(favorite.creator_id)) {
      toast.info(t('favorites.alreadyInserted'))
      return
    }
    updateConfig({ creator_ids: [...entries, value].join('\n') })
  }

  const handleRemove = async (favorite: CreatorFavorite) => {
    try {
      await creatorApi.deleteFavorite(platform, favorite.creator_id)
      await queryClient.invalidateQueries({
        queryKey: ['creatorFavorites', platform],
      })
    } catch {
      toast.error(t('favorites.removeFailed'))
    }
  }

  const allTags = Array.from(
    new Set(
      favorites.flatMap((fav) => (fav.tags ?? []).map((tag) => tag.trim()).filter(Boolean)),
    ),
  )
  const visibleFavorites =
    activeTag === 'all'
      ? favorites
      : favorites.filter((fav) => (fav.tags ?? []).includes(activeTag))

  const handleBatchImport = async () => {
    const lines = importText
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean)
    if (lines.length === 0) return
    setImporting(true)
    try {
      const tags = importTag
        .split(/[,，\s]+/)
        .map((s) => s.trim())
        .filter(Boolean)
      const { data } = await creatorApi.importFavorites(platform, lines, tags)
      await queryClient.invalidateQueries({ queryKey: ['creatorFavorites', platform] })
      toast.success(`已导入 ${data.saved} 位创作者${data.failed ? `，失败 ${data.failed} 条` : ''}`)
      setImportText('')
      setImportOpen(false)
    } catch {
      toast.error('批量导入失败')
    } finally {
      setImporting(false)
    }
  }

  const handleSaveTags = async (favorite: CreatorFavorite) => {
    const tags = tagDraft
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    try {
      await creatorApi.updateFavoriteTags(platform, favorite.creator_id, tags)
      await queryClient.invalidateQueries({ queryKey: ['creatorFavorites', platform] })
      setEditingTagsFor(null)
      toast.success('已更新分组标签')
    } catch {
      toast.error('更新标签失败')
    }
  }

  return (
    <div className="mt-2.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="min-w-[160px] flex-1 text-[11px] leading-[1.5] text-ink-muted">
          {favorites.length > 0
            ? t('favorites.title', { count: favorites.length })
            : t('favorites.empty')}
        </p>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={disabled}
            onClick={() => setImportOpen((prev) => !prev)}
            className="h-7 px-2 text-[11px]"
          >
            <Upload className="h-3 w-3" />
            导入
          </Button>
          {favorites.length > 0 && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              asChild
              className="h-7 px-2 text-[11px]"
            >
              <a href={creatorApi.exportFavoritesUrl(platform, 'json')} download>
                <Download className="h-3 w-3" />
                导出
              </a>
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={disabled || saving}
            onClick={handleSave}
            className="flex-shrink-0"
          >
            {saving ? <Loader2 className="animate-spin" /> : <Star />}
            {saving ? t('favorites.saving') : t('favorites.save')}
          </Button>
        </div>
      </div>

      {importOpen && (
        <div className="mt-2 space-y-2 rounded-md border border-line bg-app-surface p-2.5">
          <textarea
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            rows={3}
            placeholder="每行粘贴一个创作者主页链接或 ID（最多 100 条）"
            className="w-full resize-y rounded border border-line bg-app-surface-2 px-2 py-1.5 text-[11.5px] text-ink outline-none placeholder:text-ink-faint"
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <input
              value={importTag}
              onChange={(e) => setImportTag(e.target.value)}
              placeholder="可选分组标签（逗号分隔）"
              className="h-7 min-w-[160px] flex-1 rounded border border-line bg-app-surface-2 px-2 text-[11.5px] text-ink outline-none placeholder:text-ink-faint"
            />
            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-7 text-[11px]"
                onClick={() => setImportOpen(false)}
              >
                取消
              </Button>
              <Button
                type="button"
                size="sm"
                className="h-7 text-[11px]"
                disabled={importing || !importText.trim()}
                onClick={handleBatchImport}
              >
                {importing && <Loader2 className="h-3 w-3 animate-spin" />}
                确认导入
              </Button>
            </div>
          </div>
        </div>
      )}

      {allTags.length > 0 && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1">
          <button
            type="button"
            onClick={() => setActiveTag('all')}
            className={`rounded px-1.5 py-0.5 text-[10.5px] transition-colors ${
              activeTag === 'all'
                ? 'bg-ink text-app-surface'
                : 'bg-app-surface text-ink-muted hover:text-ink'
            }`}
          >
            全部 ({favorites.length})
          </button>
          {allTags.map((tag) => (
            <button
              key={tag}
              type="button"
              onClick={() => setActiveTag(tag)}
              className={`rounded px-1.5 py-0.5 text-[10.5px] transition-colors ${
                activeTag === tag
                  ? 'bg-ink text-app-surface'
                  : 'bg-app-surface text-ink-muted hover:text-ink'
              }`}
            >
              #{tag}
            </button>
          ))}
        </div>
      )}

      {visibleFavorites.length > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {visibleFavorites.map((favorite) => (
            <span
              key={`${favorite.platform}:${favorite.creator_id}`}
              className="inline-flex items-center gap-0.5 rounded-md border border-line bg-app-surface py-0.5 pl-1.5 pr-0.5 text-[11px] text-ink-secondary"
            >
              <button
                type="button"
                disabled={disabled}
                onClick={() => handleInsert(favorite)}
                title={t('favorites.insert')}
                className="max-w-[140px] truncate text-left transition-colors hover:text-ink disabled:cursor-not-allowed"
              >
                {favorite.nickname || favorite.creator_id}
              </button>
              {favorite.tags && favorite.tags.length > 0 && (
                <span className="rounded bg-app-surface-3 px-1 text-[10px] text-ink-muted">
                  {favorite.tags[0]}
                </span>
              )}
              <button
                type="button"
                disabled={disabled}
                onClick={() => {
                  setEditingTagsFor(favorite)
                  setTagDraft((favorite.tags ?? []).join(', '))
                }}
                title="编辑分组标签"
                className="rounded-sm p-0.5 text-ink-faint transition-colors hover:text-ink"
              >
                <Tag className="h-2.5 w-2.5" />
              </button>
              {favorite.platform === 'dy' && (
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => setPostsFavorite(favorite)}
                  className="inline-flex items-center gap-1 border-l border-line py-0.5 pl-1.5 pr-1 text-[11px] text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed"
                >
                  <ListVideo className="h-3 w-3" />
                  {t('favorites.loadPosts')}
                </button>
              )}
              <button
                type="button"
                disabled={disabled}
                onClick={() => handleRemove(favorite)}
                title={t('favorites.remove')}
                aria-label={t('favorites.remove')}
                className="rounded-sm p-0.5 text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      )}

      {editingTagsFor && (
        <div className="mt-2 flex items-center gap-1.5 rounded-md border border-line bg-app-surface px-2 py-1.5">
          <span className="text-[11px] text-ink-muted">
            标签（{editingTagsFor.nickname || editingTagsFor.creator_id}）：
          </span>
          <input
            value={tagDraft}
            onChange={(e) => setTagDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                void handleSaveTags(editingTagsFor)
              }
            }}
            placeholder="例如：竞品, AI博主"
            className="h-6 min-w-0 flex-1 bg-transparent text-[11.5px] text-ink outline-none placeholder:text-ink-faint"
          />
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-6 px-2 text-[11px]"
            onClick={() => setEditingTagsFor(null)}
          >
            取消
          </Button>
          <Button
            type="button"
            size="sm"
            className="h-6 px-2 text-[11px]"
            onClick={() => void handleSaveTags(editingTagsFor)}
          >
            保存
          </Button>
        </div>
      )}

      <CreatorPostsDialog
        favorite={postsFavorite}
        open={postsFavorite !== null}
        onOpenChange={(open) => {
          if (!open) setPostsFavorite(null)
        }}
      />
    </div>
  )
}
