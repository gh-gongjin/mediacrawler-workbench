import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Cpu, Download, Loader2, RefreshCw } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { imageMakerApi, subtitleApi, ttsApi, watermarkApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { TtsRuntimeVariant } from '@/types/tts'

interface ModelRowProps {
  title: string
  subtitle: string
  ready: boolean
  downloading?: boolean
  progress?: number
  sizeText?: string
  action?: React.ReactNode
}

function ModelRow({
  title,
  subtitle,
  ready,
  downloading,
  progress = 0,
  sizeText,
  action,
}: ModelRowProps) {
  return (
    <div className="flex flex-col gap-1.5 px-4 py-3 lg:px-5">
      <div className="flex flex-wrap items-center gap-3">
        <span
          className={cn(
            'h-2 w-2 flex-none rounded-full',
            ready ? 'bg-good' : downloading ? 'animate-pulse bg-info' : 'bg-warn',
          )}
        />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="text-[12.5px] font-medium text-ink">{title}</span>
            {sizeText && (
              <span className="font-mono text-[10.5px] text-ink-faint">{sizeText}</span>
            )}
          </div>
          <p className="mt-0.5 truncate text-[11px] text-ink-muted">{subtitle}</p>
        </div>
        <div className="flex flex-none items-center gap-2">
          {ready ? (
            <span className="inline-flex h-6 items-center gap-1 rounded-full border border-good/30 bg-good-soft px-2.5 text-[11px] text-good">
              <CheckCircle2 className="h-3 w-3" />
              已就绪
            </span>
          ) : (
            action
          )}
        </div>
      </div>
      {downloading && (
        <div className="flex items-center gap-2 pl-5">
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-app-surface-3">
            <div
              className="h-full rounded-full bg-info transition-[width] duration-300"
              style={{ width: `${Math.max(2, Math.min(100, progress))}%` }}
            />
          </div>
          <span className="w-10 text-right font-mono text-[10.5px] text-ink-muted">
            {Math.round(progress)}%
          </span>
        </div>
      )}
    </div>
  )
}

export function LocalModelsBoard() {
  const queryClient = useQueryClient()

  const ttsQuery = useQuery({
    queryKey: ['tts', 'status'],
    queryFn: async () => (await ttsApi.status()).data,
    staleTime: 10_000,
    refetchInterval: (q) =>
      q.state.data?.runtime.download.status === 'downloading' ||
      q.state.data?.models.download.status === 'downloading'
        ? 1500
        : false,
  })

  const subQuery = useQuery({
    queryKey: ['subtitles', 'models'],
    queryFn: async () => (await subtitleApi.models()).data,
    staleTime: 10_000,
    refetchInterval: (q) => (q.state.data?.download.status === 'downloading' ? 1500 : false),
  })

  const lamaQuery = useQuery({
    queryKey: ['watermark', 'lamaStatus'],
    queryFn: async () => (await watermarkApi.lamaStatus()).data,
    staleTime: 10_000,
    refetchInterval: (q) => (q.state.data?.status === 'downloading' ? 1500 : false),
  })

  const imgQuery = useQuery({
    queryKey: ['imageMaker', 'status'],
    queryFn: async () => (await imageMakerApi.status()).data,
    staleTime: 10_000,
    refetchInterval: (q) => {
      const d = q.state.data
      const busy =
        d?.download.status === 'downloading' ||
        d?.inpaint.download.status === 'downloading' ||
        d?.matting?.download.status === 'downloading'
      return busy ? 1500 : false
    },
  })

  const refreshAll = () => {
    void ttsQuery.refetch()
    void subQuery.refetch()
    void lamaQuery.refetch()
    void imgQuery.refetch()
  }

  const installTtsRuntime = useMutation({
    mutationFn: async (variant: TtsRuntimeVariant) => (await ttsApi.installRuntime(variant)).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
      toast.success('已开始安装语音引擎运行时')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const downloadTtsModels = useMutation({
    mutationFn: async () => (await ttsApi.downloadModels()).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
      toast.success('已开始下载 CosyVoice3 模型权重')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const downloadSubModels = useMutation({
    mutationFn: async () => (await subtitleApi.downloadModels('all')).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['subtitles', 'models'] })
      toast.success('已开始下载字幕与翻译模型')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const downloadLama = useMutation({
    mutationFn: async () => (await watermarkApi.downloadLama()).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['watermark', 'lamaStatus'] })
      toast.success('已开始下载 LaMa 去水印模型')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const downloadImgOcr = useMutation({
    mutationFn: async () => (await imageMakerApi.downloadOcrModels()).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['imageMaker', 'status'] })
      toast.success('已开始下载 OCR 文字识别模型')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const downloadImgInpaint = useMutation({
    mutationFn: async () => (await imageMakerApi.downloadInpaintModels()).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['imageMaker', 'status'] })
      toast.success('已开始下载图片擦除模型')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const downloadImgMatting = useMutation({
    mutationFn: async () => (await imageMakerApi.downloadMattingModels('birefnet')).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['imageMaker', 'status'] })
      toast.success('已开始下载智能抠图模型')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const tts = ttsQuery.data
  const sub = subQuery.data
  const lama = lamaQuery.data
  const img = imgQuery.data

  const itemsReady = [
    Boolean(tts?.runtime.ready),
    Boolean(tts?.models.ready),
    Boolean(sub?.whisper.ready && sub?.sense_voice.ready),
    Boolean(sub?.translate.ready),
    Boolean(lama?.ready),
    Boolean(img?.ready),
    Boolean(img?.inpaint.ready),
    Boolean(img?.matting?.ready),
  ]
  const readyCount = itemsReady.filter(Boolean).length
  const totalCount = itemsReady.length
  const anyFetching =
    ttsQuery.isFetching || subQuery.isFetching || lamaQuery.isFetching || imgQuery.isFetching

  return (
    <section className="overflow-hidden rounded-xl border border-line bg-app-surface shadow-card">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3 lg:px-5">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <Cpu className="h-4 w-4 text-ink-secondary" />
            <h2 className="text-[13.5px] font-semibold text-ink">本地 AI 模型与运行时总览</h2>
            <span className="rounded-full border border-line bg-app-surface-2 px-2 py-[1px] font-mono text-[10.5px] text-ink-muted">
              {readyCount} / {totalCount} 已就绪
            </span>
          </div>
          <p className="mt-0.5 text-[11.5px] leading-5 text-ink-muted">
            集中查看语音克隆、字幕转写/翻译、视频去水印与图片制作所需的全部本地运行时和模型权重。
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="h-7 gap-1.5 px-2.5 text-[11.5px]"
          disabled={anyFetching}
          onClick={refreshAll}
        >
          <RefreshCw className={cn('h-3.5 w-3.5', anyFetching && 'animate-spin')} />
          刷新全部
        </Button>
      </header>

      <div className="divide-y divide-line">
        <ModelRow
          title="CosyVoice3 独立语音运行时"
          subtitle={
            tts?.runtime.ready
              ? `运行设备：${tts.runtime.device || tts.runtime.variant || '已就绪'} · ${tts.runtimes_dir}`
              : tts?.gpu.cuda
                ? `检测到 ${tts.gpu.name}（CUDA 可用），建议安装 CUDA 版`
                : '本地语音克隆与配音合成所需的独立 Python 3.11 环境'
          }
          ready={Boolean(tts?.runtime.ready)}
          downloading={tts?.runtime.download.status === 'downloading'}
          progress={tts?.runtime.download.progress ?? 0}
          action={
            <div className="flex items-center gap-1.5">
              {tts?.gpu.cuda && (
                <Button
                  size="sm"
                  className="h-7 gap-1 px-2.5 text-[11px]"
                  disabled={installTtsRuntime.isPending || tts?.runtime.download.status === 'downloading'}
                  onClick={() => installTtsRuntime.mutate('cuda')}
                >
                  {installTtsRuntime.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <Download className="h-3 w-3" />}
                  安装 CUDA 版
                </Button>
              )}
              <Button
                size="sm"
                variant={tts?.gpu.cuda ? 'outline' : 'default'}
                className="h-7 gap-1 px-2.5 text-[11px]"
                disabled={installTtsRuntime.isPending || tts?.runtime.download.status === 'downloading'}
                onClick={() => installTtsRuntime.mutate('cpu')}
              >
                <Download className="h-3 w-3" />
                安装 CPU 版
              </Button>
            </div>
          }
        />

        <ModelRow
          title="CosyVoice3 语音克隆模型权重"
          subtitle={
            tts?.models.ready
              ? `目录：${tts.models_dir}`
              : `缺 ${tts?.models.missing.length ?? 0} 个文件 · 需先安装语音运行时后下载`
          }
          sizeText={tts?.models.bytes ? formatBytes(tts.models.bytes) : undefined}
          ready={Boolean(tts?.models.ready)}
          downloading={tts?.models.download.status === 'downloading'}
          progress={tts?.models.download.progress ?? 0}
          action={
            <Button
              size="sm"
              variant="outline"
              className="h-7 gap-1 px-2.5 text-[11px]"
              disabled={!tts?.runtime.ready || downloadTtsModels.isPending || tts?.models.download.status === 'downloading'}
              onClick={() => downloadTtsModels.mutate()}
            >
              <Download className="h-3 w-3" />
              下载权重
            </Button>
          }
        />

        <ModelRow
          title="语音转写模型（SenseVoice + Whisper）"
          subtitle={`用于高光分析、音频转文字与英文字幕识别 · 运行设备：${sub?.device?.toUpperCase() ?? '—'}`}
          sizeText={
            sub ? formatBytes((sub.whisper.bytes || 0) + (sub.sense_voice.bytes || 0)) : undefined
          }
          ready={Boolean(sub?.whisper.ready && sub?.sense_voice.ready)}
          downloading={sub?.download.status === 'downloading'}
          progress={sub?.download.progress ?? 0}
          action={
            <Button
              size="sm"
              variant="outline"
              className="h-7 gap-1 px-2.5 text-[11px]"
              disabled={downloadSubModels.isPending || sub?.download.status === 'downloading'}
              onClick={() => downloadSubModels.mutate()}
            >
              <Download className="h-3 w-3" />
              一键下载
            </Button>
          }
        />

        <ModelRow
          title="本地翻译模型（M2M100）"
          subtitle="离线多语种字幕翻译，无需消耗云端大模型 Token"
          sizeText={sub?.translate.bytes ? formatBytes(sub.translate.bytes) : undefined}
          ready={Boolean(sub?.translate.ready)}
          downloading={sub?.download.status === 'downloading'}
          progress={sub?.download.progress ?? 0}
          action={
            <Button
              size="sm"
              variant="outline"
              className="h-7 gap-1 px-2.5 text-[11px]"
              disabled={downloadSubModels.isPending || sub?.download.status === 'downloading'}
              onClick={() => downloadSubModels.mutate()}
            >
              <Download className="h-3 w-3" />
              一键下载
            </Button>
          }
        />

        <ModelRow
          title="LaMa 视频去水印模型"
          subtitle="用于素材库视频局部水印擦除与背景修复"
          ready={Boolean(lama?.ready)}
          downloading={lama?.status === 'downloading'}
          progress={lama?.percent ?? 0}
          action={
            <Button
              size="sm"
              variant="outline"
              className="h-7 gap-1 px-2.5 text-[11px]"
              disabled={downloadLama.isPending || lama?.status === 'downloading'}
              onClick={() => downloadLama.mutate()}
            >
              <Download className="h-3 w-3" />
              下载模型
            </Button>
          }
        />

        <ModelRow
          title="图片文字识别模型（OCR）"
          subtitle="用于图片制作中的文字行自动识别与就地改字"
          sizeText={img?.downloaded_bytes ? formatBytes(img.downloaded_bytes) : undefined}
          ready={Boolean(img?.ready)}
          downloading={img?.download.status === 'downloading'}
          progress={img?.download.percent ?? 0}
          action={
            <Button
              size="sm"
              variant="outline"
              className="h-7 gap-1 px-2.5 text-[11px]"
              disabled={downloadImgOcr.isPending || img?.download.status === 'downloading'}
              onClick={() => downloadImgOcr.mutate()}
            >
              <Download className="h-3 w-3" />
              下载模型
            </Button>
          }
        />

        <ModelRow
          title="图片智能擦除修复模型（Inpaint）"
          subtitle="用于图片制作涂抹消除文字/杂物后的背景补全"
          sizeText={img?.inpaint.bytes ? formatBytes(img.inpaint.bytes) : undefined}
          ready={Boolean(img?.inpaint.ready)}
          downloading={img?.inpaint.download.status === 'downloading'}
          progress={img?.inpaint.download.percent ?? 0}
          action={
            <Button
              size="sm"
              variant="outline"
              className="h-7 gap-1 px-2.5 text-[11px]"
              disabled={downloadImgInpaint.isPending || img?.inpaint.download.status === 'downloading'}
              onClick={() => downloadImgInpaint.mutate()}
            >
              <Download className="h-3 w-3" />
              下载模型
            </Button>
          }
        />

        <ModelRow
          title="图片 AI 抠图模型（BiRefNet）"
          subtitle="用于图片制作一键主体提取与人像/商品透明底导出"
          sizeText={img?.matting?.bytes ? formatBytes(img.matting.bytes) : undefined}
          ready={Boolean(img?.matting?.ready)}
          downloading={img?.matting?.download.status === 'downloading'}
          progress={img?.matting?.download.percent ?? 0}
          action={
            <Button
              size="sm"
              variant="outline"
              className="h-7 gap-1 px-2.5 text-[11px]"
              disabled={downloadImgMatting.isPending || img?.matting?.download.status === 'downloading'}
              onClick={() => downloadImgMatting.mutate()}
            >
              <Download className="h-3 w-3" />
              下载模型
            </Button>
          }
        />
      </div>
    </section>
  )
}
