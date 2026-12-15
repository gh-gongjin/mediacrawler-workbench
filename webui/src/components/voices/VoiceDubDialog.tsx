import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  AudioLines,
  Download,
  FileText,
  History,
  Loader2,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  Users,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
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
import { cn } from '@/lib/utils'
import type { TtsDialogueLine, TtsFormat, TtsVoice } from '@/types/tts'

const INSTRUCT_PRESETS = ['自然口播', '开心兴奋', '温柔旁白', '低沉悬疑']
const MAX_TEXT = 2000

interface VoiceDubDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  voice: TtsVoice | null
  voices?: TtsVoice[]
  initialTitle?: string
  initialText?: string
}

export function VoiceDubDialog({
  open,
  onOpenChange,
  voice,
  voices = [],
  initialTitle,
  initialText,
}: VoiceDubDialogProps) {
  const [mode, setMode] = useState<'single' | 'dialogue'>('single')
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [format, setFormat] = useState<TtsFormat>('mp3')
  const [speed, setSpeed] = useState(1.0)
  const [instruct, setInstruct] = useState('')
  const [dialogueLines, setDialogueLines] = useState<TtsDialogueLine[]>([])
  const [taskId, setTaskId] = useState('')
  const [audioStamp, setAudioStamp] = useState(0)
  const [segmentEdits, setSegmentEdits] = useState<Record<number, string>>({})
  const [regenIndex, setRegenIndex] = useState<number | null>(null)
  const [playingSegIndex, setPlayingSegIndex] = useState<number | null>(null)
  const [error, setError] = useState('')
  const segAudioRef = useRef<HTMLAudioElement | null>(null)

  const statusQuery = useQuery({
    queryKey: ['tts', 'status'],
    queryFn: async () => (await ttsApi.status()).data,
    enabled: open,
    staleTime: 0,
  })
  const ready = Boolean(statusQuery.data?.runtime.ready && statusQuery.data?.models.ready)

  useEffect(() => {
    if (!open) return
    setMode('single')
    setTitle(initialTitle?.trim() || (voice ? `${voice.name}-配音` : ''))
    if (initialText !== undefined) {
      setText(initialText)
    }
    setSpeed(voice?.default_speed ?? 1.0)
    setInstruct(voice?.default_instruct ?? '')
    const fallbackVoice = voice?.id || voices[0]?.id || ''
    const secondVoice = voices.find((v) => v.id !== fallbackVoice)?.id || fallbackVoice
    setDialogueLines([
      { voice_id: fallbackVoice, text: '', instruct: voice?.default_instruct ?? '' },
      { voice_id: secondVoice, text: '', instruct: '' },
    ])
    setTaskId('')
    setAudioStamp(0)
    setSegmentEdits({})
    setRegenIndex(null)
    setPlayingSegIndex(null)
    segAudioRef.current?.pause()
    setError('')
  }, [open, voice?.id, voice?.name, voice?.default_speed, voice?.default_instruct, initialTitle, initialText, voices])

  const taskQuery = useQuery({
    queryKey: ['tts', 'dub-task', taskId],
    queryFn: async () => (await ttsApi.task(taskId)).data,
    enabled: open && Boolean(taskId),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'queued' || status === 'processing' ? 800 : false
    },
  })
  const task = taskQuery.data ?? null
  const running = task?.status === 'queued' || task?.status === 'processing'

  const segmentsQuery = useQuery({
    queryKey: ['tts', 'dub-segments', taskId, audioStamp],
    queryFn: async () => (await ttsApi.segments(taskId)).data.segments,
    enabled: open && Boolean(taskId) && task?.status === 'completed',
  })

  const historyQuery = useQuery({
    queryKey: ['tts', 'tasks'],
    queryFn: async () => (await ttsApi.tasks()).data.tasks,
    enabled: open,
    staleTime: 10000,
  })
  const recentHistory = (historyQuery.data ?? [])
    .filter((item) => item.status === 'completed' && (!voice || item.voice_id === voice.id))
    .slice(0, 5)

  const startMutation = useMutation({
    mutationFn: async () => {
      if (mode === 'dialogue') {
        const cleanLines = dialogueLines
          .map((line) => ({ ...line, text: line.text.trim() }))
          .filter((line) => line.voice_id && line.text)
        if (cleanLines.length === 0) throw new Error('请至少填写一行对话台词')
        return (
          await ttsApi.generateDialogue({
            lines: cleanLines,
            format,
            title: title.trim() || '多角色对话配音',
          })
        ).data
      }
      if (!voice) throw new Error('未选择音色')
      return (
        await ttsApi.generate({
          text: text.trim(),
          voice_id: voice.id,
          speed,
          instruct: instruct.trim(),
          format,
          title: title.trim() || `${voice.name}-配音`,
        })
      ).data
    },
    onSuccess: (created) => {
      setError('')
      setSegmentEdits({})
      setTaskId(created.id)
    },
    onError: (err) => setError(getApiErrorMessage(err)),
  })

  const regenMutation = useMutation({
    mutationFn: async (payload: { index: number; text: string }) => {
      setRegenIndex(payload.index)
      return (await ttsApi.regenerateSegment(taskId, payload.index, payload.text)).data
    },
    onSuccess: () => {
      setRegenIndex(null)
      setAudioStamp(Date.now())
      void taskQuery.refetch()
      void segmentsQuery.refetch()
      toast.success('该句已重读并重新拼接成品')
    },
    onError: (err) => {
      setRegenIndex(null)
      toast.error(getApiErrorMessage(err))
    },
  })

  const cancelMutation = useMutation({
    mutationFn: async () => (await ttsApi.cancel(taskId)).data,
    onSuccess: () => {
      void taskQuery.refetch()
      toast.message('已取消合成')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const dialogueReady = dialogueLines.some((l) => l.voice_id && l.text.trim())
  const canStart =
    ready &&
    !running &&
    !startMutation.isPending &&
    (mode === 'single' ? Boolean(voice) && Boolean(text.trim()) : dialogueReady)

  return (
    <Dialog open={open} onOpenChange={(next) => !running && onOpenChange(next)}>
      <DialogContent className="flex max-h-[88vh] max-w-[620px] flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <AudioLines className="h-4 w-4 text-ink-secondary" />
            文本配音工坊
          </DialogTitle>
          <DialogDescription>
            {mode === 'single'
              ? `使用音色「${voice?.name ?? ''}」合成长文本配音，支持分句重读与对齐 SRT 字幕导出。`
              : '编排多个音色交替朗读对话或剧本，按标点分句合成并无缝拼接。'}
          </DialogDescription>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
          {voices.length >= 2 && (
            <div className="inline-flex w-fit rounded-lg border border-line bg-app-surface-2 p-0.5 text-[11.5px]">
              <button
                type="button"
                disabled={running}
                onClick={() => setMode('single')}
                className={cn(
                  'inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition-colors',
                  mode === 'single'
                    ? 'bg-app-surface font-medium text-ink shadow-card'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                <AudioLines className="h-3 w-3" />
                单人配音
              </button>
              <button
                type="button"
                disabled={running}
                onClick={() => setMode('dialogue')}
                className={cn(
                  'inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition-colors',
                  mode === 'dialogue'
                    ? 'bg-app-surface font-medium text-ink shadow-card'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                <Users className="h-3 w-3" />
                多角色对话
              </button>
            </div>
          )}
          {statusQuery.isSuccess && !ready && (
            <p className="flex items-start gap-2 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11px] leading-5 text-ink-secondary">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none text-warn" />
              <span>语音引擎运行时或模型权重尚未就绪，请先在设置中完成安装下载。</span>
            </p>
          )}

          <div className="grid grid-cols-[1fr_auto] gap-2.5">
            <label className="flex flex-col gap-1">
              <span className="text-[11px] font-semibold text-ink-secondary">输出文件名</span>
              <Input
                value={title}
                maxLength={60}
                onChange={(e) => setTitle(e.target.value)}
                disabled={running}
                className="h-8 text-[12px]"
              />
            </label>
            <div className="flex flex-col gap-1">
              <span className="text-[11px] font-semibold text-ink-secondary">导出格式</span>
              <div className="inline-flex h-8 rounded-lg border border-line bg-app-surface-2 p-0.5 text-[11.5px]">
                {(['mp3', 'wav'] as const).map((fmt) => (
                  <button
                    key={fmt}
                    type="button"
                    disabled={running}
                    onClick={() => setFormat(fmt)}
                    className={cn(
                      'rounded-md px-2.5 uppercase transition-colors',
                      format === fmt
                        ? 'bg-app-surface font-medium text-ink shadow-card'
                        : 'text-ink-muted hover:text-ink',
                    )}
                  >
                    {fmt}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {mode === 'single' ? (
            <>
              <label className="flex flex-col gap-1">
                <span className="flex items-center justify-between text-[11px] font-semibold text-ink-secondary">
                  <span>配音文案</span>
                  <span className="font-mono text-[10.5px] font-normal text-ink-faint">
                    {text.length} / {MAX_TEXT}
                  </span>
                </span>
                <textarea
                  rows={5}
                  maxLength={MAX_TEXT}
                  value={text}
                  disabled={running}
                  placeholder="输入要合成的旁白、口播稿或解说词，系统会自动按标点分句合成并无缝拼接…"
                  onChange={(e) => setText(e.target.value)}
                  className="w-full resize-none rounded-lg border border-line bg-app-surface px-2.5 py-2 text-[12.5px] leading-6 text-ink placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10"
                />
              </label>

              <div className="flex flex-col gap-2 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
                <div className="flex items-center gap-3">
                  <span className="flex-none text-[11px] font-medium text-ink-secondary">语速</span>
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
                <div className="flex flex-col gap-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-medium text-ink-secondary">语气指令（可选）</span>
                    <div className="flex flex-wrap gap-1">
                      {INSTRUCT_PRESETS.map((preset) => (
                        <button
                          key={preset}
                          type="button"
                          disabled={running}
                          onClick={() => setInstruct((prev) => (prev === preset ? '' : preset))}
                          className={cn(
                            'rounded border px-1.5 py-[1px] text-[10px] transition-colors',
                            instruct === preset
                              ? 'border-ink bg-ink text-app-surface'
                              : 'border-line bg-app-surface text-ink-muted hover:border-line-strong',
                          )}
                        >
                          {preset}
                        </button>
                      ))}
                    </div>
                  </div>
                  <input
                    value={instruct}
                    maxLength={200}
                    disabled={running}
                    placeholder="例如：用沉稳有磁性的语气朗读"
                    onChange={(e) => setInstruct(e.target.value)}
                    className="h-7 w-full rounded border border-line bg-app-surface px-2 text-[11.5px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
                  />
                </div>
              </div>
            </>
          ) : (
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between text-[11px]">
                <span className="font-semibold text-ink-secondary">对话台词编排</span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-6 gap-1 px-2 text-[11px]"
                  disabled={running || dialogueLines.length >= 50}
                  onClick={() =>
                    setDialogueLines((prev) => [
                      ...prev,
                      { voice_id: voice?.id || voices[0]?.id || '', text: '', instruct: '' },
                    ])
                  }
                >
                  <Plus className="h-3 w-3" />
                  加一行
                </Button>
              </div>
              <div className="flex max-h-[260px] flex-col gap-2 overflow-y-auto pr-1">
                {dialogueLines.map((line, idx) => (
                  <div
                    key={idx}
                    className="flex flex-col gap-1.5 rounded-lg border border-line bg-app-surface-2 p-2.5"
                  >
                    <div className="flex items-center gap-2">
                      <Select
                        value={line.voice_id}
                        disabled={running}
                        onValueChange={(val) =>
                          setDialogueLines((prev) =>
                            prev.map((item, i) => (i === idx ? { ...item, voice_id: val } : item)),
                          )
                        }
                      >
                        <SelectTrigger className="h-7 w-[150px] text-[11.5px]">
                          <SelectValue placeholder="选择音色" />
                        </SelectTrigger>
                        <SelectContent>
                          {voices.map((v) => (
                            <SelectItem key={v.id} value={v.id}>
                              {v.name}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <input
                        value={line.instruct ?? ''}
                        maxLength={100}
                        disabled={running}
                        placeholder="语气指令（可选）"
                        onChange={(e) =>
                          setDialogueLines((prev) =>
                            prev.map((item, i) =>
                              i === idx ? { ...item, instruct: e.target.value } : item,
                            ),
                          )
                        }
                        className="h-7 min-w-0 flex-1 rounded border border-line bg-app-surface px-2 text-[11px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
                      />
                      {dialogueLines.length > 1 && (
                        <button
                          type="button"
                          disabled={running}
                          onClick={() =>
                            setDialogueLines((prev) => prev.filter((_, i) => i !== idx))
                          }
                          className="text-ink-faint hover:text-bad"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                    <textarea
                      rows={2}
                      maxLength={1000}
                      disabled={running}
                      value={line.text}
                      placeholder={`第 ${idx + 1} 句台词…`}
                      onChange={(e) =>
                        setDialogueLines((prev) =>
                          prev.map((item, i) =>
                            i === idx ? { ...item, text: e.target.value } : item,
                          ),
                        )
                      }
                      className="w-full resize-none rounded border border-line bg-app-surface px-2 py-1.5 text-[12px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
                    />
                  </div>
                ))}
              </div>
            </div>
          )}

          {running && task && (
            <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="truncate font-medium text-ink">
                  {task.stage || '合成中'} · {task.sentence_done}/{task.sentence_total || '?'} 句
                </span>
                <span className="ml-auto font-mono text-ink-muted">{task.progress}%</span>
                <button
                  type="button"
                  onClick={() => cancelMutation.mutate()}
                  className="inline-flex items-center gap-0.5 text-ink-faint hover:text-bad"
                >
                  <X className="h-3 w-3" />
                  取消
                </button>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                <div
                  className="h-full rounded-full bg-info transition-[width] duration-300"
                  style={{ width: `${task.progress}%` }}
                />
              </div>
            </div>
          )}

          {task?.status === 'completed' && task.output_path && (
            <div className="space-y-2 rounded-lg border border-good/30 bg-good-soft/30 px-3 py-2.5">
              <div className="flex items-center justify-between text-[11.5px]">
                <b className="text-ink">{task.output_name}</b>
                <span className="font-mono text-[10.5px] text-ink-muted">
                  {task.duration.toFixed(1)}s
                </span>
              </div>
              <div className="flex items-center gap-2">
                <audio
                  controls
                  src={`${ttsApi.fileUrl(task.output_path)}${audioStamp ? `&v=${audioStamp}` : ''}`}
                  className="h-8 flex-1"
                />
                <a
                  href={ttsApi.fileUrl(task.output_path)}
                  download={task.output_name || `${title || '配音'}.${format}`}
                  className="inline-flex h-8 items-center gap-1 rounded-md border border-line bg-app-surface px-2.5 text-[11.5px] text-ink hover:border-line-strong"
                >
                  <Download className="h-3.5 w-3.5" />
                  音频
                </a>
                <a
                  href={ttsApi.srtUrl(task.id)}
                  download={`${title || '配音'}.srt`}
                  className="inline-flex h-8 items-center gap-1 rounded-md border border-line bg-app-surface px-2.5 text-[11.5px] text-ink hover:border-line-strong"
                >
                  <FileText className="h-3.5 w-3.5" />
                  SRT
                </a>
              </div>
              {segmentsQuery.data && segmentsQuery.data.length > 0 && (
                <div className="mt-2 space-y-1.5 border-t border-line/60 pt-2">
                  <span className="text-[11px] font-semibold text-ink-secondary">
                    分句微调与重读（共 {segmentsQuery.data.length} 句）
                  </span>
                  <div className="flex max-h-[160px] flex-col gap-1.5 overflow-y-auto pr-1">
                    {segmentsQuery.data.map((seg) => {
                      const editedText = segmentEdits[seg.index] ?? seg.text
                      const isRegen = regenIndex === seg.index && regenMutation.isPending
                      const isPlayingSeg = playingSegIndex === seg.index
                      return (
                        <div
                          key={seg.index}
                          className="flex items-center gap-1.5 rounded border border-line bg-app-surface px-2 py-1"
                        >
                          <button
                            type="button"
                            title={isPlayingSeg ? '停止' : '试听该句'}
                            onClick={() => {
                              const audio = segAudioRef.current
                              if (!audio) return
                              if (isPlayingSeg) {
                                audio.pause()
                                setPlayingSegIndex(null)
                                return
                              }
                              const url = ttsApi.segmentUrl(task.id, seg.index)
                              audio.src = audioStamp ? `${url}?v=${audioStamp}` : url
                              setPlayingSegIndex(seg.index)
                              void audio.play().catch(() => setPlayingSegIndex(null))
                            }}
                            className="grid h-5 w-5 flex-none place-items-center rounded border border-line bg-app-surface-2 text-ink-secondary hover:border-line-strong hover:text-ink"
                          >
                            {isPlayingSeg ? (
                              <Pause className="h-2.5 w-2.5" />
                            ) : (
                              <Play className="h-2.5 w-2.5" />
                            )}
                          </button>
                          <span className="w-5 flex-none font-mono text-[10px] text-ink-faint">
                            #{seg.index + 1}
                          </span>
                          <input
                            value={editedText}
                            disabled={isRegen}
                            onChange={(e) =>
                              setSegmentEdits((prev) => ({
                                ...prev,
                                [seg.index]: e.target.value,
                              }))
                            }
                            className="h-6 min-w-0 flex-1 bg-transparent text-[11.5px] text-ink outline-none"
                          />
                          <span className="font-mono text-[10px] text-ink-faint">
                            {seg.seconds.toFixed(1)}s
                          </span>
                          <button
                            type="button"
                            disabled={regenMutation.isPending || !editedText.trim()}
                            onClick={() =>
                              regenMutation.mutate({ index: seg.index, text: editedText.trim() })
                            }
                            className="inline-flex h-6 items-center gap-1 rounded border border-line bg-app-surface-2 px-1.5 text-[10.5px] text-ink-secondary hover:border-line-strong hover:text-ink disabled:opacity-50"
                          >
                            {isRegen ? (
                              <Loader2 className="h-2.5 w-2.5 animate-spin" />
                            ) : (
                              <RefreshCw className="h-2.5 w-2.5" />
                            )}
                            重读
                          </button>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}
            </div>
          )}

          {recentHistory.length > 0 && !running && (
            <div className="space-y-1.5 rounded-lg border border-line bg-app-surface-2 px-3 py-2">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold text-ink-secondary">
                <History className="h-3.5 w-3.5" />
                <span>近期已完成配音（点击加载回放/重读）</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {recentHistory.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setTaskId(item.id)
                      setSegmentEdits({})
                      setPlayingSegIndex(null)
                      segAudioRef.current?.pause()
                    }}
                    className={cn(
                      'inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10.5px] transition-colors',
                      taskId === item.id
                        ? 'border-ink bg-ink text-app-surface'
                        : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                    )}
                  >
                    <span className="max-w-[140px] truncate">{item.title || item.output_name}</span>
                    <span className="font-mono opacity-75">{item.duration.toFixed(1)}s</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {task?.status === 'failed' && task.error && (
            <p className="rounded-lg bg-bad-soft px-3 py-2 text-[11.5px] text-bad">{task.error}</p>
          )}
          {error && <p className="text-[11.5px] text-bad">{error}</p>}
          <audio
            ref={segAudioRef}
            className="hidden"
            onEnded={() => setPlayingSegIndex(null)}
          />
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
          <Button size="sm" disabled={!canStart} onClick={() => startMutation.mutate()}>
            {startMutation.isPending || running ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" />
            )}
            {running ? '合成中…' : '开始合成'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
