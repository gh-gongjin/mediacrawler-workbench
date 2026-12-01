import { useTranslation } from 'react-i18next'
import { useQuery } from '@tanstack/react-query'
import { AlertCircle, Download, Loader2 } from 'lucide-react'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { dataApi } from '@/lib/api'
import { tableHeadClass } from '@/lib/styles'
import type { DataFile } from '@/types/crawler'

function cellText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

interface FilePreviewDialogProps {
  file: DataFile | null
  onClose: () => void
}

export function FilePreviewDialog({ file, onClose }: FilePreviewDialogProps) {
  const { t } = useTranslation('data')
  const { t: tc } = useTranslation('common')

  const { data, isLoading, isError } = useQuery({
    queryKey: ['filePreview', file?.path],
    queryFn: async () => {
      if (!file) throw new Error('No file')
      const response = await dataApi.getFileContent(file.path, 200)
      return response.data
    },
    enabled: file !== null,
    retry: false,
    staleTime: 10_000,
  })

  const rows = data?.data ?? []
  const columns = data?.columns?.length ? data.columns : Object.keys(rows[0] ?? {})
  const downloadUrl = file ? dataApi.getDownloadUrl(file.path) : '#'

  return (
    <Dialog open={file !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[88vh] w-full max-w-6xl flex-col gap-0 overflow-hidden p-0">
        {file && (
          <>
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-4 pr-12">
              <DialogHeader className="min-w-0">
                <DialogTitle className="flex items-center gap-2 text-[15px] leading-6">
                  <span className="truncate">{file.name}</span>
                  <Badge variant="secondary">{file.type.toUpperCase()}</Badge>
                </DialogTitle>
                <DialogDescription className="break-all font-mono text-[11px]">
                  data/{file.path}
                </DialogDescription>
              </DialogHeader>
              {data && (
                <span className="mt-0.5 text-[11.5px] text-ink-muted">
                  {t('file.previewHint', { shown: rows.length, total: data.total })}
                </span>
              )}
            </div>

            <div className="min-h-0 flex-1 overflow-auto">
              {isLoading ? (
                <div className="flex h-56 items-center justify-center gap-2 text-[12.5px] text-ink-muted">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {t('loading')}
                </div>
              ) : isError ? (
                <div className="flex h-56 flex-col items-center justify-center gap-2 px-6 text-center">
                  <AlertCircle className="h-5 w-5 text-ink-faint" />
                  <p className="text-[12.5px] text-ink-muted">{t('file.error')}</p>
                  <Button asChild variant="outline" size="sm" className="mt-1">
                    <a href={downloadUrl} download={file.name}>
                      <Download />
                      {t('file.download')}
                    </a>
                  </Button>
                </div>
              ) : rows.length === 0 || columns.length === 0 ? (
                <div className="flex h-56 items-center justify-center text-[12.5px] text-ink-muted">
                  {t('file.empty')}
                </div>
              ) : (
                <table className="w-full min-w-[720px] border-collapse text-left">
                  <thead className="sticky top-0 z-10 bg-app-surface-2">
                    <tr className="border-b border-line">
                      <th className={tableHeadClass + ' w-12 px-4 py-2.5 text-right'}>#</th>
                      {columns.map((column) => (
                        <th key={column} className={tableHeadClass + ' whitespace-nowrap px-3 py-2.5'}>
                          {column}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, rowIndex) => (
                      <tr
                        key={rowIndex}
                        className="border-b border-line last:border-0 hover:bg-app-surface-2"
                      >
                        <td className="num px-4 py-2 text-right font-mono text-[10.5px] text-ink-faint">
                          {rowIndex + 1}
                        </td>
                        {columns.map((column) => {
                          const text = cellText(row[column])
                          return (
                            <td key={column} className="px-3 py-2 text-[11.5px] text-ink-secondary">
                              <span className="block max-w-[240px] truncate" title={text}>
                                {text || '—'}
                              </span>
                            </td>
                          )
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <DialogFooter className="flex-row items-center justify-between gap-2 border-t border-line bg-app-surface px-5 py-3">
              <span className="text-[11px] text-ink-muted">
                {file.record_count !== null ? t('file.records', { count: file.record_count }) : ''}
              </span>
              <div className="flex items-center gap-2">
                <Button variant="outline" onClick={onClose}>
                  {tc('action.close')}
                </Button>
                <Button asChild>
                  <a href={downloadUrl} download={file.name}>
                    <Download />
                    {t('file.download')}
                  </a>
                </Button>
              </div>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
