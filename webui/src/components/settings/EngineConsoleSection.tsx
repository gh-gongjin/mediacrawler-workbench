import { useEffect, useState } from 'react'
import { ChevronDown, ChevronUp, Cpu, Loader2, RefreshCw, RotateCcw, Save, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import {
  enginesApi,
  type EngineSettings,
  type EnginesStatusResponse,
} from '@/lib/semanticMcpApi'
import { cn } from '@/lib/utils'

function formatCacheSize(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

const EMBEDDING_LABELS: Record<string, string> = {
  fastembed: 'FastEmbed 真语义',
  local_hash: '离线哈希向量',
  remote: '远端 Embeddings',
}

const REFINE_LABELS: Record<string, string> = {
  netflix_3step: 'Netflix 三步精修',
  standard: '标准单步翻译',
}

export function EngineConsoleSection() {
  const [status, setStatus] = useState<EnginesStatusResponse | null>(null)
  const [draft, setDraft] = useState<EngineSettings | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [advancedOpen, setAdvancedOpen] = useState(false)

  const load = async () => {
    setLoading(true)
    try {
      const data = await enginesApi.getStatus()
      setStatus(data)
      setDraft(data.settings)
    } catch {
      toast.error('获取引擎控制台状态失败')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  const handleSave = async () => {
    if (!draft) return
    setSaving(true)
    try {
      await enginesApi.updateSettings(draft)
      toast.success('引擎与反风控设置已保存')
      await load()
    } catch {
      toast.error('保存引擎设置失败')
    } finally {
      setSaving(false)
    }
  }

  const handleReset = async () => {
    setResetting(true)
    try {
      await enginesApi.resetSettings()
      toast.success('已恢复全自动智能调度')
      await load()
    } catch {
      toast.error('恢复自动调度失败')
    } finally {
      setResetting(false)
    }
  }

  const handleClearOcr = async () => {
    setClearing(true)
    try {
      const res = await enginesApi.clearOcrCache()
      toast.success(`已清空 ${res.cleared} 条 OCR 缓存记录`)
      await load()
    } catch {
      toast.error('清空 OCR 缓存失败')
    } finally {
      setClearing(false)
    }
  }

  const capabilityItems = status
    ? [
        { label: 'Patchright', ok: status.capabilities.patchright },
        { label: 'Camoufox', ok: status.capabilities.camoufox },
        { label: 'curl_cffi', ok: status.capabilities.curl_cffi },
        { label: 'N_m3u8DL-RE', ok: status.capabilities.n_m3u8dl_re },
        { label: 'sqlite-vec', ok: status.capabilities.sqlite_vec },
        { label: 'FastEmbed', ok: status.capabilities.fastembed },
        { label: 'RapidOCR', ok: status.capabilities.rapidocr },
        { label: 'Kokoro-ONNX', ok: status.capabilities.kokoro_onnx },
        { label: '人声分离 ONNX', ok: status.capabilities.vocal_separator_onnx },
      ]
    : []

  const isAllAuto = draft
    ? draft.browser_engine === 'auto' &&
      draft.http_engine === 'auto' &&
      draft.semantic_embedding_mode === 'auto' &&
      draft.subtitle_refine_mode === 'auto'
    : true

  return (
    <section className="rounded-xl border border-line bg-app-surface p-5 shadow-card">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-[14.5px] font-semibold text-ink">
            <Cpu className="h-4 w-4 text-ink-muted" />
            引擎与反风控控制台
            <Badge className="border-0 bg-good-soft text-[10.5px] font-normal text-good">
              {isAllAuto ? '全自动智能调度' : '已启用手动覆盖'}
            </Badge>
          </h2>
          <p className="mt-0.5 text-[12px] text-ink-muted">
            默认自动选用本机已安装的最佳引擎，无需手动配置；如需指定可在下方展开高级覆盖。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={loading}
            onClick={() => void load()}
          >
            <RefreshCw className={cn('h-3.5 w-3.5', loading && 'animate-spin')} />
            刷新状态
          </Button>
          {!isAllAuto && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={resetting}
              onClick={() => void handleReset()}
            >
              {resetting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RotateCcw className="h-3.5 w-3.5" />
              )}
              恢复全自动
            </Button>
          )}
        </div>
      </div>

      {loading && !status ? (
        <div className="flex items-center justify-center gap-2 py-8 text-[13px] text-ink-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          正在检测本地引擎能力…
        </div>
      ) : (
        status &&
        draft && (
          <div className="mt-4 flex flex-col gap-4">
            {/* 自动选中的当前生效引擎一览 */}
            <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
              <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5">
                <div className="text-[11px] text-ink-muted">浏览器反检测</div>
                <div className="mt-0.5 text-[13px] font-semibold text-ink">
                  {status.active.browser_engine}
                </div>
              </div>
              <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5">
                <div className="text-[11px] text-ink-muted">HTTP TLS 指纹</div>
                <div className="mt-0.5 text-[13px] font-semibold text-ink">
                  {status.active.http_engine}
                </div>
              </div>
              <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5">
                <div className="text-[11px] text-ink-muted">语义向量引擎</div>
                <div className="mt-0.5 text-[13px] font-semibold text-ink">
                  {EMBEDDING_LABELS[status.active.embedding_mode] || status.active.embedding_mode}
                </div>
              </div>
              <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5">
                <div className="text-[11px] text-ink-muted">字幕精修策略</div>
                <div className="mt-0.5 text-[13px] font-semibold text-ink">
                  {REFINE_LABELS[status.active.subtitle_refine_mode || 'netflix_3step'] ||
                    'Netflix 三步精修'}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {capabilityItems.map((cap) => (
                <Badge
                  key={cap.label}
                  className={cn(
                    'border-0 text-[11px] font-normal',
                    cap.ok ? 'bg-good-soft text-good' : 'bg-app-surface-3 text-ink-muted',
                  )}
                >
                  {cap.label}：{cap.ok ? '就绪' : '未安装'}
                </Badge>
              ))}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5">
              <div>
                <div className="text-[12.5px] font-medium text-ink">RapidOCR 识别缓存</div>
                <div className="mt-0.5 text-[11.5px] text-ink-muted">
                  {status.ocr_cache.entries} 条记录 · {formatCacheSize(status.ocr_cache.size_bytes)}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={clearing || status.ocr_cache.entries === 0}
                  onClick={() => void handleClearOcr()}
                >
                  {clearing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Trash2 className="h-3.5 w-3.5" />
                  )}
                  清空缓存
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setAdvancedOpen((v) => !v)}
                >
                  {advancedOpen ? (
                    <ChevronUp className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )}
                  高级：手动覆盖
                </Button>
              </div>
            </div>

            {advancedOpen && (
              <div className="flex flex-col gap-4 rounded-lg border border-line bg-app-surface-2/60 p-4">
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div className="flex flex-col gap-1.5">
                    <Label className="text-[12px] text-ink-muted">浏览器反检测引擎</Label>
                    <Select
                      value={draft.browser_engine}
                      onValueChange={(value) =>
                        setDraft((prev) =>
                          prev
                            ? { ...prev, browser_engine: value as EngineSettings['browser_engine'] }
                            : prev,
                        )
                      }
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">自动（推荐，Patchright 优先）</SelectItem>
                        <SelectItem value="patchright">Patchright</SelectItem>
                        <SelectItem value="camoufox">Camoufox（防指纹 Firefox）</SelectItem>
                        <SelectItem value="playwright">标准 Playwright</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <Label className="text-[12px] text-ink-muted">HTTP TLS 指纹引擎</Label>
                    <Select
                      value={draft.http_engine}
                      onValueChange={(value) =>
                        setDraft((prev) =>
                          prev ? { ...prev, http_engine: value as EngineSettings['http_engine'] } : prev,
                        )
                      }
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">自动（推荐，curl_cffi 优先）</SelectItem>
                        <SelectItem value="curl_cffi">curl_cffi（浏览器指纹）</SelectItem>
                        <SelectItem value="httpx">标准 httpx</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <Label className="text-[12px] text-ink-muted">语义向量模式</Label>
                    <Select
                      value={draft.semantic_embedding_mode}
                      onValueChange={(value) =>
                        setDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                semantic_embedding_mode: value as EngineSettings['semantic_embedding_mode'],
                              }
                            : prev,
                        )
                      }
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">自动（推荐，FastEmbed 优先）</SelectItem>
                        <SelectItem value="local_hash">离线特征哈希（零权重）</SelectItem>
                        <SelectItem value="fastembed">FastEmbed ONNX 真语义</SelectItem>
                        <SelectItem value="remote">远端 OpenAI 兼容 Embeddings</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <Label className="text-[12px] text-ink-muted">字幕翻译精修模式</Label>
                    <Select
                      value={draft.subtitle_refine_mode}
                      onValueChange={(value) =>
                        setDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                subtitle_refine_mode: value as EngineSettings['subtitle_refine_mode'],
                              }
                            : prev,
                        )
                      }
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">自动（推荐，LLM 时自动启用三步精修）</SelectItem>
                        <SelectItem value="netflix_3step">强制 Netflix 三步精修</SelectItem>
                        <SelectItem value="standard">标准单步翻译</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12.5px] font-medium text-ink">
                      优先使用 N_m3u8DL-RE 下载 HLS/DASH 流
                    </span>
                    <Switch
                      checked={draft.m3u8dl_enabled}
                      onCheckedChange={(checked) =>
                        setDraft((prev) => (prev ? { ...prev, m3u8dl_enabled: checked } : prev))
                      }
                    />
                  </div>
                  <Input
                    value={draft.m3u8dl_path}
                    onChange={(e) =>
                      setDraft((prev) => (prev ? { ...prev, m3u8dl_path: e.target.value } : prev))
                    }
                    placeholder="留空则自动探测内置 / PATH 下的 N_m3u8DL-RE"
                  />
                </div>

                <div className="flex justify-end gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={resetting}
                    onClick={() => void handleReset()}
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    恢复全自动
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={saving}
                    className="bg-ink text-app-surface hover:bg-ink/90"
                    onClick={() => void handleSave()}
                  >
                    {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                    保存手动覆盖
                  </Button>
                </div>
              </div>
            )}
          </div>
        )
      )}
    </section>
  )
}
