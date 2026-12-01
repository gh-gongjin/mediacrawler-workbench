import { useTranslation } from 'react-i18next'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { CRAWL_FIELD_IDS } from '@/lib/crawlValidation'
import { supportsComments, unitLabelKey } from '@/lib/platforms'
import { parseLimit, splitValues } from '@/lib/textValues'
import { cn } from '@/lib/utils'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CreatorScope } from '@/types/crawler'
import { Field } from './CrawlerSection'

interface QuantityFieldsProps {
  disabled: boolean
  isDyCreator: boolean
  units: number
  creatorScope: CreatorScope
  creatorScopeHint: string
}

export function QuantityFields({
  disabled,
  isDyCreator,
  units,
  creatorScope,
  creatorScopeHint,
}: QuantityFieldsProps) {
  const { t } = useTranslation('config')
  const config = useCrawlerStore((state) => state.config)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)
  const keywordCount = t('field.keywordCount', { count: splitValues(config.keywords).length })
  const hasComments = supportsComments(config.platform)

  return (
    <div className="border-t border-line px-4 py-4 sm:px-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-[12.5px] font-semibold text-ink">{t('section.quantity.title')}</h3>
        <span className="text-[10.5px] text-ink-faint">
          {config.crawler_type === 'search'
            ? keywordCount
            : config.crawler_type === 'creator'
              ? t(unitLabelKey(config.platform, 'count', 'field.creatorCount'), { count: units })
              : ''}
        </span>
      </div>

      {isDyCreator && (
        <div className="mt-3">
          <Field label={t('field.creatorScope')} hint={creatorScopeHint}>
            <div className="space-y-2">
              <div
                className="flex w-full flex-wrap gap-1 rounded-lg bg-app-surface-3 p-1"
                role="radiogroup"
                aria-label={t('field.creatorScope')}
              >
                {(['latest', 'all', 'since'] as const).map((scope) => {
                  const selected = creatorScope === scope
                  return (
                    <button
                      key={scope}
                      type="button"
                      aria-pressed={selected}
                      disabled={disabled}
                      onClick={() => updateConfig({ creator_scope: scope })}
                      className={cn(
                        'min-h-[32px] flex-1 basis-[135px] whitespace-nowrap rounded-md px-2.5 py-1 text-center text-[12px] transition-colors disabled:cursor-not-allowed',
                        selected
                          ? 'bg-app-surface font-medium text-ink shadow-card'
                          : 'text-ink-muted hover:text-ink',
                      )}
                    >
                      {t(`scope.${scope}`)}
                    </button>
                  )
                })}
              </div>

              {creatorScope === 'since' && (
                <Input
                  id={CRAWL_FIELD_IDS.creatorSinceDate}
                  type="date"
                  value={config.creator_since_date}
                  disabled={disabled}
                  onChange={(event) =>
                    updateConfig({ creator_since_date: event.target.value })
                  }
                  className="h-8 w-full text-[12px]"
                />
              )}
            </div>
          </Field>
        </div>
      )}

      <div className="crawl-quantity-grid mt-3">
        {config.crawler_type !== 'detail' && (!isDyCreator || creatorScope === 'latest') && (
          <Field
            label={
              config.crawler_type === 'creator'
                ? t(unitLabelKey(config.platform, 'limit', 'field.maxNotesCreator'))
                : t('field.maxNotesSearch')
            }
            hint={
              config.crawler_type === 'creator'
                ? t(unitLabelKey(config.platform, 'limitHint', 'field.maxNotesCreatorHint'))
                : t('field.maxNotesSearchHint')
            }
            htmlFor={CRAWL_FIELD_IDS.maxNotes}
          >
            <div className="flex flex-wrap items-center gap-2">
              <Input
                id={CRAWL_FIELD_IDS.maxNotes}
                type="number"
                min={1}
                value={config.max_notes_count ?? ''}
                disabled={disabled}
                onChange={(event) =>
                  updateConfig({ max_notes_count: parseLimit(event.target.value) })
                }
                className="w-24 shrink-0"
              />
              <span className="whitespace-nowrap text-[11.5px] text-ink-muted">
                {config.crawler_type === 'creator'
                  ? t(unitLabelKey(config.platform, 'per', 'quantity.perCreator'))
                  : t('quantity.perKeyword')}
              </span>
            </div>
          </Field>
        )}

        {config.crawler_type === 'detail' && (
          <Field label={t('field.specifiedCount')} hint={t('field.specifiedCountHint')}>
            <div className="flex h-9 items-center rounded-lg border border-line bg-app-surface-2 px-3">
              <span className="num font-mono text-[12.5px] font-medium text-ink">
                {t('quantity.specifiedCountValue', { count: units })}
              </span>
            </div>
          </Field>
        )}

        {hasComments && (
          <Field
            label={t('field.maxCommentsPerContent')}
            hint={t('field.maxCommentsPerContentHint')}
            htmlFor={CRAWL_FIELD_IDS.maxComments}
          >
            <div className="flex flex-wrap items-center gap-2">
              <Input
                id={CRAWL_FIELD_IDS.maxComments}
                type="number"
                min={1}
                value={config.max_comments_count ?? ''}
                disabled={disabled || !config.enable_comments}
                onChange={(event) =>
                  updateConfig({ max_comments_count: parseLimit(event.target.value) })
                }
                className="w-24 shrink-0"
              />
              <span className="whitespace-nowrap text-[11.5px] text-ink-muted">
                {t('quantity.perContent')}
              </span>
            </div>
          </Field>
        )}
      </div>

      <div
        className={cn(
          'mt-2 border-t border-line pt-1.5',
          hasComments ? 'crawl-toggles-grid' : 'grid grid-cols-1',
        )}
      >
        {hasComments && (
          <>
            <ToggleRow
              label={t('field.comments')}
              hint={t('field.commentsHint')}
              checked={config.enable_comments}
              disabled={disabled}
              onChange={(checked) =>
                updateConfig({
                  enable_comments: checked,
                  enable_sub_comments: checked ? config.enable_sub_comments : false,
                })
              }
            />
            <ToggleRow
              label={t('field.subComments')}
              hint={t('field.subCommentsHint')}
              checked={config.enable_sub_comments}
              disabled={disabled || !config.enable_comments}
              onChange={(checked) => updateConfig({ enable_sub_comments: checked })}
            />
          </>
        )}
        <ToggleRow
          label={t('field.media')}
          checked={config.enable_media}
          disabled={disabled}
          onChange={(checked) => updateConfig({ enable_media: checked })}
        />
      </div>

      {config.platform === 'yt' && config.enable_media && (
        <div className="mt-3">
          <Field label={t('field.subtitleLangs')} hint={t('field.subtitleLangsHint')}>
            <Select
              value={config.subtitle_langs || 'none'}
              onValueChange={(value) =>
                updateConfig({ subtitle_langs: value === 'none' ? '' : value })
              }
              disabled={disabled}
            >
              <SelectTrigger className="h-9 w-full text-[12.5px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none">{t('field.subtitleLangsNone')}</SelectItem>
                <SelectItem value="zh">{t('field.subtitleLangsZh')}</SelectItem>
                <SelectItem value="zh,en">{t('field.subtitleLangsZhEn')}</SelectItem>
                <SelectItem value="en">{t('field.subtitleLangsEn')}</SelectItem>
              </SelectContent>
            </Select>
          </Field>
        </div>
      )}
    </div>
  )
}

interface ToggleRowProps {
  label: string
  hint?: string
  checked: boolean
  disabled?: boolean
  onChange: (checked: boolean) => void
}

function ToggleRow({ label, hint, checked, disabled, onChange }: ToggleRowProps) {
  return (
    <div className="flex items-start justify-between gap-3 py-2.5">
      <div className="min-w-0">
        <div className="text-[12.5px] text-ink">{label}</div>
        {hint && (
          <p className="mt-0.5 text-[10.5px] leading-[1.55] text-ink-muted">{hint}</p>
        )}
      </div>
      <Switch
        checked={checked}
        onCheckedChange={onChange}
        disabled={disabled}
        aria-label={label}
        className="mt-0.5 flex-shrink-0"
      />
    </div>
  )
}
