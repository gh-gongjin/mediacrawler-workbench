import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { FolderPlus, HardDrive, Loader2, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { libraryApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'

export function DuplicatesDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const queryClient = useQueryClient()
  const scanQuery = useQuery({
    queryKey: ['libraryDuplicates'],
    queryFn: async () => (await libraryApi.duplicates()).data,
    enabled: open,
  })

  const cleanupMutation = useMutation({
    mutationFn: async (ids: string[]) => (await libraryApi.remove(ids)).data,
    onSuccess: (res) => {
      toast.success(`已清理 ${res.deleted ?? 0} 条重复素材`)
      void queryClient.invalidateQueries({ queryKey: ['libraryDuplicates'] })
      void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const data = scanQuery.data
  const allDuplicateIds = (data?.groups ?? []).flatMap((g) => g.items.slice(1).map((i) => i.id))

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[85vh] max-w-2xl flex-col overflow-hidden p-0">
        <DialogHeader className="flex-none border-b border-line px-5 py-3.5">
          <DialogTitle className="flex items-center gap-2 text-[14px]">
            <HardDrive className="h-4 w-4 text-ink-muted" />
            重复素材检测与空间分析
          </DialogTitle>
        </DialogHeader>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {scanQuery.isLoading ? (
            <div className="flex items-center justify-center gap-2 py-12 text-[12.5px] text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在扫描重复素材与磁盘占用…
            </div>
          ) : data ? (
            <>
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                {Object.entries(data.space_by_source).map(([src, info]) => (
                  <div
                    key={src}
                    className="rounded-lg border border-line bg-app-surface-2 px-3 py-2"
                  >
                    <p className="text-[11px] text-ink-muted">{src}</p>
                    <p className="num mt-0.5 text-[13px] font-semibold text-ink">
                      {formatBytes(info.bytes)}
                    </p>
                    <p className="num text-[10.5px] text-ink-faint">{info.count} 条</p>
                  </div>
                ))}
              </div>

              <div className="flex items-center justify-between rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5">
                <div className="text-[12px] text-ink">
                  发现 <span className="num font-semibold">{data.total_groups}</span> 组重复素材，预计可释放{' '}
                  <span className="num font-semibold text-good">
                    {formatBytes(data.reclaimable_bytes)}
                  </span>
                </div>
                {allDuplicateIds.length > 0 && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 text-[11.5px] text-bad hover:bg-bad-soft hover:text-bad"
                    disabled={cleanupMutation.isPending}
                    onClick={() => cleanupMutation.mutate(allDuplicateIds)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    一键清理全部副本 ({allDuplicateIds.length})
                  </Button>
                )}
              </div>

              {data.groups.length === 0 ? (
                <p className="py-8 text-center text-[12px] text-ink-muted">
                  太棒了，暂未发现重复入库的素材。
                </p>
              ) : (
                <div className="space-y-2.5">
                  {data.groups.map((group) => (
                    <div
                      key={group.key}
                      className="rounded-lg border border-line bg-app-surface p-3"
                    >
                      <div className="mb-2 flex items-center justify-between gap-2 text-[11.5px]">
                        <span className="font-medium text-ink">
                          {group.reason} · 可释放 {formatBytes(group.reclaimable_bytes)}
                        </span>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-2 text-[11px] text-bad hover:bg-bad-soft hover:text-bad"
                          disabled={cleanupMutation.isPending}
                          onClick={() =>
                            cleanupMutation.mutate(group.items.slice(1).map((i) => i.id))
                          }
                        >
                          保留第 1 条，删除其余 {group.items.length - 1} 条
                        </Button>
                      </div>
                      <ul className="space-y-1 text-[11.5px]">
                        {group.items.map((item, idx) => (
                          <li
                            key={item.id}
                            className="flex items-center justify-between gap-2 rounded bg-app-surface-2 px-2 py-1"
                          >
                            <span className="min-w-0 flex-1 truncate text-ink">
                              {idx === 0 ? '【保留】' : '【副本】'}
                              {item.title}
                            </span>
                            <span className="flex-none text-[10.5px] text-ink-muted">
                              {item.platform_label} · {item.local ? formatBytes(item.size) : '远程'}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              )}
            </>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  )
}

export function LocalImportDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const queryClient = useQueryClient()
  const [pathsText, setPathsText] = useState('')
  const [tagsText, setTagsText] = useState('')

  const importMutation = useMutation({
    mutationFn: async () => {
      const paths = pathsText
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean)
      const tags = tagsText
        .split(/[,，\s]+/)
        .map((t) => t.trim())
        .filter(Boolean)
      return (await libraryApi.localImport(paths, tags)).data
    },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
      toast.success(`已纳管 ${res.added} 个本地媒体文件（跳过 ${res.skipped} 个）`)
      if (res.errors.length > 0) {
        toast.info(res.errors[0])
      }
      if (res.added > 0) {
        setPathsText('')
        onOpenChange(false)
      }
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[14px]">
            <FolderPlus className="h-4 w-4 text-ink-muted" />
            纳管本地媒体文件 / 文件夹
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-3 text-[12px]">
          <p className="text-ink-muted">
            输入本机文件或文件夹绝对路径（每行一个，支持 mp4/mov/mp3/wav/jpg/png 等），仅建立索引不复制原文件。
          </p>
          <textarea
            value={pathsText}
            onChange={(e) => setPathsText(e.target.value)}
            rows={4}
            placeholder="例如：D:\素材\口播视频"
            className="w-full resize-y rounded-md border border-line bg-app-surface-2 px-3 py-2 text-[12px] text-ink outline-none placeholder:text-ink-faint"
          />
          <input
            value={tagsText}
            onChange={(e) => setTagsText(e.target.value)}
            placeholder="可选自动打标（逗号分隔，例如：实拍, 备用）"
            className="h-8 w-full rounded-md border border-line bg-app-surface-2 px-3 text-[12px] text-ink outline-none placeholder:text-ink-faint"
          />
          <div className="flex justify-end gap-2 pt-1">
            <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
              取消
            </Button>
            <Button
              size="sm"
              disabled={!pathsText.trim() || importMutation.isPending}
              onClick={() => importMutation.mutate()}
            >
              {importMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              开始纳管导入
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
