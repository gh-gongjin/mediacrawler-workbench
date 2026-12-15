import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AudioLines, Copy, Loader2, Sparkles, Star } from 'lucide-react'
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
import { useAddPoolItem } from '@/hooks/useKnowledge'
import { knowledgeApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { useVoiceDubHandoffStore } from '@/store/voiceDubHandoffStore'
import type { KBIdeaRef } from '@/types/knowledge'

export interface OutlinePayload {
  title: string
  hook?: string
  refs: KBIdeaRef[]
  score?: number
  creator?: string
  platform?: string
  steps?: { step: number; text: string }[]
}

interface IdeaDialogProps {
  payload: OutlinePayload | null
  onClose: () => void
  onGoVoices?: () => void
}

export function IdeaDialog({ payload, onClose, onGoVoices }: IdeaDialogProps) {
  const { t } = useTranslation('knowledge')
  const addPool = useAddPoolItem()
  const [saving, setSaving] = useState(false)
  const [generatingScript, setGeneratingScript] = useState(false)
  const [scriptText, setScriptText] = useState('')

  useEffect(() => {
    setScriptText('')
  }, [payload?.title])

  const steps = payload?.steps?.length
    ? payload.steps
    : [
        { step: 1, text: t('idea.defaultStep1') },
        { step: 2, text: t('idea.defaultStep2') },
        { step: 3, text: t('idea.defaultStep3') },
      ]

  const outlineText = () => {
    if (!payload) return ''
    const lines = [
      `# ${payload.title}`,
      '',
      `${t('idea.hookLabel')}：${payload.hook || t('idea.hookMissing')}`,
      '',
      `${t('idea.structLabel')}：`,
      ...steps.map((item) => `${item.step}. ${item.text}`),
    ]
    if (payload.refs.length) {
      lines.push('', `${t('idea.refsLabel')}：`)
      lines.push(...payload.refs.map((ref) => `- ${ref.title || ref.content_id}`))
    }
    return lines.join('\n')
  }

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(outlineText())
      toast.success(t('idea.copied'))
    } catch {
      toast.error(t('idea.copyFailed'))
    }
  }

  const handleSave = async () => {
    if (!payload) return
    setSaving(true)
    try {
      await addPool.mutateAsync({
        title: payload.title,
        hook: payload.hook || '',
        creator: payload.creator || '',
        platform: payload.platform || '',
        score: payload.score,
        refs: payload.refs,
      })
      toast.success(t('idea.saved'))
      onClose()
    } catch {
      toast.error(t('idea.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={Boolean(payload)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-[520px] gap-3 p-5">
        <DialogHeader>
          <DialogTitle>{t('idea.title')}</DialogTitle>
          <DialogDescription>{t('idea.desc')}</DialogDescription>
        </DialogHeader>

        {payload && (
          <div className="space-y-2.5">
            <div>
              <span className="mb-1 block text-[11px] font-medium text-ink-secondary">
                {t('idea.topicLabel')}
              </span>
              <div className="rounded-md border border-line bg-app-surface-2 px-2.5 py-1.5 text-[12.5px] leading-5 text-ink">
                {payload.title}
              </div>
            </div>
            <div>
              <span className="mb-1 block text-[11px] font-medium text-ink-secondary">
                {t('idea.hookLabel')}
              </span>
              <div className="rounded-md border-l-2 border-info bg-info/5 px-2.5 py-1.5 text-[12px] leading-5 text-ink">
                {payload.hook || t('idea.hookMissing')}
              </div>
            </div>
            <div>
              <span className="mb-1 block text-[11px] font-medium text-ink-secondary">
                {t('idea.structLabel')}
              </span>
              <div className="space-y-1">
                {steps.map((item) => (
                  <div key={item.step} className="flex gap-2">
                    <span className="mt-0.5 flex h-4 w-4 flex-shrink-0 items-center justify-center rounded border border-line text-[9.5px] text-ink-muted">
                      {item.step}
                    </span>
                    <span className="text-[12px] leading-5 text-ink-secondary">
                      {item.text}
                    </span>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <span className="mb-1 block text-[11px] font-medium text-ink-secondary">
                {t('idea.refsLabel')}
              </span>
              <div className="flex flex-wrap gap-1">
                {payload.refs.length === 0 ? (
                  <span className="rounded border border-dashed border-line px-1.5 py-0.5 text-[10.5px] text-ink-faint">
                    {t('idea.noRefs')}
                  </span>
                ) : (
                  payload.refs.map((ref) => (
                    <span
                      key={ref.content_id}
                      className="rounded border border-line bg-app-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-secondary"
                    >
                      {ref.title || ref.content_id}
                    </span>
                  ))
                )}
              </div>
              <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
                {t('idea.footHint')}
              </p>
            </div>
            <div className="space-y-1.5 border-t border-line pt-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-medium text-ink-secondary">
                  口播配音脚本（AI 生成）
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={generatingScript}
                  className="h-7 gap-1 px-2.5 text-[11px]"
                  onClick={async () => {
                    if (!payload) return
                    setGeneratingScript(true)
                    try {
                      const res = await knowledgeApi.generateScript({
                        title: payload.title,
                        hook: payload.hook || '',
                        steps: steps.map((s) => s.text),
                        duration_sec: 60,
                      })
                      setScriptText(res.data.script)
                      toast.success('口播脚本已生成')
                    } catch (err) {
                      toast.error('生成脚本失败', { description: getApiErrorMessage(err) })
                    } finally {
                      setGeneratingScript(false)
                    }
                  }}
                >
                  {generatingScript ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Sparkles className="h-3 w-3" />
                  )}
                  {scriptText ? '重新生成脚本' : 'AI 生成口播脚本'}
                </Button>
              </div>
              {scriptText && (
                <div className="space-y-1.5">
                  <textarea
                    rows={5}
                    value={scriptText}
                    onChange={(e) => setScriptText(e.target.value)}
                    className="w-full resize-y rounded-lg border border-line bg-app-surface-2 px-2.5 py-2 text-[12px] leading-5 text-ink outline-none focus:border-line-strong focus:bg-app-surface"
                  />
                  {onGoVoices && (
                    <div className="flex justify-end">
                      <Button
                        type="button"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11px]"
                        onClick={() => {
                          useVoiceDubHandoffStore.getState().handoff({
                            title: payload.title,
                            text: scriptText.trim(),
                          })
                          onClose()
                          onGoVoices()
                        }}
                      >
                        <AudioLines className="h-3 w-3" />
                        发送到音色库配音
                      </Button>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        <DialogFooter className="gap-2">
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            {t('idea.cancel')}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void handleCopy()}
            className="gap-1"
          >
            <Copy className="h-3.5 w-3.5" />
            {t('idea.copy')}
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={saving}
            onClick={() => void handleSave()}
            className="gap-1"
          >
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Star className="h-3.5 w-3.5" />
            )}
            {t('idea.save')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
