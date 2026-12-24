import { useRef } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  CheckCircle2,
  Download,
  HardDrive,
  Loader2,
  Sparkles,
  Upload,
  XCircle,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { systemOpsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'

export function SystemOpsSection() {
  const queryClient = useQueryClient()
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const healthQuery = useQuery({
    queryKey: ['systemOpsHealth'],
    queryFn: async () => (await systemOpsApi.health()).data,
    staleTime: 30_000,
  })

  const cleanupMutation = useMutation({
    mutationFn: async () => (await systemOpsApi.cleanup()).data,
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['systemOpsHealth'] })
      toast.success(
        `已清理 ${res.removed_files} 个临时缓存文件，释放 ${formatBytes(res.freed_bytes)}`,
      )
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const restoreMutation = useMutation({
    mutationFn: async (file: File) => (await systemOpsApi.restoreBackup(file)).data,
    onSuccess: (res) => {
      void queryClient.invalidateQueries()
      toast.success(`已恢复 ${res.restored.length} 份配置文件`)
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const health = healthQuery.data
  const tools = (health?.tools ?? {}) as Record<string, { available?: boolean; path?: string }>

  return (
    <section className="panel mt-4 overflow-hidden">
      <div className="flex items-center justify-between border-b border-line px-4 py-3">
        <div className="flex items-center gap-2">
          <HardDrive className="h-4 w-4 text-ink-muted" />
          <div>
            <h2 className="text-[13px] font-semibold text-ink">工作区备份迁移与存储运维</h2>
            <p className="text-[11px] text-ink-muted">
              一键导出/恢复收藏、追更、雷达、合集与工坊规则配置；检测运行组件并清理临时预览缓存。
            </p>
          </div>
        </div>
      </div>

      <div className="space-y-4 p-4 text-[12px]">
        {/* 备份与恢复 */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-app-surface-2 px-3.5 py-3">
          <div>
            <p className="font-medium text-ink">配置文件打包备份与迁移</p>
            <p className="mt-0.5 text-[11px] text-ink-muted">
              当前已就绪 {health?.backup_files?.length ?? 0} 份核心配置文件（支持跨设备一键恢复）
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button size="sm" variant="outline" asChild>
              <a href={systemOpsApi.exportBackupUrl()} download>
                <Download className="h-3.5 w-3.5" />
                导出备份 ZIP
              </a>
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0]
                if (file) restoreMutation.mutate(file)
                e.target.value = ''
              }}
            />
            <Button
              size="sm"
              variant="outline"
              disabled={restoreMutation.isPending}
              onClick={() => fileInputRef.current?.click()}
            >
              {restoreMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Upload className="h-3.5 w-3.5" />
              )}
              导入恢复
            </Button>
          </div>
        </div>

        {/* 存储占用与一键瘦身 */}
        {health && (
          <div className="grid gap-2.5 sm:grid-cols-3">
            <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <p className="text-[11px] text-ink-muted">数据目录占用</p>
              <p className="num mt-0.5 text-[14px] font-semibold text-ink">
                {formatBytes(health.storage.data_bytes)}
              </p>
              <p className="num text-[10.5px] text-ink-faint">
                {health.storage.data_files} 个文件
              </p>
            </div>
            <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <p className="text-[11px] text-ink-muted">运行状态目录</p>
              <p className="num mt-0.5 text-[14px] font-semibold text-ink">
                {formatBytes(health.storage.runtime_bytes)}
              </p>
              <p className="num text-[10.5px] text-ink-faint">
                {health.storage.runtime_files} 个文件
              </p>
            </div>
            <div className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <div>
                <p className="text-[11px] text-ink-muted">可清理临时缓存</p>
                <p className="num mt-0.5 text-[14px] font-semibold text-ink">
                  {formatBytes(health.storage.cleanable_bytes)}
                </p>
                <p className="num text-[10.5px] text-ink-faint">
                  {health.storage.cleanable_files} 个临时文件
                </p>
              </div>
              <Button
                size="sm"
                variant="outline"
                className="h-7 text-[11px]"
                disabled={health.storage.cleanable_files === 0 || cleanupMutation.isPending}
                onClick={() => cleanupMutation.mutate()}
              >
                <Sparkles className="h-3 w-3" />
                清理
              </Button>
            </div>
          </div>
        )}

        {/* 运行组件健康状态 */}
        {Object.keys(tools).length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span className="text-ink-muted">运行组件检测：</span>
            {Object.entries(tools).map(([key, info]) => {
              if (!info || typeof info !== 'object' || !('available' in info)) return null
              const ok = Boolean(info.available)
              return (
                <span
                  key={key}
                  className="inline-flex items-center gap-1 rounded-md border border-line bg-app-surface-2 px-2 py-0.5 text-ink-secondary"
                >
                  {ok ? (
                    <CheckCircle2 className="h-3 w-3 text-good" />
                  ) : (
                    <XCircle className="h-3 w-3 text-bad" />
                  )}
                  {key}
                </span>
              )
            })}
          </div>
        )}
      </div>
    </section>
  )
}
