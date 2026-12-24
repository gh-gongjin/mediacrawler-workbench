import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Download, Film, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { libraryApi, ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import type { TtsVideoDubTask, TtsVoice } from '@/types/tts'

interface VideoDubDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  voices: TtsVoice[]
  defaultVoiceId?: string
}

const STAGE_LABEL: Record<string, string> = {
  queued: '排队中',
  transcribing: '提取原视频字幕',
  translating: '翻译文本',
  synthesizing: '音色库合成配音',
  muxing: '混音并合成 MP4',
  done: '已完成（已自动入库）',
  failed: '失败',
}

export function VideoDubDialog({
  open,
  onOpenChange,
  voices,
  defaultVoiceId = '',
}: VideoDubDialogProps) {
  const [mediaPath, setMediaPath] = useState('')
  const [voiceId, setVoiceId] = useState(defaultVoiceId)
  const [targetLang, setTargetLang] = useState('none')
  const [keepBgm, setKeepBgm] = useState(true)
  const [originalVolume, setOriginalVolume] = useState(0.15)
  const [speed, setSpeed] = useState('1')
  const [submitting, setSubmitting] = useState(false)
  const [activeTask, setActiveTask] = useState<TtsVideoDubTask | null>(null)

  const videosQuery = useQuery({
    queryKey: ['libraryLocalVideosForDub'],
    queryFn: async () =>
      (await libraryApi.getItems({ type: 'video', page: 1, page_size: 100 })).data.items.filter(
        (item) => item.local && item.local_path,
      ),
    enabled: open,
  })

  useEffect(() => {
    if (!voiceId && (defaultVoiceId || voices[0]?.id)) {
      setVoiceId(defaultVoiceId || voices[0].id)
    }
  }, [defaultVoiceId, voices, voiceId])

  useEffect(() => {
    if (!activeTask || (activeTask.status !== 'queued' && activeTask.status !== 'processing')) {
      return
    }
    const timer = window.setInterval(() => {
      void ttsApi
        .videoDubTask(activeTask.id)
        .then((res) => {
          setActiveTask(res.data)
          if (res.data.status === 'completed') {
            toast.success('视频译制配音完成，已自动加入素材库')
          } else if (res.data.status === 'failed') {
            toast.error(res.data.error || '视频译制失败')
          }
        })
        .catch(() => {})
    }, 1500)
    return () => window.clearInterval(timer)
  }, [activeTask])

  const handleSubmit = async () => {
    if (!mediaPath) {
      toast.info('请选择一个本地视频素材')
      return
    }
    if (!voiceId) {
      toast.info('请选择配音音色')
      return
    }
    setSubmitting(true)
    try {
      const { data } = await ttsApi.createVideoDub({
        media_path: mediaPath,
        voice_id: voiceId,
        target_lang: targetLang,
        keep_bgm: keepBgm,
        original_volume: originalVolume,
        speed: Number(speed) || 1.0,
      })
      setActiveTask(data)
      toast.success('已创建一键视频译制任务')
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  const localVideos = videosQuery.data ?? []

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] max-w-xl flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b border-line px-5 py-4">
          <DialogTitle className="flex items-center gap-2 text-[15px] text-ink">
            <Film className="h-4 w-4 text-ink" />
            一键视频译制配音（Video Dubbing）
          </DialogTitle>
          <DialogDescription className="text-[12px] text-ink-muted">
            自动串联「语音转写 → 可选翻译 → 音色库配音 → 保留原背景音混音」，完成后自动入库素材库。
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 space-y-3.5 overflow-y-auto px-5 py-4">
          <div>
            <span className="mb-1 block text-[11.5px] font-medium text-ink-secondary">
              选择本地视频素材
            </span>
            <Select value={mediaPath || 'none'} onValueChange={(v) => setMediaPath(v === 'none' ? '' : v)}>
              <SelectTrigger className="h-8 w-full overflow-hidden bg-app-surface-2 text-[12px] [&>span]:truncate">
                <SelectValue placeholder="请选择素材库里的本地视频" />
              </SelectTrigger>
              <SelectContent className="max-h-64 w-[var(--radix-select-trigger-width)] max-w-[var(--radix-select-trigger-width)]">
                <SelectItem value="none">请选择本地视频…</SelectItem>
                {localVideos.map((item) => {
                  const baseLabel = item.title || item.id
                  const label = item.author ? `${baseLabel} · ${item.author}` : baseLabel
                  return (
                    <SelectItem key={item.id} value={item.local_path} className="overflow-hidden">
                      <span className="block max-w-full truncate" title={label}>
                        {label}
                      </span>
                    </SelectItem>
                  )
                })}
              </SelectContent>
            </Select>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <span className="mb-1 block text-[11.5px] text-ink-muted">配音音色</span>
              <Select value={voiceId || 'none'} onValueChange={(v) => setVoiceId(v === 'none' ? '' : v)}>
                <SelectTrigger className="h-8 w-full overflow-hidden bg-app-surface-2 text-[12px] [&>span]:truncate">
                  <SelectValue placeholder="选择音色" />
                </SelectTrigger>
                <SelectContent className="max-h-64 w-[var(--radix-select-trigger-width)] max-w-[var(--radix-select-trigger-width)]">
                  <SelectItem value="none">请选择音色…</SelectItem>
                  {voices.map((voice) => (
                    <SelectItem key={voice.id} value={voice.id} className="overflow-hidden">
                      <span className="block max-w-full truncate" title={voice.name}>
                        {voice.name}
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div>
              <span className="mb-1 block text-[11.5px] text-ink-muted">目标语言</span>
              <Select value={targetLang} onValueChange={setTargetLang}>
                <SelectTrigger className="h-8 bg-app-surface-2 text-[12px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">保留原语（仅换音色）</SelectItem>
                  <SelectItem value="zh">译制为中文</SelectItem>
                  <SelectItem value="en">译制为英语</SelectItem>
                  <SelectItem value="ja">译制为日语</SelectItem>
                  <SelectItem value="ko">译制为韩语</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div>
              <span className="mb-1 block text-[11.5px] text-ink-muted">配音语速</span>
              <Select value={speed} onValueChange={setSpeed}>
                <SelectTrigger className="h-8 bg-app-surface-2 text-[12px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="0.9">0.9x</SelectItem>
                  <SelectItem value="1">1.0x</SelectItem>
                  <SelectItem value="1.1">1.1x</SelectItem>
                  <SelectItem value="1.2">1.2x</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
            <label className="flex items-center gap-2 text-[12px] text-ink">
              <input
                type="checkbox"
                checked={keepBgm}
                onChange={(e) => setKeepBgm(e.target.checked)}
                className="h-4 w-4 rounded border-line"
              />
              保留原视频背景音/环境音
            </label>
            {keepBgm && (
              <div className="flex items-center gap-2 text-[11.5px] text-ink-muted">
                <span>原声音量 {Math.round(originalVolume * 100)}%</span>
                <input
                  type="range"
                  min={0}
                  max={0.6}
                  step={0.05}
                  value={originalVolume}
                  onChange={(e) => setOriginalVolume(Number(e.target.value))}
                  className="w-24 accent-current"
                />
              </div>
            )}
          </div>

          {activeTask && (
            <div className="space-y-2 rounded-lg border border-line bg-app-surface-2 p-3">
              <div className="flex items-center justify-between text-[12px]">
                <span className="font-medium text-ink">
                  {STAGE_LABEL[activeTask.stage] || activeTask.stage}
                </span>
                <span className="font-mono text-ink-muted">{activeTask.progress}%</span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
                <div
                  className="h-full bg-ink transition-all"
                  style={{ width: `${Math.min(100, Math.max(0, activeTask.progress))}%` }}
                />
              </div>
              {activeTask.error && (
                <div className="text-[11.5px] text-bad">{activeTask.error}</div>
              )}
              {activeTask.status === 'completed' && (
                <div className="space-y-2 pt-1">
                  <video
                    src={ttsApi.videoDubVideoUrl(activeTask.id)}
                    controls
                    className="max-h-56 w-full rounded border border-line bg-black"
                  />
                  <a
                    href={ttsApi.videoDubVideoUrl(activeTask.id, true)}
                    className="inline-flex items-center gap-1 rounded border border-line bg-app-surface px-2.5 py-1 text-[11.5px] text-ink hover:bg-app-surface-3"
                  >
                    <Download className="h-3.5 w-3.5" />
                    下载译制成片
                  </a>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-line bg-app-surface px-5 py-3">
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
          <Button
            size="sm"
            disabled={
              submitting ||
              !mediaPath ||
              !voiceId ||
              activeTask?.status === 'queued' ||
              activeTask?.status === 'processing'
            }
            onClick={() => void handleSubmit()}
          >
            {submitting ||
            activeTask?.status === 'queued' ||
            activeTask?.status === 'processing' ? (
              <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
            ) : (
              <Film className="mr-1 h-3.5 w-3.5" />
            )}
            开始译制配音
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
