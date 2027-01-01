import { useEffect, useState } from 'react'
import {
  AlertCircle,
  BookOpen,
  Copy,
  Download,
  ExternalLink,
  Gamepad2,
  Loader2,
  MessageSquare,
  Play,
  Search,
  Settings2,
  ShieldCheck,
  Star,
} from 'lucide-react'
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
import { getApiErrorMessage } from '@/lib/apiError'
import {
  galleryApi,
  proxySourceImageUrl,
  sourcePluginsApi,
  tagFilterApi,
} from '@/lib/workbenchExtensionsApi'
import type { MediaEpisodeOption, MediaStreamOption } from './PrivateMediaPlayerDialog'
import type { ComicChapterOption, ComicPageItem } from './PrivateComicReaderDialog'
import { cn } from '@/lib/utils'

export interface DetailTarget {
  sourceId: string
  sourceName: string
  itemId: string
  title?: string
  cover?: string
  author?: string
  kind?: string
  tags?: string[]
  pages?: string[]
}

export interface NovelChapterOption {
  id: string
  title: string
}

interface PrivateDetailDialogProps {
  target: DetailTarget | null
  blurCovers: boolean
  isFavorite: boolean
  onClose: () => void
  onReadPages: (title: string, pages: string[]) => void
  onReadComic?: (payload: {
    sourceId: string
    itemId: string
    title: string
    chapterId?: string
    chapters?: ComicChapterOption[]
    chapterIndex?: number
    pageItems: ComicPageItem[]
    hasResolveImage?: boolean
  }) => void
  onReadNovel?: (payload: {
    sourceId: string
    itemId: string
    title: string
    chapters: NovelChapterOption[]
    singleChapterId?: string
    startIndex?: number
  }) => void
  onDownloadOffline: (title: string, pages: string[]) => void
  onToggleFavorite: (detail: DetailTarget) => void
  onPlayMedia?: (payload: {
    title: string
    cover?: string
    mode: 'video' | 'audio'
    streams: MediaStreamOption[]
    episodes: MediaEpisodeOption[]
    initialEpisodeIdx?: number
  }) => void
  onPlayGame?: (payload: { title: string; url: string; kind?: string; player?: string }) => void
  onCrossSearch?: (keyword: string, preferredKind?: string) => void
  siteUrl?: string
  onOpenPluginConfig?: (sourceId: string) => void
}

