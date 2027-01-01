import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  Activity,
  Bell,
  FileText,
  Layers,
  Loader2,
  Play,
  Rss,
  Settings2,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { PageTabs } from '@/components/ui/page-tabs'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { briefingApi } from '@/lib/briefingApi'
import { modelSettingsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { BriefingsView } from './BriefingsView'
import { SourcesView } from './SourcesView'
import { ProfilesView } from './ProfilesView'
import { ChannelsView } from './ChannelsView'
import { PipelineView } from './PipelineView'

type BriefingTab = 'briefings' | 'sources' | 'profiles' | 'channels' | 'pipeline'

interface BriefingPageProps {
  onGoModelSettings: () => void
  onGoKnowledge: () => void
  onGoCrawl: () => void
  onGoPublish: () => void
}

const TABS: Array<{ id: BriefingTab; label: string; icon: typeof FileText }> = [
  { id: 'briefings', label: '今日简报', icon: FileText },
  { id: 'sources', label: '信源管理', icon: Rss },
  { id: 'profiles', label: '主题档案', icon: Layers },
  { id: 'channels', label: '推送渠道', icon: Bell },
  { id: 'pipeline', label: '流水线透视', icon: Activity },
]

export function BriefingPage({
  onGoModelSettings,
  onGoKnowledge,
  onGoCrawl,
  onGoPublish,
}: BriefingPageProps) {
  const queryClient = useQueryClient()
  const [subTab, setSubTab] = useState<BriefingTab>('briefings')
  const [profileId, setProfileId] = useState<string>('')
  const [forceIgnoreSeen, setForceIgnoreSeen] = useState(false)
  const [enableEnrich, setEnableEnrich] = useState(true)
  const [activeRunId, setActiveRunId] = useState<string | null>(null)
  const [triggering, setTriggering] = useState(false)

  const { data: profilesData } = useQuery({
    queryKey: ['briefing', 'profiles'],
    queryFn: async () => (await briefingApi.listProfiles()).data.items,
  })
  const profiles = profilesData ?? []

  const { data: modelSettings } = useQuery({
    queryKey: ['modelSettings'],
    queryFn: async () => (await modelSettingsApi.get()).data,
    staleTime: 30_000,
    retry: false,
  })
  const activeProfile = profiles.find((p) => p.id === profileId) ?? null
  const savedModels = modelSettings?.saved_models ?? []
  const resolveModelLabel = (modelId?: string) => {
    if (!modelId || modelId === 'default') return modelSettings?.model || '未配置'
    return savedModels.find((m) => m.id === modelId)?.model || modelSettings?.model || '未配置'
  }
  const effectiveScoreModel = resolveModelLabel(activeProfile?.score_model_id)
  const effectiveComposeModel = resolveModelLabel(activeProfile?.compose_model_id)
  const modelBadgeText =
    effectiveScoreModel === effectiveComposeModel
      ? `模型：${effectiveScoreModel}`
      : `评分：${effectiveScoreModel} / 撰写：${effectiveComposeModel}`

  useEffect(() => {
    if (!profileId && profiles.length > 0) {
      const def = profiles.find((p) => p.is_default) ?? profiles[0]
      setProfileId(def.id)
    }
  }, [profiles, profileId])

  const { data: runsData } = useQuery({
    queryKey: ['briefing', 'runs'],
    queryFn: async () => (await briefingApi.listRuns(30)).data.items,
    refetchInterval: (query) => {
      const items = query.state.data ?? []
      return items.some((r) => r.status === 'running') ? 2000 : false
    },
  })
  const runs = runsData ?? []

  const runningRun = runs.find((r) => r.status === 'running') ?? null
  const trackedRunId = activeRunId ?? runningRun?.id ?? null

  const { data: activeRun } = useQuery({
    queryKey: ['briefing', 'run', trackedRunId],
    queryFn: async () => (trackedRunId ? (await briefingApi.getRun(trackedRunId, false)).data : null),
    enabled: Boolean(trackedRunId),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'running' ? 1500 : false
    },
  })

  // 当轮运行结束时刷新简报、信源健康度与运行列表
  useEffect(() => {
    if (!activeRun || !activeRunId) return
    if (activeRun.status === 'completed') {
      toast.success(`简报生成完成：${activeRun.stage_detail}`)
      setActiveRunId(null)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'runs'] })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'sources'] })
      setSubTab('briefings')
    } else if (activeRun.status === 'failed') {
      toast.error(activeRun.error || '简报生成失败')
      setActiveRunId(null)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'runs'] })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'sources'] })
    }
  }, [activeRun, activeRunId, queryClient])

  const handleRunNow = async () => {
    if (!profileId) {
      toast.error('请先选择或创建一个主题档案')
      return
    }
    setTriggering(true)
    try {
      const { data } = await briefingApi.triggerRun(profileId, forceIgnoreSeen, enableEnrich)
      setActiveRunId(data.run.id)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'runs'] })
      toast.info(`已启动「${data.run.profile_name}」生成任务`)
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '启动生成任务失败')
    } finally {
      setTriggering(false)
    }
  }

  const isRunning = Boolean(runningRun || activeRun?.status === 'running')

  return (
    <div className="flex h-full min-h-0 w-full flex-col bg-app-bg">
      <header className="mb-4 flex flex-none flex-col gap-3 px-5 pt-6 lg:px-7 lg:pt-7">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-[20px] font-semibold tracking-tight text-ink">AI 简报</h1>
            <p className="mt-1 text-[12.5px] text-ink-muted">
              国内社媒热榜与知识库动态优先，融合海外技术源，经 AI 评分、跨源去重后生成可执行的每日情报简报。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span
              onClick={onGoModelSettings}
              title="点击前往「模型设置」管理默认模型与多模型池"
              className="cursor-pointer rounded-md border border-line bg-app-surface px-2.5 py-1.5 font-mono text-[11.5px] text-ink-muted transition-colors hover:text-ink"
            >
              {modelBadgeText}
            </span>
            <Button variant="outline" size="sm" onClick={onGoModelSettings} className="gap-1.5">
              <Settings2 className="h-3.5 w-3.5" />
              模型设置
            </Button>
            <div className="w-[210px]">
              <Select value={profileId || 'none'} onValueChange={(v) => v !== 'none' && setProfileId(v)}>
                <SelectTrigger className="h-9 bg-app-surface">
                  <SelectValue placeholder="选择主题档案" />
                </SelectTrigger>
                <SelectContent>
                  {profiles.length === 0 ? (
                    <SelectItem value="none">暂无档案</SelectItem>
                  ) : (
                    profiles.map((p) => (
                      <SelectItem key={p.id} value={p.id}>
                        {p.name}
                      </SelectItem>
                    ))
                  )}
                </SelectContent>
              </Select>
            </div>
            <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-ink-muted" title="联网补全热搜事件背景并抓取相关报道正文">
              <Checkbox
                checked={enableEnrich}
                onCheckedChange={(checked) => setEnableEnrich(Boolean(checked))}
              />
              深度背景
            </label>
            <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-ink-muted">
              <Checkbox
                checked={forceIgnoreSeen}
                onCheckedChange={(checked) => setForceIgnoreSeen(Boolean(checked))}
              />
              忽略去重
            </label>
            <Button
              size="sm"
              onClick={handleRunNow}
              disabled={triggering || isRunning || !profileId}
              className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90"
            >
              {triggering || isRunning ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              {isRunning ? '正在生成...' : '立即生成简报'}
            </Button>
          </div>
        </div>

        {(activeRun?.status === 'running' || runningRun) && (
          <div className="rounded-xl border border-line bg-app-surface px-4 py-3">
            <div className="mb-1.5 flex items-center justify-between gap-2 text-[12px]">
              <span className="flex items-center gap-2 font-medium text-ink">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-muted" />
                {(activeRun ?? runningRun)?.stage_detail || '流水线运行中...'}
              </span>
              <div className="flex items-center gap-2">
                <span className="font-mono text-ink-muted">
                  {(activeRun ?? runningRun)?.progress ?? 0}%
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-6 px-2 text-[11px] text-ink-muted hover:text-bad"
                  onClick={async () => {
                    const id = (activeRun ?? runningRun)?.id
                    if (!id) return
                    try {
                      await briefingApi.cancelRun(id)
                      setActiveRunId(null)
                      toast.info('已取消生成任务')
                      void queryClient.invalidateQueries({ queryKey: ['briefing', 'runs'] })
                    } catch (error) {
                      toast.error(getApiErrorMessage(error) || '取消失败')
                    }
                  }}
                >
                  取消
                </Button>
              </div>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
              <div
                className="h-full rounded-full bg-ink transition-all duration-300"
                style={{ width: `${(activeRun ?? runningRun)?.progress ?? 5}%` }}
              />
            </div>
          </div>
        )}

        <PageTabs items={TABS} value={subTab} onChange={setSubTab} />
      </header>

      <div
        className={
          subTab === 'briefings'
            ? 'min-h-0 flex-1 overflow-y-auto px-5 pb-6 lg:flex lg:flex-col lg:overflow-hidden lg:px-7 lg:pb-7'
            : 'min-h-0 flex-1 overflow-y-auto px-5 pb-6 lg:px-7 lg:pb-7'
        }
      >
        {subTab === 'briefings' && (
          <BriefingsView
            isRunning={isRunning}
            runningDetail={(activeRun ?? runningRun)?.stage_detail || ''}
            onRunNow={handleRunNow}
            onGoKnowledge={onGoKnowledge}
            onGoCrawl={onGoCrawl}
            onGoChannels={() => setSubTab('channels')}
            onGoPipeline={() => setSubTab('pipeline')}
            onGoPublish={onGoPublish}
          />
        )}
        {subTab === 'sources' && <SourcesView />}
        {subTab === 'profiles' && <ProfilesView />}
        {subTab === 'channels' && <ChannelsView />}
        {subTab === 'pipeline' && <PipelineView initialRunId={trackedRunId ?? runs[0]?.id ?? null} />}
      </div>
    </div>
  )
}
