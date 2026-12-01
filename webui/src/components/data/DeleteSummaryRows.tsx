import { useTranslation } from 'react-i18next'
import { formatBytes, formatNumber } from '@/lib/format'

export interface DeleteCountsData {
  notes: number
  note_copies: number
  comments: number
  comment_copies: number
  media_files: number
  media_bytes: number
  record_files: number
}

interface DeleteSummaryRowsProps {
  preview: DeleteCountsData
  commentHint?: string
}

function CountRow({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="flex items-start justify-between gap-4 py-2.5">
      <span className="text-ink-muted">{label}</span>
      <span className="text-right">
        <span className="num text-ink">{value}</span>
        {hint && <span className="mt-0.5 block text-[11px] text-ink-faint">{hint}</span>}
      </span>
    </div>
  )
}

export function DeleteSummaryRows({ preview, commentHint }: DeleteSummaryRowsProps) {
  const { t, i18n } = useTranslation('data')
  const locale = i18n.language
  return (
    <div className="divide-y divide-line">
      <CountRow
        label={t('delete.notes')}
        value={t('delete.noteCount', { value: formatNumber(preview.notes, locale) })}
        hint={
          preview.note_copies > preview.notes
            ? t('delete.copies', {
                value: formatNumber(preview.note_copies - preview.notes, locale),
              })
            : undefined
        }
      />
      <CountRow
        label={t('delete.comments')}
        value={t('delete.commentCount', { value: formatNumber(preview.comments, locale) })}
        hint={
          commentHint ??
          (preview.comment_copies > preview.comments
            ? t('delete.commentCopies', {
                value: formatNumber(preview.comment_copies - preview.comments, locale),
              })
            : undefined)
        }
      />
      <CountRow
        label={t('delete.media')}
        value={
          preview.media_files > 0
            ? `${formatNumber(preview.media_files, locale)} · ${formatBytes(preview.media_bytes)}`
            : t('delete.noMedia')
        }
      />
      <CountRow
        label={t('delete.files')}
        value={t('delete.fileCount', { value: formatNumber(preview.record_files, locale) })}
      />
    </div>
  )
}
