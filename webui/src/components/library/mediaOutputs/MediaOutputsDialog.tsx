import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AudioLines, Captions, Sparkles, Type, Wand2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { formatBytes, formatEta } from '@/lib/format'
import { getApiErrorMessage } from '@/lib/apiError'
import { textExtractApi } from '@/lib/api'
import type { AudioExtractTarget } from '@/types/audioExtract'
import { TtsDialog } from '../tts/TtsDialog'
import { useAudioOutputs } from './useAudioOutputs'
import { useSubtitleOutputs } from './useSubtitleOutputs'
import { useTextOutputs } from './useTextOutputs'
import { useTtsOutputs } from './useTtsOutputs'
import type { PanelMeta, PanelView } from './types'

type Tab = 'audio' | 'text' | 'subtitle' | 'tts'

interface MediaOutputsDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 字幕接口用的路径（data/… 或 dy/media/… 都可） */
  path: string
  /** 音频与文字共用的来源标识 */
  target: AudioExtractTarget
  /** 纯音频素材：没有「音频」卡，默认落在「文字」 */
  audioOnly?: boolean
  title?: string
  /** 素材平台与原始链接：YouTube 视频在字幕页签里多一块平台原字幕 */
  platform?: string
  url?: string
  /** 任一产出完成或有变化时回调，供列表刷新 */
  onFinished?: () => void
}

const META_COLORS: Record<PanelMeta['tone'], string> = {
  has: 'text-good',
  busy: 'text-warn',
  idle: 'text-ink-faint',
}

