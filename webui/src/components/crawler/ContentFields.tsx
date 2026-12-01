import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isAxiosError } from 'axios'
import { Loader2, Search } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { crawlerApi } from '@/lib/api'
import { CRAWL_FIELD_IDS } from '@/lib/crawlValidation'
import { lookupCreatorAlias, rememberCreatorAlias, creatorIdOf } from '@/lib/creatorAliases'
import { splitValues } from '@/lib/textValues'
import { textareaClass } from '@/lib/styles'
import {
  canResolveCreator,
  creatorProfileUrl,
  isCreatorResolved,
  type ParsedId,
} from '@/lib/urlParser'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CreatorCandidate, CreatorFavorite } from '@/types/crawler'
import { ParsedIdList } from '@/components/config/ParsedIdList'
import { CreatorFavorites } from './CreatorFavorites'
import { CreatorPostsDialog } from './CreatorPostsDialog'
import { CreatorResolveDialog, type CreatorResolveGroup } from './CreatorResolveDialog'
import { Field, FieldWarning } from './CrawlerSection'
import { KeywordInput } from './KeywordInput'

interface ContentFieldsProps {
  disabled: boolean
  isDyCreator: boolean
  unresolvedCreators: string[]
  resolving: boolean
  invalidField?: string
  onResolveCreators: () => void
}

// 每个平台的创作者输入口径不一样：有的要写账号名，有的要写板块或订阅源
const CREATOR_HINT_KEYS: Record<string, string> = {
  tt: 'field.creatorIdsHintTt',
  rdt: 'field.creatorIdsHintRdt',
  bsy: 'field.creatorIdsHintBsy',
  dvt: 'field.creatorIdsHintDvt',
  mst: 'field.creatorIdsHintMst',
  ig: 'field.creatorIdsHintIg',
  x: 'field.creatorIdsHintX',
  tk: 'field.creatorIdsHintTk',
  fb: 'field.creatorIdsHintFb',
  feed: 'field.feedSourceIdsHint',
}

function creatorHintKey(platform: string, isDyCreator: boolean): string {
  const key = CREATOR_HINT_KEYS[platform]
  if (key) return key
  if (isDyCreator) return 'field.creatorIdsHintDy'
  if (canResolveCreator(platform)) return 'field.creatorIdsHintResolvable'
  return 'field.creatorIdsHint'
}

