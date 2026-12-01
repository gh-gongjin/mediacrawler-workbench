import { useTranslation } from 'react-i18next'
import { platformColor } from '@/lib/platforms'
import { cn } from '@/lib/utils'

interface PlatformTabsProps {
  values: string[]
  selected: string
  disabled?: boolean
  configuredPlatforms?: Set<string>
  expiredPlatforms?: Set<string>
  onSelect: (value: string) => void
}

export function PlatformTabs({
  values,
  selected,
  disabled = false,
  configuredPlatforms,
  expiredPlatforms,
  onSelect,
}: PlatformTabsProps) {
  const { t, i18n } = useTranslation('config')
  const { t: tc } = useTranslation()
  const isEn = i18n.language.startsWith('en')
  const isKo = i18n.language.startsWith('ko')
  const tr = (zh: string, en: string, ko?: string) => (isKo ? ko ?? en : isEn ? en : zh)

  return (
    <nav
      aria-label={t('page.selectPlatform')}
      className="flex w-fit max-w-full flex-wrap rounded-lg border border-line bg-app-surface-2 p-0.5"
    >
      {values.map((value) => {
        const isSelected = selected === value
        const isConfigured = configuredPlatforms?.has(value) ?? false
        const isExpired = expiredPlatforms?.has(value) ?? false
        return (
          <button
            key={value}
            type="button"
            aria-pressed={isSelected}
            disabled={disabled}
            onClick={() => onSelect(value)}
            className={cn(
              'flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[6px] px-3 py-1.5 text-[12.5px] transition-colors disabled:cursor-not-allowed',
              isSelected
                ? 'bg-app-surface-3 font-medium text-ink'
                : 'text-ink-muted hover:text-ink',
              disabled && !isSelected && 'opacity-50',
            )}
          >
            <span
              className="h-1.5 w-1.5 shrink-0 rounded-full"
              style={{ backgroundColor: platformColor(value) }}
            />
            <span>{tc(`platform.${value}`, { defaultValue: value })}</span>
            {isConfigured && (
              <span
                className="inline-flex items-center gap-1 rounded-full bg-good-soft px-1.5 py-0.5 text-[10px] font-semibold text-good"
                title={tr(
                  '已保存登录凭证（免扫码直接采集）',
                  'Login credentials saved (ready to crawl without QR scan)',
                  '로그인 자격 증명 저장됨 (QR 스캔 없이 바로 수집 가능)',
                )}
              >
                <span className="h-1.5 w-1.5 rounded-full bg-good" />
                {tr('已登录', 'Logged in', '로그인됨')}
              </span>
            )}
            {!isConfigured && isExpired && (
              <span
                className="inline-flex items-center gap-1 rounded-full bg-warn-soft px-1.5 py-0.5 text-[10px] font-semibold text-warn"
                title={tr(
                  '登录凭证已失效，请前往配置中心更新凭证',
                  'Login credentials expired, please update in Platform Auth',
                  '로그인 자격 증명이 만료되었습니다. 설정에서 업데이트하세요',
                )}
              >
                <span className="h-1.5 w-1.5 rounded-full bg-warn" />
                {tr('需更新凭证', 'Expired', '갱신 필요')}
              </span>
            )}
          </button>
        )
      })}
    </nav>
  )
}
