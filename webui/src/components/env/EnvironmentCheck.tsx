import { useState, useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { RefreshCw, XCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { detectClientRuntimeMode, envApi, EnvCheckResult } from '@/lib/api'
import { readLocal, removeLocal, writeLocal } from '@/lib/storage'

const ENV_CHECK_KEY = 'env_checked'

interface EnvironmentCheckProps {
  onCheckComplete: (success: boolean) => void
}

// 检查是否已经通过环境检测（桌面端内嵌 Sidecar 模式默认免检开箱即用）
export function isEnvChecked(): boolean {
  if (detectClientRuntimeMode() !== 'web_standalone') {
    return true
  }
  return readLocal(ENV_CHECK_KEY) === 'true'
}

// 清除环境检测状态
export function clearEnvCheck(): void {
  removeLocal(ENV_CHECK_KEY)
}

export function EnvironmentCheck({ onCheckComplete }: EnvironmentCheckProps) {
  const { t } = useTranslation('env')
  const [status, setStatus] = useState<'checking' | 'success' | 'error'>('checking')
  const [result, setResult] = useState<EnvCheckResult | null>(null)
  const [showDetails, setShowDetails] = useState(false)

  const checkEnvironment = async () => {
    setStatus('checking')
    setResult(null)
    setShowDetails(false)
    try {
      const response = await envApi.check()
      setResult(response.data)
      if (response.data.success) {
        setStatus('success')
        writeLocal(ENV_CHECK_KEY, 'true')
        onCheckComplete(true)
      } else {
        setStatus('error')
      }
    } catch {
      setResult({
        success: false,
        message: t('defaultError'),
        error: t('defaultErrorHint'),
      })
      setStatus('error')
    }
  }

  useEffect(() => {
    checkEnvironment()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleSkip = () => {
    writeLocal(ENV_CHECK_KEY, 'true')
    onCheckComplete(false)
  }

  // 静默模式：检测中与检测通过都不渲染任何内容，不遮挡工作台；
  // 只有真的缺环境时才弹出提示，用户仍可跳过。
  if (status !== 'error') {
    return null
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/35 p-4 backdrop-blur-[3px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="env-check-title"
    >
      <div className="my-auto w-full max-w-md rounded-xl border border-line bg-app-surface p-6 shadow-pop">
        <div className="flex items-start gap-3">
          <div className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-lg border border-bad/20 bg-bad-soft text-bad">
            <XCircle className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <h2 id="env-check-title" className="text-[16px] font-semibold tracking-tight text-ink">
              {t('title')}
            </h2>
            <p className="mt-1 text-[12px] text-ink-muted">{t('description')}</p>
          </div>
        </div>

        <div className="mt-5 rounded-lg border border-line bg-app-surface-2 p-4">
          <p className="text-[12.5px] font-medium text-bad">{t('error')}</p>
          {result?.message && (
            <p className="mt-1 text-[11.5px] leading-5 text-ink-muted">{result.message}</p>
          )}
          {result?.error && (
            <div className="mt-2.5">
              <button
                type="button"
                onClick={() => setShowDetails((current) => !current)}
                className="text-[11.5px] text-ink-secondary underline-offset-2 transition-colors hover:text-ink hover:underline"
              >
                {showDetails ? t('hideDetails') : t('showDetails')}
              </button>
              {showDetails && (
                <pre className="mt-2 max-h-40 overflow-auto rounded-md border border-line bg-app-surface px-3 py-2 font-mono text-[10.5px] leading-5 text-ink-secondary">
                  {result.error}
                </pre>
              )}
            </div>
          )}
        </div>

        <div className="mt-4">
          <p className="text-[11.5px] font-medium text-ink-secondary">{t('requirements')}</p>
          <ol className="mt-1.5 list-decimal space-y-1 pl-5 text-[11.5px] leading-5 text-ink-muted">
            <li>{t('requirementsList.1')}</li>
            <li>{t('requirementsList.2')}</li>
            <li>{t('requirementsList.3')}</li>
          </ol>
        </div>

        <div className="mt-6 flex gap-2.5">
          <Button variant="outline" className="flex-1" onClick={handleSkip}>
            {t('skipCheck')}
          </Button>
          <Button className="flex-1" onClick={checkEnvironment}>
            <RefreshCw className="h-3.5 w-3.5" />
            {t('retryCheck')}
          </Button>
        </div>
      </div>
    </div>
  )
}
