import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Cloud, Cpu, Download, HardDrive, Loader2, Play, Save } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { TtsRuntimeVariant } from '@/types/tts'

interface VoiceEngineDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

interface FieldDef {
  key: string
  label: string
  placeholder: string
  secret?: boolean
  hint?: string
}

const PROVIDER_FIELDS: Record<string, FieldDef[]> = {
  openai_compat: [
    {
      key: 'base_url',
      label: 'Base URL',
      placeholder: 'https://api.openai.com/v1',
      hint: '支持 OpenAI 官方、中转 API，以及 Kokoro-FastAPI / VoiceStudio / Fish Speech 兼容服务',
    },
    { key: 'api_key', label: 'API Key', placeholder: 'sk-...（本地兼容服务可留空）', secret: true },
    { key: 'model', label: 'Model', placeholder: 'tts-1' },
    { key: 'voice', label: 'Voice', placeholder: 'alloy' },
  ],
  elevenlabs: [
    { key: 'base_url', label: 'Base URL', placeholder: 'https://api.elevenlabs.io' },
    { key: 'api_key', label: 'API Key', placeholder: 'xi_...', secret: true },
    { key: 'voice_id', label: 'Voice ID', placeholder: '21m00Tcm4TlvDq8ikWAM' },
    { key: 'model_id', label: 'Model ID', placeholder: 'eleven_multilingual_v2' },
  ],
  minimax: [
    { key: 'base_url', label: 'Base URL', placeholder: 'https://api.minimax.chat' },
    { key: 'api_key', label: 'API Key', placeholder: 'MiniMax API Key', secret: true },
    { key: 'group_id', label: 'Group ID', placeholder: 'MiniMax Group ID' },
    { key: 'model', label: 'Model', placeholder: 'speech-01-turbo' },
    { key: 'voice_id', label: 'Voice ID', placeholder: 'female-shaonv' },
  ],
  fish_audio: [
    { key: 'base_url', label: 'Base URL', placeholder: 'https://api.fish.audio' },
    { key: 'api_key', label: 'API Key', placeholder: 'Fish Audio API Key', secret: true },
    { key: 'reference_id', label: 'Reference ID（可选）', placeholder: '音色 ID，留空使用默认音色' },
  ],
  volcengine: [
    { key: 'base_url', label: 'Base URL', placeholder: 'https://openspeech.bytedance.com' },
    { key: 'app_id', label: 'App ID', placeholder: '火山引擎 App ID' },
    { key: 'access_token', label: 'Access Token', placeholder: 'Access Token', secret: true },
    { key: 'cluster', label: 'Cluster', placeholder: 'volcano_tts' },
    { key: 'voice_type', label: 'Voice Type', placeholder: 'BV700_streaming' },
  ],
  azure: [
    { key: 'region', label: 'Region', placeholder: 'eastasia' },
    { key: 'api_key', label: 'API Key', placeholder: 'Azure Speech Key', secret: true },
    { key: 'voice', label: 'Voice', placeholder: 'zh-CN-XiaoxiaoNeural' },
  ],
}

