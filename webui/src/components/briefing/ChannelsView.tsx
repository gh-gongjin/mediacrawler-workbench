import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Loader2, Plus, Send, Trash2 } from 'lucide-react'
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
import type { BriefingChannel, BriefingChannelType } from '@/types/briefing'

const CHANNEL_LABELS: Record<BriefingChannelType, string> = {
  feishu: '飞书群机器人',
  dingtalk: '钉钉群机器人',
  wecom: '企业微信机器人',
}

export function ChannelsView() {
  const queryClient = useQueryClient()
  const [addOpen, setAddOpen] = useState(false)
  const [testingId, setTestingId] = useState<string | null>(null)

  const [name, setName] = useState('')
  const [type, setType] = useState<BriefingChannelType>('feishu')
  const [webhookUrl, setWebhookUrl] = useState('')
  const [secret, setSecret] = useState('')

  const { data: channelsData, isLoading } = useQuery({
    queryKey: ['briefing', 'channels'],
    queryFn: async () => (await briefingApi.listChannels()).data.items,
  })
  const channels = channelsData ?? []

  const handleCreate = async () => {
    try {
      await briefingApi.createChannel({
        name: name.trim(),
        type,
        webhook_url: webhookUrl.trim(),
        secret: secret.trim(),
        enabled: true,
      })
      toast.success('推送渠道已添加')
      setAddOpen(false)
      setName('')
      setWebhookUrl('')
      setSecret('')
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'channels'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '添加渠道失败')
    }
  }

  const handleToggle = async (ch: BriefingChannel, enabled: boolean) => {
    try {
      await briefingApi.updateChannel(ch.id, { enabled })
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'channels'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '更新状态失败')
    }
  }

  const handleTest = async (ch: BriefingChannel) => {
    setTestingId(ch.id)
    try {
      const { data } = await briefingApi.testChannel(ch.id)
      if (data.ok) {
        toast.success(`「${ch.name}」${data.message}`)
      } else {
        toast.error(`「${ch.name}」推送失败：${data.message}`)
      }
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'channels'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '测试推送失败')
    } finally {
      setTestingId(null)
    }
  }

  const handleDelete = async (ch: BriefingChannel) => {
    try {
      await briefingApi.deleteChannel(ch.id)
      toast.success(`已删除渠道「${ch.name}」`)
      void queryClient.invalidateQueries({ queryKey: ['briefing', 'channels'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || '删除失败')
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-3">
        <p className="text-[12.5px] text-ink-muted">
          配置飞书、钉钉或企业微信自定义机器人 Webhook，支持 HMAC-SHA256 加签校验。
        </p>
        <Button size="sm" onClick={() => setAddOpen(true)} className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90">
          <Plus className="h-3.5 w-3.5" />
          新增渠道
        </Button>
      </div>

      {isLoading ? (
        <div className="flex h-40 items-center justify-center text-[13px] text-ink-muted">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          加载渠道中...
        </div>
      ) : channels.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-line bg-app-surface px-6 py-12 text-center">
          <Send className="h-7 w-7 text-ink-muted" />
          <div className="text-[14px] font-medium text-ink">暂未配置群推送渠道</div>
          <p className="text-[12.5px] text-ink-muted">
            添加飞书、钉钉或企业微信机器人后，简报可一键或定时推送到指定工作群。
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {channels.map((ch) => (
            <div
              key={ch.id}
              className="flex flex-col justify-between gap-3 rounded-xl border border-line bg-app-surface p-4"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span
                      className={cn(
                        'h-2 w-2 shrink-0 rounded-full',
                        ch.last_status === 'ok'
                          ? 'bg-good'
                          : ch.last_status === 'error'
                            ? 'bg-bad'
                            : 'bg-ink-faint',
                      )}
                    />
                    <span className="truncate text-[14px] font-medium text-ink">{ch.name}</span>
                  </div>
                  <div className="mt-1.5 flex items-center gap-1.5">
                    <Badge variant="outline" className="text-[11px]">
                      {CHANNEL_LABELS[ch.type]}
                    </Badge>
                    {ch.has_secret && (
                      <Badge variant="outline" className="border-0 bg-good-soft text-[11px] text-good">
                        已加签
                      </Badge>
                    )}
                  </div>
                </div>
                <Switch checked={ch.enabled} onCheckedChange={(checked) => handleToggle(ch, checked)} />
              </div>

              <div className="truncate font-mono text-[11px] text-ink-faint">{ch.webhook_url}</div>

              {ch.last_error && (
                <div className="rounded-md bg-bad-soft px-2.5 py-1.5 text-[11.5px] text-bad">
                  {ch.last_error}
                </div>
              )}

              <div className="flex items-center justify-end gap-1.5 border-t border-line pt-2.5">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => handleTest(ch)}
                  disabled={testingId === ch.id}
                  className="h-7 gap-1 px-2 text-[11.5px]"
                >
                  {testingId === ch.id ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Send className="h-3 w-3" />
                  )}
                  测试推送
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => handleDelete(ch)}
                  className="h-7 px-2 text-ink-muted hover:text-bad"
                >
                  <Trash2 className="h-3 w-3" />
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      <Dialog open={addOpen} onOpenChange={setAddOpen}>
        <DialogContent className="sm:max-w-[460px]">
          <DialogHeader>
            <DialogTitle>新增推送渠道</DialogTitle>
          </DialogHeader>
          <div className="grid gap-3 py-2">
            <div className="grid gap-1.5">
              <Label>渠道名称</Label>
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：选题早报群"
              />
            </div>
            <div className="grid gap-1.5">
              <Label>平台类型</Label>
              <Select value={type} onValueChange={(v) => setType(v as BriefingChannelType)}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="feishu">飞书群机器人</SelectItem>
                  <SelectItem value="dingtalk">钉钉群机器人</SelectItem>
                  <SelectItem value="wecom">企业微信机器人</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="grid gap-1.5">
              <Label>Webhook 地址</Label>
              <Input
                value={webhookUrl}
                onChange={(e) => setWebhookUrl(e.target.value)}
                placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..."
              />
            </div>
            {type !== 'wecom' && (
              <div className="grid gap-1.5">
                <Label>加签密钥（可选，推荐开启）</Label>
                <Input
                  type="password"
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                  placeholder="机器人安全设置中的签名密钥"
                />
              </div>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAddOpen(false)}>
              取消
            </Button>
            <Button onClick={handleCreate} className="bg-ink text-app-surface hover:bg-ink/90">
              保存渠道
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
