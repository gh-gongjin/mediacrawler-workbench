import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Loader2, RotateCcw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { briefingApi } from '@/lib/briefingApi'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { BriefingAuditItem } from '@/types/briefing'

interface PipelineViewProps {
  initialRunId: string | null
}

const DECISION_LABELS: Record<string, { label: string; cls: string }> = {
  keep: { label: '入选', cls: 'bg-good-soft text-good' },
  rescued: { label: '已捞回', cls: 'bg-good-soft text-good' },
  merged: { label: '已合并', cls: 'bg-app-surface-3 text-ink' },
  dropped_low_score: { label: '低分淘汰', cls: 'bg-bad-soft text-bad' },
  dropped_seen: { label: '历史去重', cls: 'bg-app-surface-3 text-ink-muted' },
  dropped_dup: { label: '批内重复', cls: 'bg-app-surface-3 text-ink-muted' },
  dropped_blocked: { label: '屏蔽词', cls: 'bg-warn-soft text-warn' },
  dropped_quota: { label: '配额截断', cls: 'bg-warn-soft text-warn' },
  pending: { label: '待处理', cls: 'bg-app-surface-3 text-ink-muted' },
}

export function PipelineView({ initialRunId }: PipelineViewProps) {
  const queryClient = useQueryClient()
  const [selectedRunId, setSelectedRunId] = useState<string>(initialRunId ?? '')
  const [decisionFilter, setDecisionFilter] = useState<'all' | 'keep' | 'merged' | 'dropped'>('all')
  const [rescuingId, setRescuingId] = useState<string | null>(null)

  const { data: runsData } = useQuery({
    queryKey: ['briefing', 'runs'],
    queryFn: async () => (await briefingApi.listRuns(30)).data.items,
  })
  const runs = runsData ?? []

  useEffect(() => {
    if (!selectedRunId && runs.length > 0) {
      setSelectedRunId(initialRunId && runs.some((r) => r.id === initialRunId) ? initialRunId : runs[0].id)
    }
  }, [runs, selectedRunId, initialRunId])

  const { data: runDetail, isLoading } = useQuery({
    queryKey: ['briefing', 'run-audit', selectedRunId],
    queryFn: async () => (selectedRunId ? (await briefingApi.getRun(selectedRunId, true)).data : null),
    enabled: Boolean(selectedRunId),
  })

  const auditItems: BriefingAuditItem[] = runDetail?.audit_items ?? []
  const filtered = auditItems.filter((item) => {
    if (decisionFilter === 'all') return true
    if (decisionFilter === 'keep') return item.decision === 'keep' || item.decision === 'rescued'
    if (decisionFilter === 'merged') return item.decision === 'merged'
    return item.decision.startsWith('dropped')
  })

  const handleRescue = async (item: BriefingAuditItem, aiCompose = false) => {
    if (!selectedRunId) return
    setRescuingId(aiCompose ? `${item.id}:ai` : item.id)
    try {
      await briefingApi.rescueItem(selectedRunId, item.id, aiCompose)
      toast.success(
        aiCompose
          ? `已用 AI 补写并捞回「${item.title.slice(0, 18)}」`
          : `已将「${item.title.slice(0, 20)}」快速捞回简报`,
      )
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'run-audit', selectedRunId] })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
      if (stats.briefing_id) {
        void queryClient.invalidateQueries({ queryKey: ['briefing', 'detail', stats.briefing_id] })
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '捞回失败')
    } finally {
      setRescuingId(null)
    }
  }

  if (runs.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-line bg-app-surface px-6 py-12 text-center text-[13px] text-ink-muted">
        暂无流水线运行记录，先点击右上角「立即生成简报」。
      </div>
    )
  }

  const stats = runDetail?.stats ?? {}

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="w-[300px]">
            <Select value={selectedRunId || 'none'} onValueChange={(v) => v !== 'none' && setSelectedRunId(v)}>
              <SelectTrigger className="bg-app-surface">
                <SelectValue placeholder="选择运行记录" />
              </SelectTrigger>
              <SelectContent>
                {runs.map((r) => (
                  <SelectItem key={r.id} value={r.id}>
                    {r.profile_name} · {r.started_at.slice(5, 16).replace('T', ' ')} ({r.status === 'completed' ? '完成' : r.status === 'failed' ? '失败' : '运行中'})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="flex items-center gap-1">
            {(
              [
                { id: 'all', label: '全部' },
                { id: 'keep', label: '入选' },
                { id: 'merged', label: '合并' },
                { id: 'dropped', label: '淘汰' },
              ] as const
            ).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setDecisionFilter(item.id)}
                className={cn(
                  'rounded-lg px-2.5 py-1.5 text-[12px] font-medium transition-colors',
                  decisionFilter === item.id
                    ? 'bg-app-surface-3 text-ink'
                    : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink',
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {runDetail && (
        <div className="flex flex-col gap-2">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            {[
              { label: '信源成功', value: `${stats.sources_ok ?? 0}/${stats.sources_total ?? 0}` },
              { label: '原始抓取', value: String(stats.raw_count ?? 0) },
              { label: '去重后候选', value: String(stats.deduped_count ?? 0) },
              { label: 'AI 已评分', value: String(stats.scored_count ?? 0) },
              { label: '跨源合并', value: String(stats.merged_count ?? 0) },
              { label: '最终入选', value: String(stats.kept_count ?? 0) },
            ].map((kpi) => (
              <div key={kpi.label} className="rounded-xl border border-line bg-app-surface px-4 py-3">
                <div className="text-[11.5px] text-ink-muted">{kpi.label}</div>
                <div className="mt-1 font-mono text-[18px] font-semibold text-ink">{kpi.value}</div>
              </div>
            ))}
          </div>
          {Boolean(stats.total_ms) && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border border-line bg-app-surface px-4 py-2 font-mono text-[11.5px] text-ink-muted">
              <span>总耗时 {((stats.total_ms ?? 0) / 1000).toFixed(1)}s</span>
              <span>抓取 {((stats.ingest_ms ?? 0) / 1000).toFixed(1)}s</span>
              <span>评分 {((stats.score_ms ?? 0) / 1000).toFixed(1)}s</span>
              <span>
                补全 {((stats.enrich_ms ?? 0) / 1000).toFixed(1)}s
                {(stats.enrich_cache_hits ?? 0) > 0 ? `（缓存命中 ${stats.enrich_cache_hits}）` : ''}
              </span>
              <span>撰写 {((stats.compose_ms ?? 0) / 1000).toFixed(1)}s</span>
              {(stats.estimated_tokens ?? 0) > 0 && (
                <span>估算 ~{((stats.estimated_tokens ?? 0) / 1000).toFixed(1)}k tokens</span>
              )}
            </div>
          )}
        </div>
      )}

      {runDetail?.error && (
        <div className="rounded-xl border border-bad/20 bg-bad-soft px-4 py-3 text-[12.5px] text-bad">
          执行失败：{runDetail.error}
        </div>
      )}

      {isLoading ? (
        <div className="flex h-40 items-center justify-center text-[13px] text-ink-muted">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          加载审计明细中...
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border border-line bg-app-surface">
          <div className="divide-y divide-line">
            {filtered.map((item) => {
              const meta = DECISION_LABELS[item.decision] ?? DECISION_LABELS.pending
              const canRescue = item.decision.startsWith('dropped') && Boolean(stats.briefing_id)
              return (
                <div key={item.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="outline" className={cn('border-0 text-[11px]', meta.cls)}>
                        {meta.label}
                      </Badge>
                      <span className="font-mono text-[11.5px] text-ink-muted">
                        {item.score !== null && item.score !== undefined ? `${item.score} 分` : '-'}
                      </span>
                      <span className="text-[11.5px] text-ink-muted">{item.source_name}</span>
                    </div>
                    <div className="mt-1 text-[13.5px] font-medium text-ink">{item.title}</div>
                    {item.reason && <div className="mt-0.5 text-[12px] text-ink-muted">{item.reason}</div>}
                  </div>
                  {canRescue && (
                    <div className="flex items-center gap-1.5">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => handleRescue(item, false)}
                        disabled={Boolean(rescuingId)}
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                      >
                        {rescuingId === item.id ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <RotateCcw className="h-3 w-3" />
                        )}
                        快速捞回
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => handleRescue(item, true)}
                        disabled={Boolean(rescuingId)}
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                      >
                        {rescuingId === `${item.id}:ai` && (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        )}
                        AI 补写捞回
                      </Button>
                    </div>
                  )}
                </div>
              )
            })}
            {filtered.length === 0 && (
              <div className="px-4 py-10 text-center text-[12.5px] text-ink-muted">当前筛选条件下没有条目</div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
