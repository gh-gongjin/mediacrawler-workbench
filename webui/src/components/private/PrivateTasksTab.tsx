import { useMemo, useState } from 'react'
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  Clock,
  FolderOpen,
  Loader2,
  RotateCcw,
  Trash2,
  XCircle,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import type { OfflineDownloadTask } from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'

type TaskFilter = 'all' | 'active' | 'completed' | 'failed'

const KIND_LABELS: Record<OfflineDownloadTask['kind'], string> = {
  gallery: '漫画 / 图集',
  novel: '小说',
  video: '视频',
  audio: '音声',
}

interface PrivateTasksTabProps {
  tasks: OfflineDownloadTask[]
  runningCount: number
  queuedCount: number
  completedCount: number
  failedCount: number
  onRetryTask: (taskId: string) => void | Promise<void>
  onCancelTask: (taskId: string) => void
  onDeleteTask: (taskId: string) => void
  onClearFinished: () => void
  onGoToOfflineLibrary: () => void
}

export function PrivateTasksTab({
  tasks,
  runningCount,
  queuedCount,
  completedCount,
  failedCount,
  onRetryTask,
  onCancelTask,
  onDeleteTask,
  onClearFinished,
  onGoToOfflineLibrary,
}: PrivateTasksTabProps) {
  const [filter, setFilter] = useState<TaskFilter>('all')
  const [retryingId, setRetryingId] = useState<string | null>(null)

  const filteredTasks = useMemo(() => {
    if (filter === 'active') {
      return tasks.filter((t) => t.status === 'running' || t.status === 'queued')
    }
    if (filter === 'completed') {
      return tasks.filter((t) => t.status === 'completed')
    }
    if (filter === 'failed') {
      return tasks.filter((t) => t.status === 'failed' || t.status === 'cancelled')
    }
    return tasks
  }, [tasks, filter])

  const finishedCount = completedCount + failedCount + tasks.filter((t) => t.status === 'cancelled').length

  return (
    <div className="space-y-4 rounded-lg border border-line bg-app-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-[13.5px] font-semibold text-ink">
            离线缓存任务与实时进度
          </div>
          <div className="mt-0.5 text-[11.5px] text-ink-muted">
            进行中 {runningCount} · 排队中 {queuedCount} · 已完成 {completedCount} · 失败 {failedCount}（支持多任务并发排队，切换菜单不中断）
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={onGoToOfflineLibrary}>
            <FolderOpen className="mr-1.5 h-3.5 w-3.5" />
            前往本地书库
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={finishedCount === 0}
            onClick={onClearFinished}
          >
            <Trash2 className="mr-1.5 h-3.5 w-3.5" />
            清理已结束
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        {(
          [
            { key: 'all', label: `全部 (${tasks.length})` },
            { key: 'active', label: `进行中 (${runningCount + queuedCount})` },
            { key: 'completed', label: `已完成 (${completedCount})` },
            { key: 'failed', label: `失败/取消 (${tasks.filter((t) => t.status === 'failed' || t.status === 'cancelled').length})` },
          ] as const
        ).map((item) => (
          <button
            key={item.key}
            type="button"
            onClick={() => setFilter(item.key)}
            className={cn(
              'h-7 rounded-md px-2.5 text-[11.5px] font-medium transition-colors',
              filter === item.key
                ? 'bg-ink text-app-surface'
                : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
            )}
          >
            {item.label}
          </button>
        ))}
      </div>

      {filteredTasks.length === 0 ? (
        <div className="rounded-md border border-line bg-app-surface-2 p-8 text-center text-[12px] text-ink-muted">
          {tasks.length === 0
            ? '暂无离线缓存任务。在「聚合检索与榜单」、作品详情或播放器中点击「离线缓存」即可在此查看实时进度。'
            : '当前筛选条件下暂无任务记录。'}
        </div>
      ) : (
        <div className="space-y-2.5">
          {filteredTasks.map((task) => {
            const isActive = task.status === 'running' || task.status === 'queued'
            const isDone = task.status === 'completed'
            const isFailed = task.status === 'failed'
            const isCancelled = task.status === 'cancelled'
            const pct = Math.max(0, Math.min(100, Math.round(task.percent || 0)))

            return (
              <div
                key={task.task_id}
                className="space-y-2 rounded-md border border-line bg-app-surface-2 p-3.5"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="truncate text-[13px] font-semibold text-ink">
                        {task.title}
                      </span>
                      <span className="rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] font-medium text-ink-secondary">
                        {KIND_LABELS[task.kind] || task.kind}
                      </span>
                      {task.source_name && (
                        <span className="rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                          {task.source_name}
                        </span>
                      )}
                      {task.status === 'running' && (
                        <span className="inline-flex items-center gap-1 rounded bg-warn-soft px-1.5 py-0.5 text-[10.5px] font-medium text-warn">
                          <Loader2 className="h-3 w-3 animate-spin" />
                          下载中
                        </span>
                      )}
                      {task.status === 'queued' && (
                        <span className="inline-flex items-center gap-1 rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                          <Clock className="h-3 w-3" />
                          排队中
                        </span>
                      )}
                      {isDone && (
                        <span className="inline-flex items-center gap-1 rounded bg-good-soft px-1.5 py-0.5 text-[10.5px] font-medium text-good">
                          <CheckCircle2 className="h-3 w-3" />
                          已完成
                        </span>
                      )}
                      {isFailed && (
                        <span className="inline-flex items-center gap-1 rounded bg-bad-soft px-1.5 py-0.5 text-[10.5px] font-medium text-bad">
                          <AlertCircle className="h-3 w-3" />
                          失败
                        </span>
                      )}
                      {isCancelled && (
                        <span className="inline-flex items-center gap-1 rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                          <XCircle className="h-3 w-3" />
                          已取消
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-ink-muted">
                      <span>{task.stage || '处理中...'}</span>
                      <span className="font-mono text-ink-secondary">
                        {task.total > 0 ? `${task.completed}/${task.total} · ` : ''}
                        {pct}%
                      </span>
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    {isActive && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => onCancelTask(task.task_id)}
                        className="h-7 px-2.5 text-[11.5px]"
                      >
                        取消
                      </Button>
                    )}
                    {(isFailed || isCancelled) && (
                      <Button
                        size="sm"
                        disabled={retryingId === task.task_id}
                        onClick={() => {
                          setRetryingId(task.task_id)
                          void Promise.resolve(onRetryTask(task.task_id)).finally(() =>
                            setRetryingId((prev) => (prev === task.task_id ? null : prev)),
                          )
                        }}
                        className="h-7 bg-ink px-2.5 text-[11.5px] text-app-surface hover:bg-ink/90"
                      >
                        {retryingId === task.task_id ? (
                          <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                        ) : (
                          <RotateCcw className="mr-1 h-3 w-3" />
                        )}
                        重试
                      </Button>
                    )}
                    {isDone && (
                      <Button
                        size="sm"
                        onClick={onGoToOfflineLibrary}
                        className="h-7 bg-ink px-2.5 text-[11.5px] text-app-surface hover:bg-ink/90"
                      >
                        <BookOpen className="mr-1 h-3 w-3" />
                        去书库查看
                      </Button>
                    )}
                    {!isActive && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => onDeleteTask(task.task_id)}
                        className="h-7 px-2 text-[11.5px] text-ink-muted hover:text-bad"
                        title="移除记录"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    )}
                  </div>
                </div>

                <div className="h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
                  <div
                    className={cn(
                      'h-full rounded-full transition-all duration-300',
                      isDone
                        ? 'bg-good'
                        : isFailed
                          ? 'bg-bad'
                          : isCancelled
                            ? 'bg-ink-muted/40'
                            : 'bg-ink',
                    )}
                    style={{ width: `${pct}%` }}
                  />
                </div>

                {task.error && (
                  <div
                    className={cn(
                      'rounded border px-2.5 py-1.5 text-[11.5px]',
                      isDone
                        ? 'border-warn/30 bg-warn-soft text-warn'
                        : 'border-bad/25 bg-bad-soft text-bad',
                    )}
                  >
                    {task.error}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
