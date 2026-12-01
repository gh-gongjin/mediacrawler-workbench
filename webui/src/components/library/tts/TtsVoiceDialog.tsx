import { useDeferredValue, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Check, FileAudio, Film, Loader2, Mic, Music2, Search, Upload } from 'lucide-react'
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
import { libraryApi, ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes, formatRecordDate } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { Material } from '@/types/library'
import type { TtsVoice } from '@/types/tts'
import { HintBox } from '../mediaOutputs/PanelBits'

interface TtsVoiceDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 当前素材的音视频路径；有这个就用素材的音轨截参考音频 */
  materialPath?: string
  /** 没有素材上下文的页面（如音色库）也能从素材库自己挑一条本地音视频 */
  allowMaterial?: boolean
  onCreated: (voice: TtsVoice) => void
}

type SourceMode = 'material' | 'file'

const ACCEPT = 'audio/*,video/*'

export function TtsVoiceDialog({
  open,
  onOpenChange,
  materialPath,
  allowMaterial = true,
  onCreated,
}: TtsVoiceDialogProps) {
  const { t, i18n } = useTranslation('library')
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [mode, setMode] = useState<SourceMode>('file')
  const [file, setFile] = useState<File | null>(null)
  const [picked, setPicked] = useState<Material | null>(null)
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search.trim())
  const [promptText, setPromptText] = useState('')
  const [error, setError] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    setName('')
    setFile(null)
    setPicked(null)
    setSearch('')
    setPromptText('')
    setError('')
    setMode(materialPath && allowMaterial ? 'material' : 'file')
  }, [open, materialPath, allowMaterial])

  const materialQuery = useQuery({
    queryKey: ['tts', 'voice-materials', deferredSearch],
    queryFn: async () => {
      const base = {
        local: 'yes',
        q: deferredSearch || undefined,
        sort: 'time' as const,
        page_size: 60,
      }
      const [videos, audios] = await Promise.all([
        libraryApi.getItems({ ...base, type: 'video' }),
        libraryApi.getItems({ ...base, type: 'audio' }),
      ])
      return [...videos.data.items, ...audios.data.items]
        .filter((item) => item.local && item.local_path)
        .sort((a, b) => (b.collected_at ?? 0) - (a.collected_at ?? 0))
        .slice(0, 60)
    },
    enabled: open && mode === 'material' && !materialPath,
  })

  const materials = materialQuery.data ?? []

  const mutation = useMutation({
    mutationFn: async () => {
      if (!name.trim()) throw new Error(t('tts.voice.nameRequired'))
      if (mode === 'material') {
        const sourcePath = materialPath || picked?.local_path
        if (!sourcePath) throw new Error(t('tts.voice.materialRequired'))
        return (await ttsApi.createVoice({ name: name.trim(), path: sourcePath, prompt_text: promptText })).data
      }
      if (!file) throw new Error(t('tts.voice.fileRequired'))
      return (await ttsApi.uploadVoice(file, name.trim(), promptText)).data
    },
    onSuccess: (voice) => {
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
      onCreated(voice)
      onOpenChange(false)
    },
    onError: (err) => setError(getApiErrorMessage(err)),
  })

  const busy = mutation.isPending

  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="flex w-full max-w-[460px] flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b border-line px-5 py-3.5">
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            <Mic className="h-4 w-4 text-ink-secondary" />
            {t('tts.voice.title')}
          </DialogTitle>
          <DialogDescription className="text-[11.5px] text-ink-secondary">
            {t('tts.voice.subtitle')}
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3.5 px-5 pb-4 pt-4">
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] font-semibold text-ink-secondary">
              {t('tts.voice.name')}
            </span>
            <Input
              value={name}
              maxLength={40}
              placeholder={t('tts.voice.namePlaceholder')}
              onChange={(event) => setName(event.target.value)}
              disabled={busy}
              className="h-8 text-[12.5px]"
            />
          </label>

          <div className="flex flex-col gap-1.5">
            <span className="text-[11px] font-semibold text-ink-secondary">
              {t('tts.voice.source')}
            </span>
            <div className={cn('grid gap-2', allowMaterial ? 'grid-cols-2' : 'grid-cols-1')}>
              {allowMaterial && (
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setMode('material')
                  setError('')
                }}
                className={cn(
                  'flex items-center gap-2 rounded-lg border px-2.5 py-2 text-left text-[12px] transition-colors',
                  mode === 'material'
                    ? 'border-ink bg-app-surface-2 text-ink'
                    : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                  busy && 'cursor-not-allowed opacity-50',
                )}
              >
                <FileAudio className="h-3.5 w-3.5 flex-none" />
                {materialPath ? t('tts.voice.fromMaterial') : t('tts.voice.fromLibrary')}
              </button>
              )}
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setMode('file')
                  setError('')
                }}
                className={cn(
                  'flex items-center gap-2 rounded-lg border px-2.5 py-2 text-left text-[12px] transition-colors',
                  mode === 'file'
                    ? 'border-ink bg-app-surface-2 text-ink'
                    : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                  busy && 'cursor-not-allowed opacity-50',
                )}
              >
                <Upload className="h-3.5 w-3.5 flex-none" />
                {t('tts.voice.fromFile')}
              </button>
            </div>
            {mode === 'file' ? (
              <div className="flex items-center gap-2">
                <input
                  ref={inputRef}
                  type="file"
                  accept={ACCEPT}
                  className="hidden"
                  onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 px-2.5 text-[11.5px]"
                  disabled={busy}
                  onClick={() => inputRef.current?.click()}
                >
                  <Upload className="h-3.5 w-3.5" />
                  {t('tts.voice.chooseFile')}
                </Button>
                <span className="min-w-0 truncate text-[11px] text-ink-muted">
                  {file ? file.name : t('tts.voice.noFile')}
                </span>
              </div>
            ) : materialPath ? (
              <p className="truncate text-[11px] text-ink-muted" title={materialPath}>
                {materialPath}
              </p>
            ) : (
              <div className="flex flex-col gap-1.5">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-ink-faint" />
                  <Input
                    value={search}
                    placeholder={t('tts.voice.searchMaterial')}
                    onChange={(event) => setSearch(event.target.value)}
                    disabled={busy}
                    className="h-7 pl-6 text-[11.5px]"
                  />
                </div>
                <div className="max-h-[172px] overflow-y-auto rounded-lg border border-line bg-app-surface p-1">
                  {materialQuery.isPending ? (
                    <p className="px-2 py-4 text-center text-[11px] text-ink-muted">
                      {t('tts.voice.loadingMaterials')}
                    </p>
                  ) : materialQuery.isError ? (
                    <p className="px-2 py-4 text-center text-[11px] text-bad">
                      {getApiErrorMessage(materialQuery.error)}
                    </p>
                  ) : materials.length === 0 ? (
                    <p className="px-2 py-4 text-center text-[11px] text-ink-muted">
                      {deferredSearch ? t('tts.voice.noMatch') : t('tts.voice.noLocalMedia')}
                    </p>
                  ) : (
                    materials.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        disabled={busy}
                        aria-pressed={picked?.id === item.id}
                        onClick={() => {
                          setPicked(item)
                          setError('')
                        }}
                        className={cn(
                          'flex w-full items-center gap-2 rounded-md px-1.5 py-1.5 text-left transition-colors',
                          picked?.id === item.id
                            ? 'bg-app-surface-2 ring-1 ring-inset ring-line-strong'
                            : 'hover:bg-app-surface-2',
                          busy && 'cursor-not-allowed opacity-50',
                        )}
                      >
                        <span className="flex h-6 w-6 flex-none items-center justify-center rounded bg-app-surface-3 text-ink-secondary">
                          {item.type === 'video' ? (
                            <Film className="h-3 w-3" />
                          ) : (
                            <Music2 className="h-3 w-3" />
                          )}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[12px] leading-4 text-ink">
                            {item.title || item.local_path}
                          </span>
                          <span className="block truncate text-[10px] leading-4 text-ink-muted">
                            {[
                              item.platform_label,
                              item.size ? formatBytes(item.size) : '',
                              formatRecordDate(item.collected_at, i18n.language),
                            ]
                              .filter(Boolean)
                              .join(' · ')}
                          </span>
                        </span>
                        {picked?.id === item.id && (
                          <Check className="h-3.5 w-3.5 flex-none text-ink-secondary" />
                        )}
                      </button>
                    ))
                  )}
                </div>
                {picked && (
                  <p className="truncate text-[10.5px] text-ink-muted" title={picked.local_path}>
                    {picked.local_path}
                  </p>
                )}
              </div>
            )}
          </div>

          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] font-semibold text-ink-secondary">
              {t('tts.voice.promptLabel')}
            </span>
            <textarea
              value={promptText}
              maxLength={2000}
              rows={2}
              placeholder={t('tts.voice.promptPlaceholder')}
              onChange={(event) => setPromptText(event.target.value)}
              disabled={busy}
              className="w-full resize-none rounded-lg border border-line bg-app-surface px-2.5 py-2 text-[12.5px] leading-5 text-ink placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10 disabled:bg-app-surface-2"
            />
          </label>

          <HintBox>{t('tts.voice.hint')}</HintBox>
          {error && <p className="text-[11px] leading-5 text-bad">{error}</p>}
        </div>

        <DialogFooter className="border-t border-line px-5 py-3">
          <Button
            variant="outline"
            size="sm"
            className="h-8 px-3 text-[12px]"
            disabled={busy}
            onClick={() => onOpenChange(false)}
          >
            {t('tts.cancel')}
          </Button>
          <Button
            size="sm"
            className="h-8 gap-1.5 px-3 text-[12px]"
            disabled={busy}
            onClick={() => mutation.mutate()}
          >
            {busy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Mic className="h-3.5 w-3.5" />
            )}
            {busy ? t('tts.voice.creating') : t('tts.voice.create')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
