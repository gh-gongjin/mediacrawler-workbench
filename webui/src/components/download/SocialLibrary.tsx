import { useDeferredValue, useEffect, useMemo, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  CheckSquare,
  ChevronDown,
  ChevronRight,
  Download,
  Eraser,
  ExternalLink,
  FileText,
  FolderInput,
  FolderOpen,
  FolderPlus,
  Images,
  ListVideo,
  Loader2,
  Maximize2,
  MoreHorizontal,
  Pencil,
  Play,
  Plus,
  RotateCw,
  Send,
  Sparkles,
  Star,
  Trash2,
  UserCheck,
  UserPlus,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { VideoStage } from '@/components/ui/video-stage'
import { VideoProgressBar } from '@/components/ui/video-progress-bar'
import { VideoToolbar } from '@/components/ui/video-toolbar'
import { useVideoTools } from '@/hooks/useVideoTools'
import { ArticleBody } from '@/components/library/ArticleBody'
import { ImageViewer } from '@/components/library/ImageViewer'
import { MediaOutputsAction } from '@/components/library/mediaOutputs/MediaOutputsAction'
import { TtsAction } from '@/components/library/tts/TtsAction'
import { SummaryEntry } from '@/components/summary/SummaryAction'
import { SummaryPanel } from '@/components/summary/SummaryDialog'
import { NoteComments } from '@/components/data/RecordDetailDialog'
import { contentFavoriteApi, creatorApi, dataApi, downloadApi, libraryApi } from '@/lib/api'
import { CreatorPostsDialog } from '@/components/crawler/CreatorPostsDialog'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes, formatNumber, formatRecordDate } from '@/lib/format'
import { materialDate, materialTime } from '@/lib/materialTime'
import { handoffToPublish, publishWorkPath } from '@/lib/publishHandoff'
import { PLATFORM_CODES } from '@/lib/platforms'
import { cn } from '@/lib/utils'
import { toggleVideoFullscreen } from '@/lib/videoFullscreen'
import { useDownloadParseStore } from '@/store/downloadStore'
import { type DraggableHandleProps, useDraggableDialog } from '@/hooks/useDraggableDialog'
import { summaryItemOf, useSummaryLookup } from '@/hooks/useSummary'
import { useVideoSubtitles } from '@/hooks/useVideoSubtitles'
import { PopoutPlayerButton } from '@/components/player/PopoutPlayerButton'
import type { CreatorFavorite, NoteRecord } from '@/types/crawler'
import type { Material } from '@/types/library'
import type { SummaryLookupItem } from '@/types/summary'
import type { WatermarkTarget } from '@/types/download'
import { WatermarkDrawer } from './WatermarkDrawer'
import { LibrarySearch, matchesQuery } from './LibrarySearch'
import { WordCloudView } from './WordCloudView'
import { ContextMenu, MenuDivider, MenuItem } from './ContextMenu'

interface SocialLibraryProps {
  onGoParse: () => void
  onGoPublish?: () => void
  locale: string
  /** 从任务页「查看数据」跳过来时带的批次，进来直接定位到这一批 */
  initialBatchId?: string | null
}

const UNGROUPED_KEY = '__social_ungrouped__'
const UNKNOWN_CREATOR_KEY = '__social_unknown_creator__'
// 列表视图默认只拉前 60 条，滑到底再续；分组视图仍需全量才能算批次计数
const LIST_PAGE_SIZE = 60

interface LibraryGroup {
  id: string
  label: string
  items: Material[]
  children?: LibraryGroup[]
  /** 用户手建分组时带上真实 group_id，树节点据此显示改名 / 删除入口 */
  manageId?: string
}

/** 分组视图的网格、列表顺序都按采集入库时间倒序——「最新采集」的语义就是这个。 */
function sortByCollected(items: Material[]): Material[] {
  return [...items].sort((a, b) => materialTime(b) - materialTime(a))
}