export function PrivateDetailDialog({
  target,
  blurCovers,
  isFavorite,
  onClose,
  onReadPages,
  onReadComic,
  onReadNovel,
  onDownloadOffline,
  onToggleFavorite,
  onPlayMedia,
  onPlayGame,
  onCrossSearch,
  siteUrl,
  onOpenPluginConfig,
}: PrivateDetailDialogProps) {
  const [loading, setLoading] = useState(false)
  const [browserLoginLoading, setBrowserLoginLoading] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)
  const [detailData, setDetailData] = useState<Record<string, unknown> | null>(null)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [translatedTags, setTranslatedTags] = useState<
    Array<{ tag: string; translated: string; matched: boolean }>
  >([])
  const [comments, setComments] = useState<Array<Record<string, unknown>>>([])
  const [commentsLoading, setCommentsLoading] = useState(false)
  const [commentsLoaded, setCommentsLoaded] = useState(false)
  const [resolvingMedia, setResolvingMedia] = useState(false)
  const [resolvingChapter, setResolvingChapter] = useState(false)
  const [resolvingGame, setResolvingGame] = useState(false)
  const [exportingTavern, setExportingTavern] = useState(false)
  const [gameResources, setGameResources] = useState<
    Array<{
      id: string
      title: string
      version?: string
      size?: string
      notes?: string
      channels: Array<{ id: string; label: string; kind?: string; url?: string; size?: string }>
    }>
  >([])
  const [gameResourcesLoading, setGameResourcesLoading] = useState(false)
  const [gameResourcesLoaded, setGameResourcesLoaded] = useState(false)
  const [resolvingResKey, setResolvingResKey] = useState<string | null>(null)
  const [resolvedResMap, setResolvedResMap] = useState<
    Record<string, { urls: string[]; extractionCode?: string; archivePassword?: string }>
  >({})
  const [savedProg, setSavedProg] = useState<{
    chapterIdx: number
    scrollRatio: number
    updatedAt: string
  } | null>(null)
  const [downloadingSeries, setDownloadingSeries] = useState(false)
  const detailErrorIsQuota = Boolean(
    detailError && /(观看额度|限看|上限|registered less than 7 days|reached today['’]?s limit)/i.test(detailError),
  )
  const detailErrorIsCloudflare = Boolean(
    detailError && /(cloudflare|just a moment|cf-turnstile|challenges\.cloudflare)/i.test(detailError),
  )
  const detailErrorIsCloudFront = Boolean(
    detailError && /(cloudfront|block access from your country)/i.test(detailError),
  )
  const detailErrorIsAuth = Boolean(
    detailError && /(http 401|登录态已失效|需要登录|unauthorized)/i.test(detailError),
  )

  useEffect(() => {
    if (!target) {
      setDetailData(null)
      setDetailError(null)
      setTranslatedTags([])
      setComments([])
      setCommentsLoaded(false)
      setGameResources([])
      setGameResourcesLoaded(false)
      setResolvedResMap({})
      setSavedProg(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setDetailError(null)
    setSavedProg(null)
    void galleryApi
      .getProgress(`${target.sourceId}:${target.itemId}`)
      .then((prog) => {
        if (cancelled || !prog?.updated_at) return
        const idx =
          typeof prog.chapter_index === 'number'
            ? prog.chapter_index
            : typeof prog.page === 'number'
              ? prog.page
              : 0
        setSavedProg({
          chapterIdx: Math.max(0, idx),
          scrollRatio: typeof prog.scroll_ratio === 'number' ? prog.scroll_ratio : 0,
          updatedAt: String(prog.updated_at || ''),
        })
      })
      .catch(() => {})
    sourcePluginsApi
      .invoke(target.sourceId, 'detail', { id: target.itemId })
      .then(async (res) => {
        if (cancelled) return
        const d = (res && typeof res === 'object' ? res : {}) as Record<string, unknown>
        setDetailData(d)
        const rawTags = Array.isArray(d.flatTags)
          ? d.flatTags.map(String)
          : target.tags ?? []
        if (rawTags.length > 0) {
          const tr = await tagFilterApi.translateTags(rawTags).catch(() => [])
          if (!cancelled) setTranslatedTags(tr)
        }
      })
      .catch((err) => {
        if (!cancelled) {
          const msg = getApiErrorMessage(err)
          setDetailError(msg)
          toast.error(msg)
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [target, reloadKey])

  const loadGameResources = async () => {
    if (!target) return
    setGameResourcesLoading(true)
    try {
      const res = (await sourcePluginsApi.invoke(target.sourceId, 'gameResources', {
        id: target.itemId,
      })) as {
        items?: Array<{
          id: string
          title: string
          version?: string
          size?: string
          notes?: string
          channels: Array<{ id: string; label: string; kind?: string; url?: string; size?: string }>
        }>
      } | null
      setGameResources(Array.isArray(res?.items) ? res.items : [])
      setGameResourcesLoaded(true)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setGameResourcesLoading(false)
    }
  }

  const handleResolveGameChannel = async (
    resourceId: string,
    channel: { id: string; label: string; url?: string },
  ) => {
    if (channel.url && !hasResolveGameResource) {
      window.open(channel.url, '_blank', 'noopener,noreferrer')
      return
    }
    if (!target) return
    const key = `${resourceId}:${channel.id}`
    setResolvingResKey(key)
    try {
      const res = (await sourcePluginsApi.invoke(target.sourceId, 'resolveGameResource', {
        id: target.itemId,
        resourceId,
        channelId: channel.id,
      })) as {
        url?: string
        urls?: string[]
        extractionCode?: string
        archivePassword?: string
      } | null
      const urls =
        Array.isArray(res?.urls) && res.urls.length > 0
          ? res.urls
          : res?.url
            ? [res.url]
            : channel.url
              ? [channel.url]
              : []
      if (!urls.length) {
        toast.info('未解析到可用下载链接')
        return
      }
      setResolvedResMap((prev) => ({
        ...prev,
        [key]: {
          urls,
          extractionCode: res?.extractionCode || '',
          archivePassword: res?.archivePassword || '',
        },
      }))
      toast.success(`已解析到 ${urls.length} 条下载链接`)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setResolvingResKey(null)
    }
  }

  const loadComments = async () => {
    if (!target) return
    setCommentsLoading(true)
    try {
      const res = (await sourcePluginsApi.invoke(target.sourceId, 'comments', {
        id: target.itemId,
        page: 1,
      })) as { items?: Array<Record<string, unknown>> } | null
      setComments(Array.isArray(res?.items) ? res.items : [])
      setCommentsLoaded(true)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setCommentsLoading(false)
    }
  }

  const title = String(detailData?.title || target?.title || '作品详情')
  const cover = String(detailData?.cover || target?.cover || '')
  const description = String(detailData?.description || detailData?.intro || '')
  const pages: string[] = Array.isArray(detailData?.pages)
    ? detailData.pages.map(String)
    : target?.pages?.length
      ? target.pages
      : cover
        ? [cover]
        : []
  const mediaStreams: MediaStreamOption[] = Array.isArray(detailData?.mediaStreams)
    ? (detailData.mediaStreams as MediaStreamOption[])
    : []
  const episodes: MediaEpisodeOption[] = Array.isArray(detailData?.episodes)
    ? (detailData.episodes as MediaEpisodeOption[])
    : []
  const gameUrl = String(detailData?.gameUrl || '')
  const workCode = String(detailData?.workCode || '')
  const metadataOnly = Boolean(detailData?.metadataOnly)
  const hasMedia = Boolean(detailData?.hasMedia)
  const hasChapter = Boolean(detailData?.hasChapter)
  const hasResolveImage = Boolean(detailData?.hasResolveImage)
  const hasOnlineGame = Boolean(detailData?.hasOnlineGame)
  const hasGameResources = Boolean(detailData?.hasGameResources)
  const hasResolveGameResource = Boolean(detailData?.hasResolveGameResource)
  const hasTavernAsset = Boolean(detailData?.hasTavernAsset)
  const isNovel =
    target?.kind === 'novel' ||
    String(detailData?.mediaKind || '').toLowerCase() === 'novel' ||
    Boolean(detailData?.hasTextChapter)
  const isGame =
    target?.kind === 'game' ||
    String(detailData?.mediaKind || '').toLowerCase() === 'game' ||
    Boolean(gameUrl) ||
    hasOnlineGame
  const isTavern = target?.kind === 'tavern' || hasTavernAsset
  const rawChaptersList: NovelChapterOption[] = Array.isArray(detailData?.chapters)
    ? (detailData.chapters as Array<Record<string, unknown>>)
        .map((ch, idx) => ({
          id: String(ch?.id ?? ch?.chapterId ?? ''),
          title: String(ch?.title || ch?.name || `第 ${idx + 1} 章`),
        }))
        .filter((ch) => Boolean(ch.id))
    : []
  const isVideoOrAudio =
    target?.kind === 'video' ||
    target?.kind === 'audio' ||
    ['video', 'voice', 'audio', 'asmr'].includes(
      String(detailData?.mediaKind || '').toLowerCase(),
    ) ||
    mediaStreams.length > 0 ||
    episodes.length > 0
  const mediaEpisodes: MediaEpisodeOption[] = isVideoOrAudio
    ? episodes.length > 0
      ? episodes
      : rawChaptersList
    : []
  const novelChapters: NovelChapterOption[] = isNovel ? rawChaptersList : []
  const comicChapters: NovelChapterOption[] =
    !isNovel && !isGame && !isTavern && !isVideoOrAudio ? rawChaptersList : []
  const singleChapterId = detailData?.singleChapterId ? String(detailData.singleChapterId) : undefined
  const mediaMode: 'video' | 'audio' =
    target?.kind === 'audio' ||
    String(detailData?.mediaKind || '').toLowerCase() === 'voice' ||
    mediaStreams.some((s) => s.kind === 'audio')
      ? 'audio'
      : 'video'
  const activeProgressList = isNovel
    ? novelChapters
    : isVideoOrAudio
      ? mediaEpisodes
      : comicChapters
  const savedItemTitle =
    savedProg &&
    savedProg.chapterIdx >= 0 &&
    savedProg.chapterIdx < activeProgressList.length
      ? activeProgressList[savedProg.chapterIdx].title
      : ''

  const handleReadComicChapter = async (ch?: NovelChapterOption, chIdx?: number) => {
    if (!target) return
    const openWithItems = (
      items: ComicPageItem[],
      opts?: {
        chapterId?: string
        chapterIndex?: number
        resolveImage?: boolean
      },
    ) => {
      if (onReadComic) {
        onReadComic({
          sourceId: target.sourceId,
          itemId: target.itemId,
          title,
          chapterId: opts?.chapterId,
          chapters: comicChapters.length > 0 ? comicChapters : undefined,
          chapterIndex: opts?.chapterIndex,
          pageItems: items,
          hasResolveImage: opts?.resolveImage ?? hasResolveImage,
        })
        return
      }
      const urls = items.map((p) => p.url || '').filter(Boolean)
      onReadPages(ch ? `${title} · ${ch.title}` : title, urls.length > 0 ? urls : pages)
    }

    if (!ch && !hasChapter) {
      if (pages.length > 0) {
        openWithItems(pages.map((url, index) => ({ index, url })))
      } else {
        toast.info('该作品暂未解析到可预览的图片页')
      }
      return
    }

    let targetCh = ch || (comicChapters.length > 0 ? comicChapters[0] : undefined)
    let targetChIdx = ch
      ? (chIdx ?? comicChapters.findIndex((c) => c.id === ch.id))
      : comicChapters.length > 0
        ? 0
        : undefined
    if (!ch && comicChapters.length > 1 && target?.sourceId && target?.itemId) {
      try {
        const prog = await galleryApi.getProgress(`${target.sourceId}:${target.itemId}`)
        const savedIdx = typeof prog.chapter_index === 'number' ? prog.chapter_index : -1
        if (savedIdx > 0 && savedIdx < comicChapters.length) {
          targetCh = comicChapters[savedIdx]
          targetChIdx = savedIdx
        }
      } catch {
        // default to first chapter
      }
    }
    const effectiveChapterId = targetCh?.id || singleChapterId

    setResolvingChapter(true)
    try {
      const res = (await sourcePluginsApi.invoke(target.sourceId, 'chapter', {
        id: target.itemId,
        ...(effectiveChapterId ? { chapterId: effectiveChapterId } : {}),
      })) as {
        pages?: string[]
        pageItems?: ComicPageItem[]
        hasResolveImage?: boolean
      } | null

      const resolvedItems: ComicPageItem[] =
        Array.isArray(res?.pageItems) && res.pageItems.length > 0
          ? res.pageItems
          : Array.isArray(res?.pages) && res.pages.length > 0
            ? res.pages.map((url, index) => ({ index, url: String(url) }))
            : []

      if (resolvedItems.length > 0) {
        openWithItems(resolvedItems, {
          chapterId: effectiveChapterId,
          chapterIndex: targetChIdx !== undefined && targetChIdx >= 0 ? targetChIdx : undefined,
          resolveImage: Boolean(res?.hasResolveImage ?? hasResolveImage),
        })
      } else if (pages.length > 0) {
        openWithItems(pages.map((url, index) => ({ index, url })))
      } else {
        toast.info('该章节暂未解析到可预览的图片页')
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setResolvingChapter(false)
    }
  }

  const handlePlayGameClick = async () => {
    if (!onPlayGame || !target) return
    if (gameUrl) {
      onPlayGame({ title, url: gameUrl, kind: 'html' })
      return
    }
    setResolvingGame(true)
    try {
      const res = (await sourcePluginsApi.invoke(target.sourceId, 'onlineGame', {
        id: target.itemId,
      })) as { url?: string; kind?: string; player?: string } | null
      const resolvedUrl = String(res?.url || '').trim()
      if (!resolvedUrl) {
        toast.info('该游戏暂未解析到在线试玩地址')
        return
      }
      onPlayGame({
        title,
        url: resolvedUrl,
        kind: String(res?.kind || 'html'),
        player: String(res?.player || ''),
      })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setResolvingGame(false)
    }
  }

  const handleExportTavernAsset = async () => {
    if (!target) return
    setExportingTavern(true)
    try {
      const res = await sourcePluginsApi.invoke(target.sourceId, 'tavernAsset', {
        id: target.itemId,
      })
      const blob = new Blob([JSON.stringify(res, null, 2)], { type: 'application/json;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${title.replace(/[\\/:*?"<>|]/g, '_')}.json`
      a.click()
      URL.revokeObjectURL(url)
      toast.success('已导出角色卡 / 世界书 JSON')
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setExportingTavern(false)
    }
  }

  const handlePlayClick = async (forcedEpIdx?: number) => {
    if (!onPlayMedia || !target) return
    const resolvedEpIdx =
      typeof forcedEpIdx === 'number' &&
      forcedEpIdx >= 0 &&
      forcedEpIdx < mediaEpisodes.length
        ? forcedEpIdx
        : savedProg &&
            savedProg.chapterIdx >= 0 &&
            savedProg.chapterIdx < mediaEpisodes.length
          ? savedProg.chapterIdx
          : undefined
    if (mediaStreams.length > 0 || mediaEpisodes.length > 0) {
      onPlayMedia({
        title,
        cover,
        mode: mediaMode,
        streams: mediaStreams,
        episodes: mediaEpisodes,
        initialEpisodeIdx: resolvedEpIdx,
      })
      return
    }
    setResolvingMedia(true)
    try {
      const res = (await sourcePluginsApi.invoke(target.sourceId, 'media', {
        id: target.itemId,
      })) as { url?: string; streams?: MediaStreamOption[]; episodes?: MediaEpisodeOption[] } | null
      const resolvedStreams: MediaStreamOption[] =
        Array.isArray(res?.streams) && res.streams.length > 0
          ? res.streams
          : res?.url
            ? [{ label: '默认线路', url: res.url }]
            : []
      if (!resolvedStreams.length) {
        toast.info('该作品暂未解析到可播放的音视频流')
        return
      }
      const resolvedEpisodes: MediaEpisodeOption[] =
        Array.isArray(res?.episodes) && res.episodes.length > 0 ? res.episodes : mediaEpisodes
      const nextMode: 'video' | 'audio' =
        mediaMode === 'audio' || resolvedStreams.some((s) => s.kind === 'audio')
          ? 'audio'
          : 'video'
      onPlayMedia({
        title,
        cover,
        mode: nextMode,
        streams: resolvedStreams,
        episodes: resolvedEpisodes,
        initialEpisodeIdx: resolvedEpIdx,
      })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setResolvingMedia(false)
    }
  }

  return (
    <Dialog open={Boolean(target)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-2xl border-line bg-app-surface text-ink">
        <DialogHeader>
          <DialogTitle className="line-clamp-2 text-[15px]">{title}</DialogTitle>
          <DialogDescription className="text-[12px] text-ink-muted">
            来源：{target?.sourceName} · ID：{target?.itemId}
          </DialogDescription>
        </DialogHeader>

        {loading ? (
          <div className="flex items-center justify-center py-10 text-[12px] text-ink-muted">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            正在拉取作品详情...
          </div>
        ) : (
          <div className="max-h-[65vh] space-y-4 overflow-y-auto pr-1 text-[12.5px]">
            {detailError && target && (
              <div className="space-y-2 rounded-md border border-bad/30 bg-bad-soft p-3 text-[12px] text-bad">
                <div className="flex items-start gap-2 font-medium">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>详情拉取失败：{detailError}</span>
                </div>
                <div className="text-[11.5px] leading-relaxed text-ink-secondary">
                  {detailErrorIsQuota
                    ? '这是来源站点对账号的观看限制，不是浏览器验证、代理或 Cookie 问题。注册未满 7 天的账号每天限看 10 部新视频，发布超过 5 天的视频不受限制；可明天再试，或观看较早发布的视频。'
                    : detailErrorIsCloudflare
                      ? '检测到 Cloudflare 人机验证已过期或被触发。点击下方「浏览器验证并抓取 Cookie」，在弹出的窗口中完成验证并确认详情页能正常打开后关闭窗口，系统会自动保存 Cookie 并重新拉取。'
                      : detailErrorIsCloudFront
                        ? '当前代理节点被 AWS CloudFront 地区或 WAF 防护拦截。请先在代理工具中切换节点，或在「站点配置」中为该站点更换代理地址后重试。'
                        : detailErrorIsAuth
                          ? '目标站点需要登录或当前登录 Cookie 已失效。请点击「浏览器验证并抓取 Cookie」重新登录，或在「站点配置」中手动更新 Cookie。'
                          : '该站点可能触发了 Cloudflare 人机验证、地区限制或需要登录。点击「浏览器验证并抓取 Cookie」后在弹出的浏览器中完成站点验证（含详情页的验证/登录），确认详情页能正常打开后关闭窗口，会自动保存 Cookie 并重新拉取详情；也可手动填写 Cookie 或跨源搜索其他可用源。'}
                </div>
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  {siteUrl && (
                    <a
                      href={siteUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex h-7 items-center gap-1 rounded border border-line bg-app-surface px-2.5 text-[11.5px] font-medium text-ink hover:bg-app-surface-3"
                    >
                      <ExternalLink className="h-3 w-3" />
                      打开原站
                    </a>
                  )}
                  {!detailErrorIsQuota && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={browserLoginLoading}
                    onClick={() => {
                      if (!target) return
                      setBrowserLoginLoading(true)
                      void sourcePluginsApi
                        .browserLogin(target.sourceId)
                        .then((res) => {
                          if (res.ok) {
                            toast.success(`已抓取 ${res.cookie_count} 个 Cookie，正在重新拉取详情`)
                            setReloadKey((k) => k + 1)
                          } else {
                            toast.error('未捕获到 Cookie，请在弹出的浏览器中完成站点验证后关闭窗口')
                          }
                        })
                        .catch((err) => {
                          toast.error(getApiErrorMessage(err))
                        })
                        .finally(() => {
                          setBrowserLoginLoading(false)
                        })
                    }}
                    className="h-7 bg-app-surface px-2.5 text-[11.5px] text-ink"
                  >
                    {browserLoginLoading ? (
                      <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                    ) : (
                      <ShieldCheck className="mr-1 h-3 w-3" />
                    )}
                    浏览器验证并抓取 Cookie
                    </Button>
                  )}
                  {!detailErrorIsQuota && onOpenPluginConfig && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => onOpenPluginConfig(target.sourceId)}
                      className="h-7 bg-app-surface px-2.5 text-[11.5px] text-ink"
                    >
                      <Settings2 className="mr-1 h-3 w-3" />
                      站点配置（填 Cookie）
                    </Button>
                  )}
                  {onCrossSearch && (workCode || title) && (
                    <Button
                      size="sm"
                      onClick={() =>
                        onCrossSearch(
                          workCode || title,
                          target.kind === 'video' ? 'video' : target.kind === 'audio' ? 'audio' : 'gallery',
                        )
                      }
                      className="h-7 bg-ink px-2.5 text-[11.5px] text-app-surface hover:bg-ink/90"
                    >
                      <Search className="mr-1 h-3 w-3" />
                      跨源找可用源
                    </Button>
                  )}
                </div>
              </div>
            )}
            <div className="flex flex-col gap-4 sm:flex-row">
              {cover && (
                <div className="h-44 w-32 shrink-0 overflow-hidden rounded-md border border-line bg-app-surface-2">
                  <img
                    src={proxySourceImageUrl(target?.sourceId || '', cover)}
                    alt={title}
                    referrerPolicy="no-referrer"
                    className={cn(
                      'h-full w-full object-cover',
                      blurCovers && 'scale-105 blur-lg brightness-75',
                    )}
                  />
                </div>
              )}
              <div className="min-w-0 flex-1 space-y-2">
                {(target?.author || Boolean(detailData?.authors)) && (
                  <div className="text-[12px] text-ink-secondary">
                    作者：
                    {Array.isArray(detailData?.authors)
                      ? detailData.authors.join(', ')
                      : target?.author}
                  </div>
                )}
                {description && (
                  <p className="whitespace-pre-line text-[12px] leading-relaxed text-ink-muted">
                    {description}
                  </p>
                )}
                <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-ink-muted">
                  <span>
                    {isNovel
                      ? novelChapters.length > 0
                        ? `小说 · 共 ${novelChapters.length} 章 · 支持在线阅读与离线保存`
                        : '短篇小说 · 支持在线阅读与离线保存'
                      : gameUrl || hasOnlineGame
                        ? '网页游戏 · 支持直接在线游玩'
                        : isGame
                          ? '游戏资源 · 支持下方获取网盘/下载线路'
                        : isTavern
                          ? '角色卡 / 世界书 · 支持导出 SillyTavern JSON'
                          : isVideoOrAudio && mediaEpisodes.length > 0
                            ? `${mediaMode === 'audio' ? '音声 / ASMR' : '视频'} · 共 ${mediaEpisodes.length} ${mediaMode === 'audio' ? '轨' : '集'}`
                          : mediaMode === 'audio' && hasMedia
                            ? '音声 / ASMR · 支持在线播放与离线保存'
                            : comicChapters.length > 0
                              ? `漫画 / 图集 · 共 ${comicChapters.length} 话`
                              : `共 ${pages.length} 页可预览`}
                    {metadataOnly ? ' · 资料库源（仅提供作品信息与剧照，不含正片播放）' : ''}
                  </span>
                  {savedItemTitle && (
                    <span className="shrink-0 rounded bg-good-soft px-1.5 py-0.5 text-[10.5px] font-medium text-good">
                      上次看到：{savedItemTitle}
                    </span>
                  )}
                </div>
              </div>
            </div>

            {isVideoOrAudio && mediaEpisodes.length > 0 && target && onPlayMedia && (
              <div className="rounded-md border border-line bg-app-surface-2 p-3">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[12px] font-medium text-ink">
                  <span>选集列表 ({mediaEpisodes.length})</span>
                  <div className="flex items-center gap-2">
                    {savedItemTitle && (
                      <span className="text-[11px] font-normal text-good">
                        上次：{savedItemTitle}
                      </span>
                    )}
                    {mediaEpisodes.length > 1 && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={downloadingSeries}
                        onClick={async () => {
                          if (!target) return
                          setDownloadingSeries(true)
                          try {
                            const res = await galleryApi.enqueueSeriesMediaTasks({
                              source_id: target.sourceId,
                              source_name: target.sourceName,
                              item_id: target.itemId,
                              title,
                              media_kind: mediaMode === 'audio' ? 'audio' : 'video',
                              episodes: mediaEpisodes.map((ep) => ({
                                id: ep.id,
                                title: ep.title,
                                url: ep.url || '',
                              })),
                            })
                            toast.success(`已将 ${res.count} 集加入离线缓存队列，可在「缓存任务」查看进度`)
                          } catch (err) {
                            toast.error(getApiErrorMessage(err))
                          } finally {
                            setDownloadingSeries(false)
                          }
                        }}
                        className="h-6 bg-app-surface px-2 text-[11px]"
                      >
                        {downloadingSeries ? (
                          <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                        ) : (
                          <Download className="mr-1 h-3 w-3" />
                        )}
                        整部离线
                      </Button>
                    )}
                  </div>
                </div>
                <div className="grid max-h-44 grid-cols-1 gap-1.5 overflow-y-auto sm:grid-cols-2">
                  {mediaEpisodes.map((ep, idx) => {
                    const isLast = savedProg?.chapterIdx === idx
                    return (
                      <button
                        key={`${ep.id}-${idx}`}
                        type="button"
                        disabled={resolvingMedia}
                        onClick={() => void handlePlayClick(idx)}
                        className={cn(
                          'flex items-center justify-between gap-2 rounded border px-2.5 py-1.5 text-left text-[11.5px] disabled:opacity-50',
                          isLast
                            ? 'border-ink bg-ink font-medium text-app-surface'
                            : 'border-line bg-app-surface text-ink hover:bg-app-surface-3',
                        )}
                        title={ep.title}
                      >
                        <span className="min-w-0 flex-1 truncate">{ep.title}</span>
                        {isLast && (
                          <span className="shrink-0 rounded bg-app-surface/20 px-1 py-0.5 text-[10px]">
                            上次
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            {!isNovel && comicChapters.length > 0 && target && (
              <div className="rounded-md border border-line bg-app-surface-2 p-3">
                <div className="mb-2 text-[12px] font-medium text-ink">
                  漫画章节 ({comicChapters.length})
                </div>
                <div className="grid max-h-44 grid-cols-1 gap-1.5 overflow-y-auto sm:grid-cols-2">
                  {comicChapters.map((ch, idx) => {
                    const isLast = savedProg?.chapterIdx === idx
                    return (
                      <button
                        key={`${ch.id}-${idx}`}
                        type="button"
                        disabled={resolvingChapter}
                        onClick={() => void handleReadComicChapter(ch, idx)}
                        className={cn(
                          'flex items-center justify-between gap-2 rounded border px-2.5 py-1.5 text-left text-[11.5px] disabled:opacity-50',
                          isLast
                            ? 'border-ink bg-ink font-medium text-app-surface'
                            : 'border-line bg-app-surface text-ink hover:bg-app-surface-3',
                        )}
                        title={ch.title}
                      >
                        <span className="min-w-0 flex-1 truncate">{ch.title}</span>
                        {isLast && (
                          <span className="shrink-0 rounded bg-app-surface/20 px-1 py-0.5 text-[10px]">
                            上次
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            {isNovel && novelChapters.length > 0 && target && onReadNovel && (
              <div className="rounded-md border border-line bg-app-surface-2 p-3">
                <div className="mb-2 text-[12px] font-medium text-ink">
                  章节目录 ({novelChapters.length})
                </div>
                <div className="grid max-h-44 grid-cols-1 gap-1.5 overflow-y-auto sm:grid-cols-2">
                  {novelChapters.map((ch, idx) => {
                    const isLast = savedProg?.chapterIdx === idx
                    return (
                      <button
                        key={`${ch.id}-${idx}`}
                        type="button"
                        onClick={() =>
                          onReadNovel({
                            sourceId: target.sourceId,
                            itemId: target.itemId,
                            title,
                            chapters: novelChapters,
                            singleChapterId,
                            startIndex: idx,
                          })
                        }
                        className={cn(
                          'flex items-center justify-between gap-2 rounded border px-2.5 py-1.5 text-left text-[11.5px]',
                          isLast
                            ? 'border-ink bg-ink font-medium text-app-surface'
                            : 'border-line bg-app-surface text-ink hover:bg-app-surface-3',
                        )}
                        title={ch.title}
                      >
                        <span className="min-w-0 flex-1 truncate">{ch.title}</span>
                        {isLast && (
                          <span className="shrink-0 rounded bg-app-surface/20 px-1 py-0.5 text-[10px]">
                            上次
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            {translatedTags.length > 0 && (
              <div>
                <div className="mb-1.5 text-[12px] font-medium text-ink">标签</div>
                <div className="flex flex-wrap gap-1.5">
                  {translatedTags.map((item) => (
                    <span
                      key={item.tag}
                      title={item.matched ? `原标签: ${item.tag}` : undefined}
                      className="rounded bg-app-surface-2 px-2 py-0.5 text-[11px] text-ink-secondary"
                    >
                      {item.translated}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {hasGameResources && target && (
              <div className="rounded-md border border-line bg-app-surface-2 p-3">
                <div className="mb-2 flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-[12px] font-medium text-ink">
                    <Download className="h-3.5 w-3.5" />
                    游戏下载资源
                  </span>
                  {!gameResourcesLoaded && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={gameResourcesLoading}
                      onClick={() => void loadGameResources()}
                      className="h-7 text-[11.5px]"
                    >
                      {gameResourcesLoading && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                      加载资源列表
                    </Button>
                  )}
                </div>
                {gameResourcesLoaded && gameResources.length === 0 ? (
                  <div className="text-[11.5px] text-ink-muted">暂无可用的游戏下载资源</div>
                ) : (
                  <div className="space-y-2">
                    {gameResources.map((resItem) => (
                      <div
                        key={resItem.id}
                        className="rounded border border-line bg-app-surface px-2.5 py-2 text-[11.5px]"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium text-ink">{resItem.title}</span>
                          <span className="text-[10.5px] text-ink-muted">
                            {[resItem.version, resItem.size].filter(Boolean).join(' · ')}
                          </span>
                        </div>
                        {resItem.notes && (
                          <div className="mt-0.5 text-[11px] text-ink-muted">{resItem.notes}</div>
                        )}
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {resItem.channels.map((ch) => {
                            const rKey = `${resItem.id}:${ch.id}`
                            const resolved = resolvedResMap[rKey]
                            return (
                              <div key={rKey} className="space-y-1">
                                <Button
                                  variant="outline"
                                  size="sm"
                                  disabled={resolvingResKey === rKey}
                                  onClick={() => void handleResolveGameChannel(resItem.id, ch)}
                                  className="h-7 text-[11px]"
                                >
                                  {resolvingResKey === rKey ? (
                                    <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                                  ) : (
                                    <ExternalLink className="mr-1 h-3 w-3" />
                                  )}
                                  {ch.label}
                                  {ch.size ? ` (${ch.size})` : ''}
                                </Button>
                                {resolved && (
                                  <div className="space-y-1 rounded border border-line bg-app-surface-2 p-2 text-[11px]">
                                    {resolved.urls.map((u, uidx) => (
                                      <a
                                        key={`${u}-${uidx}`}
                                        href={u}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="block truncate text-ink underline underline-offset-2"
                                      >
                                        {u}
                                      </a>
                                    ))}
                                    {(resolved.extractionCode || resolved.archivePassword) && (
                                      <div className="flex flex-wrap items-center gap-2 text-ink-muted">
                                        {resolved.extractionCode && (
                                          <button
                                            type="button"
                                            onClick={() => {
                                              void navigator.clipboard.writeText(resolved.extractionCode!)
                                              toast.success('已复制提取码')
                                            }}
                                            className="inline-flex items-center gap-1 rounded border border-line bg-app-surface px-1.5 py-0.5 text-ink"
                                          >
                                            <Copy className="h-3 w-3" />
                                            提取码：{resolved.extractionCode}
                                          </button>
                                        )}
                                        {resolved.archivePassword && (
                                          <button
                                            type="button"
                                            onClick={() => {
                                              void navigator.clipboard.writeText(resolved.archivePassword!)
                                              toast.success('已复制解压密码')
                                            }}
                                            className="inline-flex items-center gap-1 rounded border border-line bg-app-surface px-1.5 py-0.5 text-ink"
                                          >
                                            <Copy className="h-3 w-3" />
                                            解压码：{resolved.archivePassword}
                                          </button>
                                        )}
                                      </div>
                                    )}
                                  </div>
                                )}
                              </div>
                            )
                          })}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            <div className="rounded-md border border-line bg-app-surface-2 p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-[12px] font-medium text-ink">
                  <MessageSquare className="h-3.5 w-3.5" />
                  原站评论
                </span>
                {!commentsLoaded && (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={commentsLoading}
                    onClick={() => void loadComments()}
                    className="h-7 text-[11.5px]"
                  >
                    {commentsLoading && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                    加载评论
                  </Button>
                )}
              </div>
              {commentsLoaded && comments.length === 0 ? (
                <div className="text-[11.5px] text-ink-muted">暂无评论或该站点不支持评论</div>
              ) : (
                <div className="space-y-2">
                  {comments.slice(0, 20).map((c, idx) => {
                    const authorObj = c.author as { name?: string } | string | undefined
                    const authorName =
                      typeof authorObj === 'string'
                        ? authorObj
                        : authorObj?.name || '匿名用户'
                    return (
                      <div
                        key={String(c.id || idx)}
                        className="rounded border border-line bg-app-surface px-2.5 py-2 text-[11.5px]"
                      >
                        <div className="font-medium text-ink">{authorName}</div>
                        <div className="mt-0.5 text-ink-secondary">
                          {String(c.body || c.content || '')}
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </div>
          </div>
        )}

        <DialogFooter className="flex flex-wrap gap-2">
          {target && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => onToggleFavorite(target)}
              className={cn(isFavorite && 'border-warn/40 bg-warn-soft text-warn')}
            >
              <Star className={cn('mr-1.5 h-3.5 w-3.5', isFavorite && 'fill-current')} />
              {isFavorite ? '已收藏' : '收藏'}
            </Button>
          )}
          <Button
            variant="outline"
            size="sm"
            disabled={!pages.length && !isNovel}
            onClick={() => onDownloadOffline(title, pages)}
          >
            <Download className="mr-1.5 h-3.5 w-3.5" />
            离线缓存
          </Button>
          {(gameUrl || hasOnlineGame) && onPlayGame && (
            <Button
              size="sm"
              disabled={resolvingGame}
              onClick={() => void handlePlayGameClick()}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {resolvingGame ? (
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Gamepad2 className="mr-1.5 h-3.5 w-3.5" />
              )}
              {resolvingGame ? '解析游戏地址...' : '游玩网页游戏'}
            </Button>
          )}
          {isTavern && hasTavernAsset && (
            <Button
              size="sm"
              disabled={exportingTavern}
              onClick={() => void handleExportTavernAsset()}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {exportingTavern ? (
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="mr-1.5 h-3.5 w-3.5" />
              )}
              导出角色卡 JSON
            </Button>
          )}
          {metadataOnly && onCrossSearch && (workCode || title) && (
            <Button
              size="sm"
              onClick={() =>
                onCrossSearch(
                  workCode || title,
                  target?.kind === 'video' ? 'video' : 'gallery',
                )
              }
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              <Search className="mr-1.5 h-3.5 w-3.5" />
              {target?.kind === 'video' ? '跨源找可播视频' : '跨源找可看资源'}
              {workCode ? ` (${workCode})` : ''}
            </Button>
          )}
          {!isNovel &&
            (mediaStreams.length > 0 || mediaEpisodes.length > 0 || (hasMedia && !metadataOnly)) &&
            onPlayMedia && (
              <Button
                size="sm"
                disabled={resolvingMedia}
                onClick={() => void handlePlayClick()}
                className="bg-ink text-app-surface hover:bg-ink/90"
              >
                {resolvingMedia ? (
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="mr-1.5 h-3.5 w-3.5" />
                )}
                {resolvingMedia
                  ? '解析播放源...'
                  : savedItemTitle && isVideoOrAudio && mediaEpisodes.length > 0
                    ? `继续播放 · ${savedItemTitle}`
                    : mediaMode === 'audio'
                      ? '播放音声'
                      : '播放视频'}
              </Button>
            )}
          {isNovel && target && onReadNovel ? (
            <Button
              size="sm"
              onClick={() =>
                onReadNovel({
                  sourceId: target.sourceId,
                  itemId: target.itemId,
                  title,
                  chapters: novelChapters,
                  singleChapterId,
                })
              }
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              <BookOpen className="mr-1.5 h-3.5 w-3.5" />
              开始阅读
            </Button>
          ) : !isGame &&
            !isTavern &&
            !(
              (target?.kind === 'video' || target?.kind === 'audio') &&
              !hasChapter &&
              pages.length <= 1
            ) ? (
            <Button
              size="sm"
              disabled={(!pages.length && !hasChapter) || resolvingChapter}
              onClick={() => void handleReadComicChapter()}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {resolvingChapter ? (
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              ) : (
                <BookOpen className="mr-1.5 h-3.5 w-3.5" />
              )}
              {resolvingChapter ? '拉取图片中...' : '开始阅读'}
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
