import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Loader2, Plus, RefreshCw, Trash2, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { briefingApi } from '@/lib/briefingApi'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { BriefingRegion, BriefingSource, BriefingSourceType } from '@/types/briefing'

const TYPE_LABELS: Record<BriefingSourceType, string> = {
  shiliu_hot: '拾流热榜',
  shiliu_kb: '知识库博主',
  shiliu_radar: '关键词雷达',
  rss: 'RSS / Atom',
  hackernews: 'Hacker News',
  github: 'GitHub Releases',
  telegram: 'Telegram 频道',
  reddit: 'Reddit 社区',
}

export function SourcesView() {
  const queryClient = useQueryClient()
  const [regionFilter, setRegionFilter] = useState<'all' | BriefingRegion>('all')
  const [testingId, setTestingId] = useState<string | null>(null)
  const [addOpen, setAddOpen] = useState(false)
  const [opmlOpen, setOpmlOpen] = useState(false)
  const [opmlText, setOpmlText] = useState('')
  const [importing, setImporting] = useState(false)

  const [newName, setNewName] = useState('')
  const [newType, setNewType] = useState<BriefingSourceType>('rss')
  const [newRegion, setNewRegion] = useState<BriefingRegion>('domestic')
  const [newUrl, setNewUrl] = useState('')
  const [newPlatform, setNewPlatform] = useState('wb')
  const [newRepo, setNewRepo] = useState('')
  const [newChannel, setNewChannel] = useState('')
  const [newSubreddit, setNewSubreddit] = useState('')
  const [newLimit, setNewLimit] = useState('20')

  const { data: sourcesData, isLoading } = useQuery({
    queryKey: ['briefing', 'sources'],
    queryFn: async () => (await briefingApi.listSources('all')).data.items,
  })
  const allSources = sourcesData ?? []
  const sources =
    regionFilter === 'all' ? allSources : allSources.filter((s) => s.region === regionFilter)

  const handleToggle = async (source: BriefingSource, enabled: boolean) => {
    try {
      await briefingApi.updateSource(source.id, { enabled })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'sources'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '更新状态失败')
    }
  }

  const handleTest = async (source: BriefingSource) => {
    setTestingId(source.id)
    try {
      const { data } = await briefingApi.testSource(source.id)
      if (data.ok) {
        toast.success(`「${source.name}」抓取成功，共 ${data.count} 条`)
      } else {
        toast.error(`「${source.name}」失败：${data.error}`)
      }
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'sources'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '测试抓取失败')
    } finally {
      setTestingId(null)
    }
  }

  const handleDelete = async (source: BriefingSource) => {
    try {
      await briefingApi.deleteSource(source.id)
      toast.success(`已删除信源「${source.name}」`)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'sources'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '删除失败')
    }
  }

  const handleCreate = async () => {
    const config: Record<string, unknown> = { limit: Number(newLimit) || 20 }
    if (newType === 'rss') config.url = newUrl.trim()
    if (newType === 'shiliu_hot') config.platform = newPlatform
    if (newType === 'github') config.repo = newRepo.trim()
    if (newType === 'telegram') config.channel = newChannel.trim().replace(/^@/, '')
    if (newType === 'reddit') config.subreddit = newSubreddit.trim().replace(/^r\//i, '')

    try {
      await briefingApi.createSource({
        name: newName.trim(),
        type: newType,
        region: newRegion,
        enabled: true,
        config,
      })
      toast.success('已新增信源')
      setAddOpen(false)
      setNewName('')
      setNewUrl('')
      setNewRepo('')
      setNewChannel('')
      setNewSubreddit('')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'sources'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '新增信源失败')
    }
  }

  const handleImportOpml = async () => {
    if (!opmlText.trim()) return
    setImporting(true)
    try {
      const { data } = await briefingApi.importOpml(opmlText)
      toast.success(`OPML 导入完成：新增 ${data.imported} 个，跳过重复 ${data.skipped} 个`)
      setOpmlOpen(false)
      setOpmlText('')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'sources'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || 'OPML 导入失败')
    } finally {
      setImporting(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          {(
            [
              { id: 'all', label: `全部 (${allSources.length})` },
              {
                id: 'domestic',
                label: `国内社媒 (${allSources.filter((s) => s.region === 'domestic').length})`,
              },
              {
                id: 'overseas',
                label: `海外源 (${allSources.filter((s) => s.region === 'overseas').length})`,
              },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setRegionFilter(item.id)}
              className={cn(
                'rounded-lg px-3 py-1.5 text-[12.5px] font-medium transition-colors',
                regionFilter === item.id
                  ? 'bg-app-surface-3 text-ink'
                  : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink',
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => setOpmlOpen(true)} className="gap-1.5">
            <Upload className="h-3.5 w-3.5" />
            导入 OPML
          </Button>
          <Button
            size="sm"
            onClick={() => setAddOpen(true)}
            className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90"
          >
            <Plus className="h-3.5 w-3.5" />
            新增信源
          </Button>
        </div>
      </div>

      {isLoading ? (
        <div className="flex h-40 items-center justify-center text-[13px] text-ink-muted">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          加载信源中...
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {sources.map((src) => (
            <div
              key={src.id}
              className="flex flex-col justify-between gap-3 rounded-xl border border-line bg-app-surface p-4"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span
                      className={cn(
                        'h-2 w-2 shrink-0 rounded-full',
                        src.last_status === 'ok'
                          ? 'bg-good'
                          : src.last_status === 'error'
                            ? 'bg-bad'
                            : 'bg-ink-faint',
                      )}
                    />
                    <span className="truncate text-[14px] font-medium text-ink">{src.name}</span>
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                    <Badge variant="outline" className="text-[11px]">
                      {TYPE_LABELS[src.type] ?? src.type}
                    </Badge>
                    <Badge
                      variant="outline"
                      className={cn(
                        'border-0 text-[11px]',
                        src.region === 'domestic'
                          ? 'bg-good-soft text-good'
                          : 'bg-app-surface-3 text-ink-muted',
                      )}
                    >
                      {src.region === 'domestic' ? '国内' : '海外'}
                    </Badge>
                    {src.last_count > 0 && (
                      <span className="font-mono text-[11px] text-ink-muted">最近 {src.last_count} 条</span>
                    )}
                  </div>
                </div>
                <Switch
                  checked={src.enabled}
                  onCheckedChange={(checked) => handleToggle(src, checked)}
                />
              </div>

              {src.last_error && (
                <div className="rounded-md bg-bad-soft px-2.5 py-1.5 text-[11.5px] text-bad">
                  {src.last_error}
                </div>
              )}

              <div className="flex items-center justify-between gap-2 border-t border-line pt-2.5">
                <span className="truncate font-mono text-[11px] text-ink-faint">
                  {String(
                    src.config?.url ??
                      src.config?.repo ??
                      src.config?.channel ??
                      src.config?.subreddit ??
                      src.config?.platform ??
                      src.type,
                  )}
                </span>
                <div className="flex shrink-0 items-center gap-1">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handleTest(src)}
                    disabled={testingId === src.id}
                    className="h-7 gap-1 px-2 text-[11.5px]"
                  >
                    {testingId === src.id ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <RefreshCw className="h-3 w-3" />
                    )}
                    测试
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handleDelete(src)}
                    className="h-7 px-2 text-ink-muted hover:text-bad"
                  >
                    <Trash2 className="h-3 w-3" />
                  </Button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 新增信源弹窗 */}
      <Dialog open={addOpen} onOpenChange={setAddOpen}>
        <DialogContent className="sm:max-w-[460px]">
          <DialogHeader>
            <DialogTitle>新增信源</DialogTitle>
          </DialogHeader>
          <div className="grid gap-3 py-2">
            <div className="grid gap-1.5">
              <Label>信源名称</Label>
              <Input
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="例如：爱范儿 / OpenAI Blog"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="grid gap-1.5">
                <Label>类型</Label>
                <Select value={newType} onValueChange={(v) => setNewType(v as BriefingSourceType)}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="rss">RSS / Atom</SelectItem>
                    <SelectItem value="shiliu_hot">拾流热榜</SelectItem>
                    <SelectItem value="shiliu_kb">知识库博主</SelectItem>
                    <SelectItem value="shiliu_radar">拾流关键词雷达</SelectItem>
                    <SelectItem value="telegram">Telegram 频道</SelectItem>
                    <SelectItem value="reddit">Reddit 社区</SelectItem>
                    <SelectItem value="hackernews">Hacker News</SelectItem>
                    <SelectItem value="github">GitHub Releases</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="grid gap-1.5">
                <Label>区域</Label>
                <Select value={newRegion} onValueChange={(v) => setNewRegion(v as BriefingRegion)}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="domestic">国内</SelectItem>
                    <SelectItem value="overseas">海外</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
            {newType === 'rss' && (
              <div className="grid gap-1.5">
                <Label>Feed URL</Label>
                <Input
                  value={newUrl}
                  onChange={(e) => setNewUrl(e.target.value)}
                  placeholder="https://example.com/feed.xml"
                />
              </div>
            )}
            {newType === 'shiliu_hot' && (
              <div className="grid gap-1.5">
                <Label>热榜平台</Label>
                <Select value={newPlatform} onValueChange={setNewPlatform}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="wb">微博热搜</SelectItem>
                    <SelectItem value="dy">抖音热点</SelectItem>
                    <SelectItem value="zhihu">知乎热榜</SelectItem>
                    <SelectItem value="bili">B站热门</SelectItem>
                    <SelectItem value="tt">今日头条</SelectItem>
                    <SelectItem value="tieba">百度贴吧</SelectItem>
                    <SelectItem value="rdt">Reddit 热门</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            )}
            {newType === 'github' && (
              <div className="grid gap-1.5">
                <Label>GitHub 仓库（owner/repo）</Label>
                <Input
                  value={newRepo}
                  onChange={(e) => setNewRepo(e.target.value)}
                  placeholder="anthropics/claude-code"
                />
              </div>
            )}
            {newType === 'telegram' && (
              <div className="grid gap-1.5">
                <Label>Telegram 公开频道用户名</Label>
                <Input
                  value={newChannel}
                  onChange={(e) => setNewChannel(e.target.value)}
                  placeholder="例如：durov"
                />
              </div>
            )}
            {newType === 'reddit' && (
              <div className="grid gap-1.5">
                <Label>Reddit Subreddit 名称</Label>
                <Input
                  value={newSubreddit}
                  onChange={(e) => setNewSubreddit(e.target.value)}
                  placeholder="例如：LocalLLaMA"
                />
              </div>
            )}
            <div className="grid gap-1.5">
              <Label>单次抓取上限</Label>
              <Input
                type="number"
                value={newLimit}
                onChange={(e) => setNewLimit(e.target.value)}
                min={1}
                max={50}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAddOpen(false)}>
              取消
            </Button>
            <Button onClick={handleCreate} className="bg-ink text-app-surface hover:bg-ink/90">
              保存信源
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 导入 OPML 弹窗 */}
      <Dialog open={opmlOpen} onOpenChange={setOpmlOpen}>
        <DialogContent className="sm:max-w-[520px]">
          <DialogHeader>
            <DialogTitle>批量导入 OPML 订阅源</DialogTitle>
          </DialogHeader>
          <div className="grid gap-2 py-2">
            <Label>粘贴 OPML XML 内容</Label>
            <textarea
              rows={8}
              value={opmlText}
              onChange={(e) => setOpmlText(e.target.value)}
              placeholder='<opml version="2.0"><body><outline text="少数派" xmlUrl="https://sspai.com/feed" /></body></opml>'
              className="w-full rounded-md border border-line bg-app-surface px-3 py-2 font-mono text-[12px] text-ink outline-none placeholder:text-ink-faint focus:border-ink/40"
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpmlOpen(false)}>
              取消
            </Button>
            <Button
              onClick={handleImportOpml}
              disabled={importing || !opmlText.trim()}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {importing && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              开始导入
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
