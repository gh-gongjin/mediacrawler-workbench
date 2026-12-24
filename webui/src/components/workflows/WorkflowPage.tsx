import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  ArrowRight,
  CheckCircle2,
  Loader2,
  Play,
  Plus,
  Sparkles,
  Trash2,
  Workflow,
  Zap,
} from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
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
import { libraryApi, workflowApi, type WorkflowRule } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'

const TRIGGER_LABELS: Record<string, string> = {
  crawl_completed: '社交采集完成时',
  download_completed: '视频/网页下载完成时',
  live_recorded: '直播录制完成时',
  manual_or_library: '手动 / 扫描新入库素材',
}

const ACTION_OPTIONS = [
  { id: 'auto_tag', label: '智能自动打标' },
  { id: 'add_collection', label: '加入自定义合集' },
  { id: 'extract_subtitle', label: '自动提取中文字幕' },
  { id: 'ai_summary', label: '生成 AI 内容摘要' },
  { id: 'extract_audio', label: '提取 MP3 音频' },
  { id: 'archive_knowledge', label: '归档至知识库选题池' },
] as const

const ACTION_LABELS: Record<string, string> = Object.fromEntries(
  ACTION_OPTIONS.map((a) => [a.id, a.label]),
)

export function WorkflowPage() {
  const queryClient = useQueryClient()
  const [createOpen, setCreateOpen] = useState(false)
  const [name, setName] = useState('')
  const [trigger, setTrigger] = useState('crawl_completed')
  const [filterPlatform, setFilterPlatform] = useState('all')
  const [filterType, setFilterType] = useState('all')
  const [filterKeyword, setFilterKeyword] = useState('')
  const [actions, setActions] = useState<string[]>(['auto_tag', 'archive_knowledge'])
  const [collectionId, setCollectionId] = useState('')

  const workflowsQuery = useQuery({
    queryKey: ['workflows'],
    queryFn: async () => (await workflowApi.list()).data,
    staleTime: 15_000,
  })

  const collectionsQuery = useQuery({
    queryKey: ['libraryCollections'],
    queryFn: async () => (await libraryApi.collections()).data,
    staleTime: 30_000,
  })

  const createMutation = useMutation({
    mutationFn: () =>
      workflowApi.create({
        name: name.trim(),
        trigger,
        filter_platform: filterPlatform,
        filter_type: filterType,
        filter_keyword: filterKeyword.trim(),
        actions,
        collection_id: collectionId,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['workflows'] })
      setName('')
      setCreateOpen(false)
      toast.success('已创建自动工坊规则')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const presetMutation = useMutation({
    mutationFn: (presetId: string) => workflowApi.createFromPreset(presetId),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['workflows'] })
      toast.success(`已添加模板：${res.data.name}`)
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const toggleMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      workflowApi.update(id, { enabled }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['workflows'] })
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const runMutation = useMutation({
    mutationFn: (id: string) => workflowApi.run(id),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['workflows'] })
      toast.success(`规则「${res.data.rule_name}」已处理 ${res.data.matched_count} 条新素材`)
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => workflowApi.delete(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['workflows'] })
      toast.success('已删除规则')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const toggleAction = (id: string) => {
    setActions((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const rules: WorkflowRule[] = workflowsQuery.data?.rules ?? []
  const runs = workflowsQuery.data?.runs ?? []
  const presets = workflowsQuery.data?.presets ?? []
  const collections = collectionsQuery.data?.collections ?? []

  return (
    <div className="flex h-full min-h-0 w-full flex-col overflow-y-auto">
      <header className="mb-4 flex flex-wrap items-end justify-between gap-3 px-5 pt-6 lg:px-7 lg:pt-7">
        <div>
          <h1 className="flex items-center gap-2 text-[17px] font-semibold tracking-tight text-ink">
            <Workflow className="h-4 w-4 text-ink-muted" />
            自动工坊
          </h1>
          <p className="mt-1 text-[12px] text-ink-muted">
            配置「触发器 → 过滤条件 → 动作链」，采集、下载或录制完成后自动完成打标、提字幕、AI 摘要与入知识库。
          </p>
        </div>
        <Button size="sm" onClick={() => setCreateOpen(true)}>
          <Plus className="h-3.5 w-3.5" />
          新建规则
        </Button>
      </header>

      <div className="space-y-4 px-5 pb-6 lg:px-7 lg:pb-7">
        {/* 快捷模板条 */}
        {presets.length > 0 && (
          <section className="panel p-4">
            <div className="mb-2.5 flex items-center gap-1.5 text-[12px] font-semibold text-ink">
              <Sparkles className="h-3.5 w-3.5 text-ink-muted" />
              一键启用常用工坊模板
            </div>
            <div className="grid gap-2.5 md:grid-cols-3">
              {presets.map((preset) => (
                <div
                  key={preset.id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5"
                >
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[12.5px] font-medium text-ink">{preset.name}</p>
                    <p className="mt-0.5 text-[11px] text-ink-muted">
                      {TRIGGER_LABELS[preset.trigger] ?? preset.trigger}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 flex-none text-[11.5px]"
                    disabled={presetMutation.isPending}
                    onClick={() => presetMutation.mutate(preset.id)}
                  >
                    添加
                  </Button>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* 流水线规则列表 */}
        <section className="panel overflow-hidden">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <div className="flex items-center gap-2">
              <h2 className="text-[13px] font-semibold text-ink">我的工坊规则</h2>
              <Badge variant="secondary" className="num">
                {rules.length}
              </Badge>
            </div>
          </div>

          {workflowsQuery.isLoading ? (
            <div className="flex items-center justify-center gap-2 py-12 text-[12px] text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              加载工坊规则…
            </div>
          ) : rules.length === 0 ? (
            <div className="px-6 py-12 text-center">
              <Zap className="mx-auto h-6 w-6 text-ink-faint" />
              <p className="mt-2 text-[12.5px] font-medium text-ink">还没有自动工坊规则</p>
              <p className="mt-1 text-[11.5px] text-ink-muted">
                点击上方模板一键创建，或点右上角「新建规则」自由编排动作链。
              </p>
            </div>
          ) : (
            <div className="divide-y divide-line">
              {rules.map((rule) => (
                <div key={rule.id} className="space-y-2.5 px-4 py-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="text-[13px] font-semibold text-ink">{rule.name}</span>
                      <span
                        className={cn(
                          'rounded-full px-2 py-0.5 text-[10.5px] font-medium',
                          rule.enabled
                            ? 'bg-good-soft text-good'
                            : 'bg-app-surface-3 text-ink-muted',
                        )}
                      >
                        {rule.enabled ? '已启用' : '已暂停'}
                      </span>
                      <span className="num text-[11px] text-ink-faint">
                        已运行 {rule.total_runs} 次 · 处理 {rule.total_processed} 条
                        {rule.last_run_at ? ` · 最近 ${rule.last_run_at}` : ''}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[11.5px]"
                        onClick={() =>
                          toggleMutation.mutate({ id: rule.id, enabled: !rule.enabled })
                        }
                      >
                        {rule.enabled ? '暂停' : '启用'}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[11.5px]"
                        disabled={runMutation.isPending}
                        onClick={() => runMutation.mutate(rule.id)}
                      >
                        {runMutation.isPending && runMutation.variables === rule.id ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Play className="h-3 w-3" />
                        )}
                        立即运行
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-7 px-2 text-bad hover:bg-bad-soft hover:text-bad"
                        onClick={() => deleteMutation.mutate(rule.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>

                  {/* 可视化步骤条：触发器 -> 过滤 -> 动作链 */}
                  <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
                    <span className="rounded-md border border-line bg-app-surface-2 px-2 py-1 font-medium text-ink">
                      当：{TRIGGER_LABELS[rule.trigger] ?? rule.trigger}
                    </span>
                    <ArrowRight className="h-3.5 w-3.5 text-ink-faint" />
                    <span className="rounded-md border border-line bg-app-surface-2 px-2 py-1 text-ink-secondary">
                      条件：平台={rule.filter_platform === 'all' ? '全部' : rule.filter_platform} · 类型=
                      {rule.filter_type === 'all' ? '全部' : rule.filter_type}
                      {rule.filter_keyword ? ` · 含「${rule.filter_keyword}」` : ''}
                    </span>
                    <ArrowRight className="h-3.5 w-3.5 text-ink-faint" />
                    <div className="flex flex-wrap items-center gap-1">
                      {rule.actions.map((act, idx) => (
                        <span
                          key={act}
                          className="inline-flex items-center gap-1 rounded-md bg-ink px-2 py-1 text-[11px] font-medium text-app-surface"
                        >
                          {idx + 1}. {ACTION_LABELS[act] ?? act}
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* 执行记录 */}
        <section className="panel overflow-hidden">
          <div className="border-b border-line px-4 py-3">
            <h2 className="text-[13px] font-semibold text-ink">最近执行记录</h2>
          </div>
          {runs.length === 0 ? (
            <p className="px-4 py-6 text-center text-[12px] text-ink-muted">暂无执行日志</p>
          ) : (
            <ul className="divide-y divide-line">
              {runs.map((run) => (
                <li key={run.id} className="px-4 py-2.5 text-[12px]">
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-1.5 font-medium text-ink">
                      <CheckCircle2 className="h-3.5 w-3.5 text-good" />
                      {run.rule_name}
                    </span>
                    <span className="num text-[11px] text-ink-faint">
                      命中 {run.matched_count} 条 · {run.ran_at}
                    </span>
                  </div>
                  {run.items.length > 0 && (
                    <div className="mt-1.5 space-y-1 pl-5 text-[11px] text-ink-muted">
                      {run.items.slice(0, 5).map((it) => (
                        <div key={it.id} className="flex items-center justify-between gap-2">
                          <span className="truncate">{it.title || it.id}</span>
                          <span className="flex-none text-ink-faint">
                            {Object.entries(it.outcomes)
                              .map(([k, v]) => `${ACTION_LABELS[k] ?? k}:${v}`)
                              .join(' · ')}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* 新建规则弹窗 */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle className="text-[14px]">新建自动工坊规则</DialogTitle>
          </DialogHeader>
          <div className="space-y-3 text-[12px]">
            <div>
              <label className="mb-1 block text-ink-muted">规则名称</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：抖音干货视频自动提字幕+摘要"
                className="h-8 w-full rounded-md border border-line bg-app-surface-2 px-3 text-[12.5px] text-ink outline-none placeholder:text-ink-faint"
              />
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <div>
                <label className="mb-1 block text-ink-muted">触发时机</label>
                <Select value={trigger} onValueChange={setTrigger}>
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {Object.entries(TRIGGER_LABELS).map(([k, label]) => (
                      <SelectItem key={k} value={k}>
                        {label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label className="mb-1 block text-ink-muted">素材类型过滤</label>
                <Select value={filterType} onValueChange={setFilterType}>
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部类型</SelectItem>
                    <SelectItem value="video">仅视频</SelectItem>
                    <SelectItem value="audio">仅音频</SelectItem>
                    <SelectItem value="gallery">仅图文</SelectItem>
                    <SelectItem value="article">仅文章</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <div>
                <label className="mb-1 block text-ink-muted">平台限定</label>
                <Select value={filterPlatform} onValueChange={setFilterPlatform}>
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部平台</SelectItem>
                    <SelectItem value="dy">抖音</SelectItem>
                    <SelectItem value="xhs">小红书</SelectItem>
                    <SelectItem value="bili">B站</SelectItem>
                    <SelectItem value="ks">快手</SelectItem>
                    <SelectItem value="wb">微博</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label className="mb-1 block text-ink-muted">标题关键词过滤（可选）</label>
                <input
                  value={filterKeyword}
                  onChange={(e) => setFilterKeyword(e.target.value)}
                  placeholder="留空则不限"
                  className="h-8 w-full rounded-md border border-line bg-app-surface-2 px-3 text-[12px] text-ink outline-none placeholder:text-ink-faint"
                />
              </div>
            </div>

            <div>
              <label className="mb-1.5 block text-ink-muted">依次执行的动作链</label>
              <div className="grid grid-cols-2 gap-1.5">
                {ACTION_OPTIONS.map((opt) => {
                  const checked = actions.includes(opt.id)
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => toggleAction(opt.id)}
                      className={cn(
                        'rounded-md border px-2.5 py-1.5 text-left text-[11.5px] transition-colors',
                        checked
                          ? 'border-ink bg-ink text-app-surface'
                          : 'border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
                      )}
                    >
                      {opt.label}
                    </button>
                  )
                })}
              </div>
            </div>

            {actions.includes('add_collection') && collections.length > 0 && (
              <div>
                <label className="mb-1 block text-ink-muted">目标自定义合集</label>
                <Select value={collectionId || 'none'} onValueChange={(v) => setCollectionId(v === 'none' ? '' : v)}>
                  <SelectTrigger className="h-8 text-[12px]">
                    <SelectValue placeholder="选择合集" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">请选择合集</SelectItem>
                    {collections.map((c) => (
                      <SelectItem key={c.id} value={c.id}>
                        {c.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" size="sm" onClick={() => setCreateOpen(false)}>
                取消
              </Button>
              <Button
                size="sm"
                disabled={!name.trim() || actions.length === 0 || createMutation.isPending}
                onClick={() => createMutation.mutate()}
              >
                {createMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                创建规则
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
