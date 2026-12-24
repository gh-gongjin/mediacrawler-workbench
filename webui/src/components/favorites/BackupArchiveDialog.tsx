import { useRef, useState } from 'react'
import { Download, Loader2, ShieldCheck, Upload } from 'lucide-react'
import { toast } from 'sonner'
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
import { backupApi, type BackupImportReport } from '@/lib/workbenchExtensionsApi'
import { getApiErrorMessage } from '@/lib/apiError'

interface BackupArchiveDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onRestored?: () => void
}

export function BackupArchiveDialog({ open, onOpenChange, onRestored }: BackupArchiveDialogProps) {
  const [exportPassword, setExportPassword] = useState('')
  const [includeCredentials, setIncludeCredentials] = useState(false)
  const [exporting, setExporting] = useState(false)

  const [importFile, setImportFile] = useState<File | null>(null)
  const importFileRef = useRef<HTMLInputElement>(null)
  const [importPassword, setImportPassword] = useState('')
  const [restoreCredentials, setRestoreCredentials] = useState(false)
  const [importing, setImporting] = useState(false)
  const [report, setReport] = useState<BackupImportReport | null>(null)

  const handleExport = async () => {
    if (includeCredentials && !exportPassword.trim()) {
      toast.error('包含登录凭据的备份必须设置加密密码')
      return
    }
    setExporting(true)
    try {
      const { blob, filename } = await backupApi.exportBackup(exportPassword, includeCredentials)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
      URL.revokeObjectURL(url)
      toast.success(`已导出备份：${filename}`)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setExporting(false)
    }
  }

  const handleImport = async () => {
    if (!importFile) {
      toast.error('请先选择 .mwbak 或 .mwbak.json 备份文件')
      return
    }
    setImporting(true)
    try {
      const res = await backupApi.importBackup(importFile, importPassword, restoreCredentials)
      setReport(res)
      toast.success('备份恢复并合并完成')
      onRestored?.()
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setImporting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg bg-app-surface text-ink border-line">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            <ShieldCheck className="h-4 w-4 text-ink-muted" />
            加密备份与增量恢复（.mwbak）
          </DialogTitle>
          <DialogDescription className="text-[12px] text-ink-muted">
            备份收藏内容、创作者列表、标签屏蔽规则、阅读进度及外部插件配置（AES-256-GCM 加密）。恢复时自动增量合并。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 text-[12px]">
          <div className="space-y-2.5 rounded-md border border-line bg-app-surface-2 p-3">
            <div className="font-medium text-ink">导出备份</div>
            <Input
              type="password"
              value={exportPassword}
              onChange={(e) => setExportPassword(e.target.value)}
              placeholder="设置加密密码（留空则导出明文 JSON）"
              className="h-8 bg-app-surface text-[12px]"
            />
            <label className="flex items-center gap-2 text-ink-muted">
              <Checkbox
                checked={includeCredentials}
                onCheckedChange={(v) => setIncludeCredentials(Boolean(v))}
              />
              <span>包含站点登录凭据（强制要求设置密码）</span>
            </label>
            <Button
              size="sm"
              disabled={exporting}
              onClick={handleExport}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {exporting ? (
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="mr-1.5 h-3.5 w-3.5" />
              )}
              导出备份包
            </Button>
          </div>

          <div className="space-y-2.5 rounded-md border border-line bg-app-surface-2 p-3">
            <div className="font-medium text-ink">导入并合并恢复</div>
            <input
              ref={importFileRef}
              type="file"
              accept=".mwbak,.json"
              className="hidden"
              onChange={(e) => setImportFile(e.target.files?.[0] ?? null)}
            />
            <div className="flex items-center gap-2 rounded-md border border-line bg-app-surface px-2.5 py-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 shrink-0 text-[12px]"
                onClick={() => importFileRef.current?.click()}
              >
                <Upload className="mr-1.5 h-3.5 w-3.5" />
                选择备份文件
              </Button>
              <span className="min-w-0 flex-1 truncate text-[12px] text-ink-muted">
                {importFile ? importFile.name : '支持 .mwbak / .mwbak.json'}
              </span>
            </div>
            <Input
              type="password"
              value={importPassword}
              onChange={(e) => setImportPassword(e.target.value)}
              placeholder="如备份已加密，请输入解密密码"
              className="h-8 bg-app-surface text-[12px]"
            />
            <label className="flex items-center gap-2 text-ink-muted">
              <Checkbox
                checked={restoreCredentials}
                onCheckedChange={(v) => setRestoreCredentials(Boolean(v))}
              />
              <span>恢复其中的站点凭据</span>
            </label>
            <Button
              size="sm"
              variant="outline"
              disabled={importing || !importFile}
              onClick={handleImport}
            >
              {importing ? (
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Upload className="mr-1.5 h-3.5 w-3.5" />
              )}
              导入并合并
            </Button>

            {report && (
              <div className="rounded border border-line bg-good-soft px-2.5 py-2 text-[11px] text-good">
                合并完成：新增内容收藏 {report.content_favorites.added} 条 / 更新{' '}
                {report.content_favorites.updated} 条，新增创作者 {report.creator_favorites.added}{' '}
                位，新增屏蔽规则 {report.tag_filter.rules_added} 条
                {report.source_plugins?.added
                  ? `，恢复插件 ${report.source_plugins.added} 个`
                  : ''}
                {report.source_plugin_configs?.merged
                  ? `，合并插件配置 ${report.source_plugin_configs.merged} 项`
                  : ''}
                。
              </div>
            )}
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
