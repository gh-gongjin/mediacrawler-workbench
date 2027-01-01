import { useEffect, useState } from 'react'
import { CheckCircle2, Languages, Loader2, Play, Sparkles } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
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
  videoDubApi,
  type VideoDubTask,
  type VideoDubVoiceOption,
} from '@/lib/semanticMcpApi'
import { cn } from '@/lib/utils'

const STAGE_LABELS: Record<string, string> = {
  queued: '排队中',
  transcribing: '识别语音与语义重切分',
  translating: '提取术语表与三步精翻',
  separating: '消原人声保留纯 BGM',
  synthesizing: '合成目标配音',
  muxing: '混音与压制双语字幕',
  done: '已完成并入库素材库',
  failed: '任务失败',
}

function parseGlossaryText(raw: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim()
    if (!trimmed) continue
    const sepIdx = trimmed.indexOf('=') >= 0 ? trimmed.indexOf('=') : trimmed.indexOf('：')
    if (sepIdx <= 0) continue
    const k = trimmed.slice(0, sepIdx).trim()
    const v = trimmed.slice(sepIdx + 1).trim()
    if (k && v) out[k] = v
  }
  return out
}

export function VideoLocalizeDialog({
  open,
  onOpenChange,
  mediaPath,
  title,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  mediaPath: string
  title: string
}) {
  const [voices, setVoices] = useState<VideoDubVoiceOption[]>([])
  const [voiceId, setVoiceId] = useState('')
  const [targetLang, setTargetLang] = useState('zh')
  const [speed, setSpeed] = useState('1.0')
  const [useLlmRefine, setUseLlmRefine] = useState(true)
  const [separateBgm, setSeparateBgm] = useState(true)
  const [burnSubtitles, setBurnSubtitles] = useState(true)
  const [bilingualSubtitles, setBilingualSubtitles] = useState(true)
  const [glossaryText, setGlossaryText] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [task, setTask] = useState<VideoDubTask | null>(null)

  useEffect(() => {
    if (!open) return
    videoDubApi
      .listVoices()
      .then((list) => {
        setVoices(list)
        if (!voiceId && list.length > 0) {
          setVoiceId(list[0]!.id)
        }
      })
      .catch(() => toast.error('获取配音音色列表失败'))
  }, [open])

  useEffect(() => {
    if (!open || !task) return
    if (task.status === 'completed' || task.status === 'failed') return
    const timer = window.setInterval(() => {
      videoDubApi
        .getTask(task.id)
        .then((next) => {
          setTask(next)
          if (next.status === 'completed') {
            toast.success('视频本地化译制完成，已自动入库素材库')
          } else if (next.status === 'failed') {
            toast.error(next.error || '视频译制失败')
          }
        })
        .catch(() => undefined)
    }, 1500)
    return () => window.clearInterval(timer)
  }, [open, task])

  const handleSubmit = async () => {
    if (!mediaPath) {
      toast.error('当前素材没有可用的本地视频路径')
      return
    }
    if (!voiceId) {
      toast.error('请先在音色库中选择一个配音音色')
      return
    }
    setSubmitting(true)
    try {
      const created = await videoDubApi.createTask({
        media_path: mediaPath,
        voice_id: voiceId,
        target_lang: targetLang,
        keep_bgm: true,
        separate_bgm: separateBgm,
        original_volume: separateBgm ? 0.28 : 0.15,
        speed: Math.max(0.5, Math.min(2.0, Number(speed) || 1.0)),
        title: title ? `${title} · 本地化译制` : '',
        use_llm_refine: useLlmRefine,
        burn_subtitles: burnSubtitles,
        bilingual_subtitles: bilingualSubtitles,
        custom_glossary: parseGlossaryText(glossaryText),
      })
      setTask(created)
      toast.success('已提交 VideoLingo 一键本地化任务')
    } catch {
      toast.error('提交译制任务失败')
    } finally {
      setSubmitting(false)
    }
  }

  const glossaryEntries = Object.entries(task?.glossary ?? {})

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="!flex max-h-[85vh] w-[calc(100vw-2rem)] max-w-2xl flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="shrink-0 border-b border-line px-6 py-4 pr-12">
          <DialogTitle className="flex items-center gap-2">
            <Languages className="h-4 w-4 text-ink" />
            一键视频本地化（VideoLingo 管线）
          </DialogTitle>
          <DialogDescription>
            识别并语义重切分 → 自动术语表 + Netflix 三步精翻 → 消原人声留 BGM → 配音混音 → 压制双语字幕
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          <div className="flex flex-col gap-4">
            <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-[12px] text-ink-muted">
              <span className="font-medium text-ink">目标视频：</span>
              <span className="break-all font-mono">{mediaPath || '无本地路径'}</span>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="flex flex-col gap-1.5">
                <Label className="text-[12px] text-ink-muted">目标语言</Label>
                <Select value={targetLang} onValueChange={setTargetLang}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="zh">中文（简体）</SelectItem>
                    <SelectItem value="en">英文</SelectItem>
                    <SelectItem value="ja">日文</SelectItem>
                    <SelectItem value="ko">韩文</SelectItem>
                    <SelectItem value="none">保留原语仅换音色</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="flex flex-col gap-1.5">
                <Label className="text-[12px] text-ink-muted">配音音色</Label>
                <Select value={voiceId} onValueChange={setVoiceId}>
                  <SelectTrigger>
                    <SelectValue placeholder={voices.length ? '选择音色' : '暂无音色'} />
                  </SelectTrigger>
                  <SelectContent>
                    {voices.map((v) => (
                      <SelectItem key={v.id} value={v.id}>
                        {v.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="flex flex-col gap-1.5">
                <Label className="text-[12px] text-ink-muted">语速（0.5 ~ 2.0）</Label>
                <Input
                  type="number"
                  step="0.1"
                  min="0.5"
                  max="2.0"
                  value={speed}
                  onChange={(e) => setSpeed(e.target.value)}
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2.5 rounded-lg border border-line bg-app-surface-2 p-3 sm:grid-cols-2">
              <label className="flex cursor-pointer items-center justify-between gap-2 text-[12.5px] text-ink">
                <span className="flex items-center gap-1.5">
                  <Sparkles className="h-3.5 w-3.5 text-ink-muted" />
                  三步精翻 + 自动术语表
                </span>
                <Switch checked={useLlmRefine} onCheckedChange={setUseLlmRefine} />
              </label>
              <label className="flex cursor-pointer items-center justify-between gap-2 text-[12.5px] text-ink">
                <span>消原人声保留纯 BGM</span>
                <Switch checked={separateBgm} onCheckedChange={setSeparateBgm} />
              </label>
              <label className="flex cursor-pointer items-center justify-between gap-2 text-[12.5px] text-ink">
                <span>压制硬字幕到成片</span>
                <Switch checked={burnSubtitles} onCheckedChange={setBurnSubtitles} />
              </label>
              <label className="flex cursor-pointer items-center justify-between gap-2 text-[12.5px] text-ink">
                <span>生成双语对照字幕</span>
                <Switch checked={bilingualSubtitles} onCheckedChange={setBilingualSubtitles} />
              </label>
            </div>

            <div className="flex flex-col gap-1.5">
              <Label className="text-[12px] text-ink-muted">
                自定义术语表（可选，每行一条：原文=译文）
              </Label>
              <textarea
                value={glossaryText}
                onChange={(e) => setGlossaryText(e.target.value)}
                rows={3}
                placeholder={'Playwright=Playwright\nToken=令牌'}
                className="w-full rounded-md border border-line bg-app-surface px-3 py-2 text-[12.5px] text-ink placeholder:text-ink-faint focus:outline-none focus:ring-2 focus:ring-ink/15"
              />
            </div>

            {task && (
              <div className="rounded-lg border border-line bg-app-surface-2 p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                    {task.status === 'completed' ? (
                      <CheckCircle2 className="h-4 w-4 text-good" />
                    ) : task.status === 'failed' ? null : (
                      <Loader2 className="h-4 w-4 animate-spin text-ink-muted" />
                    )}
                    {STAGE_LABELS[task.stage] || task.stage}
                  </span>
                  <Badge
                    className={cn(
                      'border-0 text-[11px] font-normal',
                      task.status === 'completed'
                        ? 'bg-good-soft text-good'
                        : task.status === 'failed'
                          ? 'bg-bad-soft text-bad'
                          : 'bg-app-surface-3 text-ink-muted',
                    )}
                  >
                    {task.progress}%
                  </Badge>
                </div>
                <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
                  <div
                    className={cn(
                      'h-full rounded-full transition-all',
                      task.status === 'failed' ? 'bg-bad' : task.status === 'completed' ? 'bg-good' : 'bg-ink',
                    )}
                    style={{ width: `${Math.max(4, Math.min(100, task.progress || 0))}%` }}
                  />
                </div>
                {task.error && (
                  <p className="mt-2 text-[12px] text-bad">{task.error}</p>
                )}
                {glossaryEntries.length > 0 && (
                  <div className="mt-2.5 flex flex-wrap gap-1.5">
                    {glossaryEntries.slice(0, 12).map(([k, v]) => (
                      <span
                        key={k}
                        className="rounded bg-app-surface px-1.5 py-0.5 text-[10.5px] text-ink-muted"
                      >
                        {k} → {v}
                      </span>
                    ))}
                  </div>
                )}
                {task.output_path && (
                  <p className="mt-2 break-all font-mono text-[11.5px] text-ink-muted">
                    成片：{task.output_path}
                  </p>
                )}
              </div>
            )}
          </div>
        </div>

        <DialogFooter className="shrink-0 border-t border-line px-6 py-3.5">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
          <Button
            type="button"
            disabled={submitting || !voiceId || !mediaPath}
            className="bg-ink text-app-surface hover:bg-ink/90"
            onClick={() => void handleSubmit()}
          >
            {submitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            开始一键译制
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