export function ContentFields({
  disabled,
  isDyCreator,
  unresolvedCreators,
  resolving,
  invalidField,
  onResolveCreators,
}: ContentFieldsProps) {
  const { t } = useTranslation('config')
  const config = useCrawlerStore((state) => state.config)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)
  const keywords = splitValues(config.keywords)
  const [pullTarget, setPullTarget] = useState<CreatorFavorite | null>(null)
  const [pullingValue, setPullingValue] = useState<string | null>(null)
  const [pullResolve, setPullResolve] = useState<CreatorResolveGroup | null>(null)
  const [pullSelection, setPullSelection] = useState('')

  const openPosts = (
    creator: Pick<
      CreatorCandidate,
      'creator_id' | 'nickname' | 'unique_id' | 'avatar'
    > & { sec_uid?: string },
  ) => {
    const creatorId = creatorIdOf(creator)
    setPullTarget({
      platform: 'dy',
      creator_id: creatorId,
      nickname: creator.nickname,
      unique_id: creator.unique_id,
      avatar: creator.avatar,
      source: creatorProfileUrl('dy', creatorId),
      creator_hash: '',
      created_at: '',
      updated_at: '',
      position: 0,
    })
  }

  // Keep the typed nickname / handle in the input; only the account behind it
  // is remembered for listing posts and for the later crawl.
  const rememberAndOpen = (query: string, candidate: CreatorCandidate) => {
    void rememberCreatorAlias(config.platform, query, candidate).catch(() => {
      toast.warning(t('resolve.aliasFailed'))
    })
    openPosts(candidate)
  }

  const handlePullPosts = async (item: ParsedId) => {
    if (disabled || pullingValue !== null) return
    const entry = item.original
    const alias =
      lookupCreatorAlias(config.platform, entry) ??
      (item.type === 'creator' ? lookupCreatorAlias(config.platform, item.id) : undefined)
    if (alias) {
      openPosts(alias)
      return
    }
    if (isCreatorResolved(config.platform, entry)) {
      openPosts({
        creator_id: item.type === 'creator' ? item.id : entry.trim(),
        sec_uid: item.type === 'creator' ? item.id : entry.trim(),
        nickname: '',
        unique_id: '',
        avatar: '',
      })
      return
    }

    setPullingValue(entry)
    try {
      const { data } = await crawlerApi.resolveCreators([entry], config.platform)
      const result = data.results[0]
      if (!result) return
      if (result.error) {
        toast.error(t('resolve.failed', { names: entry }), {
          description: result.error,
        })
        return
      }
      if (result.candidates.length === 0) {
        toast.warning(t('resolve.notFound', { names: entry }))
        return
      }
      const needle = entry.trim().toLowerCase()
      const exact = result.candidates.find((candidate) =>
        [candidate.nickname, candidate.unique_id, candidate.short_id].some(
          (value) => (value || '').trim().toLowerCase() === needle,
        ),
      )
      if (result.candidates.length === 1 && exact) {
        rememberAndOpen(entry, exact)
        return
      }
      setPullSelection('')
      setPullResolve({ query: entry, candidates: result.candidates })
    } catch (error) {
      const detail =
        isAxiosError(error) && typeof error.response?.data?.detail === 'string'
          ? error.response.data.detail
          : undefined
      if (isAxiosError(error) && error.response?.status === 409) {
        toast.error(t('resolve.errorBusy'))
      } else if (isAxiosError(error) && error.response?.status === 503) {
        toast.error(t('resolve.errorUnavailable'), { description: detail })
      } else if (isAxiosError(error) && !error.response) {
        toast.error(t('resolve.errorNetwork'))
      } else {
        toast.error(t('resolve.errorGeneric'), { description: detail })
      }
    } finally {
      setPullingValue(null)
    }
  }

  const handlePullResolveConfirm = () => {
    if (!pullResolve) return
    const picked = pullResolve.candidates.find(
      (candidate) => creatorIdOf(candidate) === pullSelection,
    )
    if (!picked) return
    rememberAndOpen(pullResolve.query, picked)
    setPullResolve(null)
  }

  return (
    <div className="border-t border-line px-4 py-4 sm:px-5">
      {config.crawler_type === 'search' && (
        <div className="space-y-1.5">
          <div className="flex items-baseline justify-between gap-3">
            <label htmlFor={CRAWL_FIELD_IDS.keywords} className="field-label">
              {t('field.keywords')}
            </label>
            <span className="text-[10.5px] text-ink-faint">
              {keywords.length > 0 && t('field.keywordsCount', { count: keywords.length })}
            </span>
          </div>
          <KeywordInput
            id={CRAWL_FIELD_IDS.keywords}
            value={config.keywords}
            onChange={(value) => updateConfig({ keywords: value })}
            placeholder={t('field.keywordsPlaceholder')}
            disabled={disabled}
            hint={t('field.keywordsHint')}
            invalid={invalidField === CRAWL_FIELD_IDS.keywords}
          />
        </div>
      )}

      {config.crawler_type === 'detail' && (
        <Field
          label={t('field.specifiedIds')}
          hint={t('field.specifiedIdsHint')}
          htmlFor={CRAWL_FIELD_IDS.specifiedIds}
        >
          <textarea
            id={CRAWL_FIELD_IDS.specifiedIds}
            value={config.specified_ids}
            onChange={(event) => updateConfig({ specified_ids: event.target.value })}
            disabled={disabled}
            placeholder={t(`field.specifiedIdsPlaceholder.${config.platform}`, {
              defaultValue: t('field.specifiedIdsPlaceholder.default'),
            })}
            className={textareaClass}
          />
          <ParsedIdList
            value={config.specified_ids}
            platform={config.platform}
            type="detail"
            disabled={disabled}
            onChange={(specified_ids) => updateConfig({ specified_ids })}
          />
          {config.platform === 'xhs' && <FieldWarning>{t('warning.xhsToken')}</FieldWarning>}
        </Field>
      )}

      {config.crawler_type === 'creator' && (
        <Field
          label={config.platform === 'feed' ? t('field.feedSourceIds') : t('field.creatorIds')}
          hint={t(creatorHintKey(config.platform, isDyCreator))}
          htmlFor={CRAWL_FIELD_IDS.creatorIds}
        >
          <textarea
            id={CRAWL_FIELD_IDS.creatorIds}
            value={config.creator_ids}
            onChange={(event) => updateConfig({ creator_ids: event.target.value })}
            disabled={disabled}
            placeholder={t(`field.creatorIdsPlaceholder.${config.platform}`, {
              defaultValue: t('field.creatorIdsPlaceholder.default'),
            })}
            className={textareaClass}
          />
          <ParsedIdList
            value={config.creator_ids}
            platform={config.platform}
            type="creator"
            disabled={disabled}
            onChange={(creator_ids) => updateConfig({ creator_ids })}
            onPullPosts={isDyCreator ? handlePullPosts : undefined}
            pullPostsLabel={t('favorites.loadPosts')}
            pullPostsBusy={pullingValue}
          />
          {config.platform !== 'feed' && <CreatorFavorites disabled={disabled} />}
          {canResolveCreator(config.platform) && unresolvedCreators.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
              <p className="min-w-[180px] flex-1 text-[11px] leading-[1.55] text-ink-muted">
                {t('resolve.pending', { count: unresolvedCreators.length })}
              </p>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={disabled || resolving}
                onClick={onResolveCreators}
                className="flex-shrink-0"
              >
                {resolving ? <Loader2 className="animate-spin" /> : <Search />}
                {resolving ? t('resolve.resolving') : t('resolve.action')}
              </Button>
            </div>
          )}
          {config.platform === 'xhs' && <FieldWarning>{t('warning.xhsToken')}</FieldWarning>}
        </Field>
      )}

      <CreatorPostsDialog
        favorite={pullTarget}
        open={pullTarget !== null}
        persistProfile={false}
        onOpenChange={(open) => {
          if (!open) setPullTarget(null)
        }}
      />

      <CreatorResolveDialog
        open={pullResolve !== null}
        groups={pullResolve ? [pullResolve] : []}
        selections={
          pullResolve && pullSelection ? { [pullResolve.query]: pullSelection } : {}
        }
        platform={config.platform}
        onOpenChange={(open) => {
          if (!open) setPullResolve(null)
        }}
        onSelect={(_, creatorId) => setPullSelection(creatorId)}
        onConfirm={handlePullResolveConfirm}
      />
    </div>
  )
}
