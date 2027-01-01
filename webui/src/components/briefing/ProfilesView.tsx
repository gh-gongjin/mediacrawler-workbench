import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Clock, Download, Edit3, Loader2, Plus, Trash2, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { briefingApi } from '@/lib/briefingApi'
import { modelSettingsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import type { BriefingProfile } from '@/types/briefing'

interface ProfileDraft {
  id?: string
  name: string
  description: string
  editorial_prompt: string
  blocked_keywords_text: string
  min_score: string
  max_items: string
  language: 'zh' | 'en' | 'bilingual'
  source_ids: string[]
  channel_ids: string[]
  enable_enrich: boolean
  score_model_id: string
  compose_model_id: string
  schedule_enabled: boolean
  schedule_time: string
  schedule_days: 'daily' | 'weekdays' | 'weekly_mon'
}

const SCHEDULE_DAYS_LABELS: Record<'daily' | 'weekdays' | 'weekly_mon', string> = {
  daily: '每日',
  weekdays: '工作日',
  weekly_mon: '每周一',
}

const EMPTY_DRAFT: ProfileDraft = {
  name: '',
  description: '',
  editorial_prompt: '',
  blocked_keywords_text: '',
  min_score: '6.5',
  max_items: '12',
  language: 'zh',
  source_ids: [],
  channel_ids: [],
  enable_enrich: true,
  score_model_id: 'default',
  compose_model_id: 'default',
  schedule_enabled: false,
  schedule_time: '08:30',
  schedule_days: 'daily',
}

export function ProfilesView() {
  const queryClient = useQueryClient()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const [importing, setImporting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [draft, setDraft] = useState<ProfileDraft>(EMPTY_DRAFT)

  const { data: profilesData, isLoading } = useQuery({
    queryKey: ['briefing', 'profiles'],
    queryFn: async () => (await briefingApi.listProfiles()).data.items,
  })
  const { data: sourcesData } = useQuery({
    queryKey: ['briefing', 'sources'],
    queryFn: async () => (await briefingApi.listSources('all')).data.items,
  })
  const { data: channelsData } = useQuery({
    queryKey: ['briefing', 'channels'],
    queryFn: async () => (await briefingApi.listChannels()).data.items,
  })
  const { data: modelSettings } = useQuery({
    queryKey: ['modelSettings'],
    queryFn: async () => (await modelSettingsApi.get()).data,
    staleTime: 30_000,
    retry: false,
  })
  const { data: feedbackData } = useQuery({
    queryKey: ['briefing', 'feedback'],
    queryFn: async () => (await briefingApi.listFeedback(30)).data.items,
  })
  const feedbackItems = feedbackData ?? []

  const handleDeleteFeedback = async (id: string) => {
    try {
      await briefingApi.deleteFeedback(id)
      toast.success('已移除该条偏好记忆')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'feedback'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '删除失败')
    }
  }

  const profiles = profilesData ?? []
  const sources = sourcesData ?? []
  const channels = channelsData ?? []
  const savedModels = modelSettings?.saved_models ?? []
  const modelNameOf = (modelId?: string) => {
    if (!modelId || modelId === 'default') return ''
    return savedModels.find((m) => m.id === modelId)?.model || modelId
  }

  const openCreate = () => {
    setDraft({
      ...EMPTY_DRAFT,
      source_ids: sources.filter((s) => s.enabled && s.region === 'domestic').map((s) => s.id),
    })
    setDialogOpen(true)
  }

  const openEdit = (p: BriefingProfile) => {
    setDraft({
      id: p.id,
      name: p.name,
      description: p.description,
      editorial_prompt: p.editorial_prompt,
      blocked_keywords_text: (p.blocked_keywords ?? []).join('、'),
      min_score: String(p.min_score),
      max_items: String(p.max_items),
      language: p.language === 'en' || p.language === 'bilingual' ? p.language : 'zh',
      source_ids: [...(p.source_ids ?? [])],
      channel_ids: [...(p.channel_ids ?? [])],
      enable_enrich: Boolean(p.enable_enrich),
      score_model_id: p.score_model_id || 'default',
      compose_model_id: p.compose_model_id || 'default',
      schedule_enabled: Boolean(p.schedule_enabled),
      schedule_time: p.schedule_time || '08:30',
      schedule_days:
        p.schedule_days === 'weekdays' || p.schedule_days === 'weekly_mon'
          ? p.schedule_days
          : 'daily',
    })
    setDialogOpen(true)
  }

  const toggleInList = (list: string[], id: string, checked: boolean) =>
    checked ? (list.includes(id) ? list : [...list, id]) : list.filter((x) => x !== id)

  const handleSave = async () => {
    if (!draft.name.trim()) {
      toast.error('请输入主题档案名称')
      return
    }
    setSaving(true)
    const payload = {
      name: draft.name.trim(),
      description: draft.description.trim(),
      editorial_prompt: draft.editorial_prompt.trim(),
      blocked_keywords: draft.blocked_keywords_text
        .split(/[,，、\n]+/)
        .map((s) => s.trim())
        .filter(Boolean),
      min_score: Number(draft.min_score) || 6.5,
      max_items: Number(draft.max_items) || 12,
      language: draft.language,
      source_ids: draft.source_ids,
      channel_ids: draft.channel_ids,
      enable_enrich: draft.enable_enrich,
      score_model_id: draft.score_model_id === 'default' ? '' : draft.score_model_id,
      compose_model_id: draft.compose_model_id === 'default' ? '' : draft.compose_model_id,
      schedule_enabled: draft.schedule_enabled,
      schedule_time: draft.schedule_time || '08:30',
      schedule_days: draft.schedule_days,
    }
    try {
      if (draft.id) {
        await briefingApi.updateProfile(draft.id, payload)
        toast.success('主题档案已更新')
      } else {
        await briefingApi.createProfile(payload)
        toast.success('主题档案已创建')
      }
      setDialogOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'profiles'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async (p: BriefingProfile) => {
    try {
      await briefingApi.deleteProfile(p.id)
      toast.success(`已删除档案「${p.name}」`)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'profiles'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '删除失败')
    }
  }

  const handleExport = async (p: BriefingProfile) => {
    try {
      const { data } = await briefingApi.exportProfile(p.id)
      const jsonText = JSON.stringify(data, null, 2)
      await navigator.clipboard.writeText(jsonText)
      toast.success(`已复制档案「${p.name}」的 JSON 配置`)
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '导出失败')
    }
  }

  const handleImport = async () => {
    if (!importText.trim()) return
    setImporting(true)
    try {
      const { data } = await briefingApi.importProfile(importText)
      toast.success(`已导入主题档案「${data.item.name}」`)
      setImportOpen(false)
      setImportText('')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'profiles'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '导入档案失败')
    } finally {
      setImporting(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-3">
        <p className="text-[12.5px] text-ink-muted">
          每个主题档案独立定义关注的信源组合、AI 评分标准、入选阈值、配额与每日定时推送策略。
        </p>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => setImportOpen(true)} className="gap-1.5">
            <Upload className="h-3.5 w-3.5" />
            导入档案
          </Button>
          <Button size="sm" onClick={openCreate} className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90">
            <Plus className="h-3.5 w-3.5" />
            新建档案
          </Button>
        </div>
      </div>

      {isLoading ? (
        <div className="flex h-40 items-center justify-center text-[13px] text-ink-muted">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          加载档案中...
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {profiles.map((p) => (
            <div
              key={p.id}
              className="flex flex-col justify-between gap-3 rounded-xl border border-line bg-app-surface p-5"
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <h3 className="text-[15px] font-semibold text-ink">{p.name}</h3>
                    {p.is_default && (
                      <Badge variant="outline" className="border-0 bg-good-soft text-[11px] text-good">
                        默认
                      </Badge>
                    )}
                  </div>
                  <div className="flex items-center gap-1">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => handleExport(p)}
                      className="h-7 gap-1 px-2 text-[11.5px]"
                      title="复制档案 JSON 配置"
                    >
                      <Download className="h-3 w-3" />
                      导出
                    </Button>
                    <Button variant="outline" size="sm" onClick={() => openEdit(p)} className="h-7 gap-1 px-2 text-[11.5px]">
                      <Edit3 className="h-3 w-3" />
                      编辑
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => handleDelete(p)}
                      className="h-7 px-2 text-ink-muted hover:text-bad"
                    >
                      <Trash2 className="h-3 w-3" />
                    </Button>
                  </div>
                </div>
                {p.description && <p className="mt-1.5 text-[12.5px] text-ink-muted">{p.description}</p>}
                <div className="mt-3 flex flex-wrap items-center gap-2 text-[11.5px] text-ink-muted">
                  <Badge variant="outline" className="font-mono text-[11px]">
                    阈值 ≥ {p.min_score} 分
                  </Badge>
                  <Badge variant="outline" className="font-mono text-[11px]">
                    上限 {p.max_items} 条
                  </Badge>
                  <Badge variant="outline" className="text-[11px]">
                    绑定 {p.source_ids.length} 个信源
                  </Badge>
                  <Badge variant="outline" className="text-[11px]">
                    推送 {p.channel_ids.length} 个渠道
                  </Badge>
                  {modelNameOf(p.score_model_id) && (
                    <Badge variant="outline" className="font-mono text-[11px]">
                      评分：{modelNameOf(p.score_model_id)}
                    </Badge>
                  )}
                  {modelNameOf(p.compose_model_id) && (
                    <Badge variant="outline" className="font-mono text-[11px]">
                      撰写：{modelNameOf(p.compose_model_id)}
                    </Badge>
                  )}
                  {p.schedule_enabled && (
                    <Badge variant="outline" className="gap-1 border-0 bg-good-soft text-[11px] text-good">
                      <Clock className="h-3 w-3" />
                      {SCHEDULE_DAYS_LABELS[p.schedule_days ?? 'daily']} {p.schedule_time}
                    </Badge>
                  )}
                </div>
              </div>
              {p.editorial_prompt && (
                <div className="line-clamp-2 rounded-lg bg-app-surface-2 px-3 py-2 text-[12px] text-ink-muted">
                  {p.editorial_prompt}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* AI 偏好记忆管理 */}
      <section className="mt-2 rounded-xl border border-line bg-app-surface p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-[14px] font-semibold text-ink">
              AI 偏好记忆（{feedbackItems.length}）
            </h3>
            <p className="mt-0.5 text-[12px] text-ink-muted">
              你在简报卡片上的点赞 / 点踩会自动沉淀到这里，注入后续 AI 评分提示词，让推荐越用越准。
            </p>
          </div>
        </div>
        {feedbackItems.length === 0 ? (
          <div className="rounded-lg bg-app-surface-2 px-4 py-6 text-center text-[12.5px] text-ink-muted">
            暂无偏好样本，可在「今日简报」卡片右下角点赞或点踩积累偏好。
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
            {feedbackItems.map((fb) => (
              <div
                key={fb.id}
                className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 px-3 py-2"
              >
                <div className="flex min-w-0 items-center gap-2">
                  <Badge
                    variant="outline"
                    className={
                      fb.action === 'like'
                        ? 'shrink-0 border-0 bg-good-soft text-[10.5px] text-good'
                        : 'shrink-0 border-0 bg-bad-soft text-[10.5px] text-bad'
                    }
                  >
                    {fb.action === 'like' ? '偏好' : '降权'}
                  </Badge>
                  <span className="truncate text-[12.5px] text-ink">{fb.title}</span>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => handleDeleteFeedback(fb.id)}
                  className="h-6 shrink-0 px-1.5 text-ink-muted hover:text-bad"
                >
                  <Trash2 className="h-3 w-3" />
                </Button>
              </div>
            ))}
          </div>
        )}
      </section>

      <Dialog open={importOpen} onOpenChange={setImportOpen}>
        <DialogContent className="sm:max-w-[540px]">
          <DialogHeader>
            <DialogTitle>导入主题档案（兼容 JSON / Horizon Markdown）</DialogTitle>
          </DialogHeader>
          <div className="grid gap-2 py-2">
            <Label>粘贴档案 JSON 或 Horizon Markdown 文本</Label>
            <textarea
              rows={9}
              value={importText}
              onChange={(e) => setImportText(e.target.value)}
              placeholder={'# 独立开发与出海观察\nmin_score: 7.0\nmax_items: 10\n\n重点筛选独立开发、SaaS 出海与 AI 效率工具的一手案例。'}
              className="w-full rounded-md border border-line bg-app-surface px-3 py-2 font-mono text-[12px] text-ink outline-none placeholder:text-ink-faint focus:border-ink/40"
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setImportOpen(false)}>
              取消
            </Button>
            <Button
              onClick={handleImport}
              disabled={importing || !importText.trim()}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {importing && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              导入档案
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-[600px]">
          <DialogHeader>
            <DialogTitle>{draft.id ? '编辑主题档案' : '新建主题档案'}</DialogTitle>
          </DialogHeader>
          <div className="grid gap-3 py-2">
            <div className="grid gap-1.5">
              <Label>档案名称</Label>
              <Input
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                placeholder="例如：出海工具与 AI 产品日报"
              />
            </div>
            <div className="grid gap-1.5">
              <Label>简短说明</Label>
              <Input
                value={draft.description}
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
              />
            </div>
            <div className="grid gap-1.5">
              <Label>AI 编辑准则（评分与总结 Prompt）</Label>
              <textarea
                rows={4}
                value={draft.editorial_prompt}
                onChange={(e) => setDraft({ ...draft, editorial_prompt: e.target.value })}
                placeholder="告诉 AI 优先关注哪些信号、过滤哪些噪音，以及希望输出的切入角度。"
                className="w-full rounded-md border border-line bg-app-surface px-3 py-2 text-[13px] text-ink outline-none placeholder:text-ink-faint focus:border-ink/40"
              />
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div className="grid gap-1.5">
                <Label>入选最低分（0–10）</Label>
                <Input
                  type="number"
                  step="0.5"
                  min={0}
                  max={10}
                  value={draft.min_score}
                  onChange={(e) => setDraft({ ...draft, min_score: e.target.value })}
                />
              </div>
              <div className="grid gap-1.5">
                <Label>单期最大条数</Label>
                <Input
                  type="number"
                  min={1}
                  max={40}
                  value={draft.max_items}
                  onChange={(e) => setDraft({ ...draft, max_items: e.target.value })}
                />
              </div>
              <div className="grid gap-1.5">
                <Label>输出语言</Label>
                <Select
                  value={draft.language}
                  onValueChange={(v) => setDraft({ ...draft, language: v as 'zh' | 'en' | 'bilingual' })}
                >
                  <SelectTrigger className="bg-app-surface">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="zh">简体中文</SelectItem>
                    <SelectItem value="bilingual">中英双语</SelectItem>
                    <SelectItem value="en">English</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="grid gap-1.5">
              <Label>屏蔽词（用逗号或顿号分隔）</Label>
              <Input
                value={draft.blocked_keywords_text}
                onChange={(e) => setDraft({ ...draft, blocked_keywords_text: e.target.value })}
                placeholder="抽奖、广告、互关"
              />
            </div>

            <div className="grid gap-1.5">
              <Label>绑定信源</Label>
              <div className="grid max-h-40 grid-cols-2 gap-2 overflow-y-auto rounded-lg border border-line bg-app-surface-2 p-3">
                {sources.map((s) => (
                  <label key={s.id} className="flex cursor-pointer items-center gap-2 text-[12.5px] text-ink">
                    <Checkbox
                      checked={draft.source_ids.includes(s.id)}
                      onCheckedChange={(checked) =>
                        setDraft({
                          ...draft,
                          source_ids: toggleInList(draft.source_ids, s.id, Boolean(checked)),
                        })
                      }
                    />
                    <span className="truncate">{s.name}</span>
                  </label>
                ))}
              </div>
            </div>

            {channels.length > 0 && (
              <div className="grid gap-1.5">
                <Label>自动推送群渠道</Label>
                <div className="grid grid-cols-2 gap-2 rounded-lg border border-line bg-app-surface-2 p-3">
                  {channels.map((c) => (
                    <label key={c.id} className="flex cursor-pointer items-center gap-2 text-[12.5px] text-ink">
                      <Checkbox
                        checked={draft.channel_ids.includes(c.id)}
                        onCheckedChange={(checked) =>
                          setDraft({
                            ...draft,
                            channel_ids: toggleInList(draft.channel_ids, c.id, Boolean(checked)),
                          })
                        }
                      />
                      <span className="truncate">{c.name}</span>
                    </label>
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="grid gap-1.5">
                <Label>评分筛选模型</Label>
                <Select
                  value={draft.score_model_id || 'default'}
                  onValueChange={(v) => setDraft({ ...draft, score_model_id: v })}
                >
                  <SelectTrigger className="bg-app-surface">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="default">
                      跟随全局默认（{modelSettings?.model || '未配置'}）
                    </SelectItem>
                    {savedModels.map((m) => (
                      <SelectItem key={m.id} value={m.id}>
                        {m.label || m.model}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="grid gap-1.5">
                <Label>深度撰写模型</Label>
                <Select
                  value={draft.compose_model_id || 'default'}
                  onValueChange={(v) => setDraft({ ...draft, compose_model_id: v })}
                >
                  <SelectTrigger className="bg-app-surface">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="default">
                      跟随全局默认（{modelSettings?.model || '未配置'}）
                    </SelectItem>
                    {savedModels.map((m) => (
                      <SelectItem key={m.id} value={m.id}>
                        {m.label || m.model}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <div className="flex items-center gap-2 text-[12.5px] text-ink">
                <Switch
                  checked={draft.enable_enrich}
                  onCheckedChange={(checked) => setDraft({ ...draft, enable_enrich: checked })}
                />
                <span>正文深度抽取（使用 trafilatura，耗时略增）</span>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <div className="flex items-center gap-2 text-[12.5px] text-ink">
                <Switch
                  checked={draft.schedule_enabled}
                  onCheckedChange={(checked) => setDraft({ ...draft, schedule_enabled: checked })}
                />
                <span>定时自动生成</span>
              </div>
              <div className="flex items-center gap-2">
                <div className="w-[106px]">
                  <Select
                    value={draft.schedule_days}
                    onValueChange={(v) =>
                      setDraft({ ...draft, schedule_days: v as 'daily' | 'weekdays' | 'weekly_mon' })
                    }
                  >
                    <SelectTrigger className="h-8 bg-app-surface text-[12px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="daily">每天</SelectItem>
                      <SelectItem value="weekdays">仅工作日</SelectItem>
                      <SelectItem value="weekly_mon">每周一</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <Input
                  type="time"
                  value={draft.schedule_time}
                  onChange={(e) => setDraft({ ...draft, schedule_time: e.target.value })}
                  className="h-8 w-[120px] bg-app-surface"
                />
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              取消
            </Button>
            <Button
              onClick={handleSave}
              disabled={saving}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {saving && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              保存档案
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
