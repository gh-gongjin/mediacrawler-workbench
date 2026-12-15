import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { DragEvent, ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  CheckSquare,
  ChevronDown,
  ChevronRight,
  Eraser,
  FileVideo,
  FolderInput,
  FolderOpen,
  Maximize2,
  MoreHorizontal,
  Pencil,
  Plus,
  RotateCw,
  Send,
  Star,
  Trash2,
} from 'lucide-react'
import { WatermarkDrawer } from './WatermarkDrawer'
import { LibrarySearch, matchesQuery } from './LibrarySearch'
import { pickJobsToMove } from './batchMove'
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
import { Input } from '@/components/ui/input'
import { VideoStage } from '@/components/ui/video-stage'
import { VideoToolbar } from '@/components/ui/video-toolbar'
import { useVideoTools } from '@/hooks/useVideoTools'
import { MediaOutputsAction } from '@/components/library/mediaOutputs/MediaOutputsAction'
import { TtsAction } from '@/components/library/tts/TtsAction'
import { SummaryAction } from '@/components/summary/SummaryAction'
import { VideoProgressBar } from '@/components/ui/video-progress-bar'
import { contentFavoriteApi, downloadApi, libraryApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { handoffToPublish, publishWorkPath } from '@/lib/publishHandoff'
import { cn } from '@/lib/utils'
import { toggleVideoFullscreen } from '@/lib/videoFullscreen'
import { useDownloadParseStore } from '@/store/downloadStore'
import type { LinkDownloadJob, WatermarkTarget } from '@/types/download'
import { type DraggableHandleProps, useDraggableDialog } from '@/hooks/useDraggableDialog'
import { useVideoSubtitles } from '@/hooks/useVideoSubtitles'
import { PopoutPlayerButton } from '@/components/player/PopoutPlayerButton'
import { formatClock, formatWhen } from './format'
import { ContextMenu, MenuDivider, MenuItem } from './ContextMenu'

interface DownloadedLibraryProps {
  jobs: LinkDownloadJob[]
  locale: string
  entry: 'web' | 'video'
  busyId: string | null
  onReveal: (job: LinkDownloadJob) => void
  onDelete: (job: LinkDownloadJob) => void
  onReparse: (job: LinkDownloadJob) => void
  onGoParse: () => void
  onGoPublish?: () => void
}

const UNGROUPED_KEY = '__ungrouped__'
// 批量「移动分组」下拉里代表「移出分组」的哨兵值（真实分组 id 不会长这样）
const BATCH_MOVE_NONE = '__none__'
// 和后端 MAX_GROUP_LEVEL 对齐：再多一层界面就缩进不下了
const MAX_GROUP_LEVEL = 3

type MenuState =
  | { kind: 'job'; jobId: string; x: number; y: number }
  | { kind: 'group'; groupId: string; x: number; y: number }

type NameDialogState = {
  mode: 'create' | 'rename'
  groupId?: string
  parentId?: string | null
  parentName?: string
  name: string
}

type GroupNode = {
  id: string
  name: string
  parent_id: string | null
  level: number
  children: GroupNode[]
  jobs: LinkDownloadJob[]
}

function countSubGroups(node: GroupNode): number {
  return node.children.reduce((total, child) => total + 1 + countSubGroups(child), 0)
}

/** 以该组为根的子树层数：叶子为 1，和后端 `_group_height` 同口径。 */
function groupHeight(node: GroupNode): number {
  if (node.children.length === 0) return 1
  return 1 + Math.max(...node.children.map(groupHeight))
}

function siteOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return ''
  }
}

/** 列表与详情统一显示平台名（优酷 / 抖音…），没有平台信息才退回域名。 */
function siteLabel(job: LinkDownloadJob): string {
  return job.platform || siteOf(job.url)
}

function mediaUrl(jobId: string): string {
  return `/api/download/media/${encodeURIComponent(jobId)}`
}

/** 封面走服务端落地的本地副本，浏览器不再直连图床（phncdn 这类域名本机就取不到） */
function coverUrl(jobId: string): string {
  return `/api/download/cover/${encodeURIComponent(jobId)}`
}

function JobCover({ job }: { job: LinkDownloadJob }) {
  const [state, setState] = useState<'loading' | 'ready' | 'missing'>('loading')
  return (
    <>
      {state !== 'missing' && (
        <img
          src={coverUrl(job.id)}
          alt=""
          className={cn(
            'h-full w-full object-cover transition-opacity',
            state === 'ready' ? 'opacity-100' : 'opacity-0',
          )}
          onLoad={() => setState('ready')}
          onError={() => setState('missing')}
        />
      )}
      {state === 'missing' && <FileVideo className="h-4 w-4" />}
    </>
  )
}

const IMAGE_SUFFIXES = ['.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.avif']

function isImageFile(filename: string): boolean {
  const dot = filename.lastIndexOf('.')
  if (dot < 0) return false
  return IMAGE_SUFFIXES.includes(filename.slice(dot).toLowerCase())
}

