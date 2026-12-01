import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import type { ScanLoginSession, ScanLoginStatus } from '@/types/platformAuth'

interface ScanLoginDialogProps {
  open: boolean
  platformName: string
  /** qrcode：窗口里出二维码；browser：用户在窗口里自己输账号密码 */
  mode?: 'qrcode' | 'browser'
  session: ScanLoginSession | null
  confirming: boolean
  onConfirm: () => void
  onCancel: () => void
}

const STATUS_TONE: Record<ScanLoginStatus, string> = {
  starting: 'border-info/25 bg-info-soft text-info',
  waiting: 'border-info/25 bg-info-soft text-info',
  saved: 'border-good/25 bg-good-soft text-good',
  failed: 'border-bad/25 bg-bad-soft text-bad',
  cancelled: 'border-line bg-app-surface-2 text-ink-muted',
}

export function ScanLoginDialog({
  open,
  platformName,
  mode = 'qrcode',
  session,
  confirming,
  onConfirm,
  onCancel,
}: ScanLoginDialogProps) {
  const { t } = useTranslation('platformConfig')
  const status = session?.status ?? 'starting'
  const canConfirm = status === 'waiting' || status === 'starting'
  const browserLogin = mode === 'browser'

  return (
    <Dialog open={open} onOpenChange={(next) => (next ? undefined : onCancel())}>
      <DialogContent className="w-[420px] max-w-[calc(100vw-32px)]">
        <DialogHeader>
          <DialogTitle className="text-[15px]">
            {t(browserLogin ? 'scan.browserTitle' : 'scan.title', { platform: platformName })}
          </DialogTitle>
          <DialogDescription className="text-[12px] leading-[1.7] text-ink-muted">
            {t(browserLogin ? 'scan.browserDescription' : 'scan.description', {
              platform: platformName,
            })}
          </DialogDescription>
        </DialogHeader>

        {!browserLogin && (
          <div className="flex justify-center py-1">
            <div className="flex h-[188px] w-[188px] items-center justify-center rounded-lg border border-line bg-white p-2">
              {session?.qr_image ? (
                <img
                  src={session.qr_image}
                  alt={t('scan.qrAlt')}
                  className="h-full w-full object-contain"
                />
              ) : (
                <span className="text-[11.5px] leading-[1.7] text-ink-faint">
                  {t('scan.qrPlaceholder')}
                </span>
              )}
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
          <span
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full border px-2 py-[2px] text-[11.5px]',
              STATUS_TONE[status],
            )}
          >
            <i
              className={cn(
                'h-1.5 w-1.5 rounded-full bg-current',
                (status === 'starting' || status === 'waiting') && 'animate-pulse-soft',
              )}
            />
            {t(`scan.status.${status}`)}
          </span>
          <span className="text-[11.5px] text-ink-muted">
            {session?.message || t('scan.keepWindow')}
          </span>
        </div>

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={onCancel}>
            {t('action.cancel')}
          </Button>
          <Button size="sm" variant="outline" disabled={!canConfirm || confirming} onClick={onConfirm}>
            {confirming
              ? t('scan.confirming')
              : browserLogin
                ? t('scan.browserConfirm')
                : t('scan.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
