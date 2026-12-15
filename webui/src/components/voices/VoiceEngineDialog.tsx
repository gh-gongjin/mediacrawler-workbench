import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Cpu, Download, HardDrive, Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { TtsRuntimeVariant } from '@/types/tts'

interface VoiceEngineDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function VoiceEngineDialog({ open, onOpenChange }: VoiceEngineDialogProps) {
  const queryClient = useQueryClient()
  const [actionError, setActionError] = useState('')

  const statusQuery = useQuery({
    queryKey: ['tts', 'status'],
    queryFn: async () => (await ttsApi.status()).data,
    enabled: open,
    staleTime: 0,
    refetchInterval: (query) => {
      const data = query.state.data
      const busy =
        data?.runtime.download.status === 'downloading' ||
        data?.models.download.status === 'downloading'
      return busy ? 1000 : false
    },
  })

  const status = statusQuery.data
  const runtime = status?.runtime
  const models = status?.models
  const gpu = status?.gpu
  const runtimeDownloading = runtime?.download.status === 'downloading'
  const modelsDownloading = models?.download.status === 'downloading'

  const installMutation = useMutation({
    mutationFn: async (variant: TtsRuntimeVariant) => (await ttsApi.installRuntime(variant)).data,
    onSuccess: () => {
      setActionError('')
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
    },
    onError: (err) => setActionError(getApiErrorMessage(err)),
  })

  const downloadModelsMutation = useMutation({
    mutationFn: async () => (await ttsApi.downloadModels()).data,
    onSuccess: () => {
      setActionError('')
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
    },
    onError: (err) => setActionError(getApiErrorMessage(err)),
  })

