import { useRef } from 'react'
import { Download, ExternalLink, Loader2, Plus, RefreshCw, Settings2, Star, Trash2, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import {
  getPluginSiteUrl,
  normalizeDomainUrl,
  type SourceHealthStatus,
  type SourcePluginInfo,
} from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'
import { getPluginKindLabel, PLUGIN_KIND_OPTIONS } from './types'

export type PluginStatusFilter = 'all' | 'ok' | 'fail' | 'enabled' | 'valid'

interface PrivatePluginsTabProps {
  plugins: SourcePluginInfo[]
  filteredPlugins: SourcePluginInfo[]
  pluginsLoading: boolean
  pluginQuery: string
  onPluginQueryChange: (value: string) => void
  pluginKindFilter: string
  onPluginKindFilterChange: (value: string) => void
  pluginKindCounts: Record<string, number>
  pluginStatusFilter: PluginStatusFilter
  onPluginStatusFilterChange: (value: PluginStatusFilter) => void
  pluginStatusCounts: Record<PluginStatusFilter, number>
  globalProxyInput: string
  onGlobalProxyInputChange: (value: string) => void
  detectedSystemProxy: string
  detectingProxy: boolean
  savingGlobalProxy: boolean
  testingProxy: boolean
  healthIntervalSec: string
  checkingAllHealth: boolean
  healthStatus?: SourceHealthStatus | null
  testingPluginId?: string | null
  onCheckAllHealth: () => void
  onOpenManifestImport: () => void
  onOpenInstallPlugin: () => void
  onDetectSystemProxy: () => void
  onSaveGlobalProxy: () => void
  onTestProxy: () => void
  onHealthIntervalChange: (value: string) => void
  onTogglePluginEnabled: (plugin: SourcePluginInfo, enabled: boolean) => void
  onTogglePluginPinned: (plugin: SourcePluginInfo, pinned: boolean) => void
  onOpenPluginConfig: (plugin: SourcePluginInfo) => void
  onTestPlugin: (plugin: SourcePluginInfo) => void
  onDeletePlugin: (plugin: SourcePluginInfo) => void
  exportingBundle?: boolean
  importingBundle?: boolean
  onExportBundle?: () => void
  onImportBundle?: (file: File) => void
}

export function PrivatePluginsTab({
  plugins,
  filteredPlugins,
  pluginsLoading,
  pluginQuery,
  onPluginQueryChange,
  pluginKindFilter,
  onPluginKindFilterChange,
  pluginKindCounts,
  pluginStatusFilter,
  onPluginStatusFilterChange,
  pluginStatusCounts,
  globalProxyInput,
  onGlobalProxyInputChange,
  detectedSystemProxy,
  detectingProxy,
  savingGlobalProxy,
  testingProxy,
  healthIntervalSec,
  checkingAllHealth,
  healthStatus,
  testingPluginId,
  onCheckAllHealth,
  onOpenManifestImport,
  onOpenInstallPlugin,
  onDetectSystemProxy,
  onSaveGlobalProxy,
  onTestProxy,
  onHealthIntervalChange,
  onTogglePluginEnabled,
  onTogglePluginPinned,
  onOpenPluginConfig,
  onTestPlugin,
  onDeletePlugin,
  exportingBundle = false,
  importingBundle = false,
  onExportBundle,
  onImportBundle,
}: PrivatePluginsTabProps) {
  const bundleInputRef = useRef<HTMLInputElement>(null)
  const isBatchChecking = checkingAllHealth || Boolean(healthStatus?.checking_now)
  const totalCount = healthStatus?.total || 0
  const completedCount = healthStatus?.completed || 0
  const okCount = healthStatus?.ok_count || 0
  const failCount = healthStatus?.fail_count || 0
  const progressPct = totalCount > 0 ? Math.min(100, Math.round((completedCount / totalCount) * 100)) : 0
  const activeIdSet = new Set(healthStatus?.active_ids ?? [])
  const pluginNameById = new Map(plugins.map((p) => [p.id, p.manifest.name || p.id]))
  const activeNames = (healthStatus?.active_ids ?? []).map((id) => pluginNameById.get(id) || id)

  return (
    <div className="space-y-4 rounded-lg border border-line bg-app-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-[13.5px] font-semibold text-ink">沙箱化外部 JS 插件源</div>
          <div className="text-[11.5px] text-ink-muted">
            运行于 Node VM 隔离沙箱，网络请求经 Python SSRF 校验与声明域名白名单控制。
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={isBatchChecking || plugins.length === 0}
            onClick={onCheckAllHealth}
          >
            {isBatchChecking ? (
              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
            )}
            {isBatchChecking
              ? totalCount > 0
                ? `检测中 (${completedCount}/${totalCount})`
                : '检测中...'
              : '立即检测全部'}
          </Button>
          {onExportBundle && (
            <Button
              variant="outline"
              size="sm"
              disabled={exportingBundle || plugins.length === 0}
              onClick={onExportBundle}
            >
              {exportingBundle ? (
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="mr-1.5 h-3.5 w-3.5" />
              )}
              导出插件包
            </Button>
          )}
          {onImportBundle && (
            <>
              <input
                ref={bundleInputRef}
                type="file"
                accept=".zip"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  if (file) onImportBundle(file)
                  e.target.value = ''
                }}
              />
              <Button
                variant="outline"
                size="sm"
                disabled={importingBundle}
                onClick={() => bundleInputRef.current?.click()}
              >
                {importingBundle ? (
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Upload className="mr-1.5 h-3.5 w-3.5" />
                )}
                导入插件包
              </Button>
            </>
          )}
          <Button variant="outline" size="sm" onClick={onOpenManifestImport}>
            从清单 URL 批量导入
          </Button>
          <Button
            size="sm"
            onClick={onOpenInstallPlugin}
            className="bg-ink text-app-surface hover:bg-ink/90"
          >
            <Plus className="mr-1.5 h-3.5 w-3.5" />
            导入 .js 插件
          </Button>
        </div>
      </div>

      {isBatchChecking && (
        <div className="space-y-2 rounded-md border border-line bg-app-surface-2 px-3.5 py-2.5 text-[12px]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-medium text-ink">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-muted" />
              <span>
                正在批量检测插件连通性：已完成 {completedCount} / {totalCount || '...'}
                {totalCount > 0 ? ` (${progressPct}%)` : ''}
              </span>
            </div>
            <div className="flex items-center gap-3 text-[11.5px]">
              <span className="text-good">连通 {okCount}</span>
              <span className="text-bad">不通 {failCount}</span>
              {totalCount > 0 && (
                <span className="text-ink-muted">待测 {Math.max(0, totalCount - completedCount)}</span>
              )}
            </div>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
            <div
              className="h-full rounded-full bg-ink transition-all duration-300"
              style={{ width: `${totalCount > 0 ? progressPct : 8}%` }}
            />
          </div>
          {activeNames.length > 0 && (
            <div className="truncate text-[11px] text-ink-muted">
              当前正在检测：{activeNames.join('、')}
            </div>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 rounded-md border border-line bg-app-surface-2 p-2.5">
        <Input
          value={pluginQuery}
          onChange={(e) => onPluginQueryChange(e.target.value)}
          placeholder="筛选插件名称 / ID / 类型..."
          className="h-8 min-w-[180px] flex-1 bg-app-surface text-[12px]"
        />
        <Select value={pluginKindFilter} onValueChange={onPluginKindFilterChange}>
          <SelectTrigger className="h-8 w-[145px] bg-app-surface text-[12px]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all" className="text-[12px]">
              全部类型 ({pluginKindCounts.all ?? plugins.length})
            </SelectItem>
            {PLUGIN_KIND_OPTIONS.map((opt) => (
              <SelectItem key={opt.value} value={opt.value} className="text-[12px]">
                {opt.label} ({pluginKindCounts[opt.value] ?? 0})
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={pluginStatusFilter}
          onValueChange={(v) => onPluginStatusFilterChange(v as PluginStatusFilter)}
        >
          <SelectTrigger className="h-8 w-[145px] bg-app-surface text-[12px]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all" className="text-[12px]">
              全部 ({pluginStatusCounts.all})
            </SelectItem>
            <SelectItem value="ok" className="text-[12px]">
              仅看连通 ({pluginStatusCounts.ok})
            </SelectItem>
            <SelectItem value="fail" className="text-[12px]">
              仅看不通 ({pluginStatusCounts.fail})
            </SelectItem>
            <SelectItem value="enabled" className="text-[12px]">
              已启用 ({pluginStatusCounts.enabled})
            </SelectItem>
            <SelectItem value="valid" className="text-[12px]">
              沙箱正常 ({pluginStatusCounts.valid})
            </SelectItem>
          </SelectContent>
        </Select>
        <Input
          value={globalProxyInput}
          onChange={(e) => onGlobalProxyInputChange(e.target.value)}
          placeholder={
            detectedSystemProxy
              ? `自动读取系统代理: ${detectedSystemProxy}`
              : '全局默认代理 (如 http://127.0.0.1:7890)'
          }
          className="h-8 w-[240px] bg-app-surface text-[12px]"
        />
        <Button
          variant="outline"
          size="sm"
          disabled={detectingProxy}
          onClick={onDetectSystemProxy}
          className="h-8 bg-app-surface"
        >
          {detectingProxy && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
          读取系统代理
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={savingGlobalProxy}
          onClick={onSaveGlobalProxy}
          className="h-8 bg-app-surface"
        >
          {savingGlobalProxy && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
          保存代理
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={testingProxy}
          onClick={onTestProxy}
          className="h-8 bg-app-surface"
        >
          {testingProxy && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
          测试代理
        </Button>
        <Select value={healthIntervalSec} onValueChange={onHealthIntervalChange}>
          <SelectTrigger className="h-8 w-[140px] bg-app-surface text-[12px]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="900" className="text-[12px]">
              巡检：15 分钟
            </SelectItem>
            <SelectItem value="1800" className="text-[12px]">
              巡检：30 分钟
            </SelectItem>
            <SelectItem value="3600" className="text-[12px]">
              巡检：1 小时
            </SelectItem>
            <SelectItem value="0" className="text-[12px]">
              关闭自动巡检
            </SelectItem>
          </SelectContent>
        </Select>
      </div>

      {!pluginsLoading && (
        <div className="text-[11.5px] text-ink-muted">
          当前显示 {filteredPlugins.length} / 共 {plugins.length} 个插件
        </div>
      )}

      {pluginsLoading ? (
        <div className="flex items-center justify-center py-6 text-[12px] text-ink-muted">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          加载插件列表中...
        </div>
      ) : filteredPlugins.length === 0 ? (
        <div className="rounded-md border border-line bg-app-surface-2 p-6 text-center text-[12px] text-ink-muted">
          没有匹配的外部 JS 插件。
        </div>
      ) : (
        <div className="space-y-2.5">
          {filteredPlugins.map((plugin) => {
            const siteUrl = getPluginSiteUrl(plugin.manifest)
            const domains = (plugin.manifest.domains ?? []).filter((d) => String(d || '').trim())
            const isProbing = activeIdSet.has(plugin.id) || testingPluginId === plugin.id
            return (
              <div
                key={plugin.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-app-surface-2 px-3.5 py-3"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2 text-[13px] font-semibold text-ink">
                    <span>{plugin.manifest.name || plugin.id}</span>
                    <span className="rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] font-medium text-ink">
                      {plugin.category_label || getPluginKindLabel(plugin.manifest.kind)}
                    </span>
                    {plugin.manifest.metadataOnly && (
                      <span
                        title="仅提供作品资料、排行榜或目录信息，不支持站内直接阅读或播放"
                        className="rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] text-ink-muted"
                      >
                        仅资料/目录
                      </span>
                    )}
                    {plugin.manifest.networkMode === 'browser' && (
                      <span
                        title="此站点声明使用浏览器通道，遇到 403/503 时自动切换有头离屏 Playwright 浏览器拉取"
                        className="rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] font-medium text-ink-secondary"
                      >
                        浏览器通道
                      </span>
                    )}
                    {plugin.pinned && (
                      <span className="rounded bg-ink px-1.5 py-0.5 text-[10.5px] font-medium text-app-surface">
                        ★ 置顶
                      </span>
                    )}
                    {plugin.is_popular && (
                      <span className="rounded bg-warn-soft px-1.5 py-0.5 text-[10.5px] font-medium text-warn">
                        热门
                      </span>
                    )}
                    {plugin.is_frequent && (
                      <span className="rounded bg-good-soft px-1.5 py-0.5 text-[10.5px] font-medium text-good">
                        常用
                      </span>
                    )}
                    <span
                      className={cn(
                        'rounded px-1.5 py-0.5 text-[10.5px] font-medium',
                        plugin.valid ? 'bg-good-soft text-good' : 'bg-bad-soft text-bad',
                      )}
                    >
                      {plugin.valid ? '沙箱正常' : '加载异常'}
                    </span>
                    {isProbing ? (
                      <span className="inline-flex items-center gap-1 rounded bg-warn-soft px-1.5 py-0.5 text-[10.5px] font-medium text-warn">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        检测中...
                      </span>
                    ) : plugin.health?.status === 'ok' ? (
                      <span className="rounded bg-good-soft px-1.5 py-0.5 text-[10.5px] font-medium text-good">
                        连通 {plugin.health.latency_ms}ms
                      </span>
                    ) : plugin.health?.status === 'fail' ? (
                      <span
                        title={plugin.health.error || '连通失败'}
                        className="rounded bg-bad-soft px-1.5 py-0.5 text-[10.5px] font-medium text-bad"
                      >
                        不通（已自动跳过）
                      </span>
                    ) : (
                      <span className="rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                        未检测
                      </span>
                    )}
                  </div>
                  {(plugin.description || plugin.manifest.description) && (
                    <div className="mt-0.5 text-[12px] text-ink-secondary">
                      {plugin.description || plugin.manifest.description}
                    </div>
                  )}
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11.5px] text-ink-muted">
                    <span>
                      ID: {plugin.id} · 类型: {getPluginKindLabel(plugin.manifest.kind)} · 域名白名单:
                    </span>
                    {domains.length === 0 ? (
                      <span>无</span>
                    ) : (
                      domains.map((domain, idx) => {
                        const href = normalizeDomainUrl(domain)
                        return (
                          <span key={`${domain}-${idx}`} className="inline-flex items-center gap-1">
                            {idx > 0 && <span>,</span>}
                            {href ? (
                              <a
                                href={href}
                                target="_blank"
                                rel="noopener noreferrer"
                                title={`打开 ${href}`}
                                className="underline decoration-dotted underline-offset-2 hover:text-ink"
                              >
                                {domain}
                              </a>
                            ) : (
                              <span>{domain}</span>
                            )}
                          </span>
                        )
                      })
                    )}
                  </div>
                  {plugin.health?.status === 'fail' && (
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-bad">
                      <span className="truncate">
                        失败原因：{plugin.health.error || '连通失败'}
                      </span>
                      {siteUrl && (
                        <a
                          href={siteUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex shrink-0 items-center gap-1 font-medium underline underline-offset-2 hover:opacity-80"
                        >
                          <ExternalLink className="h-3 w-3" />
                          打开原站排查
                        </a>
                      )}
                    </div>
                  )}
                  {plugin.error && (
                    <div className="mt-1 text-[11px] text-bad">{plugin.error}</div>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <label
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded border border-line bg-app-surface px-2 py-1 text-[11.5px]"
                    title={
                      plugin.enabled !== false
                        ? '已启用：聚合搜索与定时巡检会调用该插件（点击停用）'
                        : '已停用：聚合搜索与定时巡检将跳过该插件（点击启用）'
                    }
                  >
                    <Switch
                      checked={plugin.enabled !== false}
                      onCheckedChange={(checked) => onTogglePluginEnabled(plugin, checked)}
                      aria-label={`启用 ${plugin.manifest.name || plugin.id}`}
                    />
                    <span className={plugin.enabled !== false ? 'text-ink' : 'text-ink-muted'}>
                      {plugin.enabled !== false ? '已启用' : '已停用'}
                    </span>
                  </label>
                  <Button
                    variant="outline"
                    size="sm"
                    title={plugin.pinned ? '取消置顶' : '置顶此站点（搜索与站点直达排在最前）'}
                    onClick={() => onTogglePluginPinned(plugin, !plugin.pinned)}
                    className={cn(plugin.pinned && 'border-warn/40 bg-warn-soft text-warn')}
                  >
                    <Star className={cn('h-3.5 w-3.5', plugin.pinned && 'fill-current')} />
                  </Button>
                  {siteUrl && (
                    <Button
                      variant="outline"
                      size="sm"
                      title={`打开站点 ${siteUrl}`}
                      onClick={() => window.open(siteUrl, '_blank', 'noopener,noreferrer')}
                    >
                      <ExternalLink className="mr-1 h-3.5 w-3.5" />
                      打开站点
                    </Button>
                  )}
                  <Button
                    variant="outline"
                    size="sm"
                    title="配置站点 Cookie / 代理"
                    onClick={() => onOpenPluginConfig(plugin)}
                  >
                    <Settings2 className="h-3.5 w-3.5" />
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!plugin.valid || isProbing}
                    onClick={() => onTestPlugin(plugin)}
                  >
                    {isProbing && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                    连通测试
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => onDeletePlugin(plugin)}>
                    <Trash2 className="h-3.5 w-3.5 text-bad" />
                  </Button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
