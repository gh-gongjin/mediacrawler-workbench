import { useTranslation } from 'react-i18next'
import { PageTabs } from '@/components/ui/page-tabs'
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
      <header className="mb-4 flex flex-none flex-col gap-3 px-5 pt-6 lg:px-7 lg:pt-7">
        <h1 className="text-[17px] font-semibold tracking-tight text-ink">
          {t('nav.webCrawl', { ns: 'common' })}
        </h1>
        <PageTabs
          ariaLabel={t('webTab.label')}
          value={webTab}
          onChange={setWebTab}
          items={WEB_TABS.map((tab) => ({ id: tab.id, label: t(tab.labelKey) }))}
        />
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