  const runtimeBusy = runtimeDownloading || installMutation.isPending
  const modelsBusy = modelsDownloading || downloadModelsMutation.isPending

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[540px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Cpu className="h-4 w-4 text-ink-secondary" />
            语音引擎与模型管理（CosyVoice3）
          </DialogTitle>
          <DialogDescription>
            本地音色克隆与文本配音依赖独立 Python 3.11 运行时与模型权重，安装完成后即可在音色库直接试听与配音。
          </DialogDescription>
        </DialogHeader>

        {statusQuery.isPending ? (
          <div className="flex items-center justify-center gap-2 py-8 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在检测本机环境…
          </div>
        ) : statusQuery.isError ? (
          <p className="rounded-lg bg-bad-soft px-3 py-2.5 text-[12px] text-bad">
            {getApiErrorMessage(statusQuery.error)}
          </p>
        ) : (
          <div className="flex flex-col gap-3">
            {gpu && (
              <div className="flex items-center justify-between rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-[11.5px]">
                <span className="text-ink-muted">显卡环境</span>
                <span className="font-medium text-ink">
                  {gpu.cuda
                    ? `${gpu.name}（CUDA 可用 · 显存 ${Math.round(gpu.total_mb / 1024)}GB）`
                    : '未检测到 NVIDIA CUDA，建议使用 CPU 版'}
                </span>
              </div>
            )}

            <div className="rounded-xl border border-line bg-app-surface-2 p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span
                      className={cn(
                        'h-2 w-2 flex-none rounded-full',
                        runtime?.ready ? 'bg-good' : runtimeBusy ? 'animate-pulse bg-info' : 'bg-warn',
                      )}
                    />
                    <b className="text-[12.5px] text-ink">1. 独立语音引擎运行时</b>
                    {runtime?.ready && (
                      <span className="rounded bg-good-soft px-1.5 py-[1px] text-[10px] font-medium text-good">
                        已就绪 · {runtime.device || runtime.variant?.toUpperCase() || 'OK'}
                      </span>
                    )}
                  </div>
                  <p className="mt-1 truncate font-mono text-[10.5px] text-ink-faint" title={status?.runtimes_dir}>
                    目录：{status?.runtimes_dir}
                  </p>
                </div>
                {runtime?.ready && <CheckCircle2 className="h-4 w-4 flex-none text-good" />}
              </div>

              {runtimeDownloading && runtime ? (
                <div className="mt-2.5 space-y-1.5">
                  <div className="flex items-center justify-between text-[11px] text-ink-secondary">
                    <span className="truncate">{runtime.download.message || '正在安装运行时…'}</span>
                    <span className="font-mono">{runtime.download.progress}%</span>
                  </div>
                  <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                    <div
                      className="h-full rounded-full bg-info transition-[width] duration-300"
                      style={{ width: `${runtime.download.progress}%` }}
                    />
                  </div>
                </div>
              ) : !runtime?.ready ? (
                <div className="mt-2.5 flex flex-wrap items-center gap-2">
                  {gpu?.cuda && (
                    <Button
                      size="sm"
                      className="h-7 gap-1 px-2.5 text-[11.5px]"
                      disabled={runtimeBusy}
                      onClick={() => installMutation.mutate('cuda')}
                    >
                      {installMutation.isPending ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Download className="h-3 w-3" />
                      )}
                      安装 CUDA 版（推荐 · 约 3.5GB）
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant={gpu?.cuda ? 'outline' : 'default'}
                    className="h-7 gap-1 px-2.5 text-[11.5px]"
                    disabled={runtimeBusy}
                    onClick={() => installMutation.mutate('cpu')}
                  >
                    {installMutation.isPending ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Download className="h-3 w-3" />
                    )}
                    安装 CPU 版（约 1GB）
                  </Button>
                </div>
              ) : null}

              {runtime?.download.status === 'failed' && runtime.download.error && (
                <p className="mt-2 rounded bg-bad-soft px-2.5 py-1.5 text-[11px] text-bad">
                  {runtime.download.error}
                </p>
              )}
            </div>

            <div className="rounded-xl border border-line bg-app-surface-2 p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span
                      className={cn(
                        'h-2 w-2 flex-none rounded-full',
                        models?.ready ? 'bg-good' : modelsBusy ? 'animate-pulse bg-info' : 'bg-warn',
                      )}
                    />
                    <b className="text-[12.5px] text-ink">2. CosyVoice3 模型权重</b>
                    {models?.ready ? (
                      <span className="rounded bg-good-soft px-1.5 py-[1px] text-[10px] font-medium text-good">
                        已就绪 · {formatBytes(models.bytes)}
                      </span>
                    ) : (
                      <span className="rounded bg-warn-soft px-1.5 py-[1px] text-[10px] font-medium text-warn">
                        缺 {models?.missing.length ?? 0} 个文件
                      </span>
                    )}
                  </div>
                  <p className="mt-1 truncate font-mono text-[10.5px] text-ink-faint" title={status?.models_dir}>
                    目录：{status?.models_dir}
                  </p>
                </div>
                {models?.ready ? (
                  <CheckCircle2 className="h-4 w-4 flex-none text-good" />
                ) : (
                  <HardDrive className="h-4 w-4 flex-none text-ink-faint" />
                )}
              </div>

              {modelsDownloading && models ? (
                <div className="mt-2.5 space-y-1.5">
                  <div className="flex items-center justify-between text-[11px] text-ink-secondary">
                    <span className="truncate">{models.download.message || '正在下载模型权重…'}</span>
                    <span className="font-mono">{models.download.progress}%</span>
                  </div>
                  <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                    <div
                      className="h-full rounded-full bg-info transition-[width] duration-300"
                      style={{ width: `${models.download.progress}%` }}
                    />
                  </div>
                </div>
              ) : !models?.ready ? (
                <div className="mt-2.5 flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    className="h-7 gap-1 px-2.5 text-[11.5px]"
                    disabled={!runtime?.ready || modelsBusy}
                    onClick={() => downloadModelsMutation.mutate()}
                  >
                    {downloadModelsMutation.isPending ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Download className="h-3 w-3" />
                    )}
                    下载模型权重（约 5.1GB）
                  </Button>
                  {!runtime?.ready && (
                    <span className="text-[11px] text-ink-muted">请先安装第 1 步的语音引擎运行时</span>
                  )}
                </div>
              ) : null}

              {models?.download.status === 'failed' && models.download.error && (
                <p className="mt-2 rounded bg-bad-soft px-2.5 py-1.5 text-[11px] text-bad">
                  {models.download.error}
                </p>
              )}
            </div>

            {actionError && (
              <p className="rounded-lg bg-bad-soft px-3 py-2 text-[11.5px] text-bad">{actionError}</p>
            )}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
