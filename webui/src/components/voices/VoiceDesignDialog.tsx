import { useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Check, Copy, Loader2, Play, Save, Sparkles } from 'lucide-react'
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
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import type {
  TtsVoice,
  TtsVoiceDesignPreset,
  TtsVoiceDesignPreview,
} from '@/types/tts'

interface VoiceDesignDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated?: (voice: TtsVoice) => void
}

export function VoiceDesignDialog({
  open,
  onOpenChange,
  onCreated,
}: VoiceDesignDialogProps) {
  const queryClient = useQueryClient()
  const [presets, setPresets] = useState<TtsVoiceDesignPreset[]>([])
  const [description, setDescription] = useState('')
  const [sampleText, setSampleText] = useState('')
  const [gender, setGender] = useState('auto')
  const [age, setAge] = useState('auto')
  const [pitchShift, setPitchShift] = useState(0)
  const [speed, setSpeed] = useState('1')
  const [voiceName, setVoiceName] = useState('')
  const [preview, setPreview] = useState<TtsVoiceDesignPreview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [showApiTip, setShowApiTip] = useState(false)
  const [copiedApi, setCopiedApi] = useState(false)
  const audioRef = useRef<HTMLAudioElement>(null)

  useEffect(() => {
    if (!open) return
    void ttsApi
      .designPresets()
      .then((res) => {
        const list = res.data.presets || []
        setPresets(list)
        if (!sampleText && res.data.default_sample_text) {
          setSampleText(res.data.default_sample_text)
        }
      })
      .catch(() => {})
  }, [open])

  const previewUrl = useMemo(
    () => (preview ? ttsApi.designPreviewAudioUrl(preview.preview_id) : ''),
    [preview],
  )

  useEffect(() => {
    if (!previewUrl || !audioRef.current) return
    void audioRef.current.play().catch(() => {})
  }, [previewUrl])

  const applyPreset = (preset: TtsVoiceDesignPreset) => {
    setDescription(preset.description)
    setGender(preset.gender)
    setAge(preset.age)
    setPitchShift(preset.pitch_shift)
    setSpeed(String(preset.speed))
    setSampleText(preset.sample_text)
    if (!voiceName.trim()) setVoiceName(preset.label)
    setPreview(null)
  }

  const handlePreview = async () => {
    const clean = description.trim()
    if (clean.length < 2) {
      toast.info('请先输入音色描述，或点击上方预设标签')
      return
    }
    setPreviewing(true)
    try {
      const { data } = await ttsApi.designPreview({
        description: clean,
        sample_text: sampleText.trim() || undefined,
        gender,
        age,
        pitch_shift: pitchShift,
        speed: Number(speed) || 1.0,
      })
      setPreview(data)
      toast.success('定制音色试听已生成')
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setPreviewing(false)
    }
  }

  const handleSave = async () => {
    const name = voiceName.trim()
    if (!name) {
      toast.info('请给新音色起个名字')
      return
    }
    if (!preview && description.trim().length < 2) {
      toast.info('请先输入音色描述并生成试听')
      return
    }
    setSaving(true)
    try {
      const { data } = await ttsApi.designSave({
        name,
        description: description.trim(),
        sample_text: sampleText.trim() || undefined,
        gender,
        age,
        pitch_shift: pitchShift,
        speed: Number(speed) || 1.0,
        preview_id: preview?.preview_id || undefined,
      })
      await queryClient.invalidateQueries({ queryKey: ['ttsStatus'] })
      await queryClient.invalidateQueries({ queryKey: ['ttsVoices'] })
      toast.success(`已保存新音色「${data.name}」`)
      onCreated?.(data)
      onOpenChange(false)
      setPreview(null)
      setVoiceName('')
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const origin = typeof window !== 'undefined' ? window.location.origin : 'http://127.0.0.1:8080'
  const curlSnippet = `curl ${origin}/v1/audio/speech -H "Content-Type: application/json" -d '{"model":"cosyvoice3","voice":"${voiceName.trim() || 'alloy'}","input":"你好，这是本地音色库接口测试。"}' --output speech.mp3`

  const copyApi = async () => {
    try {
      await navigator.clipboard.writeText(curlSnippet)
      setCopiedApi(true)
      toast.success('已复制 OpenAI 兼容调用示例')
      window.setTimeout(() => setCopiedApi(false), 1800)
    } catch {
      toast.error('复制失败，请手动复制')
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] max-w-2xl flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b border-line px-5 py-4">
          <DialogTitle className="flex items-center gap-2 text-[15px] text-ink">
            <Sparkles className="h-4 w-4 text-ink" />
            文本捏音色（Voice Design）
          </DialogTitle>
          <DialogDescription className="text-[12px] text-ink-muted">
            无需准备参考音频，直接用文字描述声音特征（性别、年龄、气质、语速），即可试听并保存为专属音色。
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {/* 预设灵感 */}
          {presets.length > 0 && (
            <div>
              <div className="mb-1.5 text-[11.5px] font-medium text-ink-secondary">
                快速灵感预设
              </div>
              <div className="flex flex-wrap gap-1.5">
                {presets.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => applyPreset(preset)}
                    className="rounded-md border border-line bg-app-surface-2 px-2.5 py-1 text-[11.5px] text-ink hover:bg-app-surface-3"
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* 描述 */}
          <div>
            <label className="mb-1.5 block text-[11.5px] font-medium text-ink-secondary">
              音色描述
            </label>
            <textarea
              value={description}
              onChange={(e) => {
                setDescription(e.target.value)
                setPreview(null)
              }}
              rows={2}
              placeholder="例如：35岁沉稳男性播音员，嗓音低沉有磁性，吐字清晰有力，节奏从容"
              className="w-full rounded-md border border-line bg-app-surface-2 px-3 py-2 text-[12.5px] text-ink outline-none placeholder:text-ink-faint focus:border-ink"
            />
          </div>

          {/* 参数微调 */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div>
              <span className="mb-1 block text-[11.5px] text-ink-muted">性别倾向</span>
              <Select
                value={gender}
                onValueChange={(v) => {
                  setGender(v)
                  setPreview(null)
                }}
              >
                <SelectTrigger className="h-8 bg-app-surface-2 text-[12px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="auto">自动识别</SelectItem>
                  <SelectItem value="male">男声</SelectItem>
                  <SelectItem value="female">女声</SelectItem>
                  <SelectItem value="child">童声</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div>
              <span className="mb-1 block text-[11.5px] text-ink-muted">年龄感</span>
              <Select
                value={age}
                onValueChange={(v) => {
                  setAge(v)
                  setPreview(null)
                }}
              >
                <SelectTrigger className="h-8 bg-app-surface-2 text-[12px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="auto">自动识别</SelectItem>
                  <SelectItem value="child">儿童</SelectItem>
                  <SelectItem value="young">青年</SelectItem>
                  <SelectItem value="mature">成熟</SelectItem>
                  <SelectItem value="elder">长者</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div>
              <span className="mb-1 block text-[11.5px] text-ink-muted">
                音高微调 ({pitchShift > 0 ? `+${pitchShift}` : pitchShift} 半音)
              </span>
              <input
                type="range"
                min={-4}
                max={4}
                step={0.5}
                value={pitchShift}
                onChange={(e) => {
                  setPitchShift(Number(e.target.value))
                  setPreview(null)
                }}
                className="mt-2 w-full accent-current"
              />
            </div>

            <div>
              <span className="mb-1 block text-[11.5px] text-ink-muted">默认语速</span>
              <Select
                value={speed}
                onValueChange={(v) => {
                  setSpeed(v)
                  setPreview(null)
                }}
              >
                <SelectTrigger className="h-8 bg-app-surface-2 text-[12px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="0.85">0.85x 缓慢</SelectItem>
                  <SelectItem value="0.95">0.95x 从容</SelectItem>
                  <SelectItem value="1">1.0x 标准</SelectItem>
                  <SelectItem value="1.08">1.08x 轻快</SelectItem>
                  <SelectItem value="1.2">1.2x 偏快</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          {/* 试听文本 */}
          <div>
            <label className="mb-1.5 block text-[11.5px] font-medium text-ink-secondary">
              试听文案（也会作为新音色的参考文本）
            </label>
            <textarea
              value={sampleText}
              onChange={(e) => {
                setSampleText(e.target.value)
                setPreview(null)
              }}
              rows={2}
              maxLength={200}
              className="w-full rounded-md border border-line bg-app-surface-2 px-3 py-2 text-[12.5px] text-ink outline-none focus:border-ink"
            />
          </div>

          {/* 试听结果 */}
          {preview && (
            <div className="space-y-2 rounded-lg border border-good/25 bg-good-soft/30 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
                <span className="font-medium text-good">试听已生成 · {preview.duration} 秒</span>
                <div className="flex flex-wrap gap-1.5 text-[10.5px] text-ink-secondary">
                  <span className="rounded bg-app-surface px-1.5 py-0.5">
                    性别: {preview.profile.gender}
                  </span>
                  <span className="rounded bg-app-surface px-1.5 py-0.5">
                    音高: {preview.profile.pitch_shift}
                  </span>
                  <span className="rounded bg-app-surface px-1.5 py-0.5">
                    语速: {preview.profile.speed}x
                  </span>
                  <span className="rounded bg-app-surface px-1.5 py-0.5">
                    EQ: {preview.profile.eq_preset}
                  </span>
                </div>
              </div>
              <audio ref={audioRef} src={previewUrl} controls className="h-8 w-full" />
            </div>
          )}

          {/* OpenAI API 提示 */}
          <div className="rounded-lg border border-line bg-app-surface-2 p-2.5">
            <button
              type="button"
              onClick={() => setShowApiTip((v) => !v)}
              className="flex w-full items-center justify-between text-left text-[11.5px] font-medium text-ink-secondary hover:text-ink"
            >
              <span>OpenAI 兼容本地 TTS 接口（/v1/audio/speech）</span>
              <span className="text-[11px] text-ink-muted">{showApiTip ? '收起' : '展开示例'}</span>
            </button>
            {showApiTip && (
              <div className="mt-2 space-y-2">
                <pre className="overflow-x-auto rounded border border-line bg-app-surface p-2 font-mono text-[10.5px] text-ink-secondary">
                  {curlSnippet}
                </pre>
                <Button variant="outline" size="sm" onClick={() => void copyApi()} className="h-7 text-[11px]">
                  {copiedApi ? <Check className="mr-1 h-3 w-3 text-good" /> : <Copy className="mr-1 h-3 w-3" />}
                  {copiedApi ? '已复制' : '复制调用命令'}
                </Button>
              </div>
            )}
          </div>
        </div>

        {/* 底部操作栏 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-app-surface px-5 py-3">
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <input
              type="text"
              value={voiceName}
              onChange={(e) => setVoiceName(e.target.value)}
              placeholder="输入新音色名称…"
              maxLength={40}
              className="h-8 min-w-[160px] flex-1 rounded-md border border-line bg-app-surface-2 px-2.5 text-[12px] text-ink outline-none focus:border-ink"
            />
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={previewing || saving}
              onClick={() => void handlePreview()}
            >
              {previewing ? (
                <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="mr-1 h-3.5 w-3.5" />
              )}
              {previewing ? '生成中…' : '生成试听'}
            </Button>
            <Button
              size="sm"
              disabled={saving || previewing || !voiceName.trim()}
              onClick={() => void handleSave()}
            >
              {saving ? (
                <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="mr-1 h-3.5 w-3.5" />
              )}
              {saving ? '保存中…' : '保存到音色库'}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
