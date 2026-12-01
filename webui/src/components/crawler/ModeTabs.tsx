import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { modeLabelKey } from '@/lib/platforms'
import { useCrawlerStore } from '@/store/crawlerStore'

interface ModeTabsProps {
  values: string[]
  disabled: boolean
}

export function ModeTabs({ values, disabled }: ModeTabsProps) {
  const { t } = useTranslation('config')
  const crawlerType = useCrawlerStore((state) => state.config.crawler_type)
  const platform = useCrawlerStore((state) => state.config.platform)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)

  // 订阅源的采集档叫「订阅源」而不是「创作者」
  const labelKeyOf = (value: string) => modeLabelKey(platform, value)

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-5">
      <div
        className="inline-flex flex-wrap gap-1 rounded-lg bg-app-surface-3 p-1"
        role="group"
        aria-label={t('field.crawlType')}
      >
        {values.map((value) => {
          const selected = crawlerType === value
          return (
            <button
              key={value}
              type="button"
              aria-pressed={selected}
              disabled={disabled}
              onClick={() => updateConfig({ crawler_type: value })}
              className={cn(
                'min-h-[32px] whitespace-nowrap rounded-md px-3.5 py-1 text-[12.5px] transition-colors disabled:cursor-not-allowed',
                selected
                  ? 'bg-app-surface font-medium text-ink shadow-card'
                  : 'text-ink-muted hover:text-ink',
              )}
            >
              {t(labelKeyOf(value), { defaultValue: value })}
            </button>
          )
        })}
      </div>
      <span className="text-[11.5px] leading-relaxed text-ink-muted">
        {t(`${labelKeyOf(crawlerType)}Desc`, { defaultValue: '' })}
      </span>
    </div>
  )
}
