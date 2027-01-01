import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  BookmarkPlus,
  Copy,
  Download,
  ExternalLink,
  FilePenLine,
  Film,
  Headphones,
  Image as ImageIcon,
  Languages,
  Layers,
  Loader2,
  RefreshCw,
  Send,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { briefingApi } from '@/lib/briefingApi'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { BriefingItem, BriefingRecord, BriefingSocialCopy } from '@/types/briefing'
import { BriefingVideoDialog } from './BriefingVideoDialog'

interface BriefingsViewProps {
  isRunning?: boolean
  runningDetail?: string
  onRunNow: () => void
  onGoKnowledge: () => void
  onGoCrawl: () => void
  onGoChannels: () => void
  onGoPipeline?: () => void
  onGoPublish?: () => void
}

type BriefingTopicKey = 'ai_tech' | 'biz_policy' | 'world' | 'society'

const TOPIC_META: Array<{ key: BriefingTopicKey; label: string; keywords: string[] }> = [
  {
    key: 'ai_tech',
    label: 'AI 与科技',
    keywords: [
      'ai', '大模型', 'llm', 'gpt', 'claude', 'gemini', 'deepseek', 'openai', 'anthropic',
      '机器人', '具身', '芯片', '显卡', '算力', '开源', '智驾', '自动驾驶', '代码', '算法',
      '存储', '科技', '数码', '苹果', '小米', '华为', '特斯拉', 'agent', 'rag', '客户端', '隐私',
    ],
  },
  {
    key: 'biz_policy',
    label: '商业与政策',
    keywords: [
      '政策', '国补', '补贴', '法案', '修订', '监管', '财报', '营收', '融资', '上市', '股价',
      '市值', '回购', '并购', '央行', '降息', '经济', '商业', '创业', '公司', '行业', '市场',
      '汽车', '新能源', '车企', '电商', '消费', '36氪', '就业',
    ],
  },
  {
    key: 'world',
    label: '国际与宏观',
    keywords: [
      '美国', '俄罗斯', '俄乌', '乌克兰', '欧洲', '安理会', '联合国', '外交', '谈判', '制裁',
      '关税', '中东', '古巴', '朝鲜', '日本', '韩国', '印度', '中美', '国际', '军事', '战争',
      '地缘', '大选', '总统', '欧盟', '哥伦比亚',
    ],
  },
]

function classifyBriefingTopic(item: BriefingItem): BriefingTopicKey {
  const haystack = [
    ...(item.tags ?? []),
    item.headline || item.title || '',
    item.source_name || '',
    (item.summary || '').slice(0, 120),
  ]
    .join(' ')
    .toLowerCase()
  for (const t of TOPIC_META) {
    if (t.keywords.some((kw) => haystack.includes(kw))) {
      return t.key
    }
  }
  return 'society'
}

function topicLabelOf(key: BriefingTopicKey): string {
  return TOPIC_META.find((t) => t.key === key)?.label ?? '社会与热点'
}

function formatTimeHHMM(createdAt: string): string {
  if (!createdAt) return ''
  const date = new Date(createdAt)
  if (!Number.isNaN(date.getTime())) {
    return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
  }
  const match = createdAt.match(/T(\d{2}:\d{2})/)
  return match ? match[1] : ''
}

