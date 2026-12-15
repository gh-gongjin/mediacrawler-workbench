import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Check, GitCompare, Loader2, Sparkles } from 'lucide-react'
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
import { cn } from '@/lib/utils'
import type { TtsVoice } from '@/types/tts'

interface VoiceCompareDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  voices: TtsVoice[]
}

interface CompareResult {
  label: string
  voiceId: string
  stamp?: number
  duration?: number
  error?: string
  running?: boolean
}

const COMPARE_INSTRUCTS = ['自然口播', '开心兴奋', '温柔旁白', '低沉悬疑']

export function VoiceCompareDialog({ open, onOpenChange, voices }: VoiceCompareDialogProps) {
  const [mode, setMode] = useState<'voices' | 'instructs'>('voices')
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [singleVoiceId, setSingleVoiceId] = useState('')
  const [selectedInstructs, setSelectedInstructs] = useState<string[]>([
    '自然口播',
    '开心兴奋',
    '温柔旁白',
  ])
  const [instruct, setInstruct] = useState('')
  const [text, setText] = useState('大家好，今天带大家看看这套全新升级的媒体工作台，操作流畅而且效果非常惊艳。')
  const [speed, setSpeed] = useState(1.0)
  const [running, setRunning] = useState(false)
  const [results, setResults] = useState<Record<string, CompareResult>>({})

  const statusQuery = useQuery({
    queryKey: ['tts', 'status'],
    queryFn: async () => (await ttsApi.status()).data,
    enabled: open,
    staleTime: 0,
  })
  const ready = Boolean(statusQuery.data?.runtime.ready && statusQuery.data?.models.ready)

  const eligible = voices.filter((voice) => Boolean(voice.prompt_text?.trim()))

  useEffect(() => {
    if (!open) return
    setResults({})
    setSelectedIds((prev) => {
      const valid = prev.filter((id) => eligible.some((v) => v.id === id))
      if (valid.length >= 2) return valid.slice(0, 4)
      return eligible.slice(0, Math.min(3, eligible.length)).map((v) => v.id)
    })
    setSingleVoiceId((prev) =>
      eligible.some((v) => v.id === prev) ? prev : eligible[0]?.id ?? '',
    )
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const toggleId = (id: string) => {
    if (running) return
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : prev.length >= 4 ? prev : [...prev, id],
    )
  }

  const toggleInstruct = (item: string) => {
    if (running) return
    setSelectedInstructs((prev) =>
      prev.includes(item) ? prev.filter((x) => x !== item) : prev.length >= 4 ? prev : [...prev, item],
    )
  }

  const canRun =
    ready &&
    Boolean(text.trim()) &&
    !running &&
    (mode === 'voices'
      ? selectedIds.length >= 2
      : Boolean(singleVoiceId) && selectedInstructs.length >= 2)

  const handleRun = async () => {
    if (!canRun) return
    setRunning(true)
    setResults({})
    if (mode === 'voices') {
      for (const id of selectedIds) {
        const label = voices.find((v) => v.id === id)?.name ?? id
        setResults((curr) => ({ ...curr, [id]: { label, voiceId: id, running: true } }))
        try {
          const res = await ttsApi.previewVoice(id, {
            text: text.trim(),
            speed,
            instruct: instruct.trim(),
          })
          setResults((curr) => ({
            ...curr,
            [id]: { label, voiceId: id, running: false, stamp: Date.now(), duration: res.data.duration },
          }))
        } catch (err) {
          setResults((curr) => ({
            ...curr,
            [id]: { label, voiceId: id, running: false, error: getApiErrorMessage(err) },
          }))
        }
      }
    } else {
      for (const inst of selectedInstructs) {
        const key = `${singleVoiceId}:${inst}`
        setResults((curr) => ({
          ...curr,
          [key]: { label: inst, voiceId: singleVoiceId, running: true },
        }))
        try {
          const res = await ttsApi.previewVoice(singleVoiceId, {
            text: text.trim(),
            speed,
            instruct: inst,
          })
          setResults((curr) => ({
            ...curr,
            [key]: {
              label: inst,
              voiceId: singleVoiceId,
              running: false,
              stamp: Date.now(),
              duration: res.data.duration,
            },
          }))
        } catch (err) {
          setResults((curr) => ({
            ...curr,
            [key]: {
              label: inst,
              voiceId: singleVoiceId,
              running: false,
              error: getApiErrorMessage(err),
            },
          }))
        }
      }
    }
    setRunning(false)
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !running && onOpenChange(next)}>
      <DialogContent className="flex max-h-[85vh] max-w-[640px] flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <GitCompare className="h-4 w-4 text-ink-secondary" />
            多音色同文本对比试听
          </DialogTitle>
          <DialogDescription>
            选择 2–4 个已填写参考文本的音色，输入同一段测试文案排队生成，同屏对比效果。
          </DialogDescription>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
          {statusQuery.isSuccess && !ready && (
            <p className="flex items-start gap-2 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11px] text-ink-secondary">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none text-warn" />
              <span>语音引擎或模型未就绪，请先完成安装下载。</span>
            </p>
          )}

          <div className="inline-flex w-fit rounded-lg border border-line bg-app-surface-2 p-0.5 text-[11.5px]">
            {(
              [
                { key: 'voices', label: '多音色对比' },
                { key: 'instructs', label: '同音色多语气对比' },
              ] as const
            ).map((tab) => (
              <button
                key={tab.key}
                type="button"
                disabled={running}
                onClick={() => {
                  setMode(tab.key)
                  setResults({})
                }}
                className={cn(
                  'rounded-md px-3 py-1 transition-colors',
                  mode === tab.key
                    ? 'bg-app-surface font-medium text-ink shadow-card'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {tab.label}
              </button>
            ))}
          </div>

          {mode === 'voices' ? (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11.5px]">
              <span className="font-semibold text-ink-secondary">
                选择对比音色（已选 {selectedIds.length}/4）
              </span>
              <span className="text-[10.5px] text-ink-faint">仅显示已填写参考文本的音色</span>
            </div>
            {eligible.length < 2 ? (
              <p className="rounded-lg border border-dashed border-line py-4 text-center text-[11.5px] text-ink-muted">
                至少需要 2 个已填写参考文本的音色才能进行对比试听。
              </p>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {eligible.map((voice) => {
                  const on = selectedIds.includes(voice.id)
                  return (
                    <button
                      key={voice.id}
                      type="button"
                      disabled={running}
                      onClick={() => toggleId(voice.id)}
                      className={cn(
                        'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11.5px] transition-colors',
                        on
                          ? 'border-ink bg-ink text-app-surface'
                          : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                      )}
                    >
                      {on && <Check className="h-3 w-3" />}
                      {voice.name}
                    </button>
                  )
                })}
              </div>
            )}
          </div>
          ) : (
          <div className="space-y-2">
            <div className="space-y-1">
              <span className="text-[11.5px] font-semibold text-ink-secondary">选择基准音色</span>
              <div className="flex flex-wrap gap-1.5">
                {eligible.map((voice) => (
                  <button
                    key={voice.id}
                    type="button"
                    disabled={running}
                    onClick={() => setSingleVoiceId(voice.id)}
                    className={cn(
                      'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11.5px] transition-colors',
                      singleVoiceId === voice.id
                        ? 'border-ink bg-ink text-app-surface'
                        : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                    )}
                  >
                    {voice.name}
                  </button>
                ))}
              </div>
            </div>
            <div className="space-y-1">
              <span className="text-[11.5px] font-semibold text-ink-secondary">
                选择对比语气（已选 {selectedInstructs.length}/4）
              </span>
              <div className="flex flex-wrap gap-1.5">
                {COMPARE_INSTRUCTS.map((inst) => {
                  const on = selectedInstructs.includes(inst)
                  return (
                    <button
                      key={inst}
                      type="button"
                      disabled={running}
                      onClick={() => toggleInstruct(inst)}
                      className={cn(
                        'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11.5px] transition-colors',
                        on
                          ? 'border-ink bg-ink text-app-surface'
                          : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                      )}
                    >
                      {on && <Check className="h-3 w-3" />}
                      {inst}
                    </button>
                  )
                })}
              </div>
            </div>
          </div>
          )}

          <label className="flex flex-col gap-1">
            <span className="flex items-center justify-between text-[11.5px] font-semibold text-ink-secondary">
              <span>对比测试文本</span>
              <span className="font-mono text-[10.5px] font-normal text-ink-faint">
                {text.length} / 100
              </span>
            </span>
            <textarea
              rows={2}
              maxLength={100}
              value={text}
              disabled={running}
              onChange={(e) => setText(e.target.value)}
              className="w-full resize-none rounded-lg border border-line bg-app-surface px-2.5 py-2 text-[12.5px] text-ink outline-none focus:border-line-strong"
            />
          </label>

          <div className="flex flex-col gap-2 rounded-lg border border-line bg-app-surface-2 px-3 py-2">
            <div className="flex items-center gap-3">
              <span className="text-[11px] font-medium text-ink-secondary">统一语速</span>
              <input
                type="range"
                min={0.5}
                max={2.0}
                step={0.1}
                value={speed}
                disabled={running}
                onChange={(e) => setSpeed(Number(e.target.value))}
                className="h-1 flex-1 accent-ink"
              />
              <span className="w-10 text-right font-mono text-[11px] text-ink-muted">
                {speed.toFixed(1)}×
              </span>
            </div>
            {mode === 'voices' && (
              <input
                value={instruct}
                maxLength={200}
                disabled={running}
                placeholder="统一语气指令（可选），如：自然口播、低沉悬疑"
                onChange={(e) => setInstruct(e.target.value)}
                className="h-7 w-full rounded border border-line bg-app-surface px-2 text-[11.5px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
              />
            )}
          </div>

          {Object.keys(results).length > 0 && (
            <div className="space-y-2">
              {Object.entries(results).map(([key, res]) => (
                <div
                  key={key}
                  className="rounded-lg border border-line bg-app-surface-2 px-3 py-2"
                >
                  <div className="flex items-center justify-between text-[12px]">
                    <b className="text-ink">{res.label}</b>
                    {res.running ? (
                      <span className="inline-flex items-center gap-1 text-[11px] text-info">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        生成中…
                      </span>
                    ) : res.stamp ? (
                      <span className="font-mono text-[10.5px] text-ink-muted">
                        {res.duration?.toFixed(1)}s
                      </span>
                    ) : null}
                  </div>
                  {res.stamp && (
                    <audio
                      controls
                      src={ttsApi.previewAudioUrl(res.voiceId, res.stamp)}
                      className="mt-1.5 h-8 w-full"
                    />
                  )}
                  {res.error && (
                    <p className="mt-1 text-[11px] text-bad">{res.error}</p>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button
            variant="outline"
            size="sm"
            disabled={running}
            onClick={() => onOpenChange(false)}
          >
            关闭
          </Button>
          <Button
            size="sm"
            disabled={!canRun}
            onClick={() => void handleRun()}
          >
            {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
            {running ? '对比生成中…' : '开始对比生成'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