export function DownloadedLibrary({
  jobs: allJobs,
  locale,
  entry,
  busyId,
  onReveal,
  onDelete,
  onReparse,
  onGoParse,
  onGoPublish,
}: DownloadedLibraryProps) {
  const { t } = useTranslation('download')
  const queryClient = useQueryClient()

  // 搜索：作品名 / 文件名 / 站点一起匹配。过滤放在最前面，后面的分组树、
  // 计数、多选都自动基于过滤后的集合，不需要各处再判断一遍。
  const [query, setQuery] = useState('')
  const onlyFavorited = false
  const favoritesQuery = useQuery({
    queryKey: ['contentFavorites'],
    queryFn: async () => {
      const { data } = await contentFavoriteApi.list()
      return data.favorites
    },
    staleTime: 15000,
  })
  const favoriteNoteIds = useMemo(
    () => new Set((favoritesQuery.data ?? []).map((item) => item.note_id)),
    [favoritesQuery.data],
  )
  const toggleFavorite = async (job: LinkDownloadJob) => {
    const plat = siteOf(job.url) || entry
    try {
      if (favoriteNoteIds.has(job.id)) {
        const matched = (favoritesQuery.data ?? []).find((item) => item.note_id === job.id)
        await contentFavoriteApi.remove(matched ? matched.platform : plat, job.id)
        toast.success('已取消收藏')
      } else {
        await contentFavoriteApi.save(plat, job.id)
        toast.success('已加入收藏')
      }
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '收藏操作失败')
    }
  }
  const jobs = useMemo(
    () =>
      allJobs.filter((job) => {
        if (onlyFavorited && !favoriteNoteIds.has(job.id)) return false
        return matchesQuery(query, job.title, job.filename, siteLabel(job))
      }),
    [allJobs, query, onlyFavorited, favoriteNoteIds],
  )
  const view = useDownloadParseStore((state) => state.libraryView)
  const setView = useDownloadParseStore((state) => state.setLibraryView)
  const selectedId = useDownloadParseStore((state) => state.librarySelectedId)
  const setSelectedId = useDownloadParseStore((state) => state.setLibrarySelectedId)
  const selectedGroupId = useDownloadParseStore((state) => state.libraryGroupId)
  const setSelectedGroupId = useDownloadParseStore((state) => state.setLibraryGroupId)
  // 展开状态放 store：切顶栏页签会卸载本页，局部 state 一卸就回到全收起
  const collapsed = useDownloadParseStore((state) => state.libraryCollapsed)
  const setCollapsed = useDownloadParseStore((state) => state.setLibraryCollapsed)
  const expandGroups = useDownloadParseStore((state) => state.expandGroups)

  const [menu, setMenu] = useState<MenuState | null>(null)
  const [dragOver, setDragOver] = useState<string | null>(null)
  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [nameDialog, setNameDialog] = useState<NameDialogState | null>(null)
  const [nameError, setNameError] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<GroupNode | null>(null)
  // 「移动分组」：moveTarget 是要挪的组，moveParentId 是选中的新上级（空串=顶层）
  const [moveTarget, setMoveTarget] = useState<GroupNode | null>(null)
  const [moveParentId, setMoveParentId] = useState<string>('')
  const [moveError, setMoveError] = useState<string | null>(null)
  const [playerOpen, setPlayerOpen] = useState(false)
  // 分组视图里的播放弹窗可以像桌面窗口一样拖着走，抓手是文件名那一条
  const playerDrag = useDraggableDialog(view === 'group' && playerOpen)
  // 去水印抽屉固定挂在页面顶层：分组视图里点开时把手上的播放弹窗先收起来。
  // job 一直留着，“在后台继续”关掉面板后轮询还在，跑完会自动刷新列表。
  const [watermarkTarget, setWatermarkTarget] = useState<WatermarkTarget | null>(null)
  const [watermarkOpen, setWatermarkOpen] = useState(false)
  const openWatermark = useCallback((job: LinkDownloadJob) => {
    setPlayerOpen(false)
    setWatermarkTarget({ source_kind: 'download', source_ref: job.id })
    setWatermarkOpen(true)
  }, [])
  // 多选与批量操作：picked 跨列表/分组两个视图共享
  const [selectMode, setSelectMode] = useState(false)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [batchDeleteTargets, setBatchDeleteTargets] = useState<LinkDownloadJob[] | null>(null)

  const togglePick = (id: string) => {
    setPicked((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  const clearPicked = () => setPicked(new Set())

  // 弹窗只在分组视图存在，切到列表视图要把残留的打开状态清掉
  useEffect(() => {
    if (view !== 'group') setPlayerOpen(false)
  }, [view])

  const groupsQuery = useQuery({
    queryKey: ['linkDownloadGroups', entry],
    queryFn: async () => {
      const { data } = await downloadApi.groups(entry)
      return data
    },
  })
  const groups = useMemo(() => groupsQuery.data?.groups ?? [], [groupsQuery.data])

  // 隐藏索引存在素材库里（video:{jobid} / web:{jobid}），这里只取本入口的 job id
  const hiddenIdsQuery = useQuery({
    queryKey: ['hiddenMaterialIds'],
    queryFn: async () => {
      const { data } = await libraryApi.hiddenIds()
      return data.ids
    },
    staleTime: 15000,
  })
  const hiddenJobIds = useMemo(() => {
    const prefix = `${entry}:`
    return new Set(
      (hiddenIdsQuery.data ?? [])
        .filter((id) => id.startsWith(prefix))
        .map((id) => id.slice(prefix.length)),
    )
  }, [hiddenIdsQuery.data, entry])

  const pickedJobs = useMemo(
    () => jobs.filter((job) => picked.has(job.id)),
    [jobs, picked],
  )

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
    await queryClient.invalidateQueries({ queryKey: ['linkDownloadGroups'] })
    await queryClient.invalidateQueries({ queryKey: ['hiddenMaterialIds'] })
    await queryClient.invalidateQueries({ queryKey: ['libraryTotal'] })
    // 隐藏 / 删除会改变视频生成与发布的可选作品，两个列表不能继续拿旧缓存
    await queryClient.invalidateQueries({ queryKey: ['videoCompose', 'clips'] })
    await queryClient.invalidateQueries({ queryKey: ['publish', 'works'] })
  }

  const batchDeleteMutation = useMutation({
    mutationFn: async (targets: LinkDownloadJob[]) => {
      // 单条接口逐个删：批量场景下个别失败不能拖垮其余的
      const failed: Array<{ id: string; reason: string }> = []
      for (const job of targets) {
        try {
          await downloadApi.remove(job.id)
        } catch (error) {
          failed.push({ id: job.id, reason: getApiErrorMessage(error) })
        }
      }
      return { failed, requested: targets.length }
    },
    onSuccess: async (result) => {
      setBatchDeleteTargets(null)
      clearPicked()
      await refresh()
      if (result.failed.length > 0) {
        toast.error(t('batch.deleteFailedWith', { message: result.failed[0].reason }))
      }
    },
  })

  const hideMutation = useMutation({
    mutationFn: async ({
      targets,
      hidden,
    }: {
      targets: LinkDownloadJob[]
      hidden: boolean
    }) => {
      const { data } = await libraryApi.hide(
        targets.map((job) => `${entry}:${job.id}`),
        hidden,
      )
      return data
    },
    onSuccess: async () => {
      clearPicked()
      await refresh()
    },
    onError: (error) => {
      toast.error(t('batch.hideFailedWith', { message: getApiErrorMessage(error) }))
    },
  })

  // 批量移动分组：后端只有单条 assign 接口，这里逐条调用并汇总失败
  const batchAssignMutation = useMutation({
    mutationFn: async ({
      targets,
      groupId,
    }: {
      targets: LinkDownloadJob[]
      groupId: string | null
    }) => {
      // 已经在目标分组里的直接跳过，避免「全选后移入当前分组」打一串空请求
      const { todo, skipped } = pickJobsToMove(targets, groupId)
      const failed: Array<{ id: string; reason: string }> = []
      for (const job of todo) {
        try {
          await downloadApi.assignGroup(job.id, groupId)
        } catch (error) {
          failed.push({ id: job.id, reason: getApiErrorMessage(error) })
        }
      }
      return { failed, requested: todo.length, skipped }
    },
    onSuccess: async (result) => {
      // 一个都不用挪（全在当前分组）就什么也别动，选择留着
      if (result.requested === 0) return
      clearPicked()
      await refresh()
      if (result.failed.length > 0) {
        toast.error(t('batch.moveFailedWith', { message: result.failed[0].reason }))
      }
    },
    onError: (error) => {
      toast.error(t('batch.moveFailedWith', { message: getApiErrorMessage(error) }))
    },
  })

  const assignMutation = useMutation({
    mutationFn: async (payload: { jobId: string; groupId: string | null }) => {
      const { data } = await downloadApi.assignGroup(payload.jobId, payload.groupId)
      return data
    },
    onSuccess: async (job) => {
      await refresh()
      const target = job.group_id ? tree.labelByNode.get(job.group_id) : undefined
      toast.success(target ? t('group.moved', { name: target }) : t('group.movedToUngrouped'))
    },
    onError: (error) => {
      toast.error(t('group.assignFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const createMutation = useMutation({
    mutationFn: async (payload: { name: string; parentId: string | null }) => {
      const { data } = await downloadApi.createGroup(payload.name, payload.parentId, entry)
      return data
    },
    onSuccess: async (group) => {
      await refresh()
      setNameDialog(null)
      setNameError(null)
      // 新建的空组要露出「把视频拖到这里」的落点提示；挂在别人下面时把上级也展开
      expandGroups([group.id, group.parent_id])
      toast.success(t('group.created', { name: group.name }))
    },
    onError: (error) => {
      setNameError(getApiErrorMessage(error))
    },
  })

  const renameMutation = useMutation({
    mutationFn: async (payload: { groupId: string; name: string }) => {
      const { data } = await downloadApi.renameGroup(payload.groupId, payload.name)
      return data
    },
    onSuccess: async (group) => {
      await refresh()
      setNameDialog(null)
      setNameError(null)
      toast.success(t('group.renamed', { name: group.name }))
    },
    onError: (error) => {
      setNameError(getApiErrorMessage(error))
    },
  })

  const moveMutation = useMutation({
    mutationFn: async (payload: { groupId: string; parentId: string | null }) => {
      const { data } = await downloadApi.moveGroup(payload.groupId, payload.parentId)
      return data
    },
    onSuccess: async (group) => {
      await refresh()
      // 挪完把新上级展开，让分组落在可见位置——这本身就是页面内的结果反馈
      expandGroups([group.id, group.parent_id])
      setMoveTarget(null)
      setMoveError(null)
    },
    onError: (error) => {
      setMoveError(getApiErrorMessage(error))
    },
  })

  const deleteMutation = useMutation({
    mutationFn: async (payload: { groupId: string; target: string }) => {      const { data } = await downloadApi.deleteGroup(payload.groupId)
      return { ...data, target: payload.target }
    },
    onSuccess: async (data) => {
      await refresh()
      setDeleteTarget(null)
      toast.success(
        data.moved > 0
          ? t('group.deleted', { moved: data.moved, target: data.target })
          : t('group.deletedEmpty'),
      )
    },
    onError: (error) => {
      toast.error(t('group.deleteFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const tree = useMemo(() => {
    const nodes = new Map<string, GroupNode>()
    groups.forEach((group) =>
      nodes.set(group.id, {
        id: group.id,
        name: group.name,
        parent_id: group.parent_id ?? null,
        level: 1,
        children: [],
        jobs: [],
      }),
    )
    const roots: GroupNode[] = []
    nodes.forEach((node) => {
      const parent = node.parent_id ? nodes.get(node.parent_id) : undefined
      if (parent && parent.id !== node.id) parent.children.push(node)
      else roots.push(node)
    })
    const ungrouped: GroupNode = {
      id: UNGROUPED_KEY,
      name: t('group.ungrouped'),
      parent_id: null,
      level: 1,
      children: [],
      jobs: [],
    }
    jobs.forEach((job) => {
      const node = job.group_id ? nodes.get(job.group_id) : undefined
      ;(node ?? ungrouped).jobs.push(job)
    })
    const labelByNode = new Map<string, string>()
    // 父分组的角标要连下级一起数，不然「P站」永远只显示自己那 1 个
    const countByNode = new Map<string, number>()
    const countJobs = (node: GroupNode): number => {
      const total =
        node.jobs.length + node.children.reduce((sum, child) => sum + countJobs(child), 0)
      countByNode.set(node.id, total)
      return total
    }
    const walk = (node: GroupNode, level: number, prefix: string[]) => {
      node.level = level
      countJobs(node)
      const path = [...prefix, node.name]
      labelByNode.set(node.id, path.join(' / '))
      node.children.forEach((child) => walk(child, level + 1, path))
    }
    roots.forEach((root) => walk(root, 1, []))
    countJobs(ungrouped)
    return { roots, ungrouped, nodes, labelByNode, countByNode }
  }, [jobs, groups, t])

  // 菜单与角标按完整路径显示，避免两个上级下同名的小组分不清
  const flatGroups = useMemo(() => {
    const out: GroupNode[] = []
    const walk = (node: GroupNode) => {
      out.push(node)
      node.children.forEach(walk)
    }
    tree.roots.forEach(walk)
    return out
  }, [tree])

  const groupNameById = tree.labelByNode

  // 「移动分组」的可选目标：自己整棵子树都不能选（会成环），层数不够的置灰
  const moveOptions = useMemo(() => {
    if (!moveTarget) return []
    const blocked = new Set<string>([moveTarget.id])
    const collect = (node: GroupNode) => {
      node.children.forEach((child) => {
        blocked.add(child.id)
        collect(child)
      })
    }
    collect(moveTarget)
    const height = groupHeight(moveTarget)
    return [
      { id: '', name: t('group.moveToRoot'), level: 0, tooDeep: false },
      ...flatGroups
        .filter((node) => !blocked.has(node.id))
        .map((node) => ({
          id: node.id,
          name: node.name,
          level: node.level,
          tooDeep: node.level + height > MAX_GROUP_LEVEL,
        })),
    ]
  }, [flatGroups, moveTarget, t])

  // 没有选中就什么也别展开：删掉当前这条后不能顺手把列表第一条顶上来
  // （选中 id 失效时旧逻辑会回落 jobs[0]，看起来就像「删完自动打开下一个」）
  const selected = useMemo(
    () => jobs.find((job) => job.id === selectedId) ?? null,
    [jobs, selectedId],
  )

  // 分组只属于创建它的入口：store 里的选中项可能是另一个入口留下的，
  // 当前入口的树里没有它就算没选（切换入口会重挂本组件，组件内记不住入口变化）
  const validGroupId =
    selectedGroupId &&
    (selectedGroupId === UNGROUPED_KEY || tree.nodes.has(selectedGroupId))
      ? selectedGroupId
      : null
  // 分组视图：右侧平铺当前选中分组（含下级）的视频
  const activeGroupId = view === 'group' ? validGroupId ?? UNGROUPED_KEY : null
  const activeNode = useMemo(() => {
    if (activeGroupId === null) return null
    const candidate =
      tree.nodes.get(activeGroupId) ??
      (activeGroupId === UNGROUPED_KEY ? tree.ungrouped : null)
    if (onlyFavorited && candidate && (tree.countByNode.get(candidate.id) ?? 0) === 0) {
      const nonEmptyRoot = tree.roots.find((r) => (tree.countByNode.get(r.id) ?? 0) > 0)
      if (nonEmptyRoot) return nonEmptyRoot
      if ((tree.countByNode.get(UNGROUPED_KEY) ?? 0) > 0) return tree.ungrouped
    }
    return candidate
  }, [tree, activeGroupId, onlyFavorited])
  const gridJobs = useMemo(() => {
    if (!activeNode) return []
    const out: LinkDownloadJob[] = []
    const collect = (node: GroupNode) => {
      out.push(...node.jobs)
      node.children.forEach(collect)
    }
    collect(activeNode)
    return out
  }, [activeNode])
  // 全选只作用于当前看得见的范围：列表视图是全部，分组视图是当前分组（含下级）
  const visibleJobs = view === 'group' ? gridJobs : jobs
  const allVisiblePicked =
    visibleJobs.length > 0 && visibleJobs.every((job) => picked.has(job.id))
  const toggleSelectAllVisible = () => {
    setPicked((current) => {
      const next = new Set(current)
      if (allVisiblePicked) {
        visibleJobs.forEach((job) => next.delete(job.id))
      } else {
        visibleJobs.forEach((job) => next.add(job.id))
      }
      return next
    })
  }

  const assign = (jobId: string, groupId: string | null) => {    setMenu(null)
    const job = jobs.find((item) => item.id === jobId)
    if (!job || job.group_id === groupId) return
    // 分组节默认收起，落点展开一下，好让移动结果就地看得见
    expandGroups([groupId ?? UNGROUPED_KEY])
    assignMutation.mutate({ jobId, groupId })
  }

  const openJobMenu = (job: LinkDownloadJob, x: number, y: number) => {
    setMenu({ kind: 'job', jobId: job.id, x, y })
  }

  const openGroupMenu = (groupId: string, x: number, y: number) => {
    setMenu({ kind: 'group', groupId, x, y })
  }

  const openRenameDialog = (group: { id: string; name: string }) => {
    setMenu(null)
    setNameError(null)
    setNameDialog({ mode: 'rename', groupId: group.id, name: group.name })
  }

  const openCreateDialog = (parent?: GroupNode) => {
    setNameError(null)
    setNameDialog({
      mode: 'create',
      parentId: parent?.id ?? null,
      parentName: parent?.name,
      name: '',
    })
  }

  const submitNameDialog = () => {
    if (!nameDialog) return
    const name = nameDialog.name.trim()
    if (!name) {
      setNameError(t('group.nameEmpty'))
      return
    }
    if (name.length > 30) {
      setNameError(t('group.nameTooLong'))
      return
    }
    if (nameDialog.mode === 'create') {
      createMutation.mutate({ name, parentId: nameDialog.parentId ?? null })
    } else if (nameDialog.groupId) {
      renameMutation.mutate({ groupId: nameDialog.groupId, name })
    }
  }

  const handleDragStart = (job: LinkDownloadJob, event: DragEvent<HTMLElement>) => {
    event.dataTransfer.setData('text/plain', job.id)
    event.dataTransfer.effectAllowed = 'move'
    setDraggingId(job.id)
  }

  const handleDragEnd = () => {
    setDraggingId(null)
    setDragOver(null)
  }

  const handleDrop = (groupId: string | null, event: DragEvent<HTMLElement>) => {
    event.preventDefault()
    // 分组的落点是套娃的，不挡住冒泡会把上级的赋值也来一遍
    event.stopPropagation()
    const jobId = event.dataTransfer.getData('text/plain')
    setDragOver(null)
    setDraggingId(null)
    if (jobId) assign(jobId, groupId)
  }

  const renderRow = (job: LinkDownloadJob) => (
    <JobRow
      key={job.id}
      job={job}
      locale={locale}
      active={!selectMode && selected?.id === job.id}
      selectMode={selectMode}
      dragging={draggingId === job.id}
      hidden={hiddenJobIds.has(job.id)}
      picked={picked.has(job.id)}
      favorited={favoriteNoteIds.has(job.id)}
      groupLabel={
        view === 'list' && job.group_id ? groupNameById.get(job.group_id) : undefined
      }
      onTogglePick={() => togglePick(job.id)}
      onToggleFavorite={() => void toggleFavorite(job)}
      onSelect={(item) => {
        if (selectMode) {
          togglePick(item.id)
          return
        }
        setSelectedId(item.id)
      }}
      onContextMenu={openJobMenu}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
    />
  )

  const renderNode = (node: GroupNode): ReactNode => {
    // 默认收起，只有点过的节才记住展开状态
    const isCollapsed = collapsed[node.id] !== false
    const isDropTarget = dragOver === node.id
    const isSelected = activeGroupId === node.id
    const total = tree.countByNode.get(node.id) ?? 0
    return (
      <div
        key={node.id}
        data-group-id={node.id}
        data-group-level={node.level}
        style={{ marginLeft: (node.level - 1) * 12 }}
        onDragOver={(event) => {
          event.preventDefault()
          event.stopPropagation()
          event.dataTransfer.dropEffect = 'move'
          setDragOver(node.id)
        }}
        onDragLeave={(event) => {
          if (event.currentTarget.contains(event.relatedTarget as Node | null)) {
            return
          }
          setDragOver((current) => (current === node.id ? null : current))
        }}
        onDrop={(event) =>
          handleDrop(node.id === UNGROUPED_KEY ? null : node.id, event)
        }
        className={cn(
          'rounded-lg px-1 pb-1 transition-colors',
          isDropTarget && 'bg-app-surface-3',
        )}
      >
        <div
          className={cn(
            'flex items-center gap-1 rounded-md px-1 py-1.5 transition-colors',
            isSelected && 'bg-app-surface-3',
          )}
        >
          {node.children.length > 0 ? (
            <button
              type="button"
              aria-expanded={!isCollapsed}
              aria-label={node.name}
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
            onClick={() => setSelectedGroupId(node.id)}
            className="min-w-0 flex-1 truncate rounded px-1 text-left text-[12px] font-medium text-ink transition-colors hover:text-ink"
            title={node.name}
          >
            {node.name}
            {total === 0 && (
              <span className="ml-1.5 text-[10px] font-normal text-ink-faint">
                {t('group.emptyHint')}
              </span>
            )}
          </button>
          <span className="num text-[10.5px] text-ink-faint">{total}</span>
          {node.id !== UNGROUPED_KEY && (
            <button
              type="button"
              aria-label={t('group.menu', { name: node.name })}
              title={t('group.menu', { name: node.name })}
              onClick={(event) => {
                const rect = event.currentTarget.getBoundingClientRect()
                openGroupMenu(node.id, rect.left - 96, rect.bottom + 4)
              }}
              className="ml-auto rounded p-0.5 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
            >
              <MoreHorizontal className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        {!isCollapsed && node.children.length > 0 && (
          <div className="flex flex-col gap-0.5">{node.children.map(renderNode)}</div>
        )}
      </div>
    )
  }

  // 一条都没有才引导去解析；搜索没命中只是过滤结果为空，仍留在页内并给出还原入口
  if (jobs.length === 0) {
    if (allJobs.length > 0) {
      return (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="flex flex-none items-center justify-end gap-2">
            <LibrarySearch
              value={query}
              onChange={setQuery}
              placeholder={t('search.placeholderMedia')}
            />
          </div>
          <section className="panel flex flex-1 flex-col items-center justify-center gap-1.5 px-6 py-16 text-center">
            <p className="text-[12.5px] font-medium text-ink">
              {t('search.empty')}
            </p>
            <p className="text-[11.5px] leading-5 text-ink-muted">
              {t('search.emptyHint')}
            </p>
            <button
              type="button"
              onClick={() => {
                setQuery('')
              }}
              className="mt-1 text-[11.5px] font-medium text-ink-muted underline underline-offset-2 hover:text-ink"
            >
              {t('search.clear')}
            </button>
          </section>
        </div>
      )
    }
    return (
      <section className="panel">
        <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
          <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
            <FileVideo className="h-4 w-4" />
          </span>
          <p className="mt-2.5 text-[12.5px] font-medium text-ink">{t('library.empty')}</p>
          <p className="mt-1 text-[11.5px] text-ink-muted">{t('library.emptyHint')}</p>
          <Button variant="outline" size="sm" className="mt-3" onClick={onGoParse}>
            {t('library.goParse')}
          </Button>
        </div>
      </section>
    )
  }

  const menuJob =
    menu?.kind === 'job' ? jobs.find((job) => job.id === menu.jobId) ?? null : null
  const menuNode =
    menu?.kind === 'group' ? tree.nodes.get(menu.groupId) ?? null : null
  const deleteNode = deleteTarget ? tree.nodes.get(deleteTarget.id) ?? null : null
  const deleteGroupCount = deleteTarget
    ? jobs.filter((job) => job.group_id === deleteTarget.id).length
    : 0
  const deleteSubCount = deleteNode ? countSubGroups(deleteNode) : 0
  // 删掉分组后，组里的文件和下级分组都往这儿走
  const deleteTargetLabel =
    (deleteNode?.parent_id ? tree.labelByNode.get(deleteNode.parent_id) : undefined) ??
    t('group.ungrouped')

  // 批量「移动分组」：选中项整批挪进某个分组，或整批移出分组。
  // 列表视图和分组视图各有一条批量工具条，两边共用这一个控件。
  const renderBatchMove = () => {
    if (!selectMode || pickedJobs.length === 0) return null
    return (
      <select
        aria-label={t('batch.moveBatchLabel')}
        data-batch-move=""
        defaultValue=""
        disabled={batchAssignMutation.isPending}
        onChange={(event) => {
          const value = event.currentTarget.value
          // 受控没意义：选完立刻复位，同一个目标才能连续点第二次
          event.currentTarget.value = ''
          if (!value) return
          batchAssignMutation.mutate({
            targets: pickedJobs,
            groupId: value === BATCH_MOVE_NONE ? null : value,
          })
        }}
        className="h-7 rounded-md border border-line bg-app-surface px-1.5 text-[11.5px] text-ink"
      >
        <option value="">{t('batch.moveBatch')}</option>
        {flatGroups.map((node) => (
          <option key={node.id} value={node.id}>
            {`${'　 '.repeat(Math.max(0, node.level - 1))}${node.name}`}
          </option>
        ))}
        <option value={BATCH_MOVE_NONE}>{t('batch.moveNone')}</option>
      </select>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex flex-none flex-wrap items-center justify-between gap-2">
        <div
          className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5"
          role="tablist"
          aria-label={t('group.viewLabel')}
        >
          {(['list', 'group'] as const).map((value) => {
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
                {t(value === 'group' ? 'group.viewLabel' : 'group.listLabel')}
              </button>
            )
          })}
        </div>
        <div className="flex flex-none items-center gap-2">
          {query.trim() && (
            <span className="num text-[11px] text-ink-faint">
              {t('search.resultCount', { count: jobs.length })}
            </span>
          )}
          <LibrarySearch
            value={query}
            onChange={setQuery}
            placeholder={t('search.placeholderMedia')}
          />
          {view === 'group' && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
              onClick={() => openCreateDialog()}
            >
              <Plus />
              {t('group.create')}
            </Button>
          )}
          {view === 'list' &&
            (!selectMode ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2.5 text-[11.5px]"
                disabled={visibleJobs.length === 0}
                onClick={() => setSelectMode(true)}
              >
                <CheckSquare className="h-3.5 w-3.5" />
                批量选择
              </Button>
            ) : (
              <>
                <span className="num text-[11.5px] font-medium text-ink">
                  {t('batch.picked', { count: pickedJobs.length })}
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 px-2.5 text-[11.5px]"
                  disabled={visibleJobs.length === 0}
                  onClick={toggleSelectAllVisible}
                >
                  {allVisiblePicked ? '取消全选' : t('batch.selectAll')}
                </Button>
                {renderBatchMove()}
                {pickedJobs.length > 0 && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 text-[11.5px]"
                    disabled={hideMutation.isPending}
                    onClick={() =>
                      hideMutation.mutate({
                        targets: pickedJobs,
                        hidden: !pickedJobs.every((job) => hiddenJobIds.has(job.id)),
                      })
                    }
                  >
                    {pickedJobs.every((job) => hiddenJobIds.has(job.id))
                      ? t('batch.unhideBatch')
                      : t('batch.hideBatch')}
                  </Button>
                )}
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  className="h-7 gap-1 px-2.5 text-[11.5px]"
                  disabled={pickedJobs.length === 0 || batchDeleteMutation.isPending}
                  onClick={() => setBatchDeleteTargets(pickedJobs)}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  {t('batch.deleteBatch')}
                  {pickedJobs.length > 0 ? ` (${pickedJobs.length})` : ''}
                </Button>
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
      </div>

      <div className="grid min-h-0 flex-1 items-start gap-3.5 overflow-y-auto lg:grid-cols-[280px_minmax(0,1fr)] lg:items-stretch lg:overflow-hidden">
        <aside
          className="panel overflow-hidden p-1.5 lg:min-h-0 lg:overflow-y-auto"
          aria-label={t('library.files')}
        >
          {view === 'group' ? (
            <div className="flex flex-col gap-0.5">
              {[tree.ungrouped, ...tree.roots].map(renderNode)}
            </div>
          ) : (
            <div className="flex flex-col gap-0.5">{jobs.map(renderRow)}</div>
          )}
        </aside>

        {view === 'group' ? (
          (() => {
            const gridGroupId = activeNode ? activeNode.id : UNGROUPED_KEY
            const gridLabel =
              activeNode == null
                ? ''
                : activeNode.id === UNGROUPED_KEY
                  ? t('group.ungrouped')
                  : tree.labelByNode.get(activeNode.id) ?? activeNode.name
            return (
              <section
                className="panel overflow-hidden lg:flex lg:min-h-0 lg:flex-col"
                onDragOver={(event) => {
                  event.preventDefault()
                  event.dataTransfer.dropEffect = 'move'
                  setDragOver(gridGroupId)
                }}
                onDragLeave={(event) => {
                  if (event.currentTarget.contains(event.relatedTarget as Node | null)) {
                    return
                  }
                  setDragOver((current) => (current === gridGroupId ? null : current))
                }}
                onDrop={(event) =>
                  handleDrop(gridGroupId === UNGROUPED_KEY ? null : gridGroupId, event)
                }
              >
                <div
                  className={cn(
                    'flex flex-none flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5 transition-colors',
                    dragOver === gridGroupId && 'bg-app-surface-2',
                  )}
                >
                  <div className="flex min-w-0 items-baseline gap-2">
                    <h2 className="min-w-0 truncate text-[13px] font-semibold tracking-tight text-ink">
                      {gridLabel}
                    </h2>
                    <span className="num flex-none text-[11px] text-ink-faint">
                      {gridJobs.length}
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
                        disabled={gridJobs.length === 0}
                        onClick={() => setSelectMode(true)}
                      >
                        <CheckSquare className="h-3.5 w-3.5" />
                        批量选择
                      </Button>
                    ) : (
                      <>
                        <span className="num mr-1 text-[12px] font-medium text-ink">
                          {t('batch.picked', { count: pickedJobs.length })}
                        </span>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          className="h-7 px-2.5 text-[11.5px]"
                          disabled={gridJobs.length === 0}
                          onClick={toggleSelectAllVisible}
                        >
                          {allVisiblePicked ? '取消全选' : t('batch.selectAll')}
                        </Button>
                        {renderBatchMove()}
                        {pickedJobs.length > 0 && (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-7 text-[11.5px]"
                            disabled={hideMutation.isPending}
                            onClick={() =>
                              hideMutation.mutate({
                                targets: pickedJobs,
                                hidden: !pickedJobs.every((job) => hiddenJobIds.has(job.id)),
                              })
                            }
                          >
                            {pickedJobs.every((job) => hiddenJobIds.has(job.id))
                              ? t('batch.unhideBatch')
                              : t('batch.hideBatch')}
                          </Button>
                        )}
                        <Button
                          type="button"
                          variant="destructive"
                          size="sm"
                          className="h-7 gap-1 px-2.5 text-[11.5px]"
                          disabled={pickedJobs.length === 0 || batchDeleteMutation.isPending}
                          onClick={() => setBatchDeleteTargets(pickedJobs)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          {t('batch.deleteBatch')}
                          {pickedJobs.length > 0 ? ` (${pickedJobs.length})` : ''}
                        </Button>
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
                {gridJobs.length === 0 ? (
                  <div className="flex flex-col items-center justify-center gap-2.5 px-6 py-16 text-center">
                    <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                      <FileVideo className="h-4 w-4" />
                    </span>
                    <p className="text-[12.5px] font-medium text-ink">
                      {t('group.gridEmpty')}
                    </p>
                    <p className="text-[11.5px] text-ink-muted">{t('group.emptyHint')}</p>
                  </div>
                ) : (
                  <div
                    className={cn(
                      'grid grid-cols-[repeat(auto-fill,minmax(176px,1fr))] gap-2.5 p-3 transition-colors',
                      // 定高容器里 auto 行会被摊薄成容器高度，卡片会被压扁；内部滚动要按内容排行
                      'lg:auto-rows-min lg:min-h-0 lg:flex-1 lg:overflow-y-auto',
                      dragOver === gridGroupId && 'bg-app-surface-2',
                    )}
                  >
                    {gridJobs.map((job) => (
                      <JobCard
                        key={job.id}
                        job={job}
                        locale={locale}
                        active={false}
                        selectMode={selectMode}
                        dragging={draggingId === job.id}
                        hidden={hiddenJobIds.has(job.id)}
                        picked={picked.has(job.id)}
                        favorited={favoriteNoteIds.has(job.id)}
                        onTogglePick={() => togglePick(job.id)}
                        onToggleFavorite={() => void toggleFavorite(job)}
                        onSelect={(item) => {
                          if (selectMode) {
                            togglePick(item.id)
                            return
                          }
                          setSelectedId(item.id)
                          setPlayerOpen(true)
                        }}
                        onContextMenu={openJobMenu}
                        onDragStart={handleDragStart}
                        onDragEnd={handleDragEnd}
                      />
                    ))}
                  </div>
                )}
              </section>
            )
          })()
        ) : (
          selected && (
            <div className="lg:min-h-0 lg:overflow-y-auto">
              <JobPlayer
                key={selected.id}
                job={selected}
                locale={locale}
                busy={busyId === selected.id}
                favorited={favoriteNoteIds.has(selected.id)}
                groupLabel={
                  selected.group_id ? groupNameById.get(selected.group_id) : undefined
                }
                onToggleFavorite={() => void toggleFavorite(selected)}
                onReveal={onReveal}
                onDelete={onDelete}
                onReparse={onReparse}
                onOpenMenu={(x, y) => openJobMenu(selected, x, y)}
                onWatermark={openWatermark}
                onPublish={
                  onGoPublish && selected.path
                    ? () => {
                        setPlayerOpen(false)
                        handoffToPublish(
                          {
                            workPath: publishWorkPath(selected.path),
                            title: selected.filename,
                            includePublished: true,
                          },
                          onGoPublish,
                        )
                      }
                    : undefined
                }
              />
            </div>
          )
        )}
      </div>

      <Dialog open={view === 'group' && playerOpen} onOpenChange={setPlayerOpen}>
        <DialogContent className="max-w-3xl overflow-hidden p-0" style={playerDrag.style}>
          {selected && (
            <JobPlayer
              key={selected.id}
              job={selected}
              locale={locale}
              busy={busyId === selected.id}
              favorited={favoriteNoteIds.has(selected.id)}
              groupLabel={
                selected.group_id ? groupNameById.get(selected.group_id) : undefined
              }
              onToggleFavorite={() => void toggleFavorite(selected)}
              onReveal={onReveal}
              onDelete={onDelete}
              onReparse={onReparse}
              onOpenMenu={(x, y) => openJobMenu(selected, x, y)}
              onWatermark={openWatermark}
              onPublish={
                onGoPublish && selected.path
                  ? () => {
                      setPlayerOpen(false)
                      handoffToPublish(
                        {
                          workPath: publishWorkPath(selected.path),
                          title: selected.filename,
                          includePublished: true,
                        },
                        onGoPublish,
                      )
                    }
                  : undefined
              }
              dragHandleProps={playerDrag.handleProps}
              dragging={playerDrag.dragging}
            />
          )}
        </DialogContent>
      </Dialog>

      {menu && menuJob && (
        <ContextMenu x={menu.x} y={menu.y} onClose={() => setMenu(null)}>
          <p className="px-2.5 pb-1 pt-1.5 text-[10.5px] text-ink-faint">
            {t('group.moveTo')}
          </p>
          <MenuItem
            active={!menuJob.group_id}
            onClick={() => assign(menuJob.id, null)}
          >
            {t('group.ungrouped')}
          </MenuItem>
          {flatGroups.map((node) => (
            <MenuItem
              key={node.id}
              active={menuJob.group_id === node.id}
              onClick={() => assign(menuJob.id, node.id)}
            >
              <span style={{ paddingLeft: (node.level - 1) * 10 }}>{node.name}</span>
            </MenuItem>
          ))}
          <MenuDivider />
          <MenuItem
            icon={FolderOpen}
            onClick={() => {
              setMenu(null)
              onReveal(menuJob)
            }}
          >
            {t('group.openFolder')}
          </MenuItem>
          <MenuItem
            icon={Trash2}
            danger
            onClick={() => {
              setMenu(null)
              onDelete(menuJob)
            }}
          >
            {t('group.removeFile')}
          </MenuItem>
        </ContextMenu>
      )}

      {watermarkTarget && (
        <WatermarkDrawer
          target={watermarkTarget}
          open={watermarkOpen}
          onOpenChange={setWatermarkOpen}
          onFinished={() => void refresh()}
        />
      )}

      {menu && menuNode && (
        <ContextMenu x={menu.x} y={menu.y} onClose={() => setMenu(null)}>
          <MenuItem
            icon={Plus}
            disabled={menuNode.level >= MAX_GROUP_LEVEL}
            hint={t('group.subLimit')}
            onClick={() => {
              setMenu(null)
              openCreateDialog(menuNode)
            }}
          >
            {t('group.createSub')}
          </MenuItem>
          <MenuItem
            icon={FolderInput}
            onClick={() => {
              setMenu(null)
              setMoveError(null)
              setMoveParentId(menuNode.parent_id ?? '')
              setMoveTarget(menuNode)
            }}
          >
            {t('group.move')}
          </MenuItem>
          <MenuItem
            icon={Pencil}
            onClick={() => openRenameDialog(menuNode)}
          >
            {t('group.rename')}
          </MenuItem>
          <MenuItem
            icon={Trash2}
            danger
            onClick={() => {
              setMenu(null)
              setDeleteTarget(menuNode)
            }}
          >
            {t('group.delete')}
          </MenuItem>
        </ContextMenu>
      )}

      <Dialog
        open={nameDialog !== null}
        onOpenChange={(open) => {
          if (!open && !createMutation.isPending && !renameMutation.isPending) {
            setNameDialog(null)
            setNameError(null)
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>
              {nameDialog?.mode === 'rename'
                ? t('group.nameTitleRename')
                : nameDialog?.parentName
                  ? t('group.nameTitleSub', { name: nameDialog.parentName })
                  : t('group.nameTitle')}
            </DialogTitle>
            <DialogDescription>{t('group.nameDescription')}</DialogDescription>
          </DialogHeader>
          <form
            onSubmit={(event) => {
              event.preventDefault()
              submitNameDialog()
            }}
          >
            <label
              htmlFor="group-name-input"
              className="mb-1.5 block text-[12px] text-ink-secondary"
            >
              {t('group.nameLabel')}
            </label>
            <Input
              id="group-name-input"
              autoFocus
              value={nameDialog?.name ?? ''}
              maxLength={30}
              placeholder={t('group.namePlaceholder')}
              onChange={(event) => {
                setNameError(null)
                setNameDialog((current) =>
                  current ? { ...current, name: event.target.value } : current,
                )
              }}
            />
            {nameError && (
              <p className="mt-2 text-[12px] leading-[1.6] text-bad">{nameError}</p>
            )}
          </form>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={createMutation.isPending || renameMutation.isPending}
              onClick={() => {
                setNameDialog(null)
                setNameError(null)
              }}
            >
              {t('group.cancel')}
            </Button>
            <Button
              type="button"
              disabled={createMutation.isPending || renameMutation.isPending}
              onClick={() => submitNameDialog()}
            >
              {createMutation.isPending || renameMutation.isPending
                ? t('group.saving')
                : t('group.confirm')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={moveTarget !== null}
        onOpenChange={(open) => {
          if (!open && !moveMutation.isPending) {
            setMoveTarget(null)
            setMoveError(null)
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('group.moveTitle')}</DialogTitle>
            <DialogDescription>
              {t('group.moveDescription', { name: moveTarget?.name ?? '' })}
            </DialogDescription>
          </DialogHeader>
          <div className="max-h-64 overflow-y-auto rounded-lg border border-line">
            {moveOptions.map((option) => (
              <button
                key={option.id || 'root'}
                type="button"
                disabled={option.tooDeep}
                onClick={() => {
                  setMoveError(null)
                  setMoveParentId(option.id)
                }}
                style={{ paddingLeft: 12 + option.level * 14 }}
                className={cn(
                  'flex w-full items-center gap-2 py-2 pr-3 text-left text-[12.5px] transition-colors',
                  option.tooDeep
                    ? 'cursor-not-allowed text-ink-faint'
                    : 'text-ink hover:bg-app-surface-2',
                  moveParentId === option.id && !option.tooDeep && 'bg-app-surface-2 font-medium',
                )}
              >
                <span className="truncate">{option.name}</span>
                {option.tooDeep ? (
                  <span className="ml-auto flex-none text-[10.5px] text-ink-faint">
                    {t('group.subLimit')}
                  </span>
                ) : (
                  option.id === '' && (
                    <span className="ml-auto flex-none text-[10.5px] text-ink-faint">
                      {t('group.moveToRootHint')}
                    </span>
                  )
                )}
              </button>
            ))}
          </div>
          {moveError && (
            <p className="mt-2 text-[12px] leading-[1.6] text-bad">{moveError}</p>
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={moveMutation.isPending}
              onClick={() => {
                setMoveTarget(null)
                setMoveError(null)
              }}
            >
              {t('group.cancel')}
            </Button>
            <Button
              type="button"
              disabled={
                moveMutation.isPending ||
                moveParentId === (moveTarget?.parent_id ?? '') ||
                moveOptions.find((option) => option.id === moveParentId)?.tooDeep === true
              }
              onClick={() => {
                if (!moveTarget) return
                moveMutation.mutate({
                  groupId: moveTarget.id,
                  parentId: moveParentId || null,
                })
              }}
            >
              {moveMutation.isPending ? t('group.moving') : t('group.confirm')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !deleteMutation.isPending) {
            setDeleteTarget(null)
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('group.deleteTitle')}</DialogTitle>
            <DialogDescription>
              {t('group.deleteDescription', { name: deleteTarget?.name ?? '' })}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5 rounded-lg border border-line bg-app-surface-2 px-3.5 py-3 text-[12px] leading-[1.6] text-ink-secondary">
            {deleteGroupCount > 0 && (
              <p>
                {t('group.deleteNote', {
                  count: deleteGroupCount,
                  target: deleteTargetLabel,
                })}
              </p>
            )}
            {deleteSubCount > 0 && (
              <p>
                {t('group.deleteNoteChildren', {
                  children: deleteSubCount,
                  target: deleteTargetLabel,
                })}
              </p>
            )}
            {deleteGroupCount === 0 && deleteSubCount === 0 && (
              <p>{t('group.deleteNoteEmpty')}</p>
            )}
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={deleteMutation.isPending}
              onClick={() => setDeleteTarget(null)}
            >
              {t('group.cancel')}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={deleteMutation.isPending}
              onClick={() => {
                if (deleteTarget) {
                  deleteMutation.mutate({
                    groupId: deleteTarget.id,
                    target: deleteTargetLabel,
                  })
                }
              }}
            >
              {deleteMutation.isPending ? t('group.deleting') : t('group.confirmDelete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={batchDeleteTargets !== null}
        onOpenChange={(open) => {
          if (!open && !batchDeleteMutation.isPending) setBatchDeleteTargets(null)
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>
              {t('batch.deleteTitleBatch', { count: batchDeleteTargets?.length ?? 0 })}
            </DialogTitle>
            <DialogDescription>
              {t('batch.deleteDescriptionBatch', {
                count: batchDeleteTargets?.length ?? 0,
              })}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5 rounded-lg border border-line bg-app-surface-2 px-3.5 py-3 text-[12px] leading-[1.6] text-ink-secondary">
            <p>{t('batch.deleteNoteBatch')}</p>
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={batchDeleteMutation.isPending}
              onClick={() => setBatchDeleteTargets(null)}
            >
              {t('group.cancel')}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={batchDeleteMutation.isPending}
              onClick={() => {
                if (batchDeleteTargets && batchDeleteTargets.length > 0) {
                  batchDeleteMutation.mutate(batchDeleteTargets)
                }
              }}
            >
              {batchDeleteMutation.isPending ? t('group.deleting') : t('group.confirmDelete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function JobRow({
  job,
  locale,
  active,
  selectMode = false,
  dragging,
  hidden,
  picked,
  favorited = false,
  groupLabel,
  onTogglePick,
  onToggleFavorite,
  onSelect,
  onContextMenu,
  onDragStart,
  onDragEnd,
}: {
  job: LinkDownloadJob
  locale: string
  active: boolean
  selectMode?: boolean
  dragging: boolean
  hidden: boolean
  picked: boolean
  favorited?: boolean
  groupLabel?: string
  onTogglePick: () => void
  onToggleFavorite?: () => void
  onSelect: (job: LinkDownloadJob) => void
  onContextMenu: (job: LinkDownloadJob, x: number, y: number) => void
  onDragStart: (job: LinkDownloadJob, event: DragEvent<HTMLElement>) => void
  onDragEnd: () => void
}) {
  const { t } = useTranslation('download')
  return (
    <div
      role="button"
      tabIndex={0}
      draggable
      data-job-id={job.id}
      aria-current={active ? 'true' : undefined}
      onClick={() => onSelect(job)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onSelect(job)
        }
      }}
      onContextMenu={(event) => {
        event.preventDefault()
        onContextMenu(job, event.clientX, event.clientY)
      }}
      onDragStart={(event) => onDragStart(job, event)}
      onDragEnd={onDragEnd}
      className={cn(
        'relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg p-2 text-left transition-colors',
        selectMode && 'pl-6',
        dragging && 'opacity-50',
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
          <Checkbox checked={picked} onCheckedChange={onTogglePick} aria-label={t('batch.pickOne')} />
        </span>
      )}
      <span className="flex h-9 w-16 flex-none items-center justify-center overflow-hidden rounded-[5px] bg-app-surface-3 text-ink-muted">
        <JobCover key={`${job.id}:${job.status}:${job.filename}`} job={job} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[12px] font-medium text-ink">
          {job.filename}
        </span>
        <span className="num mt-0.5 block truncate text-[10.5px] text-ink-faint">
          {hidden && <span className="mr-1 text-ink-muted">[{t('batch.hiddenTag')}]</span>}
          {[
            siteLabel(job),
            job.quality,
            job.size ? formatBytes(job.size) : '',
            formatWhen(
              job.finished_at || job.created_at,
              locale,
              t('recent.today'),
              t('recent.yesterday'),
            ),
          ]
            .filter(Boolean)
            .join(' · ')}
        </span>
      </span>
      {groupLabel && (
        <span className="max-w-[92px] flex-none truncate rounded border border-line bg-app-surface-2 px-1.5 py-0.5 text-[10px] text-ink-muted">
          {groupLabel}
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

function JobCard({
  job,
  locale,
  active,
  selectMode = false,
  dragging,
  hidden,
  picked,
  favorited = false,
  onTogglePick,
  onToggleFavorite,
  onSelect,
  onContextMenu,
  onDragStart,
  onDragEnd,
}: {
  job: LinkDownloadJob
  locale: string
  active: boolean
  selectMode?: boolean
  dragging: boolean
  hidden: boolean
  picked: boolean
  favorited?: boolean
  onTogglePick: () => void
  onToggleFavorite?: () => void
  onSelect: (job: LinkDownloadJob) => void
  onContextMenu: (job: LinkDownloadJob, x: number, y: number) => void
  onDragStart: (job: LinkDownloadJob, event: DragEvent<HTMLElement>) => void
  onDragEnd: () => void
}) {
  const { t } = useTranslation('download')
  return (
    <div
      role="button"
      tabIndex={0}
      draggable
      data-job-id={job.id}
      data-job-card={job.id}
      aria-current={active ? 'true' : undefined}
      onClick={() => onSelect(job)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onSelect(job)
        }
      }}
      onContextMenu={(event) => {
        event.preventDefault()
        onContextMenu(job, event.clientX, event.clientY)
      }}
      onDragStart={(event) => onDragStart(job, event)}
      onDragEnd={onDragEnd}
      className={cn(
        'relative flex cursor-pointer flex-col overflow-hidden rounded-lg border text-left transition-colors',
        dragging && 'opacity-50',
        selectMode && picked
          ? 'border-info bg-info-soft/20 shadow-[0_0_0_2px_rgb(var(--app-info)/0.2)]'
          : active
            ? 'border-ink bg-app-surface-2'
            : 'border-line hover:border-line-strong hover:bg-app-surface-2',
      )}
    >
      <span className="relative flex aspect-video w-full items-center justify-center overflow-hidden bg-app-surface-3 text-ink-muted">
        <JobCover key={`${job.id}:${job.status}:${job.filename}`} job={job} />
        {selectMode && (
          <span
            className="absolute left-1.5 top-1.5 z-10"
            onClick={(event) => event.stopPropagation()}
          >
            <Checkbox checked={picked} onCheckedChange={onTogglePick} aria-label={t('batch.pickOne')} />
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
        {hidden && (
          <span className="absolute right-1.5 top-1.5 rounded-md bg-black/70 px-1.5 py-0.5 text-[10px] leading-4 text-white">
            {t('batch.hiddenTag')}
          </span>
        )}
      </span>
      <span className="min-w-0 px-2.5 py-2">
        <span className="line-clamp-2 min-h-[2.6em] whitespace-normal break-words text-[12px] font-medium leading-[1.3] text-ink">
          {job.filename}
        </span>
        <span className="num mt-1 block truncate text-[10.5px] text-ink-faint">
          {[
            siteLabel(job),
            job.quality,
            job.size ? formatBytes(job.size) : '',
            formatWhen(
              job.finished_at || job.created_at,
              locale,
              t('recent.today'),
              t('recent.yesterday'),
            ),
          ]
            .filter(Boolean)
            .join(' · ')}
        </span>
      </span>
    </div>
  )
}

function JobPlayer({
  job,
  locale,
  busy,
  favorited = false,
  groupLabel,
  onToggleFavorite,
  onReveal,
  onDelete,
  onReparse,
  onOpenMenu,
  onWatermark,
  onPublish,
  dragHandleProps,
  dragging = false,
}: {
  job: LinkDownloadJob
  locale: string
  busy: boolean
  favorited?: boolean
  groupLabel?: string
  onToggleFavorite?: () => void
  onReveal: (job: LinkDownloadJob) => void
  onDelete: (job: LinkDownloadJob) => void
  onReparse: (job: LinkDownloadJob) => void
  onOpenMenu: (x: number, y: number) => void
  onWatermark?: (job: LinkDownloadJob) => void
  onPublish?: () => void
  /** 只有挂在弹窗里时才传：内联在侧栏时不给抓手，免得白白出现抓取光标 */
  dragHandleProps?: DraggableHandleProps
  dragging?: boolean
}) {
  const { t } = useTranslation('download')
  const [duration, setDuration] = useState<number | null>(null)
  const [broken, setBroken] = useState(false)
  const [fullscreenOpen, setFullscreenOpen] = useState(false)
  const [resumeTime, setResumeTime] = useState(0)
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const tools = useVideoTools({
    videoRef,
    title: job.filename,
    resetKey: job.id,
  })
  const isImage = isImageFile(job.filename)
  const subtitles = useVideoSubtitles(job.path, !isImage && !broken)

  const handleFullscreen = () => {
    const player = videoRef.current
    setResumeTime(player?.currentTime ?? 0)
    player?.pause()
    void toggleVideoFullscreen(player, () => setFullscreenOpen(true))
  }

  return (
    <section className="panel overflow-hidden">
      {broken ? (
        <div className="flex aspect-video w-full flex-col items-center justify-center gap-2.5 bg-black px-6 text-center">
          <p className="text-[12.5px] font-medium text-white/90">{t('library.missing')}</p>
          <Button
            variant="outline"
            size="sm"
            className="border-white/25 bg-white/10 text-white hover:bg-white/15 hover:text-white"
            onClick={() => onReparse(job)}
          >
            <RotateCw className="h-3.5 w-3.5" />
            {t('library.reparse')}
          </Button>
        </div>
      ) : isImage ? (
        <img
          src={mediaUrl(job.id)}
          alt={job.filename}
          className="max-h-[62vh] w-full bg-black object-contain"
          onError={() => setBroken(true)}
        />
      ) : (
        <div className="group relative bg-black">
          <video
            ref={videoRef}
            controls
            controlsList="nofullscreen"
            playsInline
            preload="metadata"
            poster={coverUrl(job.id)}
            src={mediaUrl(job.id)}
            className={
              'aspect-video w-full bg-black object-contain ' +
              (tools.mirrored ? 'scale-x-[-1]' : '')
            }
            onDoubleClick={handleFullscreen}
            onLoadedMetadata={(event) => setDuration(event.currentTarget.duration)}
            onError={() => setBroken(true)}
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
      )}
      {!broken && !isImage && (
        <VideoProgressBar
          videoRef={videoRef}
          srcKey={job.id}
          className="rounded-none border-x-0 border-t border-b border-line"
        />
      )}
      <div
        className={cn(
          'flex flex-wrap items-center justify-between gap-3 px-4 py-3.5',
          dragHandleProps && 'touch-none',
          dragHandleProps && (dragging ? 'cursor-grabbing' : 'cursor-grab'),
        )}
        {...dragHandleProps}
      >
        <div className="min-w-0">
          <h2 className="cursor-text truncate text-[13.5px] font-semibold tracking-tight text-ink">
            {job.filename}
          </h2>
          <p className="num mt-1 cursor-text truncate text-[11px] text-ink-muted">
            {[
              siteLabel(job),
              job.quality,
              job.size ? formatBytes(job.size) : '',
              duration ? formatClock(duration) : '',
              formatWhen(
                job.finished_at || job.created_at,
                locale,
                t('recent.today'),
                t('recent.yesterday'),
              ),
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
        </div>
        <div className="flex flex-none items-center gap-1">
          {groupLabel && (
            <button
              type="button"
              onClick={(event) => {
                const rect = event.currentTarget.getBoundingClientRect()
                onOpenMenu(rect.left, rect.bottom + 4)
              }}
              className="max-w-[132px] truncate rounded border border-line bg-app-surface-2 px-2 py-1 text-[11px] text-ink-muted transition-colors hover:text-ink"
              title={t('group.moveTo')}
            >
              {groupLabel}
            </button>
          )}
          {!isImage && !broken && (
            <MediaOutputsAction
              path={job.path}
              target={{ source_kind: 'download', source_ref: job.id }}
              title={job.filename}
              compact
            />
          )}
          {!isImage && !broken && (
            <TtsAction
              path={job.path}
              target={{ source_kind: 'download', source_ref: job.id }}
              title={job.filename}
              compact
            />
          )}
          {!isImage && !broken && (
            <SummaryAction
              path={job.path}
              title={job.filename}
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
            />
          )}
          {!isImage && !broken && (
            <PopoutPlayerButton
              src={mediaUrl(job.id)}
              title={job.filename}
              poster={coverUrl(job.id)}
              onOpened={() => videoRef.current?.pause()}
              compact
            />
          )}
          {!broken && onWatermark && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
              onClick={() => onWatermark(job)}
            >
              <Eraser />
              <span>{t('watermark.entry')}</span>
            </Button>
          )}
          {onPublish && !isImage && !broken && (
            <Button
              type="button"
              size="sm"
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
              onClick={onPublish}
              disabled={busy}
              title="跳转到发布页并选中这条视频"
            >
              <Send />
              <span>{t('social.publish')}</span>
            </Button>
          )}
          {!isImage && !broken && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
              onClick={handleFullscreen}
            >
              <Maximize2 />
              <span>全屏</span>
            </Button>
          )}
          {onToggleFavorite && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className={cn(
                'h-7 gap-1 px-2 text-[11px] [&_svg]:size-3',
                favorited && 'border-amber-500/50 bg-amber-500/15 text-amber-500 hover:bg-amber-500/25',
              )}
              onClick={onToggleFavorite}
            >
              <Star className={cn(favorited && 'fill-current')} />
              <span>{favorited ? '已收藏' : '收藏'}</span>
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
            onClick={() => onReveal(job)}
            disabled={busy}
          >
            <FolderOpen />
            {t('library.openFolder')}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 w-7 p-0 text-ink-muted hover:bg-bad-soft hover:text-bad"
            aria-label={t('library.remove')}
            title={t('library.remove')}
            onClick={() => onDelete(job)}
            disabled={busy}
          >
            <Trash2 className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {fullscreenOpen && !isImage && (
        <VideoStage
          src={mediaUrl(job.id)}
          poster={coverUrl(job.id)}
          title={job.filename}
          startTime={resumeTime}
          tracks={subtitles.tracks}
          exitLabel="退出全屏 (ESC)"
          badge={
            job.quality ? (
              <span className="rounded bg-sky-500/20 px-2 py-0.5 font-mono text-[11px] font-semibold text-sky-400">
                {job.quality}
              </span>
            ) : null
          }
          onClose={() => setFullscreenOpen(false)}
        />
      )}
    </section>
  )
}
