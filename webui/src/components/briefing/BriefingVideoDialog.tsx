import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Download, Film, Loader2, RotateCcw, Send, ArrowRight, Upload } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { briefingApi } from '@/lib/briefingApi'
import { getApiErrorMessage } from '@/lib/apiError'
import { handoffToPublish } from '@/lib/publishHandoff'
import type {
  BriefingRecord,
  BriefingVideoBgmStyle,
  BriefingVideoScriptMode,
  BriefingVideoTheme,
  BriefingVideoTtsProvider,
  BriefingVoiceOption,
} from '@/types/briefing'

interface BriefingVideoDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  briefing: BriefingRecord | null
  voiceOptions: BriefingVoiceOption[]
  onGoPublish?: () => void
  onVideoReady?: () => void
}

export function BriefingVideoDialog({
  open,
  onOpenChange,
  briefing,
  voiceOptions,
  onGoPublish,
  onVideoReady,
}: BriefingVideoDialogProps) {
  const queryClient = useQueryClient()
  const bgmInputRef = useRef<HTMLInputElement | null>(null)
  const [scriptMode, setScriptMode] = useState<BriefingVideoScriptMode>('single_deep')
  const [bgmStyle, setBgmStyle] = useState<BriefingVideoBgmStyle>('auto')
  const [customBgmFile, setCustomBgmFile] = useState('')
  const [bgmFiles, setBgmFiles] = useState<string[]>([])
  const [uploadingBgm, setUploadingBgm] = useState(false)
  const [theme, setTheme] = useState<BriefingVideoTheme>('tech_dark')
  const [voice, setVoice] = useState<string>('zh-CN-XiaoxiaoNeural')
  const [rate, setRate] = useState<string>('+10%')
  const [selectedIndices, setSelectedIndices] = useState<number[]>([])
  const [autoPublish, setAutoPublish] = useState(false)
  const [enableBgm, setEnableBgm] = useState(true)
  const [enableBgMedia, setEnableBgMedia] = useState(true)
  const [enableAvatar, setEnableAvatar] = useState(false)
  const [showStudioCfg, setShowStudioCfg] = useState(false)
  const [stPexelsKey, setStPexelsKey] = useState('')
  const [stHasPexels, setStHasPexels] = useState(false)
  const [stPexelsMasked, setStPexelsMasked] = useState('')
  const [stPixabayKey, setStPixabayKey] = useState('')
  const [stHasPixabay, setStHasPixabay] = useState(false)
  const [stPixabayMasked, setStPixabayMasked] = useState('')
  const [stTtsProvider, setStTtsProvider] = useState<BriefingVideoTtsProvider>('edge')
  const [stTtsKey, setStTtsKey] = useState('')
  const [stHasTtsKey, setStHasTtsKey] = useState(false)
  const [stTtsMasked, setStTtsMasked] = useState('')
  const [stTtsAppId, setStTtsAppId] = useState('')
  const [stTtsEndpoint, setStTtsEndpoint] = useState('')
  const [stTtsVoiceId, setStTtsVoiceId] = useState('')
  const [stTtsModel, setStTtsModel] = useState('')
  const [savingStudioCfg, setSavingStudioCfg] = useState(false)
  const [testingTts, setTestingTts] = useState(false)
  const [showAvatarCfg, setShowAvatarCfg] = useState(false)
  const [avProvider, setAvProvider] = useState<'custom_webhook' | 'heygen'>('custom_webhook')
  const [avEndpoint, setAvEndpoint] = useState('')
  const [avApiKey, setAvApiKey] = useState('')
  const [avHasKey, setAvHasKey] = useState(false)
  const [avKeyMasked, setAvKeyMasked] = useState('')
  const [avAvatarId, setAvAvatarId] = useState('')
  const [avLayout, setAvLayout] = useState<'pip_circle' | 'pip_rounded'>('pip_circle')
  const [savingAvatarCfg, setSavingAvatarCfg] = useState(false)
  const [testingAvatarCfg, setTestingAvatarCfg] = useState(false)
  const [visibility, setVisibility] = useState<'private' | 'public'>('private')
  const [starting, setStarting] = useState(false)
  const [publishing, setPublishing] = useState(false)
  const [showConfig, setShowConfig] = useState(false)
  const [editTitle, setEditTitle] = useState('')
  const [editDesc, setEditDesc] = useState('')
  const [editTagsText, setEditTagsText] = useState('')
  const [mediaVersion, setMediaVersion] = useState(0)

  const briefingId = briefing?.id ?? ''

  useEffect(() => {
    if (!open || !briefing) return
    setSelectedIndices(briefing.items.length > 0 ? [0] : [])
    setScriptMode('single_deep')
    setShowConfig(false)
    briefingApi
      .getVideoStudioConfig()
      .then((res) => {
        const cfg = res.data
        setStHasPexels(cfg.has_pexels_key)
        setStPexelsMasked(cfg.pexels_key_masked || '')
        setStHasPixabay(cfg.has_pixabay_key)
        setStPixabayMasked(cfg.pixabay_key_masked || '')
        setStTtsProvider(cfg.tts_provider || 'edge')
        setStHasTtsKey(cfg.has_tts_key)
        setStTtsMasked(cfg.tts_key_masked || '')
        setStTtsAppId(cfg.tts_app_id || '')
        setStTtsEndpoint(cfg.tts_endpoint || '')
        setStTtsVoiceId(cfg.tts_voice_id || '')
        setStTtsModel(cfg.tts_model || '')
        setBgmStyle(cfg.bgm_style || 'auto')
        setCustomBgmFile(cfg.custom_bgm_file || '')
        setBgmFiles(cfg.bgm_files || [])
        setStPexelsKey('')
        setStPixabayKey('')
        setStTtsKey('')
      })
      .catch(() => undefined)
    briefingApi
      .getAvatarConfig()
      .then((res) => {
        const cfg = res.data
        setAvProvider(cfg.provider)
        setAvEndpoint(cfg.endpoint_url || '')
        setAvHasKey(cfg.has_api_key)
        setAvKeyMasked(cfg.api_key_masked || '')
        setAvAvatarId(cfg.avatar_id || '')
        setAvLayout(cfg.layout || 'pip_circle')
        setAvApiKey('')
      })
      .catch(() => undefined)
  }, [open, briefing?.id])

  const { data: videoStatus, refetch } = useQuery({
    queryKey: ['briefing', 'video-status', briefingId],
    queryFn: async () => (await briefingApi.getVideoStatus(briefingId)).data,
    enabled: open && Boolean(briefingId),
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 1500 : false),
  })

  const meta = videoStatus?.meta ?? null
  const isRunning = videoStatus?.status === 'running'
  const isCompleted = videoStatus?.status === 'completed' && Boolean(meta)

  useEffect(() => {
    if (!meta) return
    setEditTitle(meta.douyin_title || '')
    setEditDesc(meta.douyin_desc || '')
    setEditTagsText((meta.douyin_tags || []).join(' '))
    setMediaVersion(Date.now())
  }, [meta?.created_at])

  useEffect(() => {
    if (videoStatus?.status === 'completed' && videoStatus.meta) {
      onVideoReady?.()
    }
  }, [videoStatus?.status, videoStatus?.meta?.created_at])

  const handleModeChange = (nextMode: BriefingVideoScriptMode) => {
    setScriptMode(nextMode)
    if (!briefing) return
    if (nextMode === 'single_deep') {
      setSelectedIndices((prev) => (prev.length > 0 ? [prev[0]] : briefing.items.length > 0 ? [0] : []))
    } else {
      setSelectedIndices((prev) => {
        if (prev.length >= 2) return prev
        return Array.from({ length: Math.min(4, briefing.items.length) }, (_, i) => i)
      })
    }
  }

  const toggleIndex = (idx: number, checked: boolean) => {
    if (scriptMode === 'single_deep') {
      setSelectedIndices([idx])
      return
    }
    setSelectedIndices((prev) => {
      if (checked) {
        if (prev.includes(idx)) return prev
        if (prev.length >= 6) {
          toast.info('单个短视频建议最多选择 6 条，保证完播率')
          return prev
        }
        return [...prev, idx].sort((a, b) => a - b)
      }
      return prev.filter((x) => x !== idx)
    })
  }

  const handleStart = async () => {
    if (!briefing) return
    if (selectedIndices.length === 0) {
      toast.error('请至少勾选 1 条简报内容')
      return
    }
    setStarting(true)
    try {
      await briefingApi.generateVideo(briefing.id, {
        theme,
        voice,
        rate,
        item_indices: scriptMode === 'single_deep' ? [selectedIndices[0]] : selectedIndices,
        auto_publish_douyin: autoPublish,
        douyin_visibility: visibility,
        enable_bgm: enableBgm,
        enable_bg_media: enableBgMedia,
        enable_avatar: enableAvatar,
        script_mode: scriptMode,
        bgm_style: bgmStyle,
      })
      setShowConfig(false)
      toast.info('已开始生成抖音 9:16 短视频，可关闭弹窗后台运行')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'video-jobs'] })
      await refetch()
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '启动视频生成失败')
    } finally {
      setStarting(false)
    }
  }

  const handleSaveStudioCfg = async () => {
    setSavingStudioCfg(true)
    try {
      const { data } = await briefingApi.saveVideoStudioConfig({
        ...(stPexelsKey.trim() ? { pexels_api_key: stPexelsKey.trim() } : {}),
        ...(stPixabayKey.trim() ? { pixabay_api_key: stPixabayKey.trim() } : {}),
        tts_provider: stTtsProvider,
        ...(stTtsKey.trim() ? { tts_api_key: stTtsKey.trim() } : {}),
        tts_app_id: stTtsAppId.trim(),
        tts_endpoint: stTtsEndpoint.trim(),
        tts_voice_id: stTtsVoiceId.trim(),
        tts_model: stTtsModel.trim(),
        bgm_style: bgmStyle,
        custom_bgm_file: customBgmFile,
      })
      setStHasPexels(data.has_pexels_key)
      setStPexelsMasked(data.pexels_key_masked || '')
      setStHasPixabay(data.has_pixabay_key)
      setStPixabayMasked(data.pixabay_key_masked || '')
      setStHasTtsKey(data.has_tts_key)
      setStTtsMasked(data.tts_key_masked || '')
      setBgmFiles(data.bgm_files || [])
      setStPexelsKey('')
      setStPixabayKey('')
      setStTtsKey('')
      toast.success('已保存动态素材与拟真配音配置')
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '保存配置失败')
    } finally {
      setSavingStudioCfg(false)
    }
  }

  const handleTestTts = async () => {
    setTestingTts(true)
    try {
      const { data } = await briefingApi.testVideoTts()
      if (data.ok) toast.success(data.message)
      else toast.error(data.message)
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '配音测试失败')
    } finally {
      setTestingTts(false)
    }
  }

  const handleUploadBgm = async (file: File | null | undefined) => {
    if (!file) return
    setUploadingBgm(true)
    try {
      const { data } = await briefingApi.uploadCustomBgm(file)
      setCustomBgmFile(data.filename)
      setBgmFiles(data.config.bgm_files || [])
      setBgmStyle('custom')
      toast.success(`已上传自定义 BGM：${data.filename}`)
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '上传 BGM 失败')
    } finally {
      setUploadingBgm(false)
      if (bgmInputRef.current) bgmInputRef.current.value = ''
    }
  }

  const handleSaveAvatarCfg = async () => {
    setSavingAvatarCfg(true)
    try {
      const { data } = await briefingApi.saveAvatarConfig({
        provider: avProvider,
        endpoint_url: avEndpoint,
        ...(avApiKey.trim() ? { api_key: avApiKey.trim() } : {}),
        avatar_id: avAvatarId,
        layout: avLayout,
      })
      setAvHasKey(data.has_api_key)
      setAvKeyMasked(data.api_key_masked || '')
      setAvEndpoint(data.endpoint_url || '')
      setAvApiKey('')
      toast.success('已保存云端数字人配置')
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '保存数字人配置失败')
    } finally {
      setSavingAvatarCfg(false)
    }
  }

  const handleTestAvatarCfg = async () => {
    setTestingAvatarCfg(true)
    try {
      const { data } = await briefingApi.testAvatarConfig()
      if (data.ok) toast.success(data.message)
      else toast.error(data.message)
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '测试连接失败')
    } finally {
      setTestingAvatarCfg(false)
    }
  }

  const handleCancel = async () => {
    if (!briefing) return
    try {
      await briefingApi.cancelVideo(briefing.id)
      toast.info('已取消生成任务')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'video-jobs'] })
      await refetch()
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '取消失败')
    }
  }

  const parsedTags = () =>
    editTagsText
      .split(/[\s,，、#]+/)
      .map((s) => s.trim())
      .filter(Boolean)
      .slice(0, 5)

  const handleHandoff = () => {
    if (!meta) return
    const ok = handoffToPublish(
      {
        workId: meta.work_id,
        title: editTitle || meta.douyin_title,
        desc: editDesc || meta.douyin_desc,
        topics: parsedTags().join(' '),
        platform: 'douyin',
        includePublished: true,
      },
      onGoPublish,
    )
    if (ok) {
      onOpenChange(false)
      toast.success('已带入发布中心，确认后即可发布抖音')
    }
  }

  const handleDirectPublish = async () => {
    if (!briefing) return
    setPublishing(true)
    try {
      await briefingApi.publishVideoToDouyin(briefing.id, {
        title: editTitle,
        description: editDesc,
        tags: parsedTags(),
        visibility,
      })
      toast.success(
        visibility === 'public' ? '已提交抖音公开发布任务' : '已提交抖音发布任务（仅自己可见）',
      )
      await refetch()
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '提交抖音发布失败')
    } finally {
      setPublishing(false)
    }
  }

  const showResult = isCompleted && !showConfig && meta

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-[780px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Film className="h-4 w-4 text-ink-muted" />
            生成抖音短视频（9:16 竖屏）
          </DialogTitle>
        </DialogHeader>

        {briefing && (
          <div className="grid gap-4 py-1">
            {isRunning && (
              <div className="rounded-xl border border-line bg-app-surface-2 p-4">
                <div className="mb-2 flex items-center justify-between gap-2 text-[12.5px]">
                  <span className="flex items-center gap-2 font-medium text-ink">
                    <Loader2 className="h-4 w-4 animate-spin text-ink-muted" />
                    {videoStatus?.stage_detail || '正在生成短视频...'}
                  </span>
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-ink-muted">{videoStatus?.progress ?? 0}%</span>
                    <Button variant="outline" size="sm" className="h-6 px-2 text-[11px]" onClick={handleCancel}>
                      取消
                    </Button>
                  </div>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
                  <div
                    className="h-full rounded-full bg-ink transition-all duration-300"
                    style={{ width: `${videoStatus?.progress ?? 5}%` }}
                  />
                </div>
                <p className="mt-2.5 text-[11.5px] text-ink-muted">
                  可点击「后台运行」或关闭弹窗，视频会在后台继续合成，完成后自动提醒。
                </p>
              </div>
            )}

            {videoStatus?.status === 'failed' && videoStatus.error && !isRunning && (
              <div className="rounded-xl border border-bad/20 bg-bad-soft px-4 py-2.5 text-[12.5px] text-bad">
                生成失败：{videoStatus.error}
              </div>
            )}

            {showResult ? (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-[240px_1fr]">
                <div className="flex flex-col gap-2">
                  <div className="overflow-hidden rounded-xl border border-line bg-app-surface-2">
                    <video
                      key={mediaVersion}
                      src={briefingApi.videoFileUrl(briefing.id, mediaVersion)}
                      poster={briefingApi.videoCoverUrl(briefing.id, mediaVersion)}
                      controls
                      className="aspect-[9/16] w-full bg-black object-contain"
                    />
                  </div>
                  <div className="flex items-center justify-between text-[11.5px] text-ink-muted">
                    <span className="font-mono">{meta.duration.toFixed(0)}s · 1080×1920</span>
                    <span className="font-mono">{(meta.bytes / 1024 / 1024).toFixed(1)} MB</span>
                  </div>
                </div>
                <div className="flex flex-col gap-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge variant="outline" className="border-0 bg-good-soft text-[11px] text-good">
                      成片已就绪
                    </Badge>
                    <Badge variant="outline" className="text-[11px]">
                      {meta.scene_count} 个分镜
                    </Badge>
                    {meta.script_mode && (
                      <Badge variant="outline" className="text-[11px]">
                        {meta.script_mode === 'single_deep' ? '单条深讲' : '多条速览'}
                      </Badge>
                    )}
                    {meta.tts_provider && (
                      <Badge variant="outline" className="text-[11px]">
                        配音：{meta.tts_provider}
                      </Badge>
                    )}
                    {(meta.broll_video_count ?? 0) > 0 && (
                      <Badge variant="outline" className="border-0 bg-good-soft text-[11px] text-good">
                        {meta.broll_video_count} 段实拍视频
                      </Badge>
                    )}
                    {meta.enable_avatar && (
                      <Badge variant="outline" className="border-0 bg-info-soft text-[11px] text-info">
                        已叠加数字人
                      </Badge>
                    )}
                    {(meta.publish_task_ids?.length ?? 0) > 0 && (
                      <Badge variant="outline" className="text-[11px]">
                        已提交 {meta.publish_task_ids?.length} 次发布
                      </Badge>
                    )}
                  </div>
                  {meta.tts_warning && (
                    <div className="rounded-lg border border-warn/30 bg-warn-soft px-3 py-2 text-[11.5px] text-warn">
                      {meta.tts_warning}
                    </div>
                  )}
                  {meta.avatar_warning && (
                    <div className="rounded-lg border border-warn/30 bg-warn-soft px-3 py-2 text-[11.5px] text-warn">
                      {meta.avatar_warning}
                    </div>
                  )}
                  <div className="grid gap-1.5">
                    <Label>抖音标题</Label>
                    <Input value={editTitle} onChange={(e) => setEditTitle(e.target.value)} />
                  </div>
                  <div className="grid gap-1.5">
                    <Label>作品简介</Label>
                    <textarea
                      rows={4}
                      value={editDesc}
                      onChange={(e) => setEditDesc(e.target.value)}
                      className="w-full rounded-md border border-line bg-app-surface px-3 py-2 text-[12.5px] text-ink outline-none focus:border-ink/40"
                    />
                  </div>
                  <div className="grid gap-1.5">
                    <Label>话题标签（空格分隔，最多 5 个）</Label>
                    <Input value={editTagsText} onChange={(e) => setEditTagsText(e.target.value)} />
                  </div>
                  <div className="grid gap-1.5">
                    <Label>直发可见性</Label>
                    <div className="w-[180px]">
                      <Select value={visibility} onValueChange={(v) => setVisibility(v as 'private' | 'public')}>
                        <SelectTrigger className="h-9 bg-app-surface">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="private">仅自己可见（推荐）</SelectItem>
                          <SelectItem value="public">公开可见</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              !isRunning && (
                <div className="grid gap-3">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="grid gap-1.5">
                      <Label>创作模式</Label>
                      <Select
                        value={scriptMode}
                        onValueChange={(v) => handleModeChange(v as BriefingVideoScriptMode)}
                      >
                        <SelectTrigger className="h-9 bg-app-surface">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="single_deep">单条热点深讲（推荐 · 35-50s 高完播）</SelectItem>
                          <SelectItem value="multi_digest">多条资讯速览（45-75s）</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="grid gap-1.5">
                      <Label>背景音乐风格</Label>
                      <div className="flex items-center gap-2">
                        <Select
                          value={bgmStyle}
                          onValueChange={(v) => setBgmStyle(v as BriefingVideoBgmStyle)}
                        >
                          <SelectTrigger className="h-9 flex-1 bg-app-surface">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="auto">智能匹配（推荐）</SelectItem>
                            <SelectItem value="news_pulse">新闻快讯鼓点</SelectItem>
                            <SelectItem value="tech_drive">科技脉冲律动</SelectItem>
                            <SelectItem value="deep_focus">深度氛围铺底</SelectItem>
                            <SelectItem value="custom">
                              自定义音频{customBgmFile ? `（${customBgmFile}）` : ''}
                            </SelectItem>
                          </SelectContent>
                        </Select>
                        <input
                          ref={bgmInputRef}
                          type="file"
                          accept=".mp3,.wav,.m4a"
                          className="hidden"
                          onChange={(e) => void handleUploadBgm(e.target.files?.[0])}
                        />
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          className="h-9 shrink-0 gap-1 px-2.5 text-[12px]"
                          disabled={uploadingBgm}
                          onClick={() => bgmInputRef.current?.click()}
                        >
                          {uploadingBgm ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Upload className="h-3.5 w-3.5" />
                          )}
                          上传
                        </Button>
                      </div>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div className="grid gap-1.5">
                      <Label>视觉模板</Label>
                      <Select value={theme} onValueChange={(v) => setTheme(v as BriefingVideoTheme)}>
                        <SelectTrigger className="h-9 bg-app-surface">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="tech_dark">深色科技</SelectItem>
                          <SelectItem value="clean_light">极简白卡</SelectItem>
                          <SelectItem value="finance_gold">财经黑金</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="grid gap-1.5">
                      <Label>兜底配音音色（Edge）</Label>
                      <Select value={voice} onValueChange={setVoice}>
                        <SelectTrigger className="h-9 bg-app-surface">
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
                            <SelectItem value="zh-CN-XiaoxiaoNeural">晓晓（女声）</SelectItem>
                          )}
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="grid gap-1.5">
                      <Label>播报语速</Label>
                      <Select value={rate} onValueChange={setRate}>
                        <SelectTrigger className="h-9 bg-app-surface">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="+0%">正常 (+0%)</SelectItem>
                          <SelectItem value="+10%">轻快 (+10% 推荐)</SelectItem>
                          <SelectItem value="+20%">紧凑 (+20%)</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>

                  <div className="grid gap-1.5">
                    <Label>
                      {scriptMode === 'single_deep'
                        ? '选择 1 条爆款主线（将拆解为 5 镜深度解读）'
                        : '选择入镜条目（默认前 4 条，最多 6 条）'}
                    </Label>
                    <div className="grid max-h-52 gap-2 overflow-y-auto rounded-lg border border-line bg-app-surface-2 p-3">
                      {briefing.items.map((it, idx) => (
                        <label
                          key={it.audit_id || it.fingerprint || idx}
                          className="flex cursor-pointer items-start gap-2.5 text-[12.5px] text-ink"
                        >
                          <Checkbox
                            checked={selectedIndices.includes(idx)}
                            onCheckedChange={(checked) => toggleIndex(idx, Boolean(checked))}
                            className="mt-0.5"
                          />
                          <span className="min-w-0 flex-1">
                            <span className="font-medium">{it.headline || it.title}</span>
                            {it.source_name && (
                              <span className="ml-2 text-[11px] text-ink-muted">{it.source_name}</span>
                            )}
                          </span>
                        </label>
                      ))}
                    </div>
                  </div>

                  <div className="grid gap-2 rounded-lg border border-line bg-app-surface-2 p-3">
                    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[12.5px] text-ink">
                      <label className="flex cursor-pointer items-center gap-2">
                        <Switch checked={enableBgMedia} onCheckedChange={setEnableBgMedia} />
                        <span>真实竖屏动态背景 / 洁净配图</span>
                      </label>
                      <label className="flex cursor-pointer items-center gap-2">
                        <Switch checked={enableBgm} onCheckedChange={setEnableBgm} />
                        <span>律动背景音乐（自动闪避）</span>
                      </label>
                      <label className="flex cursor-pointer items-center gap-2">
                        <Switch checked={autoPublish} onCheckedChange={setAutoPublish} />
                        <span>完成后自动发抖音（仅自己可见）</span>
                      </label>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2 text-[12.5px] text-ink">
                      <span className="text-[12px] text-ink-muted">
                        素材源：{stHasPexels || stHasPixabay ? '已接入云端竖屏视频' : '免费兜底（填 Key 更震撼）'} · 配音：
                        {stTtsProvider === 'edge' ? 'Edge-TTS' : stTtsProvider}
                      </span>
                      <button
                        type="button"
                        onClick={() => setShowStudioCfg((v) => !v)}
                        className="text-[12px] text-ink-muted underline-offset-2 hover:text-ink hover:underline"
                      >
                        {showStudioCfg ? '收起素材与配音配置' : '配置动态素材与拟真配音'}
                      </button>
                    </div>
                    {showStudioCfg && (
                      <div className="mt-1 grid gap-2.5 rounded-lg border border-line bg-app-surface p-3">
                        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                          <div className="grid gap-1">
                            <Label className="text-[11.5px]">
                              Pexels API Key{stHasPexels ? `（已存 ${stPexelsMasked}）` : ''}
                            </Label>
                            <Input
                              type="password"
                              value={stPexelsKey}
                              onChange={(e) => setStPexelsKey(e.target.value)}
                              placeholder={stHasPexels ? '留空保持不变' : '免费申请，自动拉取 9:16 竖屏高清视频'}
                              className="h-8 text-[12px]"
                            />
                          </div>
                          <div className="grid gap-1">
                            <Label className="text-[11.5px]">
                              Pixabay API Key{stHasPixabay ? `（已存 ${stPixabayMasked}）` : ''}
                            </Label>
                            <Input
                              type="password"
                              value={stPixabayKey}
                              onChange={(e) => setStPixabayKey(e.target.value)}
                              placeholder={stHasPixabay ? '留空保持不变' : '备用免版权高清视频源'}
                              className="h-8 text-[12px]"
                            />
                          </div>
                        </div>
                        <div className="grid grid-cols-1 gap-2.5 border-t border-line pt-2.5 sm:grid-cols-2">
                          <div className="grid gap-1">
                            <Label className="text-[11.5px]">拟真配音引擎</Label>
                            <Select
                              value={stTtsProvider}
                              onValueChange={(v) => setStTtsProvider(v as BriefingVideoTtsProvider)}
                            >
                              <SelectTrigger className="h-8 bg-app-surface text-[12px]">
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                <SelectItem value="edge">Edge-TTS（免费兜底）</SelectItem>
                                <SelectItem value="volcengine">火山引擎豆包语音（抖音原生感）</SelectItem>
                                <SelectItem value="minimax">MiniMax Speech（拟真度高）</SelectItem>
                                <SelectItem value="openai_compat">OpenAI 兼容 TTS 网关</SelectItem>
                              </SelectContent>
                            </Select>
                          </div>
                          <div className="grid gap-1">
                            <Label className="text-[11.5px]">
                              配音 API Key{stHasTtsKey ? `（已存 ${stTtsMasked}）` : ''}
                            </Label>
                            <Input
                              type="password"
                              value={stTtsKey}
                              onChange={(e) => setStTtsKey(e.target.value)}
                              placeholder={stHasTtsKey ? '留空保持不变' : '填写对应平台 API Key / Token'}
                              className="h-8 text-[12px]"
                            />
                          </div>
                        </div>
                        {stTtsProvider !== 'edge' && (
                          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                            <div className="grid gap-1">
                              <Label className="text-[11.5px]">
                                {stTtsProvider === 'volcengine'
                                  ? 'App ID（必填）'
                                  : stTtsProvider === 'minimax'
                                    ? 'Group ID（可选）'
                                    : '模型名（如 tts-1-hd）'}
                              </Label>
                              <Input
                                value={stTtsProvider === 'openai_compat' ? stTtsModel : stTtsAppId}
                                onChange={(e) =>
                                  stTtsProvider === 'openai_compat'
                                    ? setStTtsModel(e.target.value)
                                    : setStTtsAppId(e.target.value)
                                }
                                placeholder={
                                  stTtsProvider === 'volcengine'
                                    ? '火山引擎应用 AppID'
                                    : stTtsProvider === 'minimax'
                                      ? 'MiniMax GroupId'
                                      : 'tts-1-hd'
                                }
                                className="h-8 text-[12px]"
                              />
                            </div>
                            <div className="grid gap-1">
                              <Label className="text-[11.5px]">音色 ID（留空用默认）</Label>
                              <Input
                                value={stTtsVoiceId}
                                onChange={(e) => setStTtsVoiceId(e.target.value)}
                                placeholder={
                                  stTtsProvider === 'volcengine'
                                    ? 'zh_male_jingqiangkuaiban_moon_bigtts'
                                    : stTtsProvider === 'minimax'
                                      ? 'male-qn-jingying'
                                      : 'alloy'
                                }
                                className="h-8 text-[12px]"
                              />
                            </div>
                            <div className="grid gap-1 sm:col-span-2">
                              <Label className="text-[11.5px]">自定义接口地址（可选，留空走官方地址）</Label>
                              <Input
                                value={stTtsEndpoint}
                                onChange={(e) => setStTtsEndpoint(e.target.value)}
                                placeholder="https://..."
                                className="h-8 text-[12px]"
                              />
                            </div>
                          </div>
                        )}
                        {bgmFiles.length > 0 && (
                          <div className="text-[11.5px] text-ink-muted">
                            已上传自定义 BGM：{bgmFiles.join('、')}
                          </div>
                        )}
                        <div className="flex items-center justify-end gap-2 pt-1">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-7 text-[11.5px]"
                            disabled={testingTts}
                            onClick={handleTestTts}
                          >
                            {testingTts && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                            测试配音
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            className="h-7 bg-ink text-[11.5px] text-app-surface hover:bg-ink/90"
                            disabled={savingStudioCfg}
                            onClick={handleSaveStudioCfg}
                          >
                            {savingStudioCfg && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                            保存配置
                          </Button>
                        </div>
                      </div>
                    )}
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2 text-[12.5px] text-ink">
                      <label className="flex cursor-pointer items-center gap-2">
                        <Switch checked={enableAvatar} onCheckedChange={setEnableAvatar} />
                        <span>启用云端数字人画中画</span>
                      </label>
                      <button
                        type="button"
                        onClick={() => setShowAvatarCfg((v) => !v)}
                        className="text-[12px] text-ink-muted underline-offset-2 hover:text-ink hover:underline"
                      >
                        {showAvatarCfg ? '收起 API 配置' : '配置云端数字人 API'}
                      </button>
                    </div>
                    {showAvatarCfg && (
                      <div className="mt-1 grid gap-2.5 rounded-lg border border-line bg-app-surface p-3">
                        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                          <div className="grid gap-1">
                            <Label className="text-[11.5px]">服务商类型</Label>
                            <Select
                              value={avProvider}
                              onValueChange={(v) => setAvProvider(v as 'custom_webhook' | 'heygen')}
                            >
                              <SelectTrigger className="h-8 bg-app-surface text-[12px]">
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                <SelectItem value="custom_webhook">通用 Webhook（火山/硅基/智影）</SelectItem>
                                <SelectItem value="heygen">HeyGen 官方 API</SelectItem>
                              </SelectContent>
                            </Select>
                          </div>
                          <div className="grid gap-1">
                            <Label className="text-[11.5px]">画中画形态</Label>
                            <Select
                              value={avLayout}
                              onValueChange={(v) => setAvLayout(v as 'pip_circle' | 'pip_rounded')}
                            >
                              <SelectTrigger className="h-8 bg-app-surface text-[12px]">
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                <SelectItem value="pip_circle">右下角圆形小窗（推荐）</SelectItem>
                                <SelectItem value="pip_rounded">右下角竖屏圆角窗</SelectItem>
                              </SelectContent>
                            </Select>
                          </div>
                        </div>
                        <div className="grid gap-1">
                          <Label className="text-[11.5px]">
                            接口地址（Endpoint URL）
                          </Label>
                          <Input
                            value={avEndpoint}
                            onChange={(e) => setAvEndpoint(e.target.value)}
                            placeholder={
                              avProvider === 'heygen'
                                ? 'https://api.heygen.com'
                                : 'https://your-avatar-gateway.example.com/generate'
                            }
                            className="h-8 text-[12px]"
                          />
                        </div>
                        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                          <div className="grid gap-1">
                            <Label className="text-[11.5px]">
                              API Key{avHasKey ? `（已存 ${avKeyMasked}）` : ''}
                            </Label>
                            <Input
                              type="password"
                              value={avApiKey}
                              onChange={(e) => setAvApiKey(e.target.value)}
                              placeholder={avHasKey ? '留空保持不变' : '填写平台 API Key'}
                              className="h-8 text-[12px]"
                            />
                          </div>
                          <div className="grid gap-1">
                            <Label className="text-[11.5px]">形象 ID（Avatar ID）</Label>
                            <Input
                              value={avAvatarId}
                              onChange={(e) => setAvAvatarId(e.target.value)}
                              placeholder="填写数字人形象 ID"
                              className="h-8 text-[12px]"
                            />
                          </div>
                        </div>
                        <div className="flex items-center justify-end gap-2 pt-1">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-7 text-[11.5px]"
                            disabled={testingAvatarCfg}
                            onClick={handleTestAvatarCfg}
                          >
                            {testingAvatarCfg && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                            测试连接
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            className="h-7 bg-ink text-[11.5px] text-app-surface hover:bg-ink/90"
                            disabled={savingAvatarCfg}
                            onClick={handleSaveAvatarCfg}
                          >
                            {savingAvatarCfg && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                            保存配置
                          </Button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              )
            )}
          </div>
        )}

        <DialogFooter className="flex flex-wrap gap-2">
          {showResult ? (
            <>
              <Button variant="outline" onClick={() => setShowConfig(true)} className="gap-1.5">
                <RotateCcw className="h-3.5 w-3.5" />
                重新生成
              </Button>
              {briefing && (
                <a
                  href={briefingApi.videoFileUrl(briefing.id, mediaVersion)}
                  download={`${briefing.id}.mp4`}
                  className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line bg-app-surface px-3 text-[13px] font-medium text-ink hover:bg-app-surface-2"
                >
                  <Download className="h-3.5 w-3.5" />
                  下载 MP4
                </a>
              )}
              {onGoPublish && (
                <Button variant="outline" onClick={handleHandoff} className="gap-1.5">
                  <ArrowRight className="h-3.5 w-3.5" />
                  一键带入发布中心
                </Button>
              )}
              <Button
                onClick={handleDirectPublish}
                disabled={publishing}
                className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90"
              >
                {publishing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                直接发布到抖音
              </Button>
            </>
          ) : isRunning ? (
            <>
              <Button variant="outline" onClick={handleCancel} className="text-ink-muted hover:text-bad">
                取消生成
              </Button>
              <Button
                onClick={() => onOpenChange(false)}
                className="bg-ink text-app-surface hover:bg-ink/90"
              >
                后台运行
              </Button>
            </>
          ) : (
            <Button
              onClick={handleStart}
              disabled={starting || !briefing || selectedIndices.length === 0}
              className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90"
            >
              {starting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {starting ? '启动中...' : '开始生成短视频'}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
