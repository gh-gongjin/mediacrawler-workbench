import { useEffect, useState } from 'react'
import QRCode from 'qrcode'
import {
  Check,
  Copy,
  Globe,
  Loader2,
  Power,
  RefreshCw,
  ShieldAlert,
  Smartphone,
  Wifi,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { getApiErrorMessage } from '@/lib/apiError'
import { sourcePluginsApi, type MobileTunnelStatus } from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'

interface PrivateMobileAccessDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  hasPin: boolean
}

export function PrivateMobileAccessDialog({
  open,
  onOpenChange,
  hasPin,
}: PrivateMobileAccessDialogProps) {
  const [mode, setMode] = useState<'tunnel' | 'lan'>('tunnel')
  const [loadingLan, setLoadingLan] = useState(false)
  const [urls, setUrls] = useState<string[]>([])
  const [mdnsUrl, setMdnsUrl] = useState('')
  const [mdnsDisplay, setMdnsDisplay] = useState('')
  const [selectedLanUrl, setSelectedLanUrl] = useState('')

  const [tunnel, setTunnel] = useState<MobileTunnelStatus | null>(null)
  const [startingTunnel, setStartingTunnel] = useState(false)
  const [stoppingTunnel, setStoppingTunnel] = useState(false)

  const [qrDataUrl, setQrDataUrl] = useState('')
  const [copied, setCopied] = useState(false)

  const activeUrl = mode === 'tunnel' ? tunnel?.public_url || '' : selectedLanUrl

  const fetchLanAccess = async () => {
    setLoadingLan(true)
    try {
      const res = await sourcePluginsApi.getLanAccess()
      const list = res.urls.length > 0 ? res.urls : [res.primary_url]
      setUrls(list)
      setMdnsUrl(res.mdns_url || '')
      setMdnsDisplay(res.mdns_display || '')
      setSelectedLanUrl(res.primary_url || list[0] || '')
    } catch (err) {
      toast.error(`获取局域网地址失败：${getApiErrorMessage(err)}`)
    } finally {
      setLoadingLan(false)
    }
  }

  const fetchTunnelStatus = async () => {
    try {
      const st = await sourcePluginsApi.getMobileTunnel()
      setTunnel(st)
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    if (open) {
      void fetchTunnelStatus()
      void fetchLanAccess()
    }
  }, [open])

  useEffect(() => {
    if (!activeUrl) {
      setQrDataUrl('')
      return
    }
    let cancelled = false
    QRCode.toDataURL(activeUrl, {
      width: 224,
      margin: 2,
      color: { dark: '#111827', light: '#FFFFFF' },
    })
      .then((dataUrl) => {
        if (!cancelled) setQrDataUrl(dataUrl)
      })
      .catch(() => {
        if (!cancelled) setQrDataUrl('')
      })
    return () => {
      cancelled = true
    }
  }, [activeUrl])

  const handleStartTunnel = async () => {
    setStartingTunnel(true)
    try {
      const st = await sourcePluginsApi.startMobileTunnel()
      setTunnel(st)
      if (st.status === 'running' && st.public_url) {
        toast.success('外网 HTTPS 隧道已开启，手机 4G/5G 可直接扫码访问')
      } else if (st.error) {
        toast.error(st.error)
      }
    } catch (err) {
      toast.error(`开启外网隧道失败：${getApiErrorMessage(err)}`)
    } finally {
      setStartingTunnel(false)
    }
  }

  const handleStopTunnel = async () => {
    setStoppingTunnel(true)
    try {
      const st = await sourcePluginsApi.stopMobileTunnel()
      setTunnel(st)
      toast.success('已关闭外网访问隧道')
    } catch (err) {
      toast.error(`关闭外网隧道失败：${getApiErrorMessage(err)}`)
    } finally {
      setStoppingTunnel(false)
    }
  }

  const handleCopy = async () => {
    if (!activeUrl) return
    try {
      await navigator.clipboard.writeText(activeUrl)
      setCopied(true)
      toast.success('已复制手机访问链接')
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      toast.error('复制失败，请手动选中链接复制')
    }
  }

  const tunnelRunning = tunnel?.status === 'running' && Boolean(tunnel.public_url)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md border-line bg-app-surface text-ink">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            <Smartphone className="h-4 w-4" />
            手机扫码访问「私密内容」
          </DialogTitle>
          <DialogDescription className="text-[12px] text-ink-muted">
            支持外网 4G/5G 一键 HTTPS 穿透，或同 Wi-Fi 局域网直连阅读。
          </DialogDescription>
        </DialogHeader>

        {/* 模式切换 */}
        <div className="grid grid-cols-2 gap-1.5 rounded-lg border border-line bg-app-surface-2 p-1">
          <button
            type="button"
            onClick={() => setMode('tunnel')}
            className={cn(
              'flex h-8 items-center justify-center gap-1.5 rounded-md text-[12px] font-medium transition-colors',
              mode === 'tunnel' ? 'bg-ink text-app-surface' : 'text-ink-secondary hover:text-ink',
            )}
          >
            <Globe className="h-3.5 w-3.5" />
            <span>外网 4G/5G 穿透</span>
            {tunnelRunning && (
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" title="外网隧道运行中" />
            )}
          </button>
          <button
            type="button"
            onClick={() => setMode('lan')}
            className={cn(
              'flex h-8 items-center justify-center gap-1.5 rounded-md text-[12px] font-medium transition-colors',
              mode === 'lan' ? 'bg-ink text-app-surface' : 'text-ink-secondary hover:text-ink',
            )}
          >
            <Wifi className="h-3.5 w-3.5" />
            <span>局域网 Wi-Fi</span>
          </button>
        </div>

        {mode === 'tunnel' ? (
          <div className="space-y-3.5">
            {!hasPin && (
              <div className="flex items-start gap-2 rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-[11.5px] text-warn">
                <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  当前未设置 PIN 锁。访问链接已内置一次性访问令牌，请勿将二维码或链接转发给他人；不用时及时关闭隧道。
                </span>
              </div>
            )}

            {tunnelRunning ? (
              <div className="flex flex-col items-center justify-center rounded-lg border border-line bg-app-surface-2 p-4">
                <div className="mb-2.5 flex w-full items-center justify-between text-[11.5px]">
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-good-soft px-2 py-0.5 font-medium text-good">
                    <span className="h-1.5 w-1.5 rounded-full bg-current" />
                    外网 HTTPS 隧道运行中
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={stoppingTunnel}
                    onClick={() => void handleStopTunnel()}
                    className="h-7 px-2 text-[11px] text-bad hover:text-bad"
                  >
                    {stoppingTunnel ? (
                      <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                    ) : (
                      <Power className="mr-1 h-3 w-3" />
                    )}
                    关闭隧道
                  </Button>
                </div>

                {qrDataUrl ? (
                  <img
                    src={qrDataUrl}
                    alt="外网手机访问二维码"
                    className="h-52 w-52 rounded-md border border-line bg-white p-1.5"
                  />
                ) : (
                  <div className="flex h-52 w-52 items-center justify-center rounded-md border border-line bg-app-surface text-[12px] text-ink-muted">
                    二维码生成中...
                  </div>
                )}

                <div className="mt-3 flex w-full items-center gap-1.5">
                  <code className="min-w-0 flex-1 truncate rounded border border-line bg-app-surface px-2.5 py-1.5 text-[11.5px] text-ink">
                    {tunnel.public_url}
                  </code>
                  <Button variant="outline" size="sm" onClick={() => void handleCopy()} className="h-8 shrink-0">
                    {copied ? <Check className="h-3.5 w-3.5 text-good" /> : <Copy className="h-3.5 w-3.5" />}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center space-y-3 rounded-lg border border-line bg-app-surface-2 p-5 text-center">
                <Globe className="h-9 w-9 text-ink-muted" />
                <div className="space-y-1">
                  <div className="text-[13px] font-semibold text-ink">
                    一键生成外网 HTTPS 访问二维码
                  </div>
                  <div className="text-[11.5px] leading-relaxed text-ink-muted">
                    无需公网 IP、无需配置路由器或防火墙，通过 Cloudflare 加密隧道直连本机，手机 4G/5G 流量扫码即可阅读。
                  </div>
                </div>

                {tunnel?.error && (
                  <div className="w-full rounded-md border border-bad/30 bg-bad-soft px-3 py-2 text-left text-[11px] text-bad">
                    {tunnel.error}
                  </div>
                )}

                <Button
                  disabled={startingTunnel}
                  onClick={() => void handleStartTunnel()}
                  className="w-full bg-ink text-app-surface hover:bg-ink/90"
                >
                  {startingTunnel ? (
                    <>
                      <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                      {tunnel?.binary_ready ? '正在建立外网 HTTPS 隧道...' : '首次自动下载隧道组件并启动...'}
                    </>
                  ) : (
                    <>
                      <Globe className="mr-1.5 h-3.5 w-3.5" />
                      一键开启外网访问
                    </>
                  )}
                </Button>

                {!tunnel?.binary_ready && (
                  <div className="text-[11px] text-ink-muted">
                    首次开启会自动下载官方 cloudflared 组件（约 35MB，自动复用当前全局代理）。
                  </div>
                )}
              </div>
            )}

            <div className="space-y-1 rounded-md border border-line bg-app-surface-2 px-3 py-2 text-[11px] leading-relaxed text-ink-muted">
              <div>• 关闭本弹窗不会断开隧道；电脑程序关闭或点击「关闭隧道」后链接立即失效。</div>
              <div>• 手机浏览器打开后可选择「添加到主屏幕」，获得全屏 App 阅读体验。</div>
            </div>
          </div>
        ) : loadingLan ? (
          <div className="flex items-center justify-center py-10 text-[12px] text-ink-muted">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            正在获取本机局域网地址...
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex flex-col items-center justify-center rounded-lg border border-line bg-app-surface-2 p-4">
              {qrDataUrl ? (
                <img
                  src={qrDataUrl}
                  alt="手机访问二维码"
                  className="h-52 w-52 rounded-md border border-line bg-white p-1.5"
                />
              ) : (
                <div className="flex h-52 w-52 items-center justify-center rounded-md border border-line bg-app-surface text-[12px] text-ink-muted">
                  二维码生成失败
                </div>
              )}
              <div className="mt-3 flex w-full items-center gap-1.5">
                <code className="min-w-0 flex-1 truncate rounded border border-line bg-app-surface px-2.5 py-1.5 text-[11.5px] text-ink">
                  {selectedLanUrl}
                </code>
                <Button variant="outline" size="sm" onClick={() => void handleCopy()} className="h-8 shrink-0">
                  {copied ? <Check className="h-3.5 w-3.5 text-good" /> : <Copy className="h-3.5 w-3.5" />}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void fetchLanAccess()}
                  title="刷新局域网地址"
                  className="h-8 shrink-0"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>

            {urls.length > 1 && (
              <div className="space-y-1.5">
                <div className="text-[11.5px] font-medium text-ink-muted">
                  检测到多个网卡地址（如多 Wi-Fi / 虚拟网卡 / Tailscale），可切换：
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {urls.map((u) => {
                    const hostLabel = u.replace(/^https?:\/\//, '').replace(/[/?#].*$/, '')
                    const label =
                      mdnsUrl && u === mdnsUrl
                        ? `${mdnsDisplay || hostLabel} · 固定域名`
                        : hostLabel
                    return (
                      <button
                        key={u}
                        type="button"
                        onClick={() => setSelectedLanUrl(u)}
                        className={cn(
                          'rounded px-2 py-1 text-[11px] font-medium',
                          selectedLanUrl === u
                            ? 'bg-ink text-app-surface'
                            : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
                        )}
                      >
                        {label}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            <div className="space-y-1 rounded-md border border-line bg-app-surface-2 px-3 py-2.5 text-[11.5px] leading-relaxed text-ink-muted">
              <div>• 需手机与电脑在同一 Wi-Fi 网段，且 Windows 防火墙放行当前端口。</div>
              <div>
                • 若局域网 IP 经常变化，可切换到「.local 固定域名」扫码添加到桌面（iOS / Windows / 新版 Android 均支持）。
              </div>
              <div>
                • 隐私提示：访问链接已内置本机访问令牌，扫码即可免密进入，令牌等同密码，请勿外传；PIN 锁仅对当前浏览器本机有效。
              </div>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