export function VoiceEngineDialog({ open, onOpenChange }: VoiceEngineDialogProps) {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<'local' | 'external'>('local')
  const [actionError, setActionError] = useState('')
  const [actionOk, setActionOk] = useState('')

  const [selectedProvider, setSelectedProvider] = useState('edge_tts')
  const [configs, setConfigs] = useState<Record<string, Record<string, string>>>({})
  const [testText, setTestText] = useState('你好，这是外部语音引擎的测试试听。')
  const [testStamp, setTestStamp] = useState(0)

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

  const providersQuery = useQuery({
    queryKey: ['tts', 'providers'],
    queryFn: async () => (await ttsApi.providers()).data,
    enabled: open,
    staleTime: 0,
  })

  useEffect(() => {
    if (!open || !providersQuery.data) return
    setConfigs(providersQuery.data.providers_config || {})
    const active = providersQuery.data.active_provider || 'cosyvoice3'
    if (active !== 'cosyvoice3') {
      setSelectedProvider(active)
      setTab('external')
    } else {
      setTab('local')
    }
  }, [open, providersQuery.data])

  const status = statusQuery.data
  const runtime = status?.runtime
  const models = status?.models
  const gpu = status?.gpu
  const runtimeDownloading = runtime?.download.status === 'downloading'
  const modelsDownloading = models?.download.status === 'downloading'
  const activeProvider = providersQuery.data?.active_provider || status?.active_provider || 'cosyvoice3'
  const externalProviders = (providersQuery.data?.providers || []).filter((p) => p.id !== 'cosyvoice3')
  const edgeVoices = providersQuery.data?.edge_voices || []
  const currentMeta = externalProviders.find((p) => p.id === selectedProvider)
  const currentCfg = configs[selectedProvider] || {}

  const updateField = (providerId: string, key: string, value: string) => {
    setConfigs((prev) => ({
      ...prev,
      [providerId]: {
        ...(prev[providerId] || {}),
        [key]: value,
      },
    }))
  }

  const installMutation = useMutation({
    mutationFn: async (variant: TtsRuntimeVariant) => (await ttsApi.installRuntime(variant)).data,
    onSuccess: () => {
      setActionError('')
      setActionOk('')
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
    },
    onError: (err) => setActionError(getApiErrorMessage(err)),
  })

  const downloadModelsMutation = useMutation({
    mutationFn: async () => (await ttsApi.downloadModels()).data,
    onSuccess: () => {
      setActionError('')
      setActionOk('')
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
    },
    onError: (err) => setActionError(getApiErrorMessage(err)),
  })

  const saveProviderMutation = useMutation({
    mutationFn: async (activateId: string) =>
      (
        await ttsApi.saveProviders({
          active_provider: activateId,
          providers: configs,
        })
      ).data,
    onSuccess: (data) => {
      setActionError('')
      const name = data.providers.find((p) => p.id === data.active_provider)?.name || data.active_provider
      setActionOk(`已保存并切换当前引擎为：${name}`)
      void queryClient.invalidateQueries({ queryKey: ['tts', 'providers'] })
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
    },
    onError: (err) => {
      setActionOk('')
      setActionError(getApiErrorMessage(err))
    },
  })

  const testProviderMutation = useMutation({
    mutationFn: async () =>
      (
        await ttsApi.testProvider({
          provider_id: selectedProvider,
          config: configs[selectedProvider] || {},
          text: testText.trim() || '你好，这是外部语音引擎的测试试听。',
        })
      ).data,
    onSuccess: () => {
      setActionError('')
      setActionOk('测试合成成功，可直接点击下方播放试听。')
      setTestStamp(Date.now())
    },
    onError: (err) => {
      setActionOk('')
      setActionError(getApiErrorMessage(err))
    },
  })

  const runtimeBusy = runtimeDownloading || installMutation.isPending
  const modelsBusy = modelsDownloading || downloadModelsMutation.isPending
  const fields = PROVIDER_FIELDS[selectedProvider] || []

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[580px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {tab === 'local' ? (
              <Cpu className="h-4 w-4 text-ink-secondary" />
            ) : (
              <Cloud className="h-4 w-4 text-ink-secondary" />
            )}
            语音引擎与模型管理
          </DialogTitle>
          <DialogDescription>
            支持本地 CosyVoice 3 零样本克隆，也可免下载切换至免费 Edge-TTS、OpenAI 兼容接口及主流云端 TTS 厂商。
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-1 rounded-lg border border-line bg-app-surface-2 p-1">
          <button
            type="button"
            onClick={() => {
              setTab('local')
              setActionError('')
              setActionOk('')
            }}
            className={cn(
              'flex flex-1 items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-[12px] font-medium transition-colors',
              tab === 'local'
                ? 'bg-ink text-app-surface'
                : 'text-ink-muted hover:text-ink',
            )}
          >
            <Cpu className="h-3.5 w-3.5" />
            本地引擎（CosyVoice 3）
            {activeProvider === 'cosyvoice3' && (
              <span className="rounded bg-good-soft px-1.5 py-[1px] text-[10px] text-good">
                当前
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => {
              setTab('external')
              setActionError('')
              setActionOk('')
            }}
            className={cn(
              'flex flex-1 items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-[12px] font-medium transition-colors',
              tab === 'external'
                ? 'bg-ink text-app-surface'
                : 'text-ink-muted hover:text-ink',
            )}
          >
            <Cloud className="h-3.5 w-3.5" />
            外部 TTS / Edge-TTS
            {activeProvider !== 'cosyvoice3' && (
              <span className="rounded bg-good-soft px-1.5 py-[1px] text-[10px] text-good">
                当前
              </span>
            )}
          </button>
        </div>

        {tab === 'local' ? (
          statusQuery.isPending ? (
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
              {activeProvider !== 'cosyvoice3' && (
                <div className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-[11.5px]">
                  <span className="text-ink-muted">
                    当前正在使用外部引擎，如需切回本地 CosyVoice 3：
                  </span>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 px-2.5 text-[11px]"
                    disabled={saveProviderMutation.isPending}
                    onClick={() => saveProviderMutation.mutate('cosyvoice3')}
                  >
                    切换回本地引擎
                  </Button>
                </div>
              )}

              {gpu && (
                <div className="flex items-center justify-between rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-[11.5px]">
                  <span className="text-ink-muted">显卡环境</span>
                  <span className="font-medium text-ink">
                    {gpu.cuda
                      ? `${gpu.name}（CUDA 可用 · 显存 ${Math.round(gpu.total_mb / 1024)}GB）`
                      : '未检测到 NVIDIA CUDA，建议使用 CPU 版或切换外部引擎'}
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
            </div>
          )
        ) : providersQuery.isPending ? (
          <div className="flex items-center justify-center gap-2 py-8 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在读取外部 TTS 配置…
          </div>
        ) : providersQuery.isError ? (
          <p className="rounded-lg bg-bad-soft px-3 py-2.5 text-[12px] text-bad">
            {getApiErrorMessage(providersQuery.error)}
          </p>
        ) : (
          <div className="flex flex-col gap-3">
            <div className="space-y-1.5">
              <label className="text-[11.5px] font-medium text-ink">选择外部引擎</label>
              <Select value={selectedProvider} onValueChange={setSelectedProvider}>
                <SelectTrigger className="h-9 text-[12px]">
                  <SelectValue placeholder="请选择外部 TTS 引擎" />
                </SelectTrigger>
                <SelectContent className="w-[var(--radix-select-trigger-width)]">
                  {externalProviders.map((provider) => (
                    <SelectItem key={provider.id} value={provider.id} className="text-[12px]">
                      {provider.name}
                      {activeProvider === provider.id ? '（当前启用）' : ''}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {currentMeta?.description && (
                <p className="text-[11px] text-ink-muted">{currentMeta.description}</p>
              )}
            </div>

            <div className="rounded-xl border border-line bg-app-surface-2 p-3.5 space-y-2.5">
              {selectedProvider === 'edge_tts' ? (
                <div className="space-y-1.5">
                  <label className="text-[11.5px] font-medium text-ink">默认音色（免 Key 免费）</label>
                  <Select
                    value={currentCfg.voice || 'zh-CN-XiaoxiaoNeural'}
                    onValueChange={(value) => updateField('edge_tts', 'voice', value)}
                  >
                    <SelectTrigger className="h-9 text-[12px]">
                      <SelectValue placeholder="选择 Edge-TTS 音色" />
                    </SelectTrigger>
                    <SelectContent className="w-[var(--radix-select-trigger-width)]">
                      {edgeVoices.map((voice) => (
                        <SelectItem key={voice.id} value={voice.id} className="text-[12px]">
                          {voice.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <p className="text-[11px] text-ink-muted">
                    启用后无需下载 5GB 模型，直接支持朗读、配音、试听与视频译制。
                  </p>
                </div>
              ) : (
                fields.map((field) => (
                  <div key={field.key} className="space-y-1">
                    <label className="text-[11.5px] font-medium text-ink">{field.label}</label>
                    <Input
                      type={field.secret ? 'password' : 'text'}
                      value={currentCfg[field.key] || ''}
                      placeholder={field.placeholder}
                      onChange={(e) => updateField(selectedProvider, field.key, e.target.value)}
                      className="h-8 bg-app-surface text-[12px]"
                    />
                    {field.hint && (
                      <p className="text-[10.5px] text-ink-faint">{field.hint}</p>
                    )}
                  </div>
                ))
              )}
            </div>

            <div className="rounded-xl border border-line bg-app-surface-2 p-3 space-y-2">
              <label className="text-[11.5px] font-medium text-ink">测试试听文本</label>
              <div className="flex items-center gap-2">
                <Input
                  value={testText}
                  onChange={(e) => setTestText(e.target.value)}
                  className="h-8 flex-1 bg-app-surface text-[12px]"
                />
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 flex-none gap-1 px-2.5 text-[11.5px]"
                  disabled={testProviderMutation.isPending}
                  onClick={() => testProviderMutation.mutate()}
                >
                  {testProviderMutation.isPending ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Play className="h-3 w-3" />
                  )}
                  测试试听
                </Button>
              </div>
              {testStamp > 0 && (
                <audio
                  key={testStamp}
                  controls
                  autoPlay
                  src={ttsApi.testProviderAudioUrl(testStamp)}
                  className="h-8 w-full"
                />
              )}
            </div>

            <div className="flex flex-wrap items-center justify-end gap-2">
              <Button
                size="sm"
                className="h-8 gap-1.5 px-3 text-[12px]"
                disabled={saveProviderMutation.isPending}
                onClick={() => saveProviderMutation.mutate(selectedProvider)}
              >
                {saveProviderMutation.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                保存并启用 {currentMeta?.name || selectedProvider}
              </Button>
            </div>
          </div>
        )}

        {actionOk && (
          <p className="rounded-lg bg-good-soft px-3 py-2 text-[11.5px] text-good">{actionOk}</p>
        )}
        {actionError && (
          <p className="rounded-lg bg-bad-soft px-3 py-2 text-[11.5px] text-bad">{actionError}</p>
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
