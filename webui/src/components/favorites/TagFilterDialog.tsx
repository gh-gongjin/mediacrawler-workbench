import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Loader2, ShieldBan, Upload } from 'lucide-react'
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
import { Switch } from '@/components/ui/switch'
import { tagFilterApi, type TagFilterConfig } from '@/lib/workbenchExtensionsApi'
import { getApiErrorMessage } from '@/lib/apiError'

interface TagFilterDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onSaved?: (config: TagFilterConfig) => void
}

export function TagFilterDialog({ open, onOpenChange, onSaved }: TagFilterDialogProps) {
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [enabled, setEnabled] = useState(true)
  const [matchTitle, setMatchTitle] = useState(true)
  const [strongEnabled, setStrongEnabled] = useState(false)
  const [rulesText, setRulesText] = useState('')
  const [strongRulesText, setStrongRulesText] = useState('')
  const [invalidRules, setInvalidRules] = useState<string[]>([])
  const [aliases, setAliases] = useState<Record<string, string[]>>({})
  const [tagTranslations, setTagTranslations] = useState<Record<string, string>>({})
  const dictFileRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    setLoading(true)
    tagFilterApi
      .getConfig()
      .then((cfg) => {
        setEnabled(cfg.enabled)
        setMatchTitle(cfg.match_title)
        setStrongEnabled(cfg.strong_enabled)
        setRulesText(cfg.rules.join('\n'))
        setStrongRulesText(cfg.strong_rules.join('\n'))
        setInvalidRules(cfg.invalid_rules ?? [])
        setAliases(cfg.aliases ?? {})
        setTagTranslations(cfg.tag_translations ?? {})
      })
      .catch((err) => {
        toast.error(getApiErrorMessage(err))
      })
      .finally(() => setLoading(false))
  }, [open])

  const handleSave = async () => {
    setSaving(true)
    try {
      const rules = rulesText
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean)
      const strong_rules = strongRulesText
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean)
      const updated = await tagFilterApi.updateConfig({
        enabled,
        match_title: matchTitle,
        strong_enabled: strongEnabled,
        rules,
        strong_rules,
        aliases,
        tag_translations: tagTranslations,
      })
      setInvalidRules(updated.invalid_rules ?? [])
      toast.success('标签过滤规则已保存')
      onSaved?.(updated)
      if (!updated.invalid_rules?.length) {
        onOpenChange(false)
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl bg-app-surface text-ink border-line">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            <ShieldBan className="h-4 w-4 text-ink-muted" />
            标签与内容屏蔽规则
          </DialogTitle>
          <DialogDescription className="text-[12px] text-ink-muted">
            展示层动态过滤，不修改原始缓存。支持普通词、命名空间（tag:/title:/author:/platform:）、通配符（*/?）与正则（regex:...）。
          </DialogDescription>
        </DialogHeader>

        {loading ? (
          <div className="flex items-center justify-center py-8 text-[12px] text-ink-muted">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            正在加载规则...
          </div>
        ) : (
          <div className="space-y-4 text-[12px]">
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <label className="flex items-center justify-between rounded-md border border-line bg-app-surface-2 px-3 py-2">
                <span>启用过滤</span>
                <Switch checked={enabled} onCheckedChange={setEnabled} />
              </label>
              <label className="flex items-center justify-between rounded-md border border-line bg-app-surface-2 px-3 py-2">
                <span>普通词匹配标题</span>
                <Switch checked={matchTitle} onCheckedChange={setMatchTitle} />
              </label>
              <label className="flex items-center justify-between rounded-md border border-line bg-app-surface-2 px-3 py-2">
                <span>启用扩大范围规则</span>
                <Switch checked={strongEnabled} onCheckedChange={setStrongEnabled} />
              </label>
            </div>

            <div>
              <div className="mb-1.5 font-medium text-ink">普通屏蔽规则（每行一条）</div>
              <textarea
                value={rulesText}
                onChange={(e) => setRulesText(e.target.value)}
                rows={5}
                placeholder={'剧透\nauthor:营销号\ntitle:regex:^广告.*\ntag:ai_*'}
                className="w-full rounded-md border border-line bg-app-surface-2 p-2.5 font-mono text-[12px] text-ink placeholder:text-ink-faint focus:outline-none focus:ring-1 focus:ring-ink"
              />
            </div>

            <div>
              <div className="mb-1.5 font-medium text-ink">扩大范围规则（可选，每行一条）</div>
              <textarea
                value={strongRulesText}
                onChange={(e) => setStrongRulesText(e.target.value)}
                rows={3}
                placeholder="title:regex:合集|搬运"
                className="w-full rounded-md border border-line bg-app-surface-2 p-2.5 font-mono text-[12px] text-ink placeholder:text-ink-faint focus:outline-none focus:ring-1 focus:ring-ink"
              />
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between font-medium text-ink">
                <span>离线标签翻译词库（当前已加载 {Object.keys(tagTranslations).length} 条）</span>
                <div>
                  <input
                    ref={dictFileRef}
                    type="file"
                    accept=".json"
                    className="hidden"
                    onChange={async (e) => {
                      const file = e.target.files?.[0]
                      if (!file) return
                      try {
                        const parsed = JSON.parse(await file.text()) as Record<string, unknown>
                        const next: Record<string, string> = { ...tagTranslations }
                        let added = 0
                        for (const [k, v] of Object.entries(parsed)) {
                          if (typeof v === 'string' && v.trim()) {
                            next[k] = v.trim()
                            added++
                          }
                        }
                        setTagTranslations(next)
                        toast.success(`已导入 ${added} 条标签译文，请点击保存规则`)
                      } catch {
                        toast.error('词库文件不是有效的 JSON 映射')
                      }
                      e.target.value = ''
                    }}
                  />
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 text-[11.5px]"
                    onClick={() => dictFileRef.current?.click()}
                  >
                    <Upload className="mr-1 h-3 w-3" />
                    导入词库 JSON
                  </Button>
                </div>
              </div>
            </div>

            {invalidRules.length > 0 && (
              <div className="rounded-md border border-line bg-bad-soft px-3 py-2 text-bad">
                <div className="mb-1 flex items-center gap-1.5 font-medium">
                  <AlertTriangle className="h-3.5 w-3.5" />
                  以下正则规则无效（已自动跳过，不影响列表显示）：
                </div>
                <ul className="list-disc pl-4 text-[11px]">
                  {invalidRules.map((err) => (
                    <li key={err}>{err}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            size="sm"
            disabled={loading || saving}
            onClick={handleSave}
            className="bg-ink text-app-surface hover:bg-ink/90"
          >
            {saving && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
            保存规则
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
