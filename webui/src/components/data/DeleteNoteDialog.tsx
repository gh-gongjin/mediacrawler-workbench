import { useState } from 'react'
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
import type { NoteRecord } from '@/types/crawler'
import { DeleteSummaryRows } from './DeleteSummaryRows'

interface DeleteNoteDialogProps {
  note: NoteRecord | null
  onClose: () => void
  onDeleted: () => void
  title?: string
}

function errorDetail(error: unknown, fallback: string): string {
  if (isAxiosError(error) && typeof error.response?.data?.detail === 'string') {
    return error.response.data.detail
  }
  return fallback
}

export function DeleteNoteDialog({ note, onClose, onDeleted, title }: DeleteNoteDialogProps) {
  const { t } = useTranslation('data')
  const [isDeleting, setIsDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const previewQuery = useQuery({
    queryKey: ['deletePreview', note?.platform, note?.id],
    queryFn: () => dataApi.getDeletePreview(note!.platform, note!.id).then((res) => res.data),
    enabled: note !== null,
    retry: false,
    staleTime: 0,
  })

  const preview = previewQuery.data
  const close = () => {
    if (!isDeleting) onClose()
  }

  const handleDelete = async () => {
    if (!note) return
    setIsDeleting(true)
    setError(null)
    try {
      await dataApi.deleteRecord(note.platform, note.id)
      onDeleted()
      onClose()
    } catch (err) {
      setError(errorDetail(err, t('delete.error')))
    } finally {
      setIsDeleting(false)
    }
  }

  return (
    <Dialog open={note !== null} onOpenChange={(open) => !open && close()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{title ?? t('delete.title')}</DialogTitle>
          <DialogDescription>
            {t('delete.description', {
              title: note?.title || t('delete.noTitle'),
            })}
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
            <DeleteSummaryRows preview={preview} />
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
            {isDeleting ? t('delete.deleting') : t('delete.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