export function MediaOutputsDialog({
  open,
  onOpenChange,
  path,
  target,
  audioOnly = false,
  title,
  platform,
  url,
  onFinished,
}: MediaOutputsDialogProps) {
  const { t } = useTranslation('library')
  const [tab, setTab] = useState<Tab>(audioOnly ? 'text' : 'audio')
  const [narrateOpen, setNarrateOpen] = useState(false)
  const [narrateText, setNarrateText] = useState('')
  const [narrateError, setNarrateError] = useState('')
  const [ttsOpen, setTtsOpen] = useState(false)
  const autoRef = useRef(false)

  const close = () => onOpenChange(false)
  const audio = useAudioOutputs({
    target,
    open,
    audioOnly,
    visible: tab === 'audio',
    onClose: close,
    onFinished,
  })
  const text = useTextOutputs({ path, target, open, onClose: close, onFinished })
  const subtitle = useSubtitleOutputs({
    path,
    open,
    audioOnly,
    platform,
    url,
    onClose: close,
    onFinished,
  })
  const tts = useTtsOutputs({
    target,
    open,
    visible: tab === 'tts',
    onClose: close,
    onCompose: () => setTtsOpen(true),
  })

  useEffect(() => {
    if (!open) {
      autoRef.current = false
      return
    }
    setTab(audioOnly ? 'text' : 'audio')
  }, [open, audioOnly])

  const panels: Record<Tab, PanelView> = { audio, text, subtitle, tts }
  const allLoaded = audio.loaded && text.loaded && subtitle.loaded && tts.loaded
  useEffect(() => {
    if (!open || autoRef.current || !allLoaded) return
    autoRef.current = true
    const preferred: Tab = !audioOnly && audio.meta.tone === 'has'
      ? 'audio'
      : text.meta.tone === 'has'
        ? 'text'
        : subtitle.meta.tone === 'has'
          ? 'subtitle'
          : tts.meta.tone === 'has'
            ? 'tts'
            : audioOnly
              ? 'text'
              : 'audio'
    setTab(preferred)
  }, [open, audioOnly, allLoaded, audio.meta.tone, text.meta.tone, subtitle.meta.tone, tts.meta.tone])

  const openNarrate = async () => {
    setNarrateError('')
    try {
      const response = await textExtractApi.file(target)
      const content = response.data.content || ''
      if (!content.trim()) {
        setNarrateError(t('tts.compose.fillEmpty'))
        return
      }
      setNarrateText(content)
      setNarrateOpen(true)
    } catch (error) {
      setNarrateError(getApiErrorMessage(error))
    }
  }

  const active = panels[tab]
  const inspect = audio.inspect ?? text.inspect
  const duration = inspect?.duration ?? subtitle.status?.duration ?? 0
  const size = inspect?.size ?? 0
  const facts = [
    duration > 0 ? formatEta(duration) : '',
    size > 0 ? formatBytes(size) : '',
    t(audioOnly ? 'mediaOutputs.kind.audio' : 'mediaOutputs.kind.video'),
  ]
    .filter(Boolean)
    .join(' · ')
  const sourceName =
    title ||
    inspect?.title ||
    inspect?.filename ||
    subtitle.status?.path.split('/').pop() ||
    path.split('/').pop() ||
    ''

  const tabs: { id: Tab; icon: typeof AudioLines; label: string }[] = [
    { id: 'audio', icon: AudioLines, label: t('mediaOutputs.tab.audio') },
    { id: 'text', icon: Type, label: t('mediaOutputs.tab.text') },
    { id: 'subtitle', icon: Captions, label: t('mediaOutputs.tab.subtitle') },
    { id: 'tts', icon: Sparkles, label: t('mediaOutputs.tab.tts') },
  ].filter((item) => !audioOnly || item.id !== 'audio') as {
    id: Tab
    icon: typeof AudioLines
    label: string
  }[]

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex w-full max-w-[560px] flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b border-line px-5 py-3.5">
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            <Wand2 className="h-4 w-4 text-ink-secondary" />
            {t('mediaOutputs.title')}
          </DialogTitle>
          <div className="flex min-w-0 items-baseline gap-2 pr-8">
            <DialogDescription
              className="min-w-0 truncate text-[11.5px] text-ink-secondary"
              title={sourceName}
            >
              {sourceName}
            </DialogDescription>
            {facts && <span className="num flex-none text-[10.5px] text-ink-muted">{facts}</span>}
          </div>
        </DialogHeader>

        {audio.element}

        <div
          className={cn(
            'grid gap-2 px-4 pb-3.5 pt-3',
            audioOnly ? 'grid-cols-3' : 'grid-cols-4',
          )}
        >
          {tabs.map(({ id, icon: Icon, label }) => {
            const meta = panels[id].meta
            const selected = tab === id
            return (
              <button
                key={id}
                type="button"
                onClick={() => setTab(id)}
                aria-pressed={selected}
                className={cn(
                  'flex items-center gap-2 rounded-[10px] border bg-app-surface px-2 py-2 text-left transition-colors',
                  selected
                    ? 'border-ink bg-app-surface-2 ring-1 ring-ink'
                    : 'border-line hover:border-line-strong hover:bg-app-surface-2',
                )}
              >
                <span
                  className={cn(
                    'grid flex-none place-items-center rounded-[7px]',
                    tabs.length > 3 ? 'h-6 w-6' : 'h-[26px] w-[26px]',
                    selected
                      ? 'bg-ink text-app-surface'
                      : 'bg-app-surface-3 text-ink-secondary',
                  )}
                >
                  <Icon className="h-3.5 w-3.5" />
                </span>
                <span className="flex min-w-0 flex-col gap-[1px]">
                  <span className="truncate text-[12px] font-semibold leading-[1.35] text-ink">
                    {label}
                  </span>
                  <span
                    className={cn(
                      'flex items-center gap-1 truncate text-[10px]',
                      META_COLORS[meta.tone],
                    )}
                  >
                    {meta.tone !== 'idle' && (
                      <span className="h-1 w-1 flex-none rounded-full bg-current" />
                    )}
                    <span className="truncate">{meta.text}</span>
                  </span>
                </span>
              </button>
            )
          })}
        </div>

        <div className="flex max-h-[min(400px,50vh)] min-h-[218px] flex-col gap-4 overflow-y-auto px-5 pb-4 pt-3.5">
          {active.body}
        </div>

        <div className="flex items-center gap-2 border-t border-line bg-app-surface px-5 py-3">
          {tab === 'text' && text.meta.tone === 'has' && (
            <Button
              variant="ghost"
              size="sm"
              className="h-8 gap-1.5 px-2 text-[12px]"
              title={t('tts.compose.fill')}
              onClick={() => void openNarrate()}
            >
              <AudioLines className="h-3.5 w-3.5" />
              {t('mediaOutputs.narrate')}
            </Button>
          )}
          {narrateError && (
            <span className="min-w-0 flex-1 truncate text-[10.5px] text-bad">{narrateError}</span>
          )}
          {active.footer}
        </div>
      </DialogContent>

      <TtsDialog
        open={narrateOpen}
        onOpenChange={setNarrateOpen}
        path={path}
        target={target}
        title={sourceName}
        initialText={narrateText}
      />

      <TtsDialog
        open={ttsOpen}
        onOpenChange={setTtsOpen}
        path={path}
        target={target}
        title={sourceName}
        onFinished={onFinished}
      />
    </Dialog>
  )
}
