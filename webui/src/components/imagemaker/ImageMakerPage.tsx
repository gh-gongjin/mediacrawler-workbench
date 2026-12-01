import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, Boxes, Download, ImagePlus, Loader2, RefreshCw } from 'lucide-react'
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
import { imageMakerApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type {
  ImageMakerDownloadState,
  ImageMakerItem,
  ImageMakerLine,
  ImageMakerStatus,
} from '@/types/imageMaker'
import { EditorStage } from './EditorStage'
import { ItemRail } from './ItemRail'
import { LinePanel } from './LinePanel'
import { exportItemPng } from './export'
import { MAX_UPLOAD_BYTES, createLine, normalizeLine, rendersLine } from './utils'

interface Draft {
  id: string
  name: string
  lines: ImageMakerLine[]
}

const ITEMS_KEY = ['imageMaker', 'items'] as const
const STATUS_KEY = ['imageMaker', 'status'] as const

/** 状态还没拉回来时占位，避免 ModelRow 里到处写可选链 */
const idleDownload: ImageMakerDownloadState = {
  status: 'idle',
  error: '',
  file: '',
  file_index: 0,
  file_total: 0,
  done: 0,
  total: 0,
  percent: 0,
  speed_bps: 0,
  eta_seconds: 0,
  resumable: false,
}

/** 改这些字段意味着这一行要重画，未替换的行顺手切成替换 */
const REWRITE_KEYS: (keyof ImageMakerLine)[] = [
  'text',
  'size',
  'color',
  'color2',
  'weight',
  'vertical',
  'font',
  'stroke',
]

function eraseSignature(lines: ImageMakerLine[]): string {
  return lines
    .filter((line) => line.erase && line.box.length > 0)
    .map((line) => line.id)
    .sort()
    .join('|')
}

export function ImageMakerPage() {
  const { t } = useTranslation('imageMaker')
  const queryClient = useQueryClient()
  const fileRef = useRef<HTMLInputElement | null>(null)

  const itemsQuery = useQuery({
    queryKey: ITEMS_KEY,
    queryFn: async () => (await imageMakerApi.items()).data.items,
    staleTime: 10000,
  })
  const statusQuery = useQuery({
    queryKey: STATUS_KEY,
    queryFn: async () => (await imageMakerApi.status()).data,
    staleTime: 10000,
    refetchInterval: (query) => {
      const data = query.state.data as ImageMakerStatus | undefined
      const busy =
        data?.download.status === 'downloading' || data?.inpaint.download.status === 'downloading'
      return busy ? 1500 : 30000
    },
  })

  const items = useMemo(() => itemsQuery.data ?? [], [itemsQuery.data])
  const status = statusQuery.data
  const [selectedId, setSelectedId] = useState('')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [selectedLineId, setSelectedLineId] = useState('')
  const [busyId, setBusyId] = useState('')
  const [progress, setProgress] = useState<{ name: string; index: number; total: number } | null>(
    null,
  )
  const [importing, setImporting] = useState(false)
  const [dialog, setDialog] = useState<'reprepare' | 'delete' | null>(null)
  // 列表和右侧面板都能发起删除，确认时按这个 id 删，不受当前选中项影响
  const [deleteTargetId, setDeleteTargetId] = useState('')
  const [modelsOpen, setModelsOpen] = useState(false)
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'error'>('idle')
  const [erasingId, setErasingId] = useState('')
  const [rotating, setRotating] = useState(false)

  const draftRef = useRef<Draft | null>(null)
  const selectedIdRef = useRef('')
  const saveTimer = useRef<number | undefined>(undefined)
  const saveChain = useRef<Promise<void>>(Promise.resolve())
  const eraseTimer = useRef<number | undefined>(undefined)
  const eraseChain = useRef<Promise<void>>(Promise.resolve())
  // 服务端底图对应的擦除行集合；和当前草稿比，变了才重算
  const erasedRef = useRef<{ id: string; signature: string } | null>(null)

  const item = items.find((row) => row.id === selectedId) ?? null
  const lines = draft && draft.id === selectedId ? draft.lines : item?.lines ?? []

  useEffect(() => {
    selectedIdRef.current = selectedId
  }, [selectedId])

  // 列表首次加载或当前图片被删掉时，自动选一张
  useEffect(() => {
    if (selectedId && items.some((row) => row.id === selectedId)) return
    setSelectedId(items[0]?.id ?? '')
  }, [items, selectedId])

  const persist = (snapshot: Draft) => {
    setSaveState('saving')
    saveChain.current = saveChain.current.then(async () => {
      try {
        const { data } = await imageMakerApi.updateItem(snapshot.id, {
          name: snapshot.name,
          lines: snapshot.lines,
        })
        queryClient.setQueryData<ImageMakerItem[]>(ITEMS_KEY, (current) =>
          (current ?? []).map((row) => (row.id === data.id ? data : row)),
        )
        setSaveState('idle')
      } catch (error) {
        setSaveState('error')
        toast.error(getApiErrorMessage(error))
      }
    })
  }

  const scheduleSave = () => {
    window.clearTimeout(saveTimer.current)
    saveTimer.current = window.setTimeout(() => {
      saveTimer.current = undefined
      const snapshot = draftRef.current
      if (snapshot) persist(snapshot)
    }, 700)
  }

  const flushNow = () => {
    window.clearTimeout(saveTimer.current)
    saveTimer.current = undefined
    const snapshot = draftRef.current
    if (snapshot) persist(snapshot)
  }

  // 切换图片前先把上一张未落盘的改动发出去
  useEffect(() => {
    const next = items.find((row) => row.id === selectedId)
    if (!next) {
      draftRef.current = null
      setDraft(null)
      return
    }
    if (draftRef.current?.id === next.id) return
    flushNow()
    const fresh: Draft = {
      id: next.id,
      name: next.name,
      lines: next.lines.map((line) => ({ ...line })),
    }
    draftRef.current = fresh
    setDraft(fresh)
    setSelectedLineId(next.lines[0]?.id ?? '')
    setSaveState('idle')
    erasedRef.current = { id: next.id, signature: eraseSignature(next.lines) }
  }, [selectedId, items])

  useEffect(
    () => () => {
      window.clearTimeout(saveTimer.current)
      window.clearTimeout(eraseTimer.current)
      const snapshot = draftRef.current
      if (snapshot) {
        void imageMakerApi.updateItem(snapshot.id, {
          name: snapshot.name,
          lines: snapshot.lines,
        })
      }
    },
    [],
  )

  // 擦除行集合变了才重算底图：先落盘文字行，再让服务端从源图重画这块区域
  const eraseSig = useMemo(() => eraseSignature(lines), [lines])

  const runErase = async (itemId: string, signature: string) => {
    setErasingId(itemId)
    try {
      flushNow()
      await saveChain.current
      const { data } = await imageMakerApi.eraseItem(itemId)
      erasedRef.current = { id: itemId, signature }
      queryClient.setQueryData<ImageMakerItem[]>(ITEMS_KEY, (current) =>
        (current ?? []).map((row) => (row.id === data.id ? data : row)),
      )
    } catch (error) {
      toast.error(getApiErrorMessage(error))
      // 擦除失败：把开关退回服务端状态，避免「显示替换了、底图却没擦」
      try {
        const server = (await imageMakerApi.getItem(itemId)).data
        const current = draftRef.current
        if (current?.id === itemId) {
          const reverted = current.lines.map((line) => {
            const row = server.lines.find((item) => item.id === line.id)
            return row ? { ...line, erase: row.erase } : line
          })
          const next = { ...current, lines: reverted }
          draftRef.current = next
          setDraft(next)
          erasedRef.current = { id: itemId, signature: eraseSignature(reverted) }
        }
      } catch {
        /* 回滚也失败就保留当前草稿，错误已经提示过 */
      }
    } finally {
      setErasingId('')
    }
  }

  useEffect(() => {
    const current = draftRef.current
    if (!current || current.id !== selectedId || !item?.prepared) return
    const previous = erasedRef.current
    if (previous?.id === current.id && previous.signature === eraseSig) return
    window.clearTimeout(eraseTimer.current)
    eraseTimer.current = window.setTimeout(() => {
      eraseTimer.current = undefined
      const snapshot = draftRef.current
      if (!snapshot || snapshot.id !== selectedId) return
      const signature = eraseSignature(snapshot.lines)
      eraseChain.current = eraseChain.current.then(() => runErase(selectedId, signature))
    }, 600)
    return () => window.clearTimeout(eraseTimer.current)
  }, [eraseSig, selectedId, item?.prepared])

  const patchDraft = (next: Draft) => {
    draftRef.current = next
    setDraft(next)
    scheduleSave()
  }

  const patchLine = (lineId: string, patch: Partial<ImageMakerLine>) => {
    const current = draftRef.current
    if (!current) return
    patchDraft({
      ...current,
      lines: current.lines.map((line) => {
        if (line.id !== lineId) return line
        const next: ImageMakerLine = { ...line, ...patch }
        // 改字/改样式说明这一行要重画：有原文字框的行自动切成「替换」
        if (
          patch.erase === undefined &&
          !line.erase &&
          line.box.length > 0 &&
          REWRITE_KEYS.some((key) => key in patch)
        ) {
          if (!status?.inpaint.ready) {
            toast.warning(t('eraseNeedModel'))
            return line
          }
          next.erase = true
        }
        if (patch.erase) {
          if (!status?.inpaint.ready) {
            toast.warning(t('eraseNeedModel'))
            return line
          }
          if (line.box.length === 0) return line
        }
        return normalizeLine(next)
      }),
    })
  }

  const moveLine = (lineId: string, cx: number, cy: number) => {
    const current = draftRef.current
    if (!current) return
    patchDraft({
      ...current,
      lines: current.lines.map((line) => (line.id === lineId ? { ...line, cx, cy } : line)),
    })
  }

  const rename = (name: string) => {
    const current = draftRef.current
    if (!current) return
    patchDraft({ ...current, name })
  }

  const addLine = () => {
    const current = draftRef.current
    if (!current || !item) return
    const line = createLine(item.width, item.height)
    patchDraft({ ...current, lines: [...current.lines, line] })
    setSelectedLineId(line.id)
  }

  const deleteLine = (lineId: string) => {
    const current = draftRef.current
    if (!current) return
    patchDraft({ ...current, lines: current.lines.filter((line) => line.id !== lineId) })
    if (selectedLineId === lineId) setSelectedLineId('')
  }

  const runPrepare = async (itemId: string, force: boolean) => {
    setBusyId(itemId)
    try {
      const { data } = await imageMakerApi.prepareItem(itemId, force)
      queryClient.setQueryData<ImageMakerItem[]>(ITEMS_KEY, (current) =>
        (current ?? []).map((row) => (row.id === data.id ? data : row)),
      )
      if (selectedIdRef.current === data.id) {
        const fresh: Draft = {
          id: data.id,
          name: data.name,
          lines: data.lines.map((line) => ({ ...line })),
        }
        draftRef.current = fresh
        setDraft(fresh)
        setSelectedLineId(data.lines[0]?.id ?? '')
        setSaveState('idle')
        erasedRef.current = { id: data.id, signature: eraseSignature(fresh.lines) }
      }
      return data
    } finally {
      setBusyId('')
    }
  }

  const importFiles = async (fileList: File[]) => {
    if (importing) return
    const images = fileList.filter((file) => file.type.startsWith('image/'))
    const tooLarge = images.filter((file) => file.size > MAX_UPLOAD_BYTES)
    const accepted = images.filter((file) => file.size <= MAX_UPLOAD_BYTES)
    const skipped = fileList.length - images.length
    if (skipped > 0) toast.warning(t('skippedFiles', { count: skipped }))
    if (tooLarge.length > 0) toast.warning(t('skippedLarge', { count: tooLarge.length }))
    if (accepted.length === 0) return

    setImporting(true)
    let done = 0
    try {
      for (let index = 0; index < accepted.length; index += 1) {
        const file = accepted[index]
        const name =
          file.name.replace(/\.[^.]+$/, '').trim().slice(0, 80) || t('untitled')
        setProgress({ name, index: index + 1, total: accepted.length })
        try {
          const created = (await imageMakerApi.createItem(file, name)).data
          queryClient.setQueryData<ImageMakerItem[]>(ITEMS_KEY, (current) => [
            created,
            ...(current ?? []),
          ])
          setSelectedId(created.id)
          await runPrepare(created.id, false)
          done += 1
        } catch (error) {
          toast.error(`${name}：${getApiErrorMessage(error)}`)
        }
      }
    } finally {
      setProgress(null)
      setImporting(false)
    }
    if (done > 0) toast.success(t('imported', { count: done }))
  }

  const startDownload = async (kind: 'ocr' | 'inpaint') => {
    const state = kind === 'ocr' ? status?.download : status?.inpaint.download
    const bytes =
      kind === 'ocr' ? status?.downloaded_bytes ?? 0 : status?.inpaint.bytes ?? 0
    const resuming = Boolean(state?.resumable) && (bytes > 0 || state?.status === 'failed')
    try {
      if (kind === 'ocr') await imageMakerApi.downloadOcrModels()
      else await imageMakerApi.downloadInpaintModels()
      toast.message(resuming ? t('downloadResumed') : t('downloadStarted'))
      void statusQuery.refetch()
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const exportPng = async () => {
    if (!item || !draft) return
    if (!draft.lines.some((line) => rendersLine(line) && line.text.trim())) {
      toast.error(t('exportNoText'))
      return
    }
    try {
      const size = await exportItemPng(
        imageMakerApi.itemFileUrl(item.id, 'base', item.image_stamp || item.updated_at),
        item.width,
        item.height,
        draft.lines,
        draft.name,
      )
      toast.success(t('exportDone', { w: size.width, h: size.height }))
    } catch {
      toast.error(t('exportFailed'))
    }
  }

  /** 顺时针旋转：先把未落盘的行发出去，再让服务端把图、底图和行坐标一起转 */
  const rotate = async (degrees: 90 | 270) => {
    if (!item || rotating || busyId || erasingId === item.id) return
    window.clearTimeout(saveTimer.current)
    saveTimer.current = undefined
    setRotating(true)
    try {
      await saveChain.current
      const snapshot = draftRef.current
      if (snapshot && snapshot.id === item.id) {
        await imageMakerApi.updateItem(snapshot.id, {
          name: snapshot.name,
          lines: snapshot.lines,
        })
      }
      const { data } = await imageMakerApi.rotateItem(item.id, degrees)
      queryClient.setQueryData<ImageMakerItem[]>(ITEMS_KEY, (current) =>
        (current ?? []).map((row) => (row.id === data.id ? data : row)),
      )
      // 行坐标已经变了，草稿必须按服务端结果重建，不能沿用旧坐标
      const fresh: Draft = {
        id: data.id,
        name: data.name,
        lines: data.lines.map((line) => ({ ...line })),
      }
      draftRef.current = fresh
      setDraft(fresh)
      erasedRef.current = { id: data.id, signature: eraseSignature(data.lines) }
      setSelectedLineId(data.lines[0]?.id ?? '')
      toast.success(t('rotated'))
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setRotating(false)
    }
  }

  const confirmDialog = async () => {
    const action = dialog
    const targetId = deleteTargetId
    setDialog(null)
    setDeleteTargetId('')
    if (action === 'delete') {
      if (!targetId) return
      window.clearTimeout(saveTimer.current)
      saveTimer.current = undefined
      try {
        await imageMakerApi.deleteItem(targetId)
        queryClient.setQueryData<ImageMakerItem[]>(ITEMS_KEY, (current) =>
          (current ?? []).filter((row) => row.id !== targetId),
        )
        if (selectedIdRef.current === targetId) {
          draftRef.current = null
          setDraft(null)
        }
        toast.success(t('deleted'))
      } catch (error) {
        toast.error(getApiErrorMessage(error))
      }
      return
    }
    if (!item) return
    if (action === 'reprepare') {
      window.clearTimeout(saveTimer.current)
      saveTimer.current = undefined
      await saveChain.current
      try {
        await runPrepare(item.id, true)
        toast.success(t('prepareDone'))
      } catch (error) {
        toast.error(getApiErrorMessage(error))
      }
    }
  }

  const downloading =
    status?.download.status === 'downloading' || status?.inpaint.download.status === 'downloading'
  const showModelStrip =
    Boolean(status) &&
    (!status?.ready || !status?.inpaint.ready || downloading)

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex flex-none flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3.5">
        <div className="min-w-0">
          <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('title')}</h1>
          <p className="mt-1 text-[12px] text-ink-muted">{t('subtitle')}</p>
        </div>
        <div className="flex flex-none items-center gap-2">
          {status?.ready && status?.inpaint.ready && (
            <span className="hidden items-center gap-1 text-[11px] text-good lg:inline-flex">
              <span className="h-1.5 w-1.5 rounded-full bg-good" />
              {t('modelsReady')}
            </span>
          )}
          <Button
            variant="outline"
            size="sm"
            className="h-8"
            onClick={() => setModelsOpen(true)}
          >
            <Boxes />
            {t('models')}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="h-8"
            disabled={itemsQuery.isFetching}
            onClick={() => {
              void itemsQuery.refetch()
              void statusQuery.refetch()
            }}
          >
            <RefreshCw className={itemsQuery.isFetching ? 'animate-spin' : undefined} />
            {t('refresh')}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="h-8"
            disabled={!item}
            onClick={() => void exportPng()}
          >
            <Download />
            {t('export')}
          </Button>
          <Button size="sm" className="h-8" onClick={() => fileRef.current?.click()}>
            <ImagePlus />
            {t('import')}
          </Button>
        </div>
      </header>

      {showModelStrip && (
        <div className="flex flex-none flex-wrap items-center gap-x-4 gap-y-1.5 border-b border-warn/25 bg-warn-soft px-5 py-1.5 text-[11.5px] text-warn">
          <span className="inline-flex items-center gap-1">
            <AlertTriangle className="h-3.5 w-3.5" />
            {t('modelStrip')}
          </span>
          {!status?.ready && (
            <StripItem
              download={status!.download}
              bytes={status?.downloaded_bytes ?? 0}
              fallback={t('modelsOcrMissing')}
              onDownload={() => void startDownload('ocr')}
            />
          )}
          {!status?.inpaint.ready && (
            <StripItem
              download={status!.inpaint.download}
              bytes={status?.inpaint.bytes ?? 0}
              fallback={t('modelsEraseMissing')}
              onDownload={() => void startDownload('inpaint')}
            />
          )}
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        <ItemRail
          items={items}
          selectedId={selectedId}
          preparingId={busyId}
          loading={itemsQuery.isLoading}
          onSelect={setSelectedId}
          onDelete={(itemId) => {
            setDeleteTargetId(itemId)
            setDialog('delete')
          }}
          onPick={() => fileRef.current?.click()}
        />
        <EditorStage
          item={item}
          lines={lines}
          selectedLineId={selectedLineId}
          busyLabel={
            progress
              ? t('progress', { name: progress.name, index: progress.index, total: progress.total })
              : busyId
                ? t('reprepareBusy')
                : erasingId === item?.id
                  ? t('erasingHint')
                  : ''
          }
          erasing={erasingId === item?.id}
          onSelectLine={setSelectedLineId}
          onMoveLine={moveLine}
          onDeleteLine={deleteLine}
          onPick={() => fileRef.current?.click()}
          onDropFiles={(files) => void importFiles(files)}
          onRotate={(degrees) => void rotate(degrees)}
          rotating={rotating}
        />
        <LinePanel
          item={item}
          name={draft?.id === selectedId ? draft.name : item?.name ?? ''}
          lines={lines}
          selectedLineId={selectedLineId}
          saveState={saveState}
          erasing={erasingId === item?.id}
          onRename={rename}
          onSelectLine={setSelectedLineId}
          onLineChange={patchLine}
          onDeleteLine={deleteLine}
          onAddLine={addLine}
          onReprepare={() => setDialog('reprepare')}
          onDeleteItem={() => {
            setDeleteTargetId(item?.id ?? '')
            setDialog('delete')
          }}
        />
      </div>

      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        multiple
        className="hidden"
        onChange={(event) => {
          const files = Array.from(event.target.files ?? [])
          event.target.value = ''
          void importFiles(files)
        }}
      />

      <Dialog open={modelsOpen} onOpenChange={setModelsOpen}>
        <DialogContent className="max-w-[540px]">
          <DialogHeader>
            <DialogTitle>{t('modelsTitle')}</DialogTitle>
            <DialogDescription>{t('modelsDesc')}</DialogDescription>
          </DialogHeader>
          <div className="space-y-2.5">
            <ModelRow
              title={t('modelsOcr')}
              desc={t('modelsOcrDesc')}
              dir={status?.dir ?? ''}
              ready={Boolean(status?.ready)}
              bytes={status?.downloaded_bytes ?? 0}
              download={status?.download ?? idleDownload}
              labels={{
                ready: t('modelsReadyState'),
                missing: t('modelsMissing'),
                download: t('modelsDownload'),
                resume: t('modelsResume'),
                downloading: (percent: number) => t('downloadingPercent', { percent }),
              }}
              onDownload={() => void startDownload('ocr')}
            />
            <ModelRow
              title={t('modelsInpaint')}
              desc={t('modelsInpaintDesc')}
              dir={status?.inpaint.dir ?? ''}
              ready={Boolean(status?.inpaint.ready)}
              bytes={status?.inpaint.bytes ?? 0}
              download={status?.inpaint.download ?? idleDownload}
              labels={{
                ready: t('modelsReadyState'),
                missing: t('modelsMissing'),
                download: t('modelsDownload'),
                resume: t('modelsResume'),
                downloading: (percent: number) => t('downloadingPercent', { percent }),
              }}
              onDownload={() => void startDownload('inpaint')}
            />
          </div>
          <p className="text-[11px] leading-5 text-ink-faint">{t('modelsNote')}</p>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setModelsOpen(false)}>
              {t('close')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={dialog !== null}
        onOpenChange={(open) => {
          if (open) return
          setDialog(null)
          setDeleteTargetId('')
        }}
      >
        <DialogContent className="max-w-[420px]">
          <DialogHeader>
            <DialogTitle>
              {dialog === 'delete' ? t('deleteTitle') : t('reprepareTitle')}
            </DialogTitle>
            <DialogDescription>
              {dialog === 'delete' ? t('deleteDesc') : t('reprepareDesc')}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setDialog(null)
                setDeleteTargetId('')
              }}
            >
              {t('cancel')}
            </Button>
            <Button
              size="sm"
              variant={dialog === 'delete' ? 'destructive' : 'default'}
              onClick={() => void confirmDialog()}
            >
              {t('confirm')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

interface ModelRowProps {
  title: string
  desc: string
  dir: string
  ready: boolean
  bytes: number
  download: ImageMakerDownloadState
  labels: {
    ready: string
    missing: string
    download: string
    resume: string
    downloading: (percent: number) => string
  }
  onDownload: () => void
}

/** 顶部黄条里的一项：没下时是按钮，下载中显示百分比与细进度条，中断后可续传 */
function StripItem({
  download,
  bytes,
  fallback,
  onDownload,
}: {
  download: ImageMakerDownloadState
  /** 盘上已有的字节数（含 .part），服务重启后靠它显示断点位置 */
  bytes: number
  fallback: string
  onDownload: () => void
}) {
  const { t } = useTranslation('imageMaker')
  const percent = Math.max(0, Math.min(100, download.percent || 0))
  if (download.status === 'downloading') {
    return (
      <span className="inline-flex items-center gap-1.5">
        <Loader2 className="h-3 w-3 animate-spin" />
        <span className="tabular-nums">{t('downloadingPercent', { percent })}</span>
        <span className="h-1.5 w-20 overflow-hidden rounded-full bg-warn/25">
          <span
            className="block h-full rounded-full bg-warn transition-[width] duration-300"
            style={{ width: `${percent}%` }}
          />
        </span>
        <span className="tabular-nums text-warn/80">
          {formatBytes(download.done)}
          {download.total ? ` / ${formatBytes(download.total)}` : ''}
        </span>
        {download.speed_bps > 0 && (
          <span className="tabular-nums text-warn/80">{formatSpeed(download.speed_bps)}</span>
        )}
        {download.eta_seconds > 0 && (
          <span className="tabular-nums text-warn/80">
            {t('downloadEta', { time: formatEta(download.eta_seconds) })}
          </span>
        )}
      </span>
    )
  }
  const partial = download.done > 0 ? download.done : bytes
  const resuming = download.resumable && (partial > 0 || download.status === 'failed')
  return (
    <button
      type="button"
      onClick={onDownload}
      className="underline underline-offset-2 hover:text-ink"
    >
      {resuming ? t('modelsResumeAt', { done: formatBytes(partial) }) : fallback}
    </button>
  )
}

function DownloadBar({ percent }: { percent: number }) {
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-line">
      <div
        className="h-full rounded-full bg-info transition-[width] duration-300"
        style={{ width: `${percent}%` }}
      />
    </div>
  )
}

function formatBytes(value: number): string {
  if (!value || value < 0) return '0 KB'
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(2)} GB`
  if (value >= 1024 ** 2) return `${(value / 1024 ** 2).toFixed(1)} MB`
  return `${Math.max(1, Math.round(value / 1024))} KB`
}

function formatSpeed(value: number): string {
  return `${formatBytes(value)}/s`
}

function formatEta(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  const minutes = Math.floor(total / 60)
  const rest = total % 60
  return minutes > 0 ? `${minutes} 分 ${rest} 秒` : `${rest} 秒`
}

function ModelRow({ title, desc, dir, ready, bytes, download, labels, onDownload }: ModelRowProps) {
  const { t } = useTranslation('imageMaker')
  const downloading = download.status === 'downloading'
  const resumable = !ready && !downloading && Boolean(download.resumable || bytes > 0)
  const percent = Math.max(0, Math.min(100, download.percent || 0))
  const failed = !ready && !downloading && download.status === 'failed'
  return (
    <div className="rounded-lg border border-line bg-app-surface px-3 py-2.5">
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <span className="text-[12.5px] font-medium text-ink">{title}</span>
            <span className="text-[10.5px] text-ink-faint">{desc}</span>
          </div>
          <div className="mt-0.5 truncate font-mono text-[10.5px] text-ink-faint" title={dir}>
            {dir}
          </div>
        </div>
        <span
          className={cn(
            'inline-flex h-5 flex-none items-center rounded-full border px-2 text-[10.5px]',
            ready
              ? 'border-good/30 bg-good-soft text-good'
              : downloading
                ? 'border-info/30 bg-info-soft text-info'
                : 'border-warn/30 bg-warn-soft text-warn',
          )}
        >
          {ready
            ? labels.ready
            : downloading
              ? labels.downloading(percent)
              : labels.missing}
        </span>
        <Button
          size="sm"
          variant="outline"
          className="h-7 flex-none px-2.5 text-[11.5px]"
          disabled={ready || downloading}
          onClick={onDownload}
        >
          {downloading && <Loader2 className="h-3 w-3 animate-spin" />}
          {downloading ? `${percent}%` : resumable ? labels.resume : labels.download}
        </Button>
      </div>
      {downloading && (
        <div className="mt-2 space-y-1">
          <DownloadBar percent={percent} />
          <div className="flex flex-wrap items-center gap-x-2 text-[10.5px] text-ink-faint">
            <span className="tabular-nums">
              {formatBytes(download.done)} / {download.total ? formatBytes(download.total) : '…'}
            </span>
            {download.speed_bps > 0 && (
              <span className="tabular-nums">{formatSpeed(download.speed_bps)}</span>
            )}
            {download.eta_seconds > 0 && (
              <span className="tabular-nums">
                {t('downloadEta', { time: formatEta(download.eta_seconds) })}
              </span>
            )}
            {download.file_total > 1 && (
              <span className="tabular-nums">
                {t('downloadFileIndex', {
                  index: download.file_index,
                  total: download.file_total,
                })}
              </span>
            )}
          </div>
        </div>
      )}
      {!downloading && failed && download.error && (
        <p className="mt-1.5 text-[10.5px] text-bad">{download.error}</p>
      )}
      {!downloading && resumable && bytes > 0 && (
        <p className="mt-1.5 text-[10.5px] text-warn">
          {t('downloadPartialHint', { done: formatBytes(bytes) })}
        </p>
      )}
    </div>
  )
}

