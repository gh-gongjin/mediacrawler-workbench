import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isAxiosError } from 'axios'
import { Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { downloadApi } from '@/lib/api'
import { formatBytes } from '@/lib/format'
import type { CollectedCreatorPost } from '@/types/crawler'

interface DeleteCollectedDownloadDialogProps {
  item: CollectedCreatorPost | null
  onClose: () => void
  onDeleted: () => void
}

/** 「已采集」里链接下载的成品没有整理记录，删除要落到下载任务上，连本地文件一起删。 */
export function DeleteCollectedDownloadDialog({
  item,
  onClose,
  onDeleted,
}: DeleteCollectedDownloadDialogProps) {
  const { t } = useTranslation('favorites')
  const [isDeleting, setIsDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const source = item?.source_file ?? ''
  const jobId = source.startsWith('download:') ? source.slice('download:'.length) : ''

  const close = () => {
    if (!isDeleting) {
      setError(null)
      onClose()
    }
  }

  const handleDelete = async () => {
    if (!jobId) {
      setError(t('collected.deleteDownloadedFailed'))
      return
    }
    setIsDeleting(true)
    setError(null)
    try {
      await downloadApi.remove(jobId, true)
      onDeleted()
      onClose()
    } catch (err) {
      const detail = isAxiosError(err) ? err.response?.data?.detail : ''
      setError(
        typeof detail === 'string' && detail
          ? detail
          : t('collected.deleteDownloadedFailed'),
      )
    } finally {
      setIsDeleting(false)
    }
  }

  return (
    <Dialog open={item !== null} onOpenChange={(open) => !open && close()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t('collected.deleteDownloadedTitle')}</DialogTitle>
          <DialogDescription>
            {t('collected.deleteDownloadedDesc', {
              title: item?.title || item?.id || '',
            })}
          </DialogDescription>
        </DialogHeader>

        {item && (
          <div className="space-y-1 rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5 text-[12px] text-ink-secondary">
            <div className="flex items-center justify-between gap-3">
              <span>{t('collected.deleteDownloadedFile')}</span>
              <span className="num text-ink">{formatBytes(item.video_bytes)}</span>
            </div>
            {item.local_path && (
              <p className="break-all text-[11px] leading-5 text-ink-faint">
                {item.local_path}
              </p>
            )}
          </div>
        )}

        <p className="text-[11.5px] leading-5 text-ink-faint">
          {t('collected.deleteDownloadedHint')}
        </p>
        {error && <p className="text-[12px] text-bad">{error}</p>}

        <DialogFooter>
          <Button variant="outline" onClick={close} disabled={isDeleting}>
            {t('collected.deleteCancel')}
          </Button>
          <Button variant="destructive" onClick={() => void handleDelete()} disabled={isDeleting}>
            {isDeleting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {isDeleting
              ? t('collected.deleteDownloadedDeleting')
              : t('collected.deleteDownloadedConfirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
