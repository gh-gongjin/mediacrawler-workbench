import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ShieldAlert, ShieldX } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { readLocal, removeLocal, writeLocal } from '@/lib/storage'

const LICENSE_KEY = 'license_accepted'

// 检查是否已经接受协议
export function isLicenseAccepted(): boolean {
  return readLocal(LICENSE_KEY) === 'true'
}

// 清除协议接受状态
export function clearLicenseAccepted(): void {
  removeLocal(LICENSE_KEY)
}

interface LicenseDisclaimerProps {
  onAccept: () => void
}

const LINES = ['line1', 'line2', 'line3', 'line4'] as const

export function LicenseDisclaimer({ onAccept }: LicenseDisclaimerProps) {
  const { t, i18n } = useTranslation('license')
  const [blocked, setBlocked] = useState(false)

  const handleConfirm = () => {
    writeLocal(LICENSE_KEY, 'true')
    onAccept()
  }

  const handleDecline = () => {
    try {
      window.close()
    } catch {
      // Browsers may refuse to close tabs that were not opened by script
    }
    setTimeout(() => setBlocked(true), 150)
  }

  if (blocked) {
    return (
      <div className="fixed inset-0 z-[100] flex flex-col items-center justify-center bg-app-bg px-6 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-full border border-line bg-app-surface-2 text-bad">
          <ShieldX className="h-5 w-5" />
        </div>
        <h1 className="mt-4 text-[18px] font-semibold tracking-tight text-ink">{t('blocked.title')}</h1>
        <p className="mt-1.5 max-w-sm text-[12.5px] leading-5 text-ink-muted">{t('blocked.description')}</p>
      </div>
    )
  }

  return (
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center overflow-y-auto bg-black/35 p-4 backdrop-blur-[3px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="license-title"
    >
      <div className="my-auto w-full max-w-lg rounded-xl border border-line bg-app-surface p-6 shadow-pop">
        <div className="mb-4 flex items-center justify-between rounded-lg border border-line bg-app-surface-2 px-3 py-1.5">
          <span className="text-[11.5px] font-semibold text-ink-muted">
            🌐 语言 / Language / 언어
          </span>
          <div className="flex items-center gap-1">
            {[
              { code: 'zh-CN', label: '简体中文' },
              { code: 'en-US', label: 'English' },
              { code: 'ko-KR', label: '한국어' },
            ].map((lang) => (
              <button
                key={lang.code}
                type="button"
                onClick={() => void i18n.changeLanguage(lang.code)}
                className={`rounded-md px-2 py-0.5 text-[11px] font-bold transition ${
                  i18n.language === lang.code
                    ? 'bg-sky-500 text-white'
                    : 'text-ink-secondary hover:text-ink'
                }`}
              >
                {lang.label}
              </button>
            ))}
          </div>
        </div>
        <div className="flex items-start gap-3">
          <div className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-lg border border-warn/20 bg-warn-soft text-warn">
            <ShieldAlert className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <h2 id="license-title" className="text-[16px] font-semibold tracking-tight text-ink">
              {t('title')}
            </h2>
            <p className="mt-1 text-[12px] text-ink-muted">{t('warning')}</p>
          </div>
        </div>

        <ul className="mt-5 space-y-2.5 rounded-lg border border-line bg-app-surface-2 p-4">
          {LINES.map((line, index) => (
            <li key={line} className="flex items-start gap-2.5 text-[12.5px] leading-5 text-ink-secondary">
              <span className="num mt-px flex h-4 w-4 flex-shrink-0 items-center justify-center rounded-full bg-app-surface-3 text-[10px] font-medium text-ink-muted">
                {index + 1}
              </span>
              <span>{t(`content.${line}`)}</span>
            </li>
          ))}
        </ul>

        <div className="mt-6 flex gap-2.5">
          <Button onClick={handleDecline} variant="outline" className="flex-1">
            {t('decline')}
          </Button>
          <Button onClick={handleConfirm} className="flex-1">
            {t('confirm')}
          </Button>
        </div>
      </div>
    </div>
  )
}
