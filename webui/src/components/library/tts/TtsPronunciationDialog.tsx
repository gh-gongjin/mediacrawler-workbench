import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { BookOpen, Check, Loader2, Plus, Trash2, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { TtsPronunciation } from '@/types/tts'
import { ErrorNote, HintBox } from '../mediaOutputs/PanelBits'

interface TtsPronunciationDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  voiceId: string
  voiceName: string
  sampleText?: string
}

type Scope = 'global' | 'voice'

export function TtsPronunciationDialog({
  open,
  onOpenChange,
  voiceId,
  voiceName,
  sampleText,
}: TtsPronunciationDialogProps) {
  const { t } = useTranslation('library')
  const queryClient = useQueryClient()

  const [fromText, setFromText] = useState('')
  const [toText, setToText] = useState('')
  const [scope, setScope] = useState<Scope>('global')
  const [testText, setTestText] = useState('')
  const [actionError, setActionError] = useState('')

  useEffect(() => {
    if (!open) return
    setActionError('')
    setFromText('')
    setToText('')
    setScope('global')
    setTestText((sampleText || '').slice(0, 5000))
  }, [open, sampleText])

  const entriesQuery = useQuery({
    queryKey: ['tts', 'pronunciations', voiceId],
    queryFn: async () => (await ttsApi.pronunciations(voiceId)).data.entries,
    enabled: open,
  })
  const entries = useMemo(() => entriesQuery.data ?? [], [entriesQuery.data])
  const globalEntries = entries.filter((entry) => !entry.voice_id)
  const voiceEntries = entries.filter((entry) => entry.voice_id)

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['tts', 'pronunciations'] })
  }

  const addMutation = useMutation({
    mutationFn: async () =>
      (
        await ttsApi.createPronunciation({
          from: fromText.trim(),
          to: toText.trim(),
          voice_id: scope === 'voice' ? voiceId : '',
        })
      ).data,
    onSuccess: () => {
      setActionError('')
      setFromText('')
      setToText('')
      invalidate()
    },
    onError: (error) => setActionError(getApiErrorMessage(error)),
  })

  const toggleMutation = useMutation({
    mutationFn: async (entry: TtsPronunciation) =>
      (await ttsApi.updatePronunciation(entry.id, { enabled: !entry.enabled })).data,
    onSuccess: (entry) => {
      setActionError('')
      queryClient.setQueryData<TtsPronunciation[]>(
        ['tts', 'pronunciations', voiceId],
        (current) =>
          current?.map((item) => (item.id === entry.id ? entry : item)) ?? current,
      )
      invalidate()
    },
    onError: (error) => setActionError(getApiErrorMessage(error)),
  })

  const deleteMutation = useMutation({
    mutationFn: async (entry: TtsPronunciation) =>
      ttsApi.deletePronunciation(entry.id),
    onSuccess: (_response, entry) => {
      setActionError('')
      queryClient.setQueryData<TtsPronunciation[]>(
        ['tts', 'pronunciations', voiceId],
        (current) => current?.filter((item) => item.id !== entry.id) ?? current,
      )
      invalidate()
    },
    onError: (error) => setActionError(getApiErrorMessage(error)),
  })

  const testMutation = useMutation({
    mutationFn: async () => (await ttsApi.testPronunciation(testText, voiceId)).data,
    onError: (error) => setActionError(getApiErrorMessage(error)),
  })

  const canAdd = Boolean(fromText.trim()) && fromText.trim() !== toText.trim()

  const renderEntry = (entry: TtsPronunciation) => (
    <li
      key={entry.id}
      className={cn(
        'flex items-center gap-2 rounded-lg border px-2 py-1.5',
        entry.enabled ? 'border-line bg-app-surface' : 'border-line bg-app-surface-2 opacity-70',
      )}
    >
      <button
        type="button"
        role="switch"
        aria-checked={entry.enabled}
        aria-label={t('tts.pron.enable')}
        onClick={() => toggleMutation.mutate(entry)}
        className={cn(
          'grid h-4 w-4 flex-none place-items-center rounded border transition-colors',
          entry.enabled
            ? 'border-ink bg-ink text-app-surface'
            : 'border-line-strong bg-app-surface text-transparent',
        )}
      >
        <Check className="h-2.5 w-2.5" />
      </button>
      <span className="min-w-0 flex-1 truncate text-[12px] text-ink">
        <span className="font-medium">{entry.from}</span>
        <span className="mx-1 text-ink-faint">→</span>
        <span className={cn(!entry.to && 'italic text-ink-muted')}>
          {entry.to || t('tts.pron.emptyTo')}
        </span>
      </span>
      <span className="flex-none rounded-[5px] bg-app-surface-3 px-1.5 py-0.5 text-[10px] text-ink-muted">
        {entry.voice_id ? voiceName || t('tts.pron.scopeVoice') : t('tts.pron.scopeGlobal')}
      </span>
      <button
        type="button"
        aria-label={t('tts.pron.delete')}
        disabled={deleteMutation.isPending}
        onClick={() => deleteMutation.mutate(entry)}
        className="grid h-6 w-6 flex-none place-items-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-bad disabled:opacity-50"
      >
        <Trash2 className="h-3 w-3" />
      </button>
    </li>
  )

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="flex w-full max-w-[600px] flex-col gap-0 overflow-hidden p-0"
        hideCloseButton
      >
        <DialogHeader className="flex-row items-start justify-between gap-3 border-b border-line px-5 py-3.5">
          <div className="min-w-0">
            <DialogTitle className="flex items-center gap-2 text-[15px]">
              <BookOpen className="h-4 w-4 text-ink-secondary" />
              {t('tts.pron.title')}
            </DialogTitle>
            <DialogDescription className="mt-0.5 truncate text-[11.5px] text-ink-secondary">
              {t('tts.pron.subtitle')}
            </DialogDescription>
          </div>
          <button
            type="button"
            aria-label={t('tts.close')}
            onClick={() => onOpenChange(false)}
            className="rounded-md p-1 text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </DialogHeader>

        <div className="flex max-h-[min(560px,68vh)] flex-col gap-3 overflow-y-auto px-5 pb-4 pt-3.5">
          <div className="flex flex-col gap-2 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <input
                value={fromText}
                maxLength={100}
                placeholder={t('tts.pron.fromPlaceholder')}
                onChange={(event) => setFromText(event.target.value)}
                className="h-8 min-w-[110px] flex-1 rounded-md border border-line bg-app-surface px-2 text-[12px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong focus:ring-2 focus:ring-ink/10"
              />
              <span className="flex-none text-[11px] text-ink-muted">{t('tts.pron.readAs')}</span>
              <input
                value={toText}
                maxLength={200}
                placeholder={t('tts.pron.toPlaceholder')}
                onChange={(event) => setToText(event.target.value)}
                className="h-8 min-w-[110px] flex-1 rounded-md border border-line bg-app-surface px-2 text-[12px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong focus:ring-2 focus:ring-ink/10"
              />
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setScope('global')}
                className={cn(
                  'inline-flex h-6 items-center rounded-md border px-2 text-[10.5px] transition-colors',
                  scope === 'global'
                    ? 'border-ink bg-app-surface font-semibold text-ink'
                    : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                )}
              >
                {t('tts.pron.scopeGlobal')}
              </button>
              <button
                type="button"
                onClick={() => setScope('voice')}
                disabled={!voiceId}
                className={cn(
                  'inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[10.5px] transition-colors disabled:cursor-not-allowed disabled:opacity-45',
                  scope === 'voice'
                    ? 'border-ink bg-app-surface font-semibold text-ink'
                    : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                )}
              >
                {t('tts.pron.scopeVoice')}
                {voiceName && <span className="max-w-[90px] truncate">· {voiceName}</span>}
              </button>
              <Button
                size="sm"
                className="ml-auto h-7 gap-1 px-2.5 text-[11.5px]"
                disabled={!canAdd || addMutation.isPending}
                onClick={() => addMutation.mutate()}
              >
                {addMutation.isPending ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <Plus className="h-3 w-3" />
                )}
                {t('tts.pron.add')}
              </Button>
            </div>
            <p className="text-[10px] leading-[1.6] text-ink-faint">{t('tts.pron.addHint')}</p>
          </div>

          {entriesQuery.isPending && (
            <div className="flex items-center gap-2 py-4 text-[11.5px] text-ink-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              {t('tts.pron.loading')}
            </div>
          )}

          {entriesQuery.isError && <ErrorNote>{getApiErrorMessage(entriesQuery.error)}</ErrorNote>}

          {!entriesQuery.isPending && !entriesQuery.isError && entries.length === 0 && (
            <p className="py-3 text-center text-[11.5px] text-ink-muted">{t('tts.pron.empty')}</p>
          )}

          {voiceEntries.length > 0 && (
            <section className="flex flex-col gap-1.5">
              <span className="text-[11px] font-semibold text-ink-secondary">
                {t('tts.pron.voiceSection', { name: voiceName || t('tts.pron.scopeVoice') })}
              </span>
              <ul className="flex flex-col gap-1">{voiceEntries.map(renderEntry)}</ul>
            </section>
          )}

          {globalEntries.length > 0 && (
            <section className="flex flex-col gap-1.5">
              <span className="text-[11px] font-semibold text-ink-secondary">
                {t('tts.pron.globalSection')}
              </span>
              <ul className="flex flex-col gap-1">{globalEntries.map(renderEntry)}</ul>
            </section>
          )}

          <section className="flex flex-col gap-1.5 border-t border-line pt-3">
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-[11px] font-semibold text-ink-secondary">
                {t('tts.pron.testLabel')}
              </span>
              <button
                type="button"
                disabled={!testText.trim() || testMutation.isPending}
                onClick={() => testMutation.mutate()}
                className="inline-flex items-center gap-1 text-[10.5px] text-ink-secondary transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
              >
                {testMutation.isPending ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <BookOpen className="h-3 w-3" />
                )}
                {t('tts.pron.test')}
              </button>
            </div>
            <textarea
              value={testText}
              maxLength={5000}
              rows={2}
              placeholder={t('tts.pron.testPlaceholder')}
              onChange={(event) => setTestText(event.target.value)}
              className="w-full resize-none rounded-lg border border-line bg-app-surface px-2.5 py-2 text-[12px] leading-[1.7] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong focus:ring-2 focus:ring-ink/10"
            />
            {testMutation.data && (
              <div className="rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
                <div className="text-[10px] font-semibold text-ink-muted">
                  {t('tts.pron.testResult')}
                </div>
                <p className="mt-0.5 break-words text-[12px] leading-[1.7] text-ink">
                  {testMutation.data.result || t('tts.pron.testNoChange')}
                </p>
                {testMutation.data.hits.length > 0 && (
                  <p className="num mt-1 text-[10px] text-ink-muted">
                    {testMutation.data.hits
                      .map((hit) => `${hit.from} → ${hit.to || t('tts.pron.emptyTo')} ×${hit.count}`)
                      .join(' · ')}
                  </p>
                )}
              </div>
            )}
            <HintBox>{t('tts.pron.testHint')}</HintBox>
          </section>

          {actionError && <ErrorNote>{actionError}</ErrorNote>}
        </div>
      </DialogContent>
    </Dialog>
  )
}
