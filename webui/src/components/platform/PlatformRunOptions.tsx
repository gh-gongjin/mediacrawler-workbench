import { useTranslation } from 'react-i18next'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useConfigOptions } from '@/hooks/useCrawler'
import { isNoBrowserPlatform } from '@/lib/platforms'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { HeadlessMode } from '@/types/crawler'
import { cn } from '@/lib/utils'

const HEADLESS_MODES: HeadlessMode[] = ['auto', 'headless', 'headed']
const fallbackSaves = ['jsonl', 'json', 'csv', 'excel', 'sqlite', 'db', 'mongodb']

interface OptionButtonProps {
  label: string
  selected: boolean
  disabled?: boolean
  onClick: () => void
}

function OptionButton({ label, selected, disabled, onClick }: OptionButtonProps) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'h-9 whitespace-nowrap rounded-lg border px-2 text-[12px] transition-colors disabled:cursor-not-allowed disabled:opacity-50',
        selected
          ? 'border-ink bg-app-surface-3 font-medium text-ink'
          : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
      )}
    >
      {label}
    </button>
  )
}

interface PlatformRunOptionsProps {
  platform: string
  /** 该平台采集进行中时锁住选项 */
  disabled?: boolean
}

/**
 * 平台设置页的「采集默认参数」：浏览器窗口 / 起始页 / 保存格式。
 * 全部按平台各存一份（crawlerStore.platformInputs），采集时直接从配置中心读取生效。
 * 登录凭证由配置中心上方「扫码登录 / Cookie」统一托管并自动复用，不再让用户手动选择登录方式。
 */
export function PlatformRunOptions({ platform, disabled = false }: PlatformRunOptionsProps) {
  const { t } = useTranslation('config')
  const { t: tp } = useTranslation('platformConfig')
  const { data: options } = useConfigOptions()

  const saved = useCrawlerStore((state) => state.platformInputs[platform])
  const config = useCrawlerStore((state) => state.config)
  const setPlatformOptions = useCrawlerStore((state) => state.setPlatformOptions)

  const isCurrent = config.platform === platform
  const headless = saved?.headless ?? (isCurrent ? config.headless : 'headed')
  const startPage = saved?.start_page ?? (isCurrent ? config.start_page : 1)
  const saveOption = saved?.save_option ?? (isCurrent ? config.save_option : 'jsonl')

  const noBrowser = isNoBrowserPlatform(platform)
  const saveValues = options?.save_options?.length
    ? options.save_options.map((item) => item.value)
    : fallbackSaves
  const progressAvailable = (options?.limits?.progress_save_options ?? []).includes(saveOption)

  return (
    <div className="p-4">
      <h2 className="text-[13.5px] font-semibold text-ink">{t('section.options.title')}</h2>
      <p className="mt-1 text-[11.5px] leading-[1.65] text-ink-muted">{tp('options.hint')}</p>

      <div
        className={cn(
          'mt-3 grid items-start gap-4',
          noBrowser ? 'sm:grid-cols-2' : 'sm:grid-cols-2 xl:grid-cols-[1.35fr_.9fr_1.1fr]',
        )}
      >
        {!noBrowser && (
          <div>
            <div className="text-[11px] uppercase tracking-[0.05em] text-ink-faint">
              {t('field.headless')}
            </div>
            <div className="mt-1.5 grid grid-cols-3 gap-1.5">
              {HEADLESS_MODES.map((value) => (
                <OptionButton
                  key={value}
                  label={t(`headless.${value}`, { defaultValue: value })}
                  selected={headless === value}
                  disabled={disabled}
                  onClick={() => setPlatformOptions(platform, { headless: value })}
                />
              ))}
            </div>
            <p className="mt-1 text-[10.5px] leading-[1.6] text-ink-faint">
              {t('field.headlessHint')}
            </p>
          </div>
        )}

        <div>
          <label
            htmlFor="platform-start-page"
            className="text-[11px] uppercase tracking-[0.05em] text-ink-faint"
          >
            {t('field.startPage')}
          </label>
          <Input
            id="platform-start-page"
            type="number"
            min={1}
            value={startPage}
            disabled={disabled}
            onChange={(event) =>
              setPlatformOptions(platform, { start_page: Number(event.target.value) || 0 })
            }
            className="mt-1.5 w-full"
          />
        </div>

        <div>
          <label
            htmlFor="platform-save-format"
            className="text-[11px] uppercase tracking-[0.05em] text-ink-faint"
          >
            {t('field.saveFormat')}
          </label>
          <Select
            value={saveOption}
            onValueChange={(value) => setPlatformOptions(platform, { save_option: value })}
            disabled={disabled}
          >
            <SelectTrigger id="platform-save-format" className="mt-1.5 w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {saveValues.map((value) => (
                <SelectItem key={value} value={value}>
                  {t(`save.${value}`, { defaultValue: value })}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="mt-1 text-[10.5px] leading-[1.6] text-ink-faint">
            {progressAvailable ? undefined : t('field.noLiveProgress')}
          </p>
        </div>
      </div>
    </div>
  )
}