/** 落盘媒体走本地服务的流式接口；封面多为平台图床，浏览器要直连。 */
function mediaPreviewUrl(localPath: string): string | null {
  if (!localPath) return null
  const relative = localPath.replace(/^data\//, '')
  if (!relative.includes('/media/') && !relative.startsWith('downloads/')) return null
  return `/api/data/media/${relative.split('/').map(encodeURIComponent).join('/')}`
}

function isVideoFile(path: string): boolean {
  return /\.(mp4|webm|mov|m4v|mkv|flv|ts|avi)$/i.test(path)
}

function TypeIcon({ type, className }: { type: Material['type']; className?: string }) {
  if (type === 'video') return <Play className={className} />
  if (type === 'gallery') return <Images className={className} />
  return <FileText className={className} />
}

/** 封面候选：优先落盘图片，再依次尝试 cover 地址；旧数据 cover 是逗号拼接的多候选串，整串塞 src 必挂。 */
function coverCandidates(material: Material): string[] {
  const candidates: string[] = []
  if (material.local) {
    const localImage = material.media_paths.find((path) => !isVideoFile(path))
    const url = localImage ? mediaPreviewUrl(localImage) : null
    if (url) candidates.push(url)
  }
  if (material.cover) {
    candidates.push(
      ...material.cover
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
    )
  }
  // 兜底：封面文件缺失/损坏（有的平台封面是 HEIC 或签名直链已过期）时，
  // 从本地视频抽一帧当封面，避免整行只剩一个占位图标
  if (material.local && isVideoFile(material.local_path)) {
    candidates.push(
      `/api/video-compose/clip-thumb?kind=material&ref=${encodeURIComponent(material.id)}`,
    )
  }
  return [...new Set(candidates)]
}

function MaterialCover({ material }: { material: Material }) {
  const candidates = useMemo(() => coverCandidates(material), [material])
  const candidateKey = candidates.join('|')
  const [index, setIndex] = useState(0)
  useEffect(() => {
    setIndex(0)
  }, [candidateKey])
  const src = candidates[index]
  if (!src) {
    return <TypeIcon type={material.type} className="h-4 w-4" />
  }
  return (
    <img
      src={src}
      alt=""
      loading="lazy"
      referrerPolicy="no-referrer"
      className="h-full w-full object-cover"
      onError={() => setIndex((current) => current + 1)}
    />
  )
}

function metaLine(
  material: Material,
  locale: string,
  typeLabel: string,
  platformLabel: string,
): string {
  return [
    platformLabel,
    typeLabel,
    material.size ? formatBytes(material.size) : '',
    formatRecordDate(materialDate(material), locale),
  ]
    .filter(Boolean)
    .join(' · ')
}

function isPageLimitError(error: unknown): boolean {
  const status = (error as { response?: { status?: number } } | null)?.response?.status
  return status === 422 || status === 400
}

/** 素材库一次拉全量：分组视图左侧要按批次铺满，分页会让分组计数对不上。
 *  hidden=all：采集结果要能看到已隐藏的（带标记、可取消），过滤只发生在素材库页。 */
async function fetchAllSocialMaterials() {
  try {
    const { data } = await libraryApi.getItems({
      source: 'social',
      page: 1,
      page_size: 2000,
      hidden: 'all',
    })
    return data
  } catch (error) {
    if (!isPageLimitError(error)) throw error
    // 老版本后端把 page_size 卡在 100，逐页拉，别并发把后台扫描压垮
    const first = await libraryApi.getItems({
      source: 'social',
      page: 1,
      page_size: 100,
      hidden: 'all',
    })
    const items = [...first.data.items]
    const pages = Math.ceil(first.data.total / 100)
    for (let page = 2; page <= pages; page += 1) {
      const { data } = await libraryApi.getItems({
        source: 'social',
        page,
        page_size: 100,
        hidden: 'all',
      })
      items.push(...data.items)
    }
    return { ...first.data, items }
  }
}

export function SocialLibrary({
  onGoParse,
  onGoPublish,
  locale,
  initialBatchId,
}: SocialLibraryProps) {
  const { t } = useTranslation('download')
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()
  const view = useDownloadParseStore((state) => state.socialView)
  const setView = useDownloadParseStore((state) => state.setSocialView)
  const selectedId = useDownloadParseStore((state) => state.socialSelectedId)
  const setSelectedId = useDownloadParseStore((state) => state.setSocialSelectedId)
  const selectedBatchId = useDownloadParseStore((state) => state.socialBatchId)
  const setSelectedBatchId = useDownloadParseStore((state) => state.setSocialBatchId)
  const collapsed = useDownloadParseStore((state) => state.socialCollapsed)
  const setCollapsed = useDownloadParseStore((state) => state.setSocialCollapsed)
  const [deleteTargets, setDeleteTargets] = useState<Material[]>([])
  const [busyId, setBusyId] = useState<string | null>(null)
  const [playerOpen, setPlayerOpen] = useState(false)
  // 分组视图里的详情弹窗可以像桌面窗口一样拖着走，抓手是标题那一条
  const playerDrag = useDraggableDialog(view === 'group' && playerOpen)
  const [selectMode, setSelectMode] = useState(false)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [watermarkTarget, setWatermarkTarget] = useState<WatermarkTarget | null>(null)
  const [watermarkOpen, setWatermarkOpen] = useState(false)
  // 自媒体分组：新建 / 改名走同一个输入弹窗，删除单独一个确认弹窗
  const [groupDialog, setGroupDialog] = useState<
    | { mode: 'create'; name: string; parentId?: string }
    | { mode: 'rename'; groupId: string; name: string }
    | null
  >(null)
  // 分组行右侧「…」菜单：浮层位置 + 目标分组（和视频站分组同一套交互）
  const [groupMenu, setGroupMenu] = useState<{
    id: string
    name: string
    x: number
    y: number
  } | null>(null)
  // 拖素材时当前悬停的分组，用来给落点高亮
  const [dragOverGroup, setDragOverGroup] = useState<string | null>(null)
  // 「移动分组」：要挪的组 + 选中的新上级（空串 = 顶层）
  const [groupMoveId, setGroupMoveId] = useState<string | null>(null)
  const [groupMoveParent, setGroupMoveParent] = useState<string>('')
  const [groupDeleteId, setGroupDeleteId] = useState<string | null>(null)

  const togglePick = (id: string) => {
    setPicked((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  const clearPicked = () => setPicked(new Set())

  // 弹窗只在分组视图里用，切回列表视图要把残留的打开状态清掉
  useEffect(() => {
    if (view !== 'group') setPlayerOpen(false)
  }, [view])

  // 搜索：创作者名与作品名一起匹配，多词用空格分隔、要求全部命中
  const [query, setQuery] = useState('')
  // 列表视图的关键词要发到后端分页查；延迟一拍，避免每敲一个字都打一次接口
  const serverQuery = useDeferredValue(query.trim())
  const onlyFavorited = false

  const libraryQuery = useQuery({
    queryKey: ['socialLibrary'],
    queryFn: fetchAllSocialMaterials,
    // 全量拉取只服务分组视图（批次计数要对得上）；列表视图走下面的分页查询
    enabled: view === 'group' || view === 'cloud' || Boolean(initialBatchId),
    staleTime: 15000,
  })
  // 列表视图：默认只取前 60 条，滚到底续下一页，和视频生成/高光左栏一致
  const listQuery = useInfiniteQuery({
    queryKey: ['socialLibraryList', serverQuery, onlyFavorited],
    enabled: view === 'list',
    initialPageParam: 1,
    queryFn: async ({ pageParam }) => {
      const { data } = await libraryApi.getItems({
        source: 'social',
        page: pageParam,
        page_size: LIST_PAGE_SIZE,
        hidden: 'all',
        q: serverQuery || undefined,
        favorited: onlyFavorited ? 'yes' : 'all',
      })
      return data
    },
    getNextPageParam: (lastPage, allPages) => {
      const shown = allPages.reduce((sum, page) => sum + page.items.length, 0)
      return shown < lastPage.total ? allPages.length + 1 : undefined
    },
    staleTime: 15000,
  })
  // 搜索：创作者名与作品名一起匹配，多词用空格分隔、要求全部命中
  const listMaterials = useMemo(
    () => (listQuery.data?.pages ?? []).flatMap((page) => page.items),
    [listQuery.data],
  )
  const listPages = listQuery.data?.pages ?? []
  const listTotal = listPages.length ? listPages[listPages.length - 1].total : 0
  // 滚动到列表底部 80px 内自动续页；失败不自动重试，留给「加载更多」按钮
  const loadMoreList = () => {
    if (view !== 'list' || !listQuery.hasNextPage || listQuery.isFetchingNextPage) return
    void listQuery.fetchNextPage()
  }
  const allMaterials = useMemo(
    () => (view === 'list' ? listMaterials : (libraryQuery.data?.items ?? [])),
    [view, listMaterials, libraryQuery.data],
  )

  // 自媒体分组：分组树和素材归属都存在下载服务里，分组视图才需要
  const socialGroupsQuery = useQuery({
    queryKey: ['socialGroups'],
    queryFn: async () => {
      const { data } = await downloadApi.groups('social')
      return data.groups
    },
    enabled: view === 'group',
  })
  // 素材分组归属由素材接口直接带 group_id 下发，这里只需要分组树本身

  const favoritesQuery = useQuery({
    queryKey: ['contentFavorites'],
    queryFn: async () => {
      const { data } = await contentFavoriteApi.list()
      return data.favorites
    },
    staleTime: 15000,
  })
  const favoriteKeys = useMemo(
    () =>
      new Set(
        (favoritesQuery.data ?? []).map((item) => `${item.platform}:${item.note_id}`),
      ),
    [favoritesQuery.data],
  )
  const favoriteNoteIds = useMemo(
    () => new Set((favoritesQuery.data ?? []).map((item) => item.note_id)),
    [favoritesQuery.data],
  )

  const materials = useMemo(
    () =>
      allMaterials.filter((item) => {
        if (onlyFavorited) {
          const refId = item.ref?.id ?? ''
          const isFav =
            Boolean(refId) &&
            (favoriteKeys.has(`${item.platform}:${refId}`) || favoriteNoteIds.has(refId))
          if (!isFav) return false
        }
        return matchesQuery(query, item.title, item.author)
      }),
    [allMaterials, query, onlyFavorited, favoriteKeys, favoriteNoteIds],
  )

  const summaryRefs = useMemo(
    () =>
      materials
        .filter((item) => item.type === 'video' && item.local && item.local_path)
        .map((item) => item.local_path),
    [materials],
  )
  const summaryLookup = useSummaryLookup(summaryRefs)

  // 创作者关注（收藏创作者）：作品详情里直接关注/取关，不用跳收藏页
  const creatorFavQuery = useQuery({
    queryKey: ['creatorFavorites', 'all'],
    queryFn: async () => {
      const { data } = await creatorApi.listFavorites()
      return data.favorites
    },
    staleTime: 30000,
  })
  const followedCreators = useMemo(
    () =>
      new Set(
        (creatorFavQuery.data ?? []).map((item) => `${item.platform}:${item.creator_id}`),
      ),
    [creatorFavQuery.data],
  )
  const [creatorBusy, setCreatorBusy] = useState(false)
  const [creatorPostsOpen, setCreatorPostsOpen] = useState(false)
  const [creatorPostsFavorite, setCreatorPostsFavorite] = useState<CreatorFavorite | null>(null)
  const [creatorError, setCreatorError] = useState('')
  // 没收藏过的作者没有平台 ID，要回平台读一次作品详情才拿得到。
  // 解析结果按素材 id 记住，同一件作品反复点不会反复开浏览器。
  const [resolvedCreators, setResolvedCreators] = useState<Record<string, string>>({})
  const [resolvingId, setResolvingId] = useState<string | null>(null)
  // 记住是哪个动作在等作者解析：只有被点的那个按钮换文案，两个按钮不会都变成同一句
  const [pendingAction, setPendingAction] = useState<'posts' | 'follow' | null>(null)

  const creatorIdOf = (material: Material) =>
    material.creator_id || resolvedCreators[material.id] || ''

  /** 拿创作者 ID：收藏过的直接有，没收藏的回平台解析一次（可能很慢）。 */
  const ensureCreatorId = async (material: Material): Promise<string> => {
    const known = creatorIdOf(material)
    if (known) return known
    const noteId = material.ref?.id ?? ''
    if (!noteId || !material.creator_resolvable) return ''
    setResolvingId(material.id)
    setCreatorError('')
    try {
      const { data } = await libraryApi.resolveCreator({
        platform: material.platform,
        note: noteId,
        creator_hash: material.creator_hash || undefined,
      })
      if (!data.creator_id) return ''
      setResolvedCreators((prev) => ({ ...prev, [material.id]: data.creator_id }))
      return data.creator_id
    } catch (error) {
      // 解析失败的原因就地落在详情底部，不弹提示条
      setCreatorError(getApiErrorMessage(error))
      return ''
    } finally {
      setResolvingId(null)
    }
  }

  const openCreatorPosts = async (material: Material) => {
    setCreatorBusy(true)
    setPendingAction('posts')
    try {
      const creatorId = await ensureCreatorId(material)
      if (!creatorId) return
      setCreatorPostsFavorite({
        platform: material.platform,
        creator_id: creatorId,
        nickname: material.author,
        unique_id: '',
        avatar: '',
        source: 'library',
        creator_hash: material.creator_hash ?? '',
        created_at: '',
        updated_at: '',
        position: 0,
      })
      setCreatorPostsOpen(true)
    } finally {
      setCreatorBusy(false)
      setPendingAction(null)
    }
  }

  const toggleCreatorFollow = async (material: Material) => {
    setCreatorBusy(true)
    setPendingAction('follow')
    try {
      const creatorId = await ensureCreatorId(material)
      if (!creatorId) return
      const key = `${material.platform}:${creatorId}`
      if (followedCreators.has(key)) {
        await creatorApi.deleteFavorite(material.platform, creatorId)
      } else {
        await creatorApi.saveFavorite({
          platform: material.platform,
          creator_id: creatorId,
          nickname: material.author,
          creator_hash: material.creator_hash ?? '',
          source: 'library',
        })
      }
      await queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
      // 关注关系会影响作者全名的映射，列表跟着重取一次
      await queryClient.invalidateQueries({ queryKey: ['socialLibrary'] })
    } catch (error) {
      setCreatorError(getApiErrorMessage(error))
    } finally {
      setCreatorBusy(false)
      setPendingAction(null)
    }
  }

  // 两级分组：平台 → 创作者 → 素材。平台组跟采集页平台顺序一致，
  // 平台内创作者按作品数降序，组内内容按采集入库时间倒序
  const platformGroups = useMemo<LibraryGroup[]>(() => {
    const byPlatform = new Map<string, Material[]>()
    materials.forEach((material) => {
      const key = material.platform || UNGROUPED_KEY
      const items = byPlatform.get(key)
      if (items) items.push(material)
      else byPlatform.set(key, [material])
    })
    const nodes = [...byPlatform.entries()].map(([platformKey, items]) => {
      const byCreator = new Map<string, Material[]>()
      items.forEach((material) => {
        const key = material.author?.trim() || UNKNOWN_CREATOR_KEY
        const bucket = byCreator.get(key)
        if (bucket) bucket.push(material)
        else byCreator.set(key, [material])
      })
      const children = [...byCreator.entries()]
        .map(([creatorKey, creatorItems]) => ({
          id: `creator:${platformKey}:${creatorKey}`,
          label: creatorKey === UNKNOWN_CREATOR_KEY ? t('social.unknownCreator') : creatorKey,
          items: sortByCollected(creatorItems),
        }))
        .sort(
          (a, b) => b.items.length - a.items.length || a.label.localeCompare(b.label, 'zh-Hans-CN'),
        )
      return {
        id: `platform:${platformKey}`,
        label:
          platformKey === UNGROUPED_KEY
            ? t('social.noBatch')
            : tc(`platform.${platformKey}`, { defaultValue: items[0].platform_label || platformKey }),
        items: sortByCollected(items),
        children,
      }
    })
    nodes.sort((a, b) => {
      const rank = (id: string) => {
        const index = PLATFORM_CODES.indexOf(id.replace(/^platform:/, ''))
        return index === -1 ? PLATFORM_CODES.length : index
      }
      return rank(a.id) - rank(b.id)
    })
    return nodes
  }, [materials, t, tc])

  // 自媒体分组树：分组本身来自下载服务（entry=social），素材挂在哪一组来自每条笔记的 group_id。
  // 采集结果只读，挂组靠服务端单独存的一份 `平台:作品ID -> group_id` 映射。
  const customGroupTree = useMemo<LibraryGroup[]>(() => {
    const groups = socialGroupsQuery.data ?? []
    const members = new Map<string, Material[]>()
    const ungrouped: Material[] = []
    materials.forEach((material) => {
      const gid = material.group_id || ''
      if (!gid) {
        ungrouped.push(material)
        return
      }
      const bucket = members.get(gid)
      if (bucket) bucket.push(material)
      else members.set(gid, [material])
    })
    const validIds = new Set(groups.map((group) => group.id))
    const childrenOf = (parentId: string | null) =>
      groups
        .filter((group) => {
          const parent = group.parent_id && validIds.has(group.parent_id) ? group.parent_id : null
          return parent === parentId
        })
        .sort((a, b) => a.name.localeCompare(b.name, 'zh-Hans-CN'))
    const build = (parentId: string | null): LibraryGroup[] =>
      childrenOf(parentId).map((group) => {
        const children = build(group.id)
        return {
          id: `custom:${group.id}`,
          label: group.name,
          manageId: group.id,
          items: sortByCollected(members.get(group.id) ?? []),
          // 空数组会让 renderGroup 走子树分支，叶子必须给 undefined
          children: children.length ? children : undefined,
        }
      })
    const nodes = build(null)
    if (ungrouped.length) {
      nodes.push({
        id: 'custom:__ungrouped__',
        label: '未分组',
        items: sortByCollected(ungrouped),
      })
    }
    return nodes
  }, [materials, socialGroupsQuery.data])

  // 移入分组下拉：只列用户手建的分组，跳过「未分组」这个虚拟节点
  const flatCustomGroups = useMemo(() => {
    const rows: { id: string; label: string; depth: number }[] = []
    const walk = (nodes: LibraryGroup[], depth: number) => {
      nodes.forEach((node) => {
        if (node.manageId) rows.push({ id: node.manageId, label: node.label, depth })
        if (node.children) walk(node.children, depth + 1)
      })
    }
    walk(customGroupTree, 0)
    return rows
  }, [customGroupTree])

  const refreshSocialGroups = () =>
    queryClient.invalidateQueries({ queryKey: ['socialGroups'] })

  // 「移动分组」的可选目标：自己和自己的子孙不能选（会成环）
  const moveTargets = useMemo(() => {
    const groups = socialGroupsQuery.data ?? []
    if (!groupMoveId) return []
    const blocked = new Set<string>([groupMoveId])
    let changed = true
    while (changed) {
      changed = false
      for (const group of groups) {
        if (group.parent_id && blocked.has(group.parent_id) && !blocked.has(group.id)) {
          blocked.add(group.id)
          changed = true
        }
      }
    }
    return groups.filter((group) => !blocked.has(group.id))
  }, [socialGroupsQuery.data, groupMoveId])

  const createGroupMutation = useMutation({
    mutationFn: async (payload: { name: string; parentId?: string }) => {
      const { data } = await downloadApi.createGroup(
        payload.name,
        payload.parentId ?? null,
        'social',
      )
      return data
    },
    onSuccess: async (group) => {
      await refreshSocialGroups()
      // 新建的空组要露出「把素材拖到这里」的落点提示，挂在别人下面时把上级也展开
      setCollapsed(`custom:${group.id}`, false)
      if (group.parent_id) setCollapsed(`custom:${group.parent_id}`, false)
      setGroupDialog(null)
      toast.success('分组已创建')
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })
  const renameGroupMutation = useMutation({
    mutationFn: (payload: { groupId: string; name: string }) =>
      downloadApi.renameGroup(payload.groupId, payload.name),
    onSuccess: async () => {
      await refreshSocialGroups()
      setGroupDialog(null)
      toast.success('分组已改名')
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })
  // 「移动分组」：把分组挪到顶层或另一个分组下面
  const moveGroupMutation = useMutation({
    mutationFn: async (payload: { groupId: string; parentId: string | null }) => {
      const { data } = await downloadApi.moveGroup(payload.groupId, payload.parentId)
      return data
    },
    onSuccess: async () => {
      await refreshSocialGroups()
      setGroupMoveId(null)
      toast.success('分组已移动')
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })
  const deleteSocialGroupMutation = useMutation({
    mutationFn: (groupId: string) => downloadApi.deleteGroup(groupId),
    onSuccess: async () => {
      await refreshSocialGroups()
      // 删组会把组里的笔记上提一层，素材的 group_id 跟着变，列表要重取
      await queryClient.invalidateQueries({ queryKey: ['socialLibrary'] })
      setGroupDeleteId(null)
      toast.success('分组已删除')
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })
  // 自媒体素材没有下载 job，一条条按「平台 + 作品 ID」写归属
  const assignSocialMutation = useMutation({
    mutationFn: async (payload: { items: Material[]; groupId: string | null }) => {
      let moved = 0
      for (const item of payload.items) {
        const noteId = item.ref?.id ?? ''
        if (!noteId) continue
        await downloadApi.assignSocialGroup({
          platform: item.platform,
          note_id: noteId,
          group_id: payload.groupId,
        })
        moved += 1
      }
      return moved
    },
    onSuccess: async (moved, variables) => {
      await queryClient.invalidateQueries({ queryKey: ['socialLibrary'] })
      // 落点展开一下，移动结果就地看得见
      if (variables.groupId) setCollapsed(`custom:${variables.groupId}`, false)
      clearPicked()
      toast.success(moved > 0 ? `已移入 ${moved} 条` : '没有可移动的素材')
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })

  // 展开的组可能是一级平台，也可能是二级创作者；自媒体分组是另一棵树，一起纳入选中查找
  const flatGroups = useMemo(() => {
    const collect = (nodes: LibraryGroup[]): LibraryGroup[] =>
      nodes.flatMap((node) => [node, ...(node.children ? collect(node.children) : [])])
    return [...collect(customGroupTree), ...collect(platformGroups)]
  }, [customGroupTree, platformGroups])
  const activeGroup =
    view === 'group'
      ? (flatGroups.find((item) => item.id === selectedBatchId) ?? platformGroups[0] ?? null)
      : null
  const activeGroupId = activeGroup?.id ?? null
  const gridItems = activeGroup?.items ?? []
  const visibleMaterials = view === 'group' ? gridItems : materials
  const pickedMaterials = useMemo(
    () => materials.filter((item) => picked.has(item.id)),
    [materials, picked],
  )
  const allVisiblePicked =
    visibleMaterials.length > 0 && visibleMaterials.every((item) => picked.has(item.id))
  const toggleSelectAllVisible = () => {
    setPicked((current) => {
      const next = new Set(current)
      if (allVisiblePicked) {
        visibleMaterials.forEach((item) => next.delete(item.id))
      } else {
        visibleMaterials.forEach((item) => next.add(item.id))
      }
      return next
    })
  }

  const selected = useMemo(() => {
    const matched = materials.find((item) => item.id === selectedId)
    if (matched) return matched
    if (view === 'group') {
      const items = activeGroup?.items ?? []
      return items.find((item) => item.local) ?? items[0] ?? null
    }
    return materials.find((item) => item.local) ?? materials[0] ?? null
  }, [materials, selectedId, view, activeGroup])

  // 首屏挑第一条有本地媒体的：自媒体里没落盘的笔记占多数，选中它们右侧只能给空占位
  useEffect(() => {
    if (selectedId || materials.length === 0) return
    setSelectedId((materials.find((item) => item.local) ?? materials[0]).id)
  }, [materials, selectedId, setSelectedId])

  // 任务页带着批次跳进来时只定位一次：批次 → 所属平台组，之后用户手动切换不再被拉回去
  const locatedGroup = useRef<string | null>(null)
  useEffect(() => {
    if (!initialBatchId || locatedGroup.current === initialBatchId) return
    const material = materials.find((item) => item.batch_id === initialBatchId)
    if (!material) return
    locatedGroup.current = initialBatchId
    const groupId = `platform:${material.platform || UNGROUPED_KEY}`
    setView('group')
    setSelectedBatchId(groupId)
    setCollapsed(groupId, false)
    setSelectedId(material.id)
  }, [
    initialBatchId,
    materials,
    setCollapsed,
    setSelectedBatchId,
    setSelectedId,
    setView,
  ])

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ['socialLibrary'] })
    await queryClient.invalidateQueries({ queryKey: ['socialLibraryList'] })
    await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
    await queryClient.invalidateQueries({ queryKey: ['dataSummary'] })
    await queryClient.invalidateQueries({ queryKey: ['libraryTotal'] })
  }

  const favoriteKey = (material: Material) => `${material.platform}:${material.ref?.id ?? ''}`

  const toggleFavorite = async (material: Material) => {
    const noteId = material.ref?.id
    if (!noteId) return
    const key = favoriteKey(material)
    setBusyId(key)
    try {
      if (favoriteKeys.has(key)) {
        await contentFavoriteApi.remove(material.platform, noteId)
        toast.success(t('favorite.removed', { ns: 'data' }))
      } else {
        await contentFavoriteApi.save(material.platform, noteId)
        toast.success(t('favorite.added', { ns: 'data' }))
      }
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || t('social.favoriteFailed'))
    } finally {
      setBusyId(null)
    }
  }

  const deleteMutation = useMutation({
    mutationFn: async (targets: Material[]) => {
      const { data } = await libraryApi.remove(targets.map((item) => item.id))
      return data
    },
    onSuccess: async (result) => {
      setDeleteTargets([])
      clearPicked()
      if (result.failed?.length) {
        toast.error(result.failed[0].reason || t('social.deleteFailed'))
        return
      }
      await refresh()
    },
    onError: (error) => {
      toast.error(t('social.deleteFailedWith', { message: getApiErrorMessage(error) }))
    },
  })

  const queueMutation = useMutation({
    mutationFn: async (material: Material) => {
      const { data } = await libraryApi.queue([material.id])
      return data
    },
    onSuccess: async (result) => {
      if (result.failed?.length) {
        toast.error(result.failed[0].reason || t('social.queueFailed'))
        return
      }
      await refresh()
    },
    onError: (error) => {
      toast.error(t('social.queueFailedWith', { message: getApiErrorMessage(error) }))
    },
  })

  const reveal = async (material: Material) => {
    const path = material.local_dir || material.local_path
    if (!path) return
    setBusyId(material.id)
    try {
      await libraryApi.reveal(path)
    } catch (error) {
      toast.error(getApiErrorMessage(error) || t('social.revealFailed'))
    } finally {
      setBusyId(null)
    }
  }

  // 分组视图里平台名已经是一级组名，行内再标一遍是冗余
  const showPlatformInMeta = view !== 'group'

  const renderRow = (material: Material) => (
    <div
      key={material.id}
      draggable={view === 'group'}
      onDragStart={(event) => {
        event.dataTransfer.setData('text/plain', `material:${material.id}`)
        event.dataTransfer.effectAllowed = 'move'
      }}
      onDragEnd={() => setDragOverGroup(null)}
    >
      <MaterialRow
        key={material.id}
        material={material}
        locale={locale}
        active={!selectMode && selected?.id === material.id}
        selectMode={selectMode}
        picked={picked.has(material.id)}
        favorited={favoriteKeys.has(favoriteKey(material))}
        showPlatform={showPlatformInMeta}
        summaryItem={summaryItemOf(summaryLookup.data, material.local_path)}
        onTogglePick={() => togglePick(material.id)}
        onToggleFavorite={() => void toggleFavorite(material)}
        onSelect={(item) => {
          if (selectMode) {
            togglePick(item.id)
            return
          }
          setSelectedId(item.id)
          if (view === 'group') setPlayerOpen(true)
        }}
      />
    </div>
  )

  const renderCard = (material: Material) => (
    <div
      key={material.id}
      draggable={view === 'group'}
      onDragStart={(event) => {
        event.dataTransfer.setData('text/plain', `material:${material.id}`)
        event.dataTransfer.effectAllowed = 'move'
      }}
      onDragEnd={() => setDragOverGroup(null)}
    >
      <MaterialCard
        key={material.id}
        material={material}
        locale={locale}
        active={false}
        selectMode={selectMode}
        picked={picked.has(material.id)}
        favorited={favoriteKeys.has(favoriteKey(material))}
        showPlatform={showPlatformInMeta}
        summaryItem={summaryItemOf(summaryLookup.data, material.local_path)}
        onTogglePick={() => togglePick(material.id)}
        onToggleFavorite={() => void toggleFavorite(material)}
        onSelect={(item) => {
          if (selectMode) {
            togglePick(item.id)
            return
          }
          setSelectedId(item.id)
          setPlayerOpen(true)
        }}
      />
    </div>
  )

  // 批量选择时能把选中的自媒体素材挂进某个分组（或移出分组）
  const renderMoveSelect = () => {
    if (!selectMode || pickedMaterials.length === 0) return null
    return (
      <select
        aria-label="移入分组"
        defaultValue=""
        disabled={assignSocialMutation.isPending}
        onChange={(event) => {
          const value = event.currentTarget.value
          event.currentTarget.value = ''
          if (!value) return
          assignSocialMutation.mutate({
            items: pickedMaterials,
            groupId: value === '__none__' ? null : value,
          })
        }}
        className="h-7 rounded-md border border-line bg-app-surface px-1.5 text-[11.5px] text-ink"
      >
        <option value="">移入分组…</option>
        {flatCustomGroups.map((group) => (
          <option key={group.id} value={group.id}>
            {`${'　 '.repeat(group.depth)}${group.label}`}
          </option>
        ))}
        <option value="__none__">移出分组</option>
      </select>
    )
  }

  // 节点下的素材合计（含子组），数字口径与视频站分组一致
  const countGroupItems = (node: LibraryGroup): number =>
    node.items.length + (node.children ?? []).reduce((sum, child) => sum + countGroupItems(child), 0)

  // 把素材拖到某个分组：拖拽源在 renderRow 里写入 material id
  const handleMaterialDrop = (groupId: string | null, event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    setDragOverGroup(null)
    const raw = event.dataTransfer.getData('text/plain')
    if (!raw.startsWith('material:')) return
    const material = materials.find((item) => item.id === raw.slice('material:'.length))
    if (!material) return
    if ((material.group_id || null) === groupId) return
    assignSocialMutation.mutate({ items: [material], groupId })
  }

  const renderGroup = (node: LibraryGroup, depth = 0): ReactNode => {
    // 和视频站一样默认收起，只有点过的组才记住展开状态；一级是平台，二级是创作者
    const isCollapsed = collapsed[node.id] !== false
    const isSelected = activeGroupId === node.id
    const isPlatform = depth === 0
    const manageId = node.manageId
    const isDropTarget = dragOverGroup === node.id
    const total = countGroupItems(node)
    // 「未分组」和手建分组能接住拖拽；平台 / 创作者是自动派生的只读节点
    const isUngrouped = node.id === 'custom:__ungrouped__'
    const dropEnabled = isUngrouped || Boolean(manageId)
    const dropGroupId = isUngrouped ? null : (manageId ?? null)
    return (
      <div
        key={node.id}
        data-group-id={node.id}
        data-group-level={depth + 1}
        onDragOver={(event) => {
          if (!dropEnabled) return
          event.preventDefault()
          event.stopPropagation()
          event.dataTransfer.dropEffect = 'move'
          setDragOverGroup(node.id)
        }}
        onDragLeave={(event) => {
          if (!dropEnabled) return
          if (event.currentTarget.contains(event.relatedTarget as Node | null)) return
          setDragOverGroup((current) => (current === node.id ? null : current))
        }}
        onDrop={(event) => {
          if (!dropEnabled) return
          handleMaterialDrop(dropGroupId, event)
        }}
        className={cn(
          'rounded-lg px-1 pb-1 transition-colors',
          isPlatform && 'px-1 pb-1',
          isDropTarget && 'bg-app-surface-3',
        )}
      >
        <div
          className={cn(
            'flex items-center gap-1 rounded-md px-1 py-1.5 transition-colors',
            isSelected && 'bg-app-surface-3',
          )}
        >
          {node.children ? (
            <button
              type="button"
              aria-expanded={!isCollapsed}
              aria-label={node.label}
              onClick={() => setCollapsed(node.id, !isCollapsed)}
              className="rounded p-0.5 text-ink-faint transition-colors hover:text-ink"
            >
              {isCollapsed ? (
                <ChevronRight className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
          ) : (
            <span className="w-[18px] flex-none" />
          )}
          <button
            type="button"
            onClick={() => {
              setSelectedBatchId(node.id)
              setCollapsed(node.id, false)
              if (node.items[0]) setSelectedId(node.items[0].id)
            }}
            className={cn(
              'min-w-0 flex-1 truncate rounded px-1 text-left',
              isPlatform
                ? 'text-[12px] font-medium text-ink'
                : 'text-[12px] font-medium text-ink',
            )}
            title={node.label}
          >
            {node.label}
            {total === 0 && dropEnabled && (
              <span className="ml-1.5 text-[10px] font-normal text-ink-faint">
                把素材拖到这里
              </span>
            )}
          </button>
          <span className="num flex-none text-[10.5px] text-ink-faint">{total}</span>
          {manageId && (
            <button
              type="button"
              aria-label={`${node.label} 分组操作`}
              title="分组操作"
              onClick={(event) => {
                const rect = event.currentTarget.getBoundingClientRect()
                setGroupMenu({
                  id: manageId,
                  name: node.label,
                  x: rect.left - 96,
                  y: rect.bottom + 4,
                })
              }}
              className="ml-auto flex-none rounded p-0.5 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
            >
              <MoreHorizontal className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        {!isCollapsed && (
          <div className={cn('flex flex-col gap-0.5', isPlatform ? 'pl-3' : 'pl-4')}>
            {node.children
              ? node.children.map((child) => renderGroup(child, depth + 1))
              : node.items.map(renderRow)}
          </div>
        )}
      </div>
    )
  }

  if (view === 'list' ? listQuery.isLoading : libraryQuery.isLoading) {
    return (
      <section className="panel flex flex-1 items-center justify-center gap-2 py-20 text-[12.5px] text-ink-muted">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t('social.loading')}
      </section>
    )
  }

  const activeError = view === 'list' ? listQuery.isError : libraryQuery.isError
  const activeRefetch = view === 'list' ? listQuery.refetch : libraryQuery.refetch
  if (activeError) {
    return (
      <section className="panel flex flex-1 flex-col items-center justify-center gap-2 py-20 text-center">
        <FileText className="h-5 w-5 text-ink-faint" />
        <p className="text-[12.5px] text-ink-muted">{t('social.loadFailed')}</p>
        <Button
          variant="outline"
          size="sm"
          className="mt-1"
          onClick={() => void activeRefetch()}
        >
          <RotateCw className="h-3.5 w-3.5" />
          {t('social.retry')}
        </Button>
      </section>
    )
  }

  // 一条都没采到才走「去采集」引导；搜索没命中不算空库，留在页内给一句可清空的说明
  const libraryEmpty =
    view === 'list' ? listTotal === 0 && !query.trim() : allMaterials.length === 0
  if (libraryEmpty) {
    return (
      <section className="panel">
        <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
          <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
            <Play className="h-4 w-4" />
          </span>
          <p className="mt-2.5 text-[12.5px] font-medium text-ink">{t('social.empty')}</p>
          <p className="mt-1 text-[11.5px] text-ink-muted">{t('social.emptyHint')}</p>
          <Button variant="outline" size="sm" className="mt-3" onClick={onGoParse}>
            {t('social.goCrawl')}
          </Button>
        </div>
      </section>
    )
  }

  // 详情里给不给创作者入口：收藏过（有 ID）或这个平台能按作品反查（抖音）
  const selectedCreatorId = selected ? creatorIdOf(selected) : ''
  const creatorActionsReady = Boolean(selected && (selectedCreatorId || selected.creator_resolvable))
  const creatorFollowed = selectedCreatorId
    ? followedCreators.has(`${selected?.platform}:${selectedCreatorId}`)
    : false

  const playerProps = selected
    ? {
        material: selected,
        locale,
        busy: busyId === selected.id,
        favorited: favoriteKeys.has(favoriteKey(selected)),
        onReveal: () => void reveal(selected),
        onFavorite: () => void toggleFavorite(selected),
        onQueue: () => queueMutation.mutate(selected),
        onDelete: () => setDeleteTargets([selected]),
        creatorFollowed,
        creatorBusy: creatorBusy || resolvingId === selected.id,
        creatorPending: pendingAction,
        creatorError,
        // 没收藏过的作者也能点：先回平台解析出创作者 ID 再继续
        onShowCreatorPosts: creatorActionsReady ? () => void openCreatorPosts(selected) : undefined,
        onToggleCreatorFollow: creatorActionsReady
          ? () => void toggleCreatorFollow(selected)
          : undefined,
        onPublish:
          onGoPublish && selected.local && selected.local_path
            ? () => {
                setPlayerOpen(false)
                handoffToPublish(
                  {
                    workId: selected.id,
                    workPath: publishWorkPath(selected.local_path),
                    title: selected.title,
                    includePublished: true,
                  },
                  onGoPublish,
                )
              }
            : undefined,
        onWatermark: (sourceRef: string) => {
          setPlayerOpen(false)
          setWatermarkTarget({ source_kind: 'material', source_ref: sourceRef })
          setWatermarkOpen(true)
        },
      }
    : null

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex flex-none flex-wrap items-center justify-between gap-2">
        <div
          className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5"
          role="tablist"
          aria-label={t('group.viewLabel')}
        >
          {(['list', 'group', 'cloud'] as const).map((value) => {
            const active = view === value
            return (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={active}
                data-library-view={value}
                onClick={() => setView(value)}
                className={cn(
                  'rounded-[6px] px-2.5 py-1 text-[12px] transition-colors',
                  active
                    ? 'bg-app-surface-3 font-medium text-ink'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {t(value === 'group' ? 'group.viewLabel' : value === 'cloud' ? 'wordcloud.view' : 'group.listLabel')}
              </button>
            )
          })}
        </div>
        {view !== 'cloud' && (
          <div className="flex flex-none flex-wrap items-center gap-2">
            {query.trim() ? (
              <span className="num text-[11px] text-ink-faint">
                {t('search.resultCount', { count: materials.length })}
              </span>
            ) : (
              view === 'group' && (
                <span className="num text-[11px] text-ink-faint">
                  {t('social.platformCount', { count: platformGroups.length })}
                </span>
              )
          )}
          <LibrarySearch value={query} onChange={setQuery} />
          {view === 'group' && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
              onClick={() => setGroupDialog({ mode: 'create', name: '' })}
            >
              <Plus className="h-3 w-3" />
              新建分组
            </Button>
          )}
          {view === 'list' &&
            (!selectMode ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2.5 text-[11.5px]"
                disabled={visibleMaterials.length === 0}
                onClick={() => setSelectMode(true)}
              >
                <CheckSquare className="h-3.5 w-3.5" />
                批量选择
              </Button>
            ) : (
              <>
                <span className="num text-[11.5px] font-medium text-ink">
                  已选 {pickedMaterials.length} 项
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 px-2.5 text-[11.5px]"
                  disabled={visibleMaterials.length === 0}
                  onClick={toggleSelectAllVisible}
                >
                  {allVisiblePicked ? '取消全选' : '全选'}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  className="h-7 gap-1 px-2.5 text-[11.5px]"
                  disabled={pickedMaterials.length === 0 || deleteMutation.isPending}
                  onClick={() => setDeleteTargets(pickedMaterials)}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  批量删除{pickedMaterials.length > 0 ? ` (${pickedMaterials.length})` : ''}
                </Button>
                {renderMoveSelect()}
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2 text-[11.5px]"
                  onClick={() => {
                    setSelectMode(false)
                    clearPicked()
                  }}
                >
                  退出选择
                </Button>
              </>
            ))}
        </div>
        )}
      </div>

      {view === 'cloud' ? (
        <WordCloudView locale={locale} />
      ) : (
      <div className="grid min-h-0 flex-1 items-start gap-3.5 overflow-y-auto lg:grid-cols-[280px_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)] lg:items-stretch lg:overflow-hidden">
        <aside
          className="panel overflow-hidden p-1.5 lg:min-h-0 lg:overflow-y-auto"
          aria-label={t('library.files')}
          onScroll={(event) => {
            if (view !== 'list') return
            const el = event.currentTarget
            if (el.scrollHeight - el.scrollTop - el.clientHeight < 80) loadMoreList()
          }}
        >
          {materials.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-1.5 px-4 py-10 text-center">
              <p className="text-[12px] font-medium text-ink">
                {onlyFavorited && !query.trim() ? '暂无已收藏的素材' : t('search.empty')}
              </p>
              <p className="text-[11px] leading-5 text-ink-muted">
                {onlyFavorited && !query.trim()
                  ? '点击素材卡片或列表上的「⭐ 收藏」按钮即可收藏'
                  : t('search.emptyHint')}
              </p>
              {query.trim() && (
                <button
                  type="button"
                  onClick={() => {
                    setQuery('')
                  }}
                  className="mt-1 text-[11.5px] font-medium text-ink-muted underline underline-offset-2 hover:text-ink"
                >
                  {t('search.clear')}
                </button>
              )}
            </div>
          ) : view === 'group' ? (
            <div className="flex flex-col gap-0.5">
              {/* 和视频站一样直接列分组行：不额外加小标题和说明文字 */}
              {customGroupTree.map((node) => renderGroup(node))}
              <div className="my-1 border-t border-line" />
              {platformGroups.map((node) => renderGroup(node))}
            </div>
          ) : (
            <div className="flex flex-col gap-0.5">
              {materials.map(renderRow)}
              {view === 'list' && (
                <div className="flex flex-col items-center gap-1 px-2 py-2">
                  {listQuery.hasNextPage ? (
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 text-[11.5px]"
                      disabled={listQuery.isFetchingNextPage}
                      onClick={loadMoreList}
                    >
                      {listQuery.isFetchingNextPage
                        ? t('social.loadingMore')
                        : t('social.loadMore')}
                    </Button>
                  ) : (
                    <span className="text-[10.5px] text-ink-faint">{t('social.listEnd')}</span>
                  )}
                  <span className="num text-[10px] text-ink-faint">
                    {t('social.listShown', {
                      shown: listMaterials.length,
                      total: listTotal,
                    })}
                  </span>
                </div>
              )}
            </div>
          )}
        </aside>

        {view === 'group' ? (
          (() => {
            const node = flatGroups.find((item) => item.id === activeGroupId) ?? null
            return (
              <section className="panel overflow-hidden lg:flex lg:min-h-0 lg:flex-col">
                <div className="flex flex-none flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
                  <div className="flex min-w-0 items-baseline gap-2">
                    <h2 className="min-w-0 truncate text-[13px] font-semibold tracking-tight text-ink">
                      {node?.label ?? ''}
                    </h2>
                    <span className="num flex-none text-[11px] text-ink-faint">
                      {gridItems.length}
                    </span>
                    {selectMode && (
                      <span className="rounded bg-info-soft px-2 py-0.5 text-[11px] font-medium text-info">
                        已进入批量选择模式 · 点击卡片即可选中/取消
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {!selectMode ? (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        disabled={gridItems.length === 0}
                        onClick={() => setSelectMode(true)}
                      >
                        <CheckSquare className="h-3.5 w-3.5" />
                        批量选择
                      </Button>
                    ) : (
                      <>
                        <span className="num mr-1 text-[12px] font-medium text-ink">
                          已选 {pickedMaterials.length} 项
                        </span>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          className="h-7 px-2.5 text-[11.5px]"
                          disabled={gridItems.length === 0}
                          onClick={toggleSelectAllVisible}
                        >
                          {allVisiblePicked ? '取消全选' : '全选'}
                        </Button>
                        <Button
                          type="button"
                          variant="destructive"
                          size="sm"
                          className="h-7 gap-1 px-2.5 text-[11.5px]"
                          disabled={pickedMaterials.length === 0 || deleteMutation.isPending}
                          onClick={() => setDeleteTargets(pickedMaterials)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          批量删除{pickedMaterials.length > 0 ? ` (${pickedMaterials.length})` : ''}
                        </Button>
                        {renderMoveSelect()}
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-[11.5px]"
                          onClick={() => {
                            setSelectMode(false)
                            clearPicked()
                          }}
                        >
                          退出选择
                        </Button>
                      </>
                    )}
                  </div>
                </div>
                {gridItems.length === 0 ? (
                  <div className="flex flex-col items-center justify-center gap-2.5 px-6 py-16 text-center">
                    <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                      <Play className="h-4 w-4" />
                    </span>
                    <p className="text-[12.5px] font-medium text-ink">
                      {query.trim() ? t('search.empty') : t('social.batchEmpty')}
                    </p>
                  </div>
                ) : (
                  <div
                    className={cn(
                      'grid grid-cols-[repeat(auto-fill,minmax(176px,1fr))] gap-2.5 p-3',
                      'lg:auto-rows-min lg:min-h-0 lg:flex-1 lg:overflow-y-auto',
                    )}
                  >
                    {gridItems.map(renderCard)}
                  </div>
                )}
              </section>
            )
          })()
        ) : selected && playerProps ? (
          <div className="flex min-h-0 flex-1 flex-col">
            <NoteDetailPanel key={selected.id} {...playerProps} />
          </div>
        ) : (
          <section className="panel flex items-center justify-center px-6 py-16 text-[12px] text-ink-muted">
            {t('search.emptyHint')}
          </section>
        )}
      </div>
      )}

      <Dialog open={view === 'group' && playerOpen} onOpenChange={setPlayerOpen}>
        <DialogContent
          hideCloseButton
          className="flex max-h-[86vh] max-w-3xl flex-col overflow-hidden p-0"
          style={playerDrag.style}
        >
          <DialogTitle className="sr-only">{selected?.title || t('social.empty')}</DialogTitle>
          {selected && playerProps && (
            <NoteDetailPanel
              key={selected.id}
              {...playerProps}
              onClose={() => setPlayerOpen(false)}
              dragHandleProps={playerDrag.handleProps}
              dragging={playerDrag.dragging}
            />
          )}
        </DialogContent>
      </Dialog>

      <Dialog
        open={deleteTargets.length > 0}
        onOpenChange={(open) => {
          if (!open && !deleteMutation.isPending) setDeleteTargets([])
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>
              {deleteTargets.length > 1
                ? `确认批量删除 ${deleteTargets.length} 条素材？`
                : t('social.deleteTitle')}
            </DialogTitle>
            <DialogDescription>
              {deleteTargets.length > 1
                ? `将永久移除所选的 ${deleteTargets.length} 条素材记录及其本地关联文件，删除后不可恢复。`
                : t('social.deleteDescription', { name: deleteTargets[0]?.title ?? '' })}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5 rounded-lg border border-line bg-app-surface-2 px-3.5 py-3 text-[12px] leading-[1.6] text-ink-secondary">
            <p>
              {deleteTargets.some((item) => item.local)
                ? t('social.deleteNoteLocal')
                : t('social.deleteNote')}
            </p>
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={deleteMutation.isPending}
              onClick={() => setDeleteTargets([])}
            >
              {t('group.cancel')}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={deleteMutation.isPending}
              onClick={() => {
                if (deleteTargets.length > 0) deleteMutation.mutate(deleteTargets)
              }}
            >
              {deleteMutation.isPending ? t('group.deleting') : t('group.confirmDelete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={groupDialog !== null}
        onOpenChange={(open) => {
          if (!open) setGroupDialog(null)
        }}
      >
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle>{groupDialog?.mode === 'rename' ? '重命名分组' : '新建分组'}</DialogTitle>
            <DialogDescription>
              自媒体分组只影响「分组查看」里的归类，不改动已采集的数据。
            </DialogDescription>
          </DialogHeader>
          <input
            autoFocus
            value={groupDialog?.name ?? ''}
            maxLength={30}
            placeholder="分组名称"
            onChange={(event) => {
              const name = event.currentTarget.value
              setGroupDialog((current) => {
                if (!current) return current
                return current.mode === 'create'
                  ? { mode: 'create', name, parentId: current.parentId }
                  : { ...current, name }
              })
            }}
            className="h-9 w-full rounded-md border border-line bg-app-surface px-2.5 text-[13px] text-ink outline-none focus:border-ink-faint"
          />
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={createGroupMutation.isPending || renameGroupMutation.isPending}
              onClick={() => setGroupDialog(null)}
            >
              取消
            </Button>
            <Button
              type="button"
              disabled={
                !groupDialog?.name.trim() ||
                createGroupMutation.isPending ||
                renameGroupMutation.isPending
              }
              onClick={() => {
                if (!groupDialog) return
                const name = groupDialog.name.trim()
                if (!name) return
                if (groupDialog.mode === 'create')
                  createGroupMutation.mutate({ name, parentId: groupDialog.parentId })
                else renameGroupMutation.mutate({ groupId: groupDialog.groupId, name })
              }}
            >
              {createGroupMutation.isPending || renameGroupMutation.isPending ? '保存中…' : '确定'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {groupMenu && (
        <ContextMenu x={groupMenu.x} y={groupMenu.y} onClose={() => setGroupMenu(null)}>
          <MenuItem
            icon={FolderPlus}
            onClick={() => {
              const target = groupMenu
              setGroupMenu(null)
              setGroupDialog({ mode: 'create', name: '', parentId: target.id })
            }}
          >
            新建下级分组
          </MenuItem>
          <MenuItem
            icon={FolderInput}
            onClick={() => {
              const target = groupMenu
              setGroupMenu(null)
              setGroupMoveId(target.id)
              setGroupMoveParent('')
            }}
          >
            移动分组
          </MenuItem>
          <MenuItem
            icon={Pencil}
            onClick={() => {
              const target = groupMenu
              setGroupMenu(null)
              setGroupDialog({ mode: 'rename', groupId: target.id, name: target.name })
            }}
          >
            重命名分组
          </MenuItem>
          <MenuDivider />
          <MenuItem
            icon={Trash2}
            danger
            onClick={() => {
              const target = groupMenu
              setGroupMenu(null)
              setGroupDeleteId(target.id)
            }}
          >
            删除分组
          </MenuItem>
        </ContextMenu>
      )}

      <Dialog
        open={groupMoveId !== null}
        onOpenChange={(open) => {
          if (!open && !moveGroupMutation.isPending) setGroupMoveId(null)
        }}
      >
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle>移动分组</DialogTitle>
            <DialogDescription>
              把分组挪到另一个分组下面，选「顶层」就放回最外层。
            </DialogDescription>
          </DialogHeader>
          <select
            value={groupMoveParent}
            onChange={(event) => setGroupMoveParent(event.currentTarget.value)}
            className="h-9 w-full rounded-md border border-line bg-app-surface px-2 text-[13px] text-ink outline-none focus:border-ink-faint"
          >
            <option value="">顶层</option>
            {moveTargets.map((group) => (
              <option key={group.id} value={group.id}>
                {group.name}
              </option>
            ))}
          </select>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={moveGroupMutation.isPending}
              onClick={() => setGroupMoveId(null)}
            >
              取消
            </Button>
            <Button
              type="button"
              disabled={moveGroupMutation.isPending}
              onClick={() => {
                if (!groupMoveId) return
                moveGroupMutation.mutate({
                  groupId: groupMoveId,
                  parentId: groupMoveParent || null,
                })
              }}
            >
              {moveGroupMutation.isPending ? '移动中…' : '确定'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={groupDeleteId !== null}
        onOpenChange={(open) => {
          if (!open && !deleteSocialGroupMutation.isPending) setGroupDeleteId(null)
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>确认删除这个分组？</DialogTitle>
            <DialogDescription>
              组里的素材不会被删除，会连同下级分组一起上提到上一级。
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={deleteSocialGroupMutation.isPending}
              onClick={() => setGroupDeleteId(null)}
            >
              取消
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={deleteSocialGroupMutation.isPending}
              onClick={() => {
                if (groupDeleteId) deleteSocialGroupMutation.mutate(groupDeleteId)
              }}
            >
              {deleteSocialGroupMutation.isPending ? '删除中…' : '删除分组'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {watermarkTarget && (
        <WatermarkDrawer
          target={watermarkTarget}
          open={watermarkOpen}
          onOpenChange={setWatermarkOpen}
          onFinished={() => {
            void queryClient.invalidateQueries({ queryKey: ['socialLibrary'] })
            void queryClient.invalidateQueries({ queryKey: ['socialLibraryList'] })
            void queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
          }}
        />
      )}

      <CreatorPostsDialog
        favorite={creatorPostsFavorite}
        open={creatorPostsOpen}
        onOpenChange={setCreatorPostsOpen}
      />
    </div>
  )
}

function MaterialRow({
  material,
  locale,
  active,
  selectMode = false,
  picked = false,
  favorited = false,
  showPlatform,
  summaryItem,
  onTogglePick,
  onToggleFavorite,
  onSelect,
}: {
  material: Material
  locale: string
  active: boolean
  selectMode?: boolean
  picked?: boolean
  favorited?: boolean
  showPlatform: boolean
  summaryItem?: SummaryLookupItem
  onTogglePick?: () => void
  onToggleFavorite?: () => void
  onSelect: (material: Material) => void
}) {
  const { t } = useTranslation('download')
  return (
    <div
      role="button"
      tabIndex={0}
      data-job-id={material.id}
      aria-current={active ? 'true' : undefined}
      onClick={() => onSelect(material)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onSelect(material)
        }
      }}
      className={cn(
        'relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg p-2 text-left transition-colors',
        selectMode && 'pl-7',
        selectMode && picked
          ? 'bg-info-soft'
          : active
            ? 'bg-app-surface-3'
            : 'hover:bg-app-surface-2',
      )}
    >
      {selectMode && (
        <span
          className="absolute left-1.5 top-1/2 z-10 -translate-y-1/2"
          onClick={(event) => event.stopPropagation()}
        >
          <Checkbox
            checked={picked}
            onCheckedChange={() => onTogglePick?.()}
            aria-label={t('batch.pickOne')}
          />
        </span>
      )}
      <span className="flex h-9 w-16 flex-none items-center justify-center overflow-hidden rounded-[5px] bg-app-surface-3 text-ink-muted">
        <MaterialCover key={`${material.id}:${material.cover}`} material={material} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span className="min-w-0 truncate text-[12px] font-medium text-ink">
            {material.title}
          </span>
          {material.type === 'video' && material.local && isVideoFile(material.local_path) && (
            <SummaryEntry
              path={material.local_path}
              title={material.title}
              item={summaryItem}
              variant="inline"
              className="shrink-0"
            />
          )}
        </span>
        <span className="num mt-0.5 block truncate text-[10.5px] text-ink-faint">
          {material.hidden && <span className="mr-1 text-ink-muted">[{t('social.hiddenTag')}]</span>}
          {metaLine(material, locale, t(`social.type.${material.type}`), showPlatform ? material.platform_label : '')}
        </span>
      </span>
      {onToggleFavorite && (
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation()
            onToggleFavorite()
          }}
          title={favorited ? '取消收藏' : '收藏'}
          aria-label={favorited ? '取消收藏' : '收藏'}
          className={cn(
            'inline-flex h-6 w-6 flex-none items-center justify-center rounded border transition-colors',
            favorited
              ? 'border-amber-500/40 bg-amber-500/15 text-amber-500 hover:bg-amber-500/25'
              : 'border-transparent text-ink-faint hover:border-line hover:bg-app-surface-3 hover:text-amber-500',
          )}
        >
          <Star className={cn('h-3.5 w-3.5', favorited && 'fill-current')} />
        </button>
      )}
    </div>
  )
}

function MaterialCard({
  material,
  locale,
  active,
  selectMode = false,
  picked = false,
  favorited = false,
  showPlatform,
  summaryItem,
  onTogglePick,
  onToggleFavorite,
  onSelect,
}: {
  material: Material
  locale: string
  active: boolean
  selectMode?: boolean
  picked?: boolean
  favorited?: boolean
  showPlatform: boolean
  summaryItem?: SummaryLookupItem
  onTogglePick?: () => void
  onToggleFavorite?: () => void
  onSelect: (material: Material) => void
}) {
  const { t } = useTranslation('download')
  return (
    <div
      role="button"
      tabIndex={0}
      data-job-card={material.id}
      aria-current={active ? 'true' : undefined}
      onClick={() => onSelect(material)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onSelect(material)
        }
      }}
      className={cn(
        'relative flex cursor-pointer flex-col overflow-hidden rounded-lg border text-left transition-colors',
        selectMode && picked
          ? 'border-info bg-info-soft/20 shadow-[0_0_0_2px_rgb(var(--app-info)/0.2)]'
          : active
            ? 'border-ink bg-app-surface-2'
            : 'border-line hover:border-line-strong hover:bg-app-surface-2',
      )}
    >
      <span className="relative flex aspect-video w-full items-center justify-center overflow-hidden bg-app-surface-3 text-ink-muted">
        <MaterialCover key={`${material.id}:${material.cover}`} material={material} />
        {selectMode && (
          <span
            className="absolute left-1.5 top-1.5 z-10"
            onClick={(event) => event.stopPropagation()}
          >
            <Checkbox
              checked={picked}
              onCheckedChange={() => onTogglePick?.()}
              aria-label={t('batch.pickOne')}
            />
          </span>
        )}
        {onToggleFavorite && (
          <button
            type="button"
            onClick={(event) => {
              event.stopPropagation()
              onToggleFavorite()
            }}
            title={favorited ? '取消收藏' : '收藏'}
            aria-label={favorited ? '取消收藏' : '收藏'}
            className={cn(
              'absolute top-1.5 z-10 inline-flex h-6 items-center gap-1 rounded-md border px-1.5 text-[10px] font-medium backdrop-blur-sm transition',
              selectMode ? 'left-7' : 'left-1.5',
              favorited
                ? 'border-amber-400/80 bg-amber-500 text-white shadow-sm hover:bg-amber-600'
                : 'border-white/25 bg-black/60 text-white/95 hover:border-amber-400/70 hover:bg-amber-500 hover:text-white',
            )}
          >
            <Star className={cn('h-3 w-3', favorited && 'fill-current')} />
            <span>{favorited ? '已收藏' : '收藏'}</span>
          </button>
        )}
        {material.hidden && (
          <span className="absolute right-1.5 top-1.5 rounded-md bg-black/70 px-1.5 py-0.5 text-[10px] leading-4 text-white">
            {t('social.hiddenTag')}
          </span>
        )}
        {material.type === 'video' && material.local && isVideoFile(material.local_path) && (
          <span className="absolute bottom-1.5 left-1.5 z-10">
            <SummaryEntry
              path={material.local_path}
              title={material.title}
              item={summaryItem}
              variant="overlay"
            />
          </span>
        )}
      </span>
      <span className="min-w-0 px-2.5 py-2">
        <span className="line-clamp-2 min-h-[2.6em] whitespace-normal break-words text-[12px] font-medium leading-[1.3] text-ink">
          {material.title}
        </span>
        <span className="num mt-1 block truncate text-[10.5px] text-ink-faint">
          {metaLine(material, locale, t(`social.type.${material.type}`), showPlatform ? material.platform_label : '')}
        </span>
      </span>
    </div>
  )
}

function NoteDetailPanel({
  material,
  locale,
  busy,
  favorited,
  creatorFollowed,
  creatorBusy,
  creatorPending,
  creatorError,
  onReveal,
  onFavorite,
  onQueue,
  onDelete,
  onWatermark,
  onPublish,
  onShowCreatorPosts,
  onToggleCreatorFollow,
  onClose,
  dragHandleProps,
  dragging = false,
}: {
  material: Material
  locale: string
  busy: boolean
  favorited: boolean
  creatorFollowed: boolean
  creatorBusy: boolean
  /** 正在回平台解析作者：只有被点的那个按钮换文案 */
  creatorPending?: 'posts' | 'follow' | null
  /** 解析创作者失败的原因：就地显示在底部按钮旁 */
  creatorError?: string
  onReveal: () => void
  onFavorite: () => void
  onQueue: () => void
  onDelete: () => void
  onWatermark?: (sourceRef: string) => void
  onPublish?: () => void
  onShowCreatorPosts?: () => void
  onToggleCreatorFollow?: () => void
  onClose?: () => void
  /** 只有挂在弹窗里时才传：内联在侧栏时不给抓手，免得白白出现抓取光标 */
  dragHandleProps?: DraggableHandleProps
  dragging?: boolean
}) {
  const { t } = useTranslation('download')
  const { t: td } = useTranslation('data')
  const { t: tc } = useTranslation('common')
  const { t: ta } = useTranslation('ai')
  const [fullscreenOpen, setFullscreenOpen] = useState(false)
  const [resumeTime, setResumeTime] = useState(0)
  const [imageIndex, setImageIndex] = useState(0)
  const [viewerOpen, setViewerOpen] = useState(false)
  const [brokenImage, setBrokenImage] = useState<string | null>(null)
  // 摘要就地铺满详情面板，不再叠一层弹窗
  const [summaryOpen, setSummaryOpen] = useState(false)

  // 视频素材取第一个落盘文件；图文素材把整组本地图排成一条。
  // 没落盘的笔记不去拉平台图床当大图——那些域名本机多半取不到，只会留一块黑。
  const videoSrc = useMemo(() => {
    if (!material.local) return null
    const candidate = mediaPreviewUrl(material.local_path)
    if (candidate && isVideoFile(material.local_path)) return candidate
    return null
  }, [material.local, material.local_path])
  const subtitles = useVideoSubtitles(videoSrc ? material.local_path : '', Boolean(videoSrc))
  const imagePaths = useMemo(
    () =>
      material.local
        ? material.media_paths.filter((path) => !isVideoFile(path))
        : [],
    [material.local, material.media_paths],
  )
  const images = useMemo(() => {
    if (!material.local) return []
    const fromPaths = imagePaths
      .map(mediaPreviewUrl)
      .filter((url): url is string => Boolean(url))
    if (fromPaths.length > 0) return fromPaths
    const single = videoSrc ? null : mediaPreviewUrl(material.local_path)
    return single ? [single] : []
  }, [material.local, imagePaths, material.local_path, videoSrc])

  const currentImage = images[Math.min(imageIndex, Math.max(0, images.length - 1))]
  // 去水印按本地路径处理：视频用原片，图文用当前翻阅的那张
  const watermarkRef = !material.local
    ? ''
    : videoSrc
      ? material.local_path
      : imagePaths.length > 0
        ? imagePaths[Math.min(imageIndex, imagePaths.length - 1)]
        : images.length > 0
          ? material.local_path
          : ''
  const showImage = Boolean(currentImage) && brokenImage !== currentImage
  const downloadUrl = videoSrc
    ? dataApi.getDownloadUrl(material.local_path.replace(/^data\//, ''))
    : null
  // 封面只用本机服务的；平台图床的远程封面多半取不到，只会黑屏
  const localCover = material.cover.startsWith('/api/') ? material.cover : undefined

  const videoRef = useRef<HTMLVideoElement | null>(null)
  const tools = useVideoTools({
    videoRef,
    title: material.title,
    resetKey: material.id,
  })

  const handleFullscreen = () => {
    const player = document.querySelector<HTMLVideoElement>(
      `[data-social-video="${material.id}"]`,
    )
    setResumeTime(player?.currentTime ?? 0)
    player?.pause()
    void toggleVideoFullscreen(player, () => setFullscreenOpen(true))
  }

  return (
    <section className="panel flex min-h-0 flex-1 flex-col overflow-hidden">
      {summaryOpen ? (
        <SummaryPanel
          embedded
          open
          path={material.local_path}
          title={material.title}
          poster={localCover}
          onClose={() => setSummaryOpen(false)}
        />
      ) : (
      <>
      <header
        className={cn(
          'flex flex-none items-start justify-between gap-4 border-b border-line px-4 py-3.5',
          dragHandleProps && 'touch-none',
          dragHandleProps && (dragging ? 'cursor-grabbing' : 'cursor-grab'),
        )}
        {...dragHandleProps}
      >
        <div className="min-w-0 flex-1">
          <h2 className="cursor-text break-words text-[15px] font-semibold leading-6 tracking-tight text-ink">
            {material.title || td('detail.noContent')}
          </h2>
          <p className="mt-1 flex cursor-text flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] text-ink-muted">
            {material.author && (
              <>
                <span className="truncate">{material.author}</span>
                <span className="text-ink-faint">·</span>
              </>
            )}
            <span className="rounded border border-line bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] leading-4 text-ink-secondary">
              {material.platform_label}
            </span>
            <span className="text-ink-faint">·</span>
            <span>{t('social.collectedAt', { date: formatRecordDate(materialDate(material), locale) })}</span>
            {material.published_at ? (
              <>
                <span className="text-ink-faint">·</span>
                <span>
                  {t('social.publishedAt', {
                    date: formatRecordDate(material.published_at, locale),
                  })}
                </span>
              </>
            ) : null}
          </p>
        </div>
        <div className="flex flex-none items-center gap-2">
          {material.url && (
            <Button asChild size="sm">
              <a href={material.url} target="_blank" rel="noreferrer noopener">
                {td('detail.original')}
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            </Button>
          )}
          {onClose && (
            <Button type="button" variant="outline" size="sm" onClick={onClose}>
              {tc('action.close')}
            </Button>
          )}
        </div>
      </header>

      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-4">
        {material.type === 'article' && material.ref?.id ? (
          // 文章正文里自带图片视频，媒体区就不重复渲染了
          <section>
            <h3 className="text-[11.5px] font-medium text-ink-secondary">
              {t('content.bodyTitle')}
            </h3>
            <div className="mt-2">
              <ArticleBody platform={material.ref.platform} noteId={material.ref.id} />
            </div>
          </section>
        ) : videoSrc ? (
          <section>
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-[11.5px] font-medium text-ink-secondary">{td('detail.video')}</h3>
              <div className="flex items-center gap-1.5">
                <Button type="button" variant="outline" size="sm" onClick={handleFullscreen}>
                  <Maximize2 className="h-3.5 w-3.5" />
                  {t('social.fullscreenShort')}
                </Button>
                <MediaOutputsAction
                  path={material.local_path}
                  target={{ source_kind: 'material', source_ref: material.local_path }}
                  title={material.title}
                  disabled={!material.local_path}
                />
                <TtsAction
                  path={material.local_path}
                  target={{ source_kind: 'material', source_ref: material.local_path }}
                  title={material.title}
                  disabled={!material.local_path}
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={!material.local_path}
                  title={ta('summary.hint')}
                  onClick={() => {
                    document
                      .querySelector<HTMLVideoElement>(`[data-social-video="${material.id}"]`)
                      ?.pause()
                    setSummaryOpen(true)
                  }}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  {ta('summary.entry')}
                </Button>
                <PopoutPlayerButton
                  src={videoSrc}
                  title={material.title}
                  poster={localCover}
                  onOpened={() => {
                    document
                      .querySelector<HTMLVideoElement>(`[data-social-video="${material.id}"]`)
                      ?.pause()
                  }}
                />
                {downloadUrl && (
                  <Button asChild variant="outline" size="sm">
                    <a href={downloadUrl} download>
                      <Download className="h-3.5 w-3.5" />
                      {td('detail.videoDownload')}
                    </a>
                  </Button>
                )}
              </div>
            </div>
            <div className="relative mt-2">
              <video
                ref={videoRef}
                data-social-video={material.id}
                controls
                controlsList="nofullscreen"
                playsInline
                preload="auto"
                poster={localCover}
                src={videoSrc}
                className={
                  'max-h-[280px] w-full rounded-lg border border-line bg-black object-contain ' +
                  (tools.mirrored ? 'scale-x-[-1]' : '')
                }
                onDoubleClick={handleFullscreen}
              >
                {subtitles.tracks.map((track) => (
                  <track
                    key={track.key}
                    kind="subtitles"
                    src={track.src}
                    srcLang={track.lang}
                    label={track.label}
                    default={track.default}
                  />
                ))}
              </video>
              <div className="absolute right-2.5 top-2.5 z-10">
                <VideoToolbar
                  mirrored={tools.mirrored}
                  playbackRate={tools.playbackRate}
                  isRecording={tools.isRecording}
                  recordSeconds={tools.recordSeconds}
                  pipActive={tools.pipActive}
                  onScreenshot={tools.takeScreenshot}
                  onToggleRecord={tools.toggleRecording}
                  onCycleRate={tools.cycleRate}
                  onToggleMirror={tools.toggleMirror}
                  onTogglePip={() => void tools.togglePip()}
                  onToggleFullscreen={handleFullscreen}
                  allowRate
                />
              </div>
            </div>
            <VideoProgressBar
              selector={`[data-social-video="${material.id}"]`}
              srcKey={material.id}
              className="mt-2"
            />
            {material.size ? (
              <div className="num mt-1 text-[10.5px] text-ink-faint">
                {formatBytes(material.size)}
              </div>
            ) : null}
          </section>
        ) : showImage ? (
          <section>
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-[11.5px] font-medium text-ink-secondary">
                {td('detail.media')} ({images.length})
              </h3>
            </div>
            <div className="mt-2 flex flex-col gap-1.5">
              <img
                src={currentImage ?? ''}
                alt={material.title}
                referrerPolicy="no-referrer"
                onError={() => setBrokenImage(currentImage ?? null)}
                onClick={() => setViewerOpen(true)}
                className="max-h-[280px] w-full cursor-zoom-in rounded-lg border border-line bg-black object-contain"
              />
              {images.length > 1 && (
                <div className="flex gap-1.5 overflow-x-auto pb-0.5">
                  {images.map((src, index) => (
                    <button
                      key={`${src}-${index}`}
                      type="button"
                      aria-label={`${index + 1}/${images.length}`}
                      onClick={() => {
                        setBrokenImage(null)
                        setImageIndex(index)
                      }}
                      className={cn(
                        'h-12 w-12 flex-none overflow-hidden rounded-md border-2 transition',
                        index === imageIndex
                          ? 'border-info'
                          : 'border-transparent opacity-70 hover:opacity-100',
                      )}
                    >
                      <img
                        src={src}
                        alt=""
                        loading="lazy"
                        referrerPolicy="no-referrer"
                        className="h-full w-full object-cover"
                      />
                    </button>
                  ))}
                </div>
              )}
            </div>
          </section>
        ) : (
          <section>
            <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-line px-5 py-8 text-center">
              <TypeIcon type={material.type} className="h-7 w-7 text-ink-faint" />
              <p className="text-[12.5px] font-medium text-ink">{t('social.noLocalMedia')}</p>
              <p className="max-w-sm text-[11.5px] leading-5 text-ink-muted">
                {t('social.noLocalMediaHint')}
              </p>
              {material.url && (
                <Button size="sm" variant="outline" disabled={busy} onClick={onQueue}>
                  <RotateCw className="h-3.5 w-3.5" />
                  {t('social.fetch')}
                </Button>
              )}
            </div>
          </section>
        )}

        <section>
          <h3 className="mb-2 text-[11.5px] font-medium text-ink-secondary">
            {td('detail.metrics')}
          </h3>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <StatBox label={td('table.likes')} value={formatNumber(material.stats.likes, locale)} />
            <StatBox
              label={td('table.comments')}
              value={formatNumber(material.stats.comments, locale)}
            />
            <StatBox
              label={td('table.collected')}
              value={formatNumber(material.stats.collected, locale)}
            />
            <StatBox label={td('table.shares')} value={formatNumber(material.stats.shares, locale)} />
          </div>
        </section>

        {material.ref?.id && (
          <NoteComments
            key={material.id}
            note={
              {
                id: material.ref.id,
                platform: material.platform,
                title: material.title,
                comments: material.stats.comments,
              } as NoteRecord
            }
          />
        )}
      </div>

      <footer className="flex flex-none items-center justify-between gap-2 border-t border-line px-4 py-2.5">
        <div className="flex min-w-0 flex-col gap-1">
          {creatorError && (
            <p className="truncate text-[11px] text-bad" title={creatorError}>
              {creatorError}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-1.5">
            {videoSrc && (
              <Button type="button" variant="outline" size="sm" onClick={handleFullscreen}>
                <Maximize2 className="h-3.5 w-3.5" />
                {t('social.fullscreen')}
              </Button>
            )}
            {watermarkRef && onWatermark && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={() => onWatermark(watermarkRef)}
              >
                <Eraser className="h-3.5 w-3.5" />
                {t('watermark.entry')}
              </Button>
            )}
            {material.local && (
              <Button type="button" variant="outline" size="sm" disabled={busy} onClick={onReveal}>
                <FolderOpen className="h-3.5 w-3.5" />
                {t('library.openFolder')}
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy || !material.ref?.id}
              onClick={onFavorite}
              className={cn(
                favorited && 'border-amber-500/50 bg-amber-500/15 text-amber-500 hover:bg-amber-500/25',
              )}
            >
              <Star className={cn('h-3.5 w-3.5', favorited && 'fill-current')} />
              {favorited ? t('social.unfavorite') : t('social.favorite')}
            </Button>
            {onShowCreatorPosts && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={onShowCreatorPosts}
              >
                <ListVideo className="h-3.5 w-3.5" />
                {creatorPending === 'posts'
                  ? t('social.resolvingCreator')
                  : t('social.creatorPosts')}
              </Button>
            )}
            {onToggleCreatorFollow && (
              <Button
                type="button"
                variant={creatorFollowed ? 'ghost' : 'outline'}
                size="sm"
                disabled={creatorBusy}
                onClick={onToggleCreatorFollow}
              >
                {creatorFollowed ? (
                  <UserCheck className="h-3.5 w-3.5" />
                ) : (
                  <UserPlus className="h-3.5 w-3.5" />
                )}
                {creatorPending === 'follow'
                  ? t('social.resolvingCreator')
                  : creatorFollowed
                    ? t('social.followed')
                    : t('social.followCreator')}
              </Button>
            )}
            {onPublish && videoSrc && (
              <Button
                type="button"
                size="sm"
                disabled={busy}
                title="跳转到发布页并选中这条视频"
                onClick={onPublish}
              >
                <Send className="h-3.5 w-3.5" />
                {t('social.publish')}
              </Button>
            )}
          </div>
        </div>

        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={busy}
          onClick={onDelete}
          className="ml-auto shrink-0 text-bad hover:bg-bad-soft hover:text-bad"
        >
          <Trash2 className="h-3.5 w-3.5" />
          {t('library.remove')}
        </Button>
      </footer>
      </>
      )}

      {fullscreenOpen && videoSrc && (
        <VideoStage
          src={videoSrc}
          title={material.title}
          startTime={resumeTime}
          tracks={subtitles.tracks}
          exitLabel={t('social.exitFullscreen')}
          onClose={() => setFullscreenOpen(false)}
        />
      )}

      {viewerOpen && currentImage && (
        <ImageViewer
          srcs={images}
          index={imageIndex}
          onIndexChange={(next) => {
            setBrokenImage(null)
            setImageIndex(next)
          }}
          title={material.title || td('detail.media')}
          onClose={() => setViewerOpen(false)}
        />
      )}
    </section>
  )
}

function StatBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
      <div className="text-[10.5px] text-ink-muted">{label}</div>
      <div className="num mt-0.5 text-[15px] font-semibold tracking-tight text-ink">{value}</div>
    </div>
  )
}
