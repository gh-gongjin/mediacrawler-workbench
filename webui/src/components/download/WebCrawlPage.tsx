import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { useDownloadParseStore } from '@/store/downloadStore'
import { ContentExtractPage } from './ContentExtractPage'
import { LinkDownloadPage } from './LinkDownloadPage'

const WEB_TABS = [
  { id: 'media' as const, labelKey: 'webTab.media' },
  { id: 'content' as const, labelKey: 'webTab.content' },
]

/** 网页采集入口：媒体下载沿用原有链路，内容提取走正文抓取，tab 状态记忆切换。 */
export function WebCrawlPage({ onGoLibrary }: { onGoLibrary: () => void }) {
  const { t } = useTranslation('download')
  const webTab = useDownloadParseStore((state) => state.webTab)
  const setWebTab = useDownloadParseStore((state) => state.setWebTab)

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="mb-4 flex flex-none flex-wrap items-center justify-between gap-3 px-5 pt-6 lg:px-7 lg:pt-7">
        <h1 className="text-[17px] font-semibold tracking-tight text-ink">
          {t('nav.webCrawl', { ns: 'common' })}
        </h1>
        <div
          className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5"
          role="tablist"
          aria-label={t('webTab.label')}
        >
          {WEB_TABS.map((tab) => {
            const active = webTab === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setWebTab(tab.id)}
                className={cn(
                  'rounded-[6px] px-3 py-1.5 text-[12.5px] transition-colors',
                  active
                    ? 'bg-app-surface-3 font-medium text-ink'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {t(tab.labelKey)}
              </button>
            )
          })}
        </div>
      </header>

      {webTab === 'media' ? (
        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 lg:px-7 lg:pb-7">
          <LinkDownloadPage
            mode="parse"
            entry="web"
            embedded
            onGoParse={() => setWebTab('media')}
          />
        </div>
      ) : (
        <div className="min-h-0 flex-1 px-5 pb-6 lg:px-7 lg:pb-7">
          <ContentExtractPage onGoLibrary={onGoLibrary} />
        </div>
      )}
    </div>
  )
}
