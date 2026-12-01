import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useTranslation } from 'react-i18next'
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
import { dataApi } from '@/lib/api'
import { formatNumber } from '@/lib/format'
import type { DataRun } from '@/types/crawler'
import { DeleteSummaryRows } from './DeleteSummaryRows'

interface DeleteBatchDialogProps {
  run: DataRun | null
  label: string
  onClose: () => void
  onDeleted: () => void
}

function errorDetail(error: unknown, fallback: string): string {
  if (isAxiosError(error) && typeof error.response?.data?.detail === 'string') {
    return error.response.data.detail
  }
  return fallback
}

export function DeleteBatchDialog({ run, label, onClose, onDeleted }: DeleteBatchDialogProps) {
  const { t, i18n } = useTranslation('data')
  const locale = i18n.language
  const [isDeleting, setIsDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const previewQuery = useQuery({
    queryKey: ['batchDeletePreview', run?.id],
    queryFn: () => dataApi.getBatchDeletePreview(run!.id).then((res) => res.data),
    enabled: run !== null,
    retry: false,
    staleTime: 0,
  })

  const preview = previewQuery.data
  const commentHint = useMemo(() => {
    if (!preview) return undefined
    const parts: string[] = []
    const fromOtherBatches = preview.comments - preview.assigned_comments
    if (fromOtherBatches > 0) {
      parts.push(
        t('batchDelete.otherBatchComments', {
          value: formatNumber(fromOtherBatches, locale),
        }),
      )
    }
    const duplicates = preview.comment_copies - preview.comments
    if (duplicates > 0) {
      parts.push(t('delete.commentCopies', { value: formatNumber(duplicates, locale) }))
    }
    return parts.join(' · ') || undefined
  }, [preview, t, locale])

  const close = () => {
    if (!isDeleting) onClose()
  }

  const handleDelete = async () => {
    if (!run) return
    setIsDeleting(true)
    setError(null)
    try {
      await dataApi.deleteBatch(run.id)
      onDeleted()
      onClose()
    } catch (err) {
      setError(errorDetail(err, t('batchDelete.error')))
    } finally {
      setIsDeleting(false)
    }
  }

  return (
    <Dialog open={run !== null} onOpenChange={(open) => !open && close()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t('batchDelete.title')}</DialogTitle>
          <DialogDescription>
            {t('batchDelete.description', { label: label || t('runs.untitled') })}
          </DialogDescription>
        </DialogHeader>

        <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-1 text-[12.5px]">
          {previewQuery.isLoading ? (
            <div className="flex items-center justify-center gap-2 py-6 text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t('delete.loading')}
            </div>
          ) : previewQuery.isError ? (
            <div className="flex flex-col items-center gap-2 py-5 text-center">
              <p className="text-[12px] text-bad">{t('delete.previewError')}</p>
              <Button variant="outline" size="sm" onClick={() => void previewQuery.refetch()}>
                {t('delete.retry')}
              </Button>
            </div>
          ) : preview ? (
            <DeleteSummaryRows preview={preview} commentHint={commentHint} />
          ) : null}
        </div>

        <p className="text-[11.5px] leading-5 text-ink-faint">{t('delete.afterward')}</p>
        {error && <p className="text-[12px] text-bad">{error}</p>}

        <DialogFooter>
          <Button variant="outline" onClick={close} disabled={isDeleting}>
            {t('delete.cancel')}
          </Button>
          <Button
            variant="destructive"
            onClick={() => void handleDelete()}
            disabled={
              isDeleting || previewQuery.isLoading || previewQuery.isError || !preview
            }
          >
            {isDeleting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {isDeleting ? t('delete.deleting') : t('batchDelete.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