function localDateStr(date: Date): string {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function formatDateGroupLabel(dateStr: string): string {
  const now = new Date()
  if (dateStr === localDateStr(now)) return `今天 · ${dateStr}`
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  if (dateStr === localDateStr(yesterday)) return `昨天 · ${dateStr}`
  return dateStr
}

export function BriefingsView({
  isRunning = false,
  runningDetail = '',
  onRunNow,
  onGoKnowledge,
  onGoCrawl,
  onGoChannels,
  onGoPipeline,
  onGoPublish,
}: BriefingsViewProps) {
  const queryClient = useQueryClient()
  const [selectedId, setSelectedId] = useState<string>('')
  const [profileFilter, setProfileFilter] = useState<string>('all')
  const [pushing, setPushing] = useState(false)
  const [feedbackMap, setFeedbackMap] = useState<Record<string, 'like' | 'dislike'>>({})
  const [langMode, setLangMode] = useState<'zh' | 'en' | 'bilingual'>('zh')
  const [translating, setTranslating] = useState(false)
  const [audioStyle, setAudioStyle] = useState<'broadcast' | 'podcast'>('broadcast')
  const [audioVoice, setAudioVoice] = useState<string>('zh-CN-XiaoxiaoNeural')
  const [generatingAudio, setGeneratingAudio] = useState(false)
  const [showScript, setShowScript] = useState(false)
  const [posterOpen, setPosterOpen] = useState(false)
  const [generatingPoster, setGeneratingPoster] = useState(false)
  const [posterVersion, setPosterVersion] = useState<number>(0)
  const [copyOpen, setCopyOpen] = useState(false)
  const [copyPlatform, setCopyPlatform] = useState<'xhs' | 'wechat' | 'weibo'>('xhs')
  const [generatingCopy, setGeneratingCopy] = useState(false)
  const [socialCopy, setSocialCopy] = useState<BriefingSocialCopy | null>(null)
  const [videoOpen, setVideoOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [generatingWeekly, setGeneratingWeekly] = useState(false)
  const [topicFilter, setTopicFilter] = useState<'all' | BriefingTopicKey>('all')
  const [highScoreOnly, setHighScoreOnly] = useState(false)
  const [compactMode, setCompactMode] = useState(true)
  const [expandedCards, setExpandedCards] = useState<Set<string>>(() => new Set())

  useEffect(() => {
    setTopicFilter('all')
    setExpandedCards(new Set())
  }, [selectedId])

  const toggleCardExpanded = (key: string) => {
    setExpandedCards((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const handleMuteTag = async (tag: string) => {
    if (!selected?.profile_id || !tag.trim()) return
    try {
      await briefingApi.muteProfileKeyword(selected.profile_id, tag.trim())
      toast.success(`已屏蔽话题「${tag.trim()}」，后续简报将自动过滤`)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'profiles'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '屏蔽话题失败')
    }
  }

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(searchQuery.trim()), 260)
    return () => window.clearTimeout(timer)
  }, [searchQuery])

  const { data: voicesData } = useQuery({
    queryKey: ['briefing', 'voices'],
    queryFn: async () => (await briefingApi.listVoices()).data,
    staleTime: 300_000,
  })
  const voiceOptions = voicesData?.voices ?? []

  const { data: videoJobsData } = useQuery({
    queryKey: ['briefing', 'video-jobs'],
    queryFn: async () => (await briefingApi.listVideoJobs()).data.items,
    refetchInterval: (query) => {
      const items = query.state.data ?? []
      return items.some((j) => j.status === 'running') ? 2000 : false
    },
  })
  const videoJobs = videoJobsData ?? []
  const runningVideoJobs = videoJobs.filter((j) => j.status === 'running')
  const prevRunningVideoIdsRef = useRef<Set<string>>(new Set())

  useEffect(() => {
    const currentRunning = new Set(runningVideoJobs.map((j) => j.briefing_id))
    for (const prevId of prevRunningVideoIdsRef.current) {
      if (currentRunning.has(prevId)) continue
      const finished = videoJobs.find((j) => j.briefing_id === prevId)
      if (!finished) continue
      if (finished.status === 'completed') {
        void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
        void queryClient.invalidateQueries({ queryKey: ['briefing', 'detail', prevId] })
        if (!videoOpen || selectedId !== prevId) {
          toast.success(`抖音短视频已生成：${finished.briefing_title || '点击查看/发布'}`, {
            action: {
              label: '查看/发布',
              onClick: () => {
                setSelectedId(prevId)
                setVideoOpen(true)
              },
            },
          })
        }
      } else if (finished.status === 'failed' && finished.error && finished.error !== '用户已手动取消') {
        if (!videoOpen || selectedId !== prevId) {
          toast.error(`短视频生成失败：${finished.error}`)
        }
      }
    }
    prevRunningVideoIdsRef.current = currentRunning
  }, [videoJobs, runningVideoJobs, queryClient, videoOpen, selectedId])

  const { data: briefingsData, isLoading } = useQuery({
    queryKey: ['briefing', 'briefings', debouncedQuery],
    queryFn: async () =>
      (await briefingApi.listBriefings('', 60, { summaryOnly: true, q: debouncedQuery })).data.items,
  })
  const briefings = briefingsData ?? []

  const profileOptions = useMemo(() => {
    const map = new Map<string, string>()
    for (const b of briefings) {
      if (b.profile_id && !map.has(b.profile_id)) {
        map.set(b.profile_id, b.profile_name || b.profile_id)
      }
    }
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }))
  }, [briefings])

  const filteredBriefings = useMemo(
    () =>
      profileFilter === 'all'
        ? briefings
        : briefings.filter((b) => b.profile_id === profileFilter),
    [briefings, profileFilter],
  )

  const groupedBriefings = useMemo(() => {
    const groups: Array<{ dateStr: string; items: BriefingRecord[] }> = []
    for (const b of filteredBriefings) {
      const key = b.date_str || '未知日期'
      const last = groups[groups.length - 1]
      if (last && last.dateStr === key) {
        last.items.push(b)
      } else {
        groups.push({ dateStr: key, items: [b] })
      }
    }
    return groups
  }, [filteredBriefings])

  useEffect(() => {
    if (profileFilter !== 'all' && !profileOptions.some((p) => p.id === profileFilter)) {
      setProfileFilter('all')
    }
  }, [profileFilter, profileOptions])

  useEffect(() => {
    if (filteredBriefings.length === 0) {
      setSelectedId('')
      return
    }
    if (!selectedId || !filteredBriefings.some((b) => b.id === selectedId)) {
      setSelectedId(filteredBriefings[0].id)
    }
  }, [filteredBriefings, selectedId])

  const selectedSummary: BriefingRecord | null =
    filteredBriefings.find((b) => b.id === selectedId) ?? filteredBriefings[0] ?? null

  const { data: selectedDetail } = useQuery({
    queryKey: ['briefing', 'detail', selectedSummary?.id ?? ''],
    queryFn: async () =>
      selectedSummary?.id ? (await briefingApi.getBriefing(selectedSummary.id)).data : null,
    enabled: Boolean(selectedSummary?.id),
    staleTime: 15_000,
  })

  const selected: BriefingRecord | null =
    selectedDetail && selectedDetail.id === selectedSummary?.id
      ? selectedDetail
      : selectedSummary

  const handleGenerateWeekly = async () => {
    setGeneratingWeekly(true)
    try {
      const targetProfile = profileFilter === 'all' ? '' : profileFilter
      const { data } = await briefingApi.generateWeeklyDigest(targetProfile, 7)
      toast.success('已生成近 7 天趋势周报')
      await queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
      setSelectedId(data.briefing.id)
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '周报生成失败')
    } finally {
      setGeneratingWeekly(false)
    }
  }

  const hasBilingual = Boolean(
    selected &&
      (selected.overview_en || selected.items.some((it) => Boolean(it.headline_en || it.summary_en))),
  )

  useEffect(() => {
    setShowScript(false)
    if (!hasBilingual && langMode !== 'zh') {
      setLangMode('zh')
    }
  }, [selected?.id, hasBilingual, langMode])

  const handleGenerateAudio = async () => {
    if (!selected) return
    setGeneratingAudio(true)
    try {
      await briefingApi.generateAudio(selected.id, {
        style: audioStyle,
        voice: audioVoice,
        partner_voice: 'zh-CN-YunxiNeural',
      })
      toast.success(audioStyle === 'podcast' ? '双人播客生成完成' : '语音晨报生成完成')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'detail', selected.id] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '语音生成失败')
    } finally {
      setGeneratingAudio(false)
    }
  }

  const handleGenerateBilingual = async () => {
    if (!selected) return
    setTranslating(true)
    try {
      await briefingApi.generateBilingual(selected.id)
      toast.success('已生成中英双语对照版')
      setLangMode('bilingual')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'detail', selected.id] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '双语翻译失败')
    } finally {
      setTranslating(false)
    }
  }

  const handleGeneratePoster = async (forceRegenerate = false) => {
    if (!selected) return
    if (!forceRegenerate && selected.has_poster) {
      setPosterOpen(true)
      return
    }
    setGeneratingPoster(true)
    try {
      await briefingApi.generatePoster(selected.id)
      setPosterVersion(Date.now())
      setPosterOpen(true)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'detail', selected.id] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '生成分享长图失败')
    } finally {
      setGeneratingPoster(false)
    }
  }

  const handleGenerateCopy = async () => {
    if (!selected) return
    setGeneratingCopy(true)
    try {
      const { data } = await briefingApi.generateSocialCopy(selected.id, copyPlatform)
      setSocialCopy({
        platform: data.platform,
        title: data.title,
        body: data.body,
        tags: data.tags,
      })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '生成图文文案失败')
    } finally {
      setGeneratingCopy(false)
    }
  }

  const handleCopySocialText = async () => {
    if (!socialCopy) return
    const tags = socialCopy.tags.map((t) => `#${t}`).join(' ')
    const text = `${socialCopy.title}\n\n${socialCopy.body}${tags ? `\n\n${tags}` : ''}`
    try {
      await navigator.clipboard.writeText(text)
      toast.success('已复制完整图文文案')
    } catch {
      toast.error('复制失败，请检查剪贴板权限')
    }
  }

  const handleCopyMarkdown = async () => {
    if (!selected) return
    try {
      await navigator.clipboard.writeText(selected.markdown)
      toast.success('已复制 Markdown 简报')
    } catch {
      toast.error('复制失败，请检查剪贴板权限')
    }
  }

  const handlePushAll = async () => {
    if (!selected) return
    setPushing(true)
    try {
      const { data } = await briefingApi.pushBriefing(selected.id, [])
      const okCount = data.results.filter((r) => r.ok).length
      const failCount = data.results.length - okCount
      if (okCount > 0 && failCount === 0) {
        toast.success(`已成功推送至 ${okCount} 个群渠道`)
      } else if (okCount > 0) {
        toast.warning(`推送完成：成功 ${okCount} 个，失败 ${failCount} 个`)
      } else {
        toast.error(data.results[0]?.message || '推送失败')
      }
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
    } catch (error) {
      const msg = getApiErrorMessage(error) || '推送失败'
      toast.error(msg)
      if (msg.includes('推送渠道')) onGoChannels()
    } finally {
      setPushing(false)
    }
  }

  const handleDelete = async (id: string) => {
    try {
      await briefingApi.deleteBriefing(id)
      toast.success('已删除该期简报')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
      void queryClient.removeQueries({ queryKey: ['briefing', 'detail', id] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '删除失败')
    }
  }

  const handleSendToPool = async (item: BriefingItem) => {
    if (!selected) return
    try {
      await briefingApi.sendToPool(selected.id, {
        title: item.headline || item.title,
        summary: item.summary,
        url: item.url,
        source_name: item.source_name,
        angle: item.angle,
        tags: item.tags,
        fingerprint: item.fingerprint,
      })
      toast.success('已加入「知识库选题池」', {
        action: { label: '去查看', onClick: onGoKnowledge },
      })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '加入选题池失败')
    }
  }

  const handleFeedback = async (item: BriefingItem, action: 'like' | 'dislike') => {
    if (!selected) return
    try {
      await briefingApi.submitFeedback({
        briefing_id: selected.id,
        item_fingerprint: item.fingerprint,
        title: item.headline || item.title,
        action,
        profile_id: selected.profile_id,
        source_name: item.source_name,
      })
      setFeedbackMap((prev) => ({ ...prev, [item.fingerprint]: action }))
      toast.success(action === 'like' ? '已记录偏好：后续优先关注此类内容' : '已记录反馈：后续降低此类内容权重')
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '提交反馈失败')
    }
  }

  if (isLoading) {
    return (
      <div className="flex h-64 items-center justify-center gap-2 text-[13px] text-ink-muted">
        <Loader2 className="h-4 w-4 animate-spin" />
        加载简报中...
      </div>
    )
  }

  if (briefings.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-line bg-app-surface px-6 py-16 text-center">
        {isRunning ? (
          <>
            <Loader2 className="h-8 w-8 animate-spin text-ink-muted" />
            <div className="text-[15px] font-medium text-ink">正在生成首期 AI 简报...</div>
            <p className="max-w-md text-[12.5px] text-ink-muted">
              {runningDetail || '正在抓取信源并由 AI 评分筛选，请稍候...'}
            </p>
            {onGoPipeline && (
              <Button variant="outline" size="sm" onClick={onGoPipeline} className="mt-1">
                查看流水线进度
              </Button>
            )}
          </>
        ) : (
          <>
            <Sparkles className="h-8 w-8 text-ink-muted" />
            <div className="text-[15px] font-medium text-ink">还没有生成过 AI 简报</div>
            <p className="max-w-md text-[12.5px] text-ink-muted">
              已为你内置微博、抖音、知乎、B站、头条热榜、知识库博主动态、36氪、少数派与 Hacker News 信源。点击右上角或下方按钮即可一键生成首期简报。
            </p>
            <Button
              size="sm"
              onClick={onRunNow}
              disabled={isRunning}
              className="mt-1 bg-ink text-app-surface hover:bg-ink/90"
            >
              立即生成首期简报
            </Button>
          </>
        )}
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-3 lg:h-full lg:min-h-0">
      {runningVideoJobs.length > 0 && (
        <div className="flex shrink-0 flex-col gap-2">
          {runningVideoJobs.map((job) => (
            <div key={job.briefing_id} className="rounded-xl border border-line bg-app-surface px-4 py-3">
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[12px]">
                <span className="flex min-w-0 items-center gap-2 font-medium text-ink">
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-ink-muted" />
                  <span className="shrink-0">短视频后台生成中</span>
                  {job.briefing_title && (
                    <span className="truncate text-ink-muted">· {job.briefing_title}</span>
                  )}
                  <span className="truncate font-normal text-ink-muted">
                    — {job.stage_detail || '正在处理...'}
                  </span>
                </span>
                <div className="flex shrink-0 items-center gap-2">
                  <span className="font-mono text-ink-muted">{job.progress ?? 0}%</span>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-6 px-2 text-[11px]"
                    onClick={() => {
                      setSelectedId(job.briefing_id)
                      setVideoOpen(true)
                    }}
                  >
                    查看
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-6 px-2 text-[11px] text-ink-muted hover:text-bad"
                    onClick={async () => {
                      try {
                        await briefingApi.cancelVideo(job.briefing_id)
                        toast.info('已取消短视频生成')
                        void queryClient.invalidateQueries({ queryKey: ['briefing', 'video-jobs'] })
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
                  style={{ width: `${job.progress ?? 5}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      )}
      <div className="grid grid-cols-1 gap-4 lg:min-h-0 lg:flex-1 lg:grid-cols-[260px_minmax(0,1fr)] lg:overflow-hidden">
      {/* 左侧历史列表 */}
      <aside className="flex flex-col gap-2 lg:h-full lg:min-h-0 lg:overflow-hidden">
        <div className="flex items-center justify-between gap-2 px-1">
          <span className="text-[12px] font-medium text-ink-muted">
            历史期数（{filteredBriefings.length}）
          </span>
          <Button
            variant="outline"
            size="sm"
            onClick={handleGenerateWeekly}
            disabled={generatingWeekly}
            className="h-6 gap-1 px-2 text-[11px]"
            title="汇总近 7 天历史简报生成趋势周报"
          >
            {generatingWeekly && <Loader2 className="h-3 w-3 animate-spin" />}
            7天周报
          </Button>
        </div>
        <Input
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="搜索历史简报标题或内容..."
          className="h-8 bg-app-surface text-[12px]"
        />
        {profileOptions.length > 1 && (
          <Select value={profileFilter} onValueChange={setProfileFilter}>
            <SelectTrigger className="h-8 bg-app-surface text-[12px]">
              <SelectValue placeholder="筛选主题档案" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部档案（{briefings.length}）</SelectItem>
              {profileOptions.map((opt) => (
                <SelectItem key={opt.id} value={opt.id}>
                  {opt.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        <div className="flex max-h-[360px] flex-col gap-3 overflow-y-auto pr-1 lg:max-h-none lg:min-h-0 lg:flex-1">
          {groupedBriefings.map((group) => (
            <div key={group.dateStr} className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between px-1 text-[11px] font-medium text-ink-faint">
                <span>{formatDateGroupLabel(group.dateStr)}</span>
                <span className="font-mono">{group.items.length} 份</span>
              </div>
              {group.items.map((b) => {
                const active = selected?.id === b.id
                const hhmm = formatTimeHHMM(b.created_at)
                return (
                  <button
                    key={b.id}
                    type="button"
                    onClick={() => setSelectedId(b.id)}
                    className={cn(
                      'group flex flex-col gap-1.5 rounded-xl border px-3.5 py-2.5 text-left transition-colors',
                      active
                        ? 'border-ink/30 bg-app-surface-2'
                        : 'border-line bg-app-surface hover:bg-app-surface-2',
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="line-clamp-2 text-[13px] font-medium text-ink">{b.title}</span>
                      <Trash2
                        className="h-3.5 w-3.5 shrink-0 text-ink-faint opacity-0 transition-opacity hover:text-bad group-hover:opacity-100"
                        onClick={(e) => {
                          e.stopPropagation()
                          void handleDelete(b.id)
                        }}
                      />
                    </div>
                    <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                      {hhmm && <span className="shrink-0 font-mono text-ink-faint">{hhmm}</span>}
                      <span className="min-w-0 truncate rounded bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                        {b.profile_name}
                      </span>
                      <span className="ml-auto shrink-0 font-mono">{b.item_count} 条</span>
                    </div>
                  </button>
                )
              })}
            </div>
          ))}
        </div>
      </aside>

      {/* 右侧简报阅读器 */}
      {selected && (
        <section className="flex min-w-0 flex-col gap-4 lg:h-full lg:min-h-0 lg:overflow-y-auto lg:pr-1">
          <div className="rounded-xl border border-line bg-app-surface p-5">
            <div className="flex flex-col gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline" className="text-[11px]">
                    {selected.profile_name}
                  </Badge>
                  <span className="font-mono text-[11.5px] text-ink-muted">
                    {selected.date_str}
                    {formatTimeHHMM(selected.created_at) ? ` ${formatTimeHHMM(selected.created_at)}` : ''}
                  </span>
                  <span className="text-[11.5px] text-ink-muted">精选 {selected.item_count} 条</span>
                </div>
                <h2 className="mt-2 text-[18px] font-semibold text-ink">{selected.title}</h2>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {hasBilingual ? (
                  <div className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5 text-[11.5px]">
                    {(
                      [
                        { id: 'zh', label: '中文' },
                        { id: 'en', label: 'EN' },
                        { id: 'bilingual', label: '双语' },
                      ] as const
                    ).map((m) => (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => setLangMode(m.id)}
                        className={cn(
                          'rounded-md px-2 py-1 font-medium transition-colors',
                          langMode === m.id ? 'bg-app-surface text-ink shadow-sm' : 'text-ink-muted hover:text-ink',
                        )}
                      >
                        {m.label}
                      </button>
                    ))}
                  </div>
                ) : (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleGenerateBilingual}
                    disabled={translating}
                    className="gap-1.5"
                  >
                    {translating ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Languages className="h-3.5 w-3.5" />
                    )}
                    双语翻译
                  </Button>
                )}
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleGeneratePoster(false)}
                  disabled={generatingPoster}
                  className="gap-1.5"
                >
                  {generatingPoster ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ImageIcon className="h-3.5 w-3.5" />
                  )}
                  {selected.has_poster ? '查看长图' : '生成长图'}
                </Button>
                {(() => {
                  const selVideoJob = runningVideoJobs.find((j) => j.briefing_id === selected.id)
                  return (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setVideoOpen(true)}
                      className="gap-1.5"
                    >
                      {selVideoJob ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Film className="h-3.5 w-3.5" />
                      )}
                      {selVideoJob ? `生成中 ${selVideoJob.progress}%` : '抖音视频'}
                      {!selVideoJob && selected.has_video && (
                        <span className="h-1.5 w-1.5 rounded-full bg-good" />
                      )}
                    </Button>
                  )
                })()}
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setCopyOpen(true)
                    setSocialCopy(null)
                  }}
                  className="gap-1.5"
                >
                  <FilePenLine className="h-3.5 w-3.5" />
                  图文文案
                </Button>
                <Button variant="outline" size="sm" onClick={handleCopyMarkdown} className="gap-1.5">
                  <Copy className="h-3.5 w-3.5" />
                  复制 Markdown
                </Button>
                <Button
                  size="sm"
                  onClick={handlePushAll}
                  disabled={pushing}
                  className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90"
                >
                  {pushing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                  推送到群
                </Button>
              </div>
            </div>
            {(selected.overview || selected.overview_en) && (
              <div className="mt-4 rounded-lg bg-app-surface-2 px-4 py-3 text-[13.5px] leading-relaxed text-ink">
                <div className="mb-1 text-[11.5px] font-semibold text-ink-muted">今日核心速览</div>
                {langMode !== 'en' && selected.overview && <div>{selected.overview}</div>}
                {langMode !== 'zh' && selected.overview_en && (
                  <div className={cn('text-ink-muted', langMode === 'bilingual' && 'mt-2 border-t border-line pt-2 text-[13px]')}>
                    {selected.overview_en}
                  </div>
                )}
              </div>
            )}

            {/* AI 语音晨报 / 双人播客 */}
            <div className="mt-4 flex flex-col gap-2.5 rounded-lg border border-line bg-app-surface-2/60 p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-[12.5px] font-medium text-ink">
                  <Headphones className="h-4 w-4 text-ink-muted" />
                  AI 语音晨报
                  {selected.has_audio && selected.audio_meta && (
                    <Badge variant="outline" className="border-0 bg-good-soft text-[10.5px] text-good">
                      {selected.audio_meta.style === 'podcast' ? '双人播客' : '单人播音'}
                    </Badge>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="w-[125px]">
                    <Select
                      value={audioStyle}
                      onValueChange={(v) => setAudioStyle(v as 'broadcast' | 'podcast')}
                    >
                      <SelectTrigger className="h-8 bg-app-surface text-[12px]">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="broadcast">单人播音</SelectItem>
                        <SelectItem value="podcast">双人播客</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="w-[175px]">
                    <Select value={audioVoice} onValueChange={setAudioVoice}>
                      <SelectTrigger className="h-8 bg-app-surface text-[12px]">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {voiceOptions.length > 0 ? (
                          voiceOptions.map((v) => (
                            <SelectItem key={v.id} value={v.id}>
                              {v.name}
                            </SelectItem>
                          ))
                        ) : (
                          <SelectItem value="zh-CN-XiaoxiaoNeural">晓晓（女 · 温暖自然）</SelectItem>
                        )}
                      </SelectContent>
                    </Select>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleGenerateAudio}
                    disabled={generatingAudio}
                    className="h-8 gap-1.5 text-[12px]"
                  >
                    {generatingAudio ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Headphones className="h-3.5 w-3.5" />
                    )}
                    {generatingAudio
                      ? '合成中...'
                      : selected.has_audio
                        ? '重新生成'
                        : '生成语音晨报'}
                  </Button>
                </div>
              </div>
              {selected.has_audio && (
                <div className="flex flex-col gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <audio
                      controls
                      className="h-9 min-w-[240px] flex-1"
                      src={briefingApi.audioUrl(selected.id, selected.audio_meta?.created_at)}
                    />
                    <a
                      href={briefingApi.audioUrl(selected.id, selected.audio_meta?.created_at)}
                      download={`${selected.id}.mp3`}
                      className="inline-flex h-8 items-center gap-1 rounded-md border border-line bg-app-surface px-2.5 text-[12px] text-ink-muted hover:text-ink"
                    >
                      <Download className="h-3.5 w-3.5" />
                      MP3
                    </a>
                    {selected.audio_meta?.script && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setShowScript((v) => !v)}
                        className="h-8 px-2.5 text-[12px]"
                      >
                        {showScript ? '隐藏播报稿' : '查看播报稿'}
                      </Button>
                    )}
                  </div>
                  {showScript && selected.audio_meta?.script && (
                    <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap rounded-md border border-line bg-app-surface p-3 font-sans text-[12.5px] leading-relaxed text-ink-muted">
                      {selected.audio_meta.script}
                    </pre>
                  )}
                </div>
              )}
            </div>
          </div>

          {(() => {
            const allItems = selected.items ?? []
            const topicCounts: Partial<Record<BriefingTopicKey, number>> = {}
            for (const it of allItems) {
              const tk = classifyBriefingTopic(it)
              topicCounts[tk] = (topicCounts[tk] ?? 0) + 1
            }
            const topicOrder: BriefingTopicKey[] = ['ai_tech', 'biz_policy', 'world', 'society']
            const activeTopics = topicOrder.filter((k) => (topicCounts[k] ?? 0) > 0)

            const visibleItems = allItems
              .map((item, origIdx) => ({
                item,
                origIdx,
                topic: classifyBriefingTopic(item),
              }))
              .filter(({ item, topic }) => {
                if (topicFilter !== 'all' && topic !== topicFilter) return false
                if (highScoreOnly && (item.score ?? 0) < 8.0) return false
                return true
              })

            const groups: Array<{
              key: BriefingTopicKey
              label: string
              entries: typeof visibleItems
              topScore: number
            }> = []
            if (topicFilter === 'all' && activeTopics.length > 1) {
              const map = new Map<BriefingTopicKey, typeof visibleItems>()
              for (const entry of visibleItems) {
                const list = map.get(entry.topic) ?? []
                list.push(entry)
                map.set(entry.topic, list)
              }
              for (const [k, entries] of map.entries()) {
                groups.push({
                  key: k,
                  label: topicLabelOf(k),
                  entries,
                  topScore: Math.max(...entries.map((e) => Number(e.item.score ?? 0))),
                })
              }
              groups.sort((a, b) => b.topScore - a.topScore)
            } else {
              groups.push({
                key: topicFilter === 'all' ? (activeTopics[0] ?? 'society') : topicFilter,
                label: topicFilter === 'all' ? '精选条目' : topicLabelOf(topicFilter),
                entries: visibleItems,
                topScore: 0,
              })
            }

            const renderCard = (item: BriefingItem, idx: number) => {
              const cardKey = `${item.audit_id || item.fingerprint || idx}-${idx}`
              const fb = feedbackMap[item.fingerprint]
              const merged = item.merged_sources ?? []
              const isExpanded = !compactMode || expandedCards.has(cardKey)
              const hasDeep = Boolean(item.why_it_matters || item.angle || (item.references && item.references.length > 0))
              return (
                <article
                  key={cardKey}
                  className="flex flex-col gap-3 rounded-xl border border-line bg-app-surface p-4 lg:p-5"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex min-w-0 flex-1 items-start gap-2.5">
                      <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-app-surface-3 font-mono text-[12px] font-semibold text-ink">
                        {idx + 1}
                      </span>
                      <div className="min-w-0 flex-1">
                        <h3 className="text-[15px] font-semibold leading-snug text-ink">
                          {langMode === 'en' && item.headline_en
                            ? item.headline_en
                            : item.headline || item.title}
                        </h3>
                        {langMode === 'bilingual' && item.headline_en && (
                          <div className="mt-0.5 text-[13px] font-medium text-ink-muted">
                            {item.headline_en}
                          </div>
                        )}
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11.5px]">
                          <Badge
                            variant="outline"
                            className={cn(
                              'border-0 px-2 py-0.5 font-mono text-[11px]',
                              (item.score ?? 0) >= 8
                                ? 'bg-good-soft text-good'
                                : 'bg-app-surface-3 text-ink',
                            )}
                          >
                            {item.score ?? '-'} 分
                          </Badge>
                          <Badge variant="outline" className="px-2 py-0.5 text-[11px] text-ink-muted">
                            {item.region === 'overseas' ? '海外' : '国内'}
                          </Badge>
                          {merged.length > 1 ? (
                            <Badge variant="outline" className="gap-1 border-good/20 bg-good-soft px-2 py-0.5 text-[11px] text-good">
                              <Layers className="h-3 w-3" />
                              {merged.length} 源印证：{merged.join(' / ')}
                            </Badge>
                          ) : (
                            <span className="text-ink-muted">{item.source_name}</span>
                          )}
                          {item.tags?.map((tag) => (
                            <button
                              key={tag}
                              type="button"
                              onClick={() => void handleMuteTag(tag)}
                              title={`点击屏蔽话题「${tag}」，后续简报不再推送`}
                              className="rounded bg-app-surface-2 px-1.5 py-0.5 text-[11px] text-ink-muted transition-colors hover:bg-bad-soft hover:text-bad"
                            >
                              #{tag}
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>
                  </div>

                  {(item.summary || item.summary_en) && (
                    <div className="space-y-1.5 text-[13.5px] leading-relaxed text-ink">
                      {langMode !== 'en' && item.summary && (
                        <p className={cn(!isExpanded && 'line-clamp-2 text-ink-muted')}>{item.summary}</p>
                      )}
                      {langMode !== 'zh' && item.summary_en && (
                        <p className={cn(langMode === 'bilingual' && 'text-[13px] text-ink-muted', !isExpanded && 'line-clamp-2')}>
                          {item.summary_en}
                        </p>
                      )}
                    </div>
                  )}

                  {item.key_points && item.key_points.length > 0 && (
                    <div className="rounded-lg border border-line/70 bg-app-surface-2/60 px-3.5 py-2.5">
                      <div className="mb-1 text-[11px] font-semibold text-ink-muted">核心要点</div>
                      <ul className="space-y-1 text-[12.5px] leading-relaxed text-ink">
                        {(isExpanded ? item.key_points : item.key_points.slice(0, 2)).map((pt, pIdx) => (
                          <li key={pIdx} className="flex items-start gap-2">
                            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-ink-muted" />
                            <span>{pt}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {isExpanded && (item.why_it_matters || item.angle) && (
                    <div className="grid grid-cols-1 gap-3 rounded-lg bg-app-surface-2 px-4 py-3 text-[12.5px] leading-relaxed md:grid-cols-2">
                      {item.why_it_matters && (
                        <div>
                          <div className="mb-0.5 font-medium text-ink">深度影响</div>
                          <div className="text-ink-muted">{item.why_it_matters}</div>
                        </div>
                      )}
                      {item.angle && (
                        <div>
                          <div className="mb-0.5 font-medium text-ink">选题切入点</div>
                          <div className="text-ink-muted">{item.angle}</div>
                        </div>
                      )}
                    </div>
                  )}

                  {isExpanded && item.references && item.references.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
                      <span className="text-ink-muted">参考背景：</span>
                      {item.references.map((ref, rIdx) => (
                        <a
                          key={rIdx}
                          href={ref.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex max-w-[260px] items-center gap-1 truncate rounded-md border border-line bg-app-surface-2 px-2 py-0.5 text-ink-muted transition-colors hover:text-ink"
                          title={ref.title}
                        >
                          <ExternalLink className="h-3 w-3 shrink-0" />
                          <span className="truncate">{ref.title || ref.url}</span>
                        </a>
                      ))}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => handleSendToPool(item)}
                        className="h-7 gap-1.5 text-[11.5px]"
                      >
                        <BookmarkPlus className="h-3.5 w-3.5" />
                        入选题池
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={onGoCrawl}
                        className="h-7 gap-1.5 text-[11.5px]"
                      >
                        去深度采集
                      </Button>
                      {compactMode && hasDeep && (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => toggleCardExpanded(cardKey)}
                          className="h-7 px-2.5 text-[11.5px] text-ink-muted hover:text-ink"
                        >
                          {isExpanded ? '收起详情' : '展开影响与选题'}
                        </Button>
                      )}
                      {item.url && (
                        <a
                          href={item.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex h-7 items-center gap-1 rounded-md border border-line px-2 text-[11.5px] text-ink-muted transition-colors hover:bg-app-surface-2 hover:text-ink"
                        >
                          <ExternalLink className="h-3 w-3" />
                          原文
                        </a>
                      )}
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => handleFeedback(item, 'like')}
                        className={cn(
                          'inline-flex h-7 w-7 items-center justify-center rounded-md border border-line transition-colors',
                          fb === 'like'
                            ? 'border-good/30 bg-good-soft text-good'
                            : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink',
                        )}
                        title="喜欢此类内容（提升后续评分权重）"
                      >
                        <ThumbsUp className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleFeedback(item, 'dislike')}
                        className={cn(
                          'inline-flex h-7 w-7 items-center justify-center rounded-md border border-line transition-colors',
                          fb === 'dislike'
                            ? 'border-bad/30 bg-bad-soft text-bad'
                            : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink',
                        )}
                        title="降低此类内容权重"
                      >
                        <ThumbsDown className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </article>
              )
            }

            return (
              <div className="flex flex-col gap-3">
                {/* 主题分组与快速筛选工具栏 */}
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-app-surface px-3.5 py-2.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setTopicFilter('all')}
                      className={cn(
                        'rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors',
                        topicFilter === 'all'
                          ? 'bg-app-surface-3 text-ink'
                          : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink',
                      )}
                    >
                      全部 ({allItems.length})
                    </button>
                    {activeTopics.map((tk) => (
                      <button
                        key={tk}
                        type="button"
                        onClick={() => setTopicFilter(tk)}
                        className={cn(
                          'rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors',
                          topicFilter === tk
                            ? 'bg-app-surface-3 text-ink'
                            : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink',
                        )}
                      >
                        {topicLabelOf(tk)} ({topicCounts[tk]})
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setHighScoreOnly((v) => !v)}
                      className={cn(
                        'rounded-md border px-2.5 py-1 text-[11.5px] font-medium transition-colors',
                        highScoreOnly
                          ? 'border-good/30 bg-good-soft text-good'
                          : 'border-line bg-app-surface text-ink-muted hover:text-ink',
                      )}
                    >
                      高分 ≥8.0
                    </button>
                    <button
                      type="button"
                      onClick={() => setCompactMode((v) => !v)}
                      className="rounded-md border border-line bg-app-surface px-2.5 py-1 text-[11.5px] text-ink-muted transition-colors hover:bg-app-surface-2 hover:text-ink"
                    >
                      {compactMode ? '精简视图' : '完整视图'}
                    </button>
                  </div>
                </div>

                {visibleItems.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-line bg-app-surface px-4 py-10 text-center text-[12.5px] text-ink-muted">
                    当前筛选条件下没有匹配的简报条目
                  </div>
                ) : (
                  groups.map((grp) => (
                    <div key={grp.key} className="flex flex-col gap-3">
                      {topicFilter === 'all' && activeTopics.length > 1 && (
                        <div className="flex items-center gap-2 px-1 pt-1">
                          <span className="h-3.5 w-1 rounded-full bg-ink" />
                          <span className="text-[13px] font-semibold text-ink">{grp.label}</span>
                          <span className="font-mono text-[11.5px] text-ink-muted">
                            {grp.entries.length} 条
                          </span>
                        </div>
                      )}
                      {grp.entries.map(({ item, origIdx }) => renderCard(item, origIdx))}
                    </div>
                  ))
                )}
              </div>
            )
          })()}
        </section>
      )}

      {/* 高清分享长图预览弹窗 */}
      <Dialog open={posterOpen} onOpenChange={setPosterOpen}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-[560px]">
          <DialogHeader>
            <DialogTitle>分享长图预览</DialogTitle>
          </DialogHeader>
          {selected && (
            <div className="overflow-hidden rounded-lg border border-line bg-app-surface-2">
              <img
                src={briefingApi.posterUrl(selected.id, posterVersion || selected.created_at)}
                alt={selected.title}
                className="h-auto w-full object-contain"
              />
            </div>
          )}
          <DialogFooter className="flex flex-wrap gap-2">
            {selected && (
              <Button
                variant="outline"
                onClick={() => void handleGeneratePoster(true)}
                disabled={generatingPoster}
                className="gap-1.5"
              >
                {generatingPoster ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                重新生成
              </Button>
            )}
            {selected && (
              <a
                href={briefingApi.posterUrl(selected.id, posterVersion || selected.created_at)}
                download={`${selected.id}.png`}
                className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line bg-app-surface px-3 text-[13px] font-medium text-ink hover:bg-app-surface-2"
              >
                <Download className="h-3.5 w-3.5" />
                下载 PNG 长图
              </a>
            )}
            {onGoPublish && (
              <Button
                onClick={() => {
                  setPosterOpen(false)
                  onGoPublish()
                }}
                className="bg-ink text-app-surface hover:bg-ink/90"
              >
                前往发布中心
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 社媒图文文案生成弹窗 */}
      <Dialog open={copyOpen} onOpenChange={setCopyOpen}>
        <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-[600px]">
          <DialogHeader>
            <DialogTitle>生成社媒图文文案</DialogTitle>
          </DialogHeader>
          <div className="grid gap-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-[180px]">
                <Select
                  value={copyPlatform}
                  onValueChange={(v) => setCopyPlatform(v as 'xhs' | 'wechat' | 'weibo')}
                >
                  <SelectTrigger className="bg-app-surface">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="xhs">小红书图文</SelectItem>
                    <SelectItem value="wechat">微信公众号短讯</SelectItem>
                    <SelectItem value="weibo">微博长文</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <Button
                onClick={handleGenerateCopy}
                disabled={generatingCopy}
                className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90"
              >
                {generatingCopy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {generatingCopy ? '生成中...' : '一键生成'}
              </Button>
            </div>
            {socialCopy && (
              <div className="grid gap-3">
                <div className="grid gap-1.5">
                  <Label>标题</Label>
                  <Input
                    value={socialCopy.title}
                    onChange={(e) => setSocialCopy({ ...socialCopy, title: e.target.value })}
                  />
                </div>
                <div className="grid gap-1.5">
                  <Label>正文</Label>
                  <textarea
                    rows={10}
                    value={socialCopy.body}
                    onChange={(e) => setSocialCopy({ ...socialCopy, body: e.target.value })}
                    className="w-full rounded-md border border-line bg-app-surface px-3 py-2 text-[13px] leading-relaxed text-ink outline-none focus:border-ink/40"
                  />
                </div>
                {socialCopy.tags.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {socialCopy.tags.map((t) => (
                      <Badge key={t} variant="outline" className="text-[11px]">
                        #{t}
                      </Badge>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
          <DialogFooter className="flex flex-wrap gap-2">
            {socialCopy && (
              <Button variant="outline" onClick={handleCopySocialText} className="gap-1.5">
                <Copy className="h-3.5 w-3.5" />
                复制文案
              </Button>
            )}
            {onGoPublish && (
              <Button
                onClick={() => {
                  setCopyOpen(false)
                  onGoPublish()
                }}
                className="bg-ink text-app-surface hover:bg-ink/90"
              >
                前往发布中心
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <BriefingVideoDialog
        open={videoOpen}
        onOpenChange={setVideoOpen}
        briefing={selected}
        voiceOptions={voiceOptions}
        onGoPublish={onGoPublish}
        onVideoReady={() => {
          void queryClient.invalidateQueries({ queryKey: ['briefing', 'briefings'] })
          if (selected?.id) {
            void queryClient.invalidateQueries({ queryKey: ['briefing', 'detail', selected.id] })
          }
        }}
      />
      </div>
    </div>
  )
}
