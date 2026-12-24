import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  Camera,
  Check,
  Copy,
  ExternalLink,
  Film,
  Loader2,
  Plug,
  Radio,
  Trash2,
  Video,
} from 'lucide-react'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { obsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let idx = 0
  let val = bytes
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024
    idx += 1
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`
}

export function ObsControlPanel() {
  const queryClient = useQueryClient()
  const { data: status, isLoading } = useQuery({
    queryKey: ['obsStatus'],
    queryFn: async () => (await obsApi.status()).data,
    refetchInterval: 3000,
  })

  const [host, setHost] = useState('127.0.0.1')
  const [port, setPort] = useState(4455)
  const [password, setPassword] = useState('')
  const [autoImport, setAutoImport] = useState(true)
  const [danmakuReplay, setDanmakuReplay] = useState(false)
  const [threshold, setThreshold] = useState(20)
  const [keywordsText, setKeywordsText] = useState('高能, 名场面, 666')
  const [cooldown, setCooldown] = useState(60)
  const [initialized, setInitialized] = useState(false)

  // 浏览器源叠加层参数生成器
  const [overlayFontSize, setOverlayFontSize] = useState('22')
  const [overlayAlign, setOverlayAlign] = useState('left')
  const [copiedKey, setCopiedKey] = useState<string | null>(null)

  useEffect(() => {
    if (!status?.settings || initialized) return
    setHost(status.settings.host)
    setPort(status.settings.port)
    setPassword(status.settings.password)
    setAutoImport(status.settings.auto_import_recordings)
    setDanmakuReplay(status.settings.danmaku_replay_enabled)
    setThreshold(status.settings.danmaku_replay_threshold)
    setKeywordsText((status.settings.danmaku_replay_keywords || []).join(', '))
    setCooldown(status.settings.danmaku_replay_cooldown_sec)
    setInitialized(true)
  }, [status, initialized])

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['obsStatus'] })
  }

  const saveSettingsMutation = useMutation({
    mutationFn: async () => {
      const keywords = keywordsText
        .split(/[,，\n]/)
        .map((s) => s.trim())
        .filter(Boolean)
      return (
        await obsApi.saveSettings({
          host: host.trim() || '127.0.0.1',
          port: Math.max(1, Math.min(65535, Number(port) || 4455)),
          password,
          auto_import_recordings: autoImport,
          danmaku_replay_enabled: danmakuReplay,
          danmaku_replay_threshold: Math.max(3, Number(threshold) || 20),
          danmaku_replay_keywords: keywords,
          danmaku_replay_cooldown_sec: Math.max(10, Number(cooldown) || 60),
        })
      ).data
    },
    onSuccess: () => {
      invalidate()
      toast.success('OBS 联动配置已保存')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const connectMutation = useMutation({
    mutationFn: async () => {
      if (status?.connected || status?.settings.enabled) {
        return (await obsApi.disconnect()).data
      }
      await saveSettingsMutation.mutateAsync()
      return (await obsApi.connect()).data
    },
    onSuccess: (data) => {
      invalidate()
      if (data.connected) toast.success('已连接到 OBS Studio')
      else if (data.last_error) toast.error(`连接失败：${data.last_error}`)
      else toast.success('已断开 OBS 连接')
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const actionMutation = useMutation({
    mutationFn: async (
      fn: () => Promise<unknown>,
    ) => {
      await fn()
    },
    onSuccess: () => invalidate(),
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const baseOrigin = useMemo(() => {
    if (typeof window === 'undefined') return 'http://127.0.0.1:8080'
    return window.location.origin
  }, [])

  const overlayUrls = useMemo(() => {
    const query = `fontSize=${encodeURIComponent(overlayFontSize)}&align=${encodeURIComponent(overlayAlign)}`
    return [
      {
        key: 'danmaku',
        title: '透明弹幕叠加层',
        desc: '自动聚合当前直播间实时弹幕，支持平台徽章与昵称高亮',
        url: `${baseOrigin}/#/overlay/danmaku?${query}`,
      },
      {
        key: 'subtitle',
        title: '实时直播字幕叠加层',
        desc: '自动读取当前录制会话的 AI 实时识别与翻译字幕',
        url: `${baseOrigin}/#/overlay/subtitle?${query}&align=center`,
      },
      {
        key: 'lyrics',
        title: '透明音乐歌词叠加层',
        desc: '同步当前音乐播放器正在播放的歌曲、双语歌词与下一句预告',
        url: `${baseOrigin}/#/overlay/lyrics?${query}&align=center`,
      },
    ]
  }, [baseOrigin, overlayFontSize, overlayAlign])

  const copyUrl = async (key: string, url: string) => {
    try {
      await navigator.clipboard.writeText(url)
      setCopiedKey(key)
      toast.success('已复制 OBS 浏览器源地址')
      window.setTimeout(() => setCopiedKey(null), 1800)
    } catch {
      toast.error('复制失败，请手动复制输入框内容')
    }
  }

  return (
    <div className="panel space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
        <div>
          <div className="flex items-center gap-2">
            <Video className="h-4 w-4 text-ink" />
            <h2 className="text-[14px] font-semibold text-ink">
              OBS Studio 联动与浏览器源
            </h2>
            {isLoading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-muted" />
            ) : status?.connected ? (
              <span className="rounded border border-good/20 bg-good-soft px-2 py-0.5 text-[11px] font-medium text-good">
                已连接{status.obs_version ? ` v${status.obs_version}` : ''}
              </span>
            ) : (
              <span className="rounded border border-line bg-app-surface-2 px-2 py-0.5 text-[11px] text-ink-muted">
                未连接
              </span>
            )}
          </div>
          <p className="mt-0.5 text-[12px] text-ink-muted">
            连接 OBS 内置 WebSocket（默认端口 4455），实现远程导播、高光回放自动入库及透明弹幕/字幕/歌词叠加层。
          </p>
        </div>

        <button
          type="button"
          disabled={connectMutation.isPending}
          onClick={() => connectMutation.mutate()}
          className={
            status?.connected || status?.settings.enabled
              ? 'inline-flex items-center gap-1.5 rounded-md border border-line bg-app-surface-2 px-3 py-1.5 text-[12px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-50'
              : 'inline-flex items-center gap-1.5 rounded-md bg-ink px-3 py-1.5 text-[12px] font-medium text-app-surface disabled:opacity-50'
          }
        >
          <Plug className="h-3.5 w-3.5" />
          {status?.connected
            ? '断开 OBS'
            : status?.settings.enabled
              ? '停止重连'
              : '连接 OBS'}
        </button>
      </div>

      {status?.last_error && !status.connected ? (
        <div className="rounded-md border border-bad/25 bg-bad-soft px-3 py-2 text-[12px] text-bad">
          连接提示：{status.last_error}
        </div>
      ) : null}

      {/* 连接参数 */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-ink-secondary">
            主机地址
          </span>
          <input
            type="text"
            value={host}
            onChange={(e) => setHost(e.target.value)}
            className="w-full rounded-md border border-line bg-app-surface-2 px-2.5 py-1.5 text-[12.5px] text-ink outline-none focus:border-ink"
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-ink-secondary">
            WebSocket 端口
          </span>
          <input
            type="number"
            min={1}
            max={65535}
            value={port}
            onChange={(e) => setPort(Number(e.target.value) || 4455)}
            className="w-full rounded-md border border-line bg-app-surface-2 px-2.5 py-1.5 text-[12.5px] text-ink outline-none focus:border-ink"
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-ink-secondary">
            WebSocket 密码（未设留空）
          </span>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="选填"
            className="w-full rounded-md border border-line bg-app-surface-2 px-2.5 py-1.5 text-[12.5px] text-ink outline-none focus:border-ink"
          />
        </label>
        <div className="flex items-end">
          <button
            type="button"
            disabled={saveSettingsMutation.isPending}
            onClick={() => saveSettingsMutation.mutate()}
            className="w-full rounded-md border border-line bg-app-surface-2 px-3 py-1.5 text-[12.5px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-50"
          >
            {saveSettingsMutation.isPending ? '保存中…' : '保存配置'}
          </button>
        </div>
      </div>

      {/* 实时导播控制 */}
      <div className="rounded-lg border border-line bg-app-surface-2 p-3">
        <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
          <span className="text-[12.5px] font-medium text-ink">
            实时导播控制
          </span>
          {status?.connected && (status.scenes?.length ?? 0) > 0 ? (
            <div className="flex items-center gap-2">
              <span className="text-[11.5px] text-ink-muted">当前场景</span>
              <Select
                value={status.current_scene || status.scenes[0]}
                onValueChange={(val) =>
                  actionMutation.mutate(() => obsApi.switchScene(val))
                }
              >
                <SelectTrigger className="h-7 w-[180px] bg-app-surface text-[12px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {status.scenes.map((scene) => (
                    <SelectItem key={scene} value={scene}>
                      {scene}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          ) : null}
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={!status?.connected || actionMutation.isPending}
            onClick={() =>
              actionMutation.mutate(() =>
                obsApi.controlStream(status?.streaming ? 'stop' : 'start'),
              )
            }
            className={
              status?.streaming
                ? 'inline-flex items-center gap-1.5 rounded-md border border-bad/30 bg-bad-soft px-3 py-1.5 text-[12px] font-medium text-bad disabled:opacity-40'
                : 'inline-flex items-center gap-1.5 rounded-md border border-line bg-app-surface px-3 py-1.5 text-[12px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-40'
            }
          >
            <Radio className="h-3.5 w-3.5" />
            {status?.streaming ? '停止推流' : '开始推流'}
          </button>

          <button
            type="button"
            disabled={!status?.connected || actionMutation.isPending}
            onClick={() =>
              actionMutation.mutate(() =>
                obsApi.controlRecord(status?.recording ? 'stop' : 'start'),
              )
            }
            className={
              status?.recording
                ? 'inline-flex items-center gap-1.5 rounded-md border border-bad/30 bg-bad-soft px-3 py-1.5 text-[12px] font-medium text-bad disabled:opacity-40'
                : 'inline-flex items-center gap-1.5 rounded-md border border-line bg-app-surface px-3 py-1.5 text-[12px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-40'
            }
          >
            <Film className="h-3.5 w-3.5" />
            {status?.recording ? '停止录制' : '开始录制'}
          </button>

          <button
            type="button"
            disabled={!status?.connected || actionMutation.isPending}
            onClick={() =>
              actionMutation.mutate(() =>
                obsApi.controlReplayBuffer(
                  status?.replay_buffer_active ? 'stop' : 'start',
                ),
              )
            }
            className={
              status?.replay_buffer_active
                ? 'inline-flex items-center gap-1.5 rounded-md border border-good/30 bg-good-soft px-3 py-1.5 text-[12px] font-medium text-good disabled:opacity-40'
                : 'inline-flex items-center gap-1.5 rounded-md border border-line bg-app-surface px-3 py-1.5 text-[12px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-40'
            }
          >
            {status?.replay_buffer_active ? '回放缓存运行中（点击停止）' : '开启回放缓存'}
          </button>

          <button
            type="button"
            disabled={
              !status?.connected ||
              !status?.replay_buffer_active ||
              actionMutation.isPending
            }
            onClick={() =>
              actionMutation.mutate(async () => {
                await obsApi.controlReplayBuffer('save')
                toast.success('已触发 OBS 保存高光回放')
              })
            }
            className="inline-flex items-center gap-1.5 rounded-md bg-ink px-3 py-1.5 text-[12px] font-medium text-app-surface disabled:opacity-40"
          >
            <Camera className="h-3.5 w-3.5" />
            一键保存高光回放
          </button>
        </div>
      </div>

      {/* 自动化联动规则 */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <label className="flex items-start gap-2.5 rounded-lg border border-line bg-app-surface-2 p-3">
          <input
            type="checkbox"
            checked={autoImport}
            onChange={(e) => setAutoImport(e.target.checked)}
            className="mt-0.5 h-4 w-4 rounded border-line"
          />
          <div>
            <div className="text-[12.5px] font-medium text-ink">
              录屏与回放自动导入素材库
            </div>
            <div className="mt-0.5 text-[11.5px] text-ink-muted">
              OBS 停止录制或保存回放缓存后，自动加入「素材库」（打标 OBS回放/OBS录屏），可直接送去高光燃剪、加字幕或发布。
            </div>
          </div>
        </label>

        <div className="rounded-lg border border-line bg-app-surface-2 p-3">
          <label className="flex items-start gap-2.5">
            <input
              type="checkbox"
              checked={danmakuReplay}
              onChange={(e) => setDanmakuReplay(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-line"
            />
            <div>
              <div className="text-[12.5px] font-medium text-ink">
                弹幕高能自动保存回放缓存
              </div>
              <div className="mt-0.5 text-[11.5px] text-ink-muted">
                10 秒内弹幕数达到阈值或命中关键词时自动抓拍回放（需 OBS 开启回放缓存）。
              </div>
            </div>
          </label>
          {danmakuReplay ? (
            <div className="mt-2.5 grid grid-cols-3 gap-2">
              <label className="block">
                <span className="text-[11px] text-ink-muted">10秒阈值(条)</span>
                <input
                  type="number"
                  min={3}
                  max={500}
                  value={threshold}
                  onChange={(e) => setThreshold(Number(e.target.value) || 20)}
                  className="mt-0.5 w-full rounded border border-line bg-app-surface px-2 py-1 text-[12px] text-ink"
                />
              </label>
              <label className="block">
                <span className="text-[11px] text-ink-muted">冷却(秒)</span>
                <input
                  type="number"
                  min={10}
                  max={3600}
                  value={cooldown}
                  onChange={(e) => setCooldown(Number(e.target.value) || 60)}
                  className="mt-0.5 w-full rounded border border-line bg-app-surface px-2 py-1 text-[12px] text-ink"
                />
              </label>
              <label className="block">
                <span className="text-[11px] text-ink-muted">关键词(逗号分隔)</span>
                <input
                  type="text"
                  value={keywordsText}
                  onChange={(e) => setKeywordsText(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line bg-app-surface px-2 py-1 text-[12px] text-ink"
                />
              </label>
            </div>
          ) : null}
        </div>
      </div>

      {/* OBS 浏览器源地址生成器 */}
      <div className="rounded-lg border border-line bg-app-surface-2 p-3">
        <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-[12.5px] font-medium text-ink">
              OBS 透明浏览器源（Browser Source）
            </div>
            <div className="text-[11.5px] text-ink-muted">
              在 OBS 中添加「浏览器」来源并粘贴下方地址，背景自动透明，无需额外安装弹幕姬。
            </div>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-[11.5px] text-ink-muted">字号</span>
            <Select value={overlayFontSize} onValueChange={setOverlayFontSize}>
              <SelectTrigger className="h-7 w-[88px] bg-app-surface text-[12px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="16">16px</SelectItem>
                <SelectItem value="20">20px</SelectItem>
                <SelectItem value="22">22px</SelectItem>
                <SelectItem value="28">28px</SelectItem>
                <SelectItem value="36">36px</SelectItem>
              </SelectContent>
            </Select>
            <span className="text-[11.5px] text-ink-muted">对齐</span>
            <Select value={overlayAlign} onValueChange={setOverlayAlign}>
              <SelectTrigger className="h-7 w-[88px] bg-app-surface text-[12px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="left">居左</SelectItem>
                <SelectItem value="center">居中</SelectItem>
                <SelectItem value="right">居右</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-3">
          {overlayUrls.map((item) => (
            <div
              key={item.key}
              className="flex flex-col justify-between rounded-md border border-line bg-app-surface p-2.5"
            >
              <div>
                <div className="text-[12.5px] font-medium text-ink">
                  {item.title}
                </div>
                <div className="mt-0.5 text-[11px] text-ink-muted">
                  {item.desc}
                </div>
                <input
                  readOnly
                  value={item.url}
                  onFocus={(e) => e.currentTarget.select()}
                  className="mt-2 w-full rounded border border-line bg-app-surface-2 px-2 py-1 font-mono text-[11px] text-ink-secondary"
                />
              </div>
              <div className="mt-2 flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => void copyUrl(item.key, item.url)}
                  className="inline-flex flex-1 items-center justify-center gap-1 rounded border border-line bg-app-surface-2 px-2 py-1 text-[11.5px] font-medium text-ink hover:bg-app-surface-3"
                >
                  {copiedKey === item.key ? (
                    <>
                      <Check className="h-3 w-3 text-good" />
                      已复制
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" />
                      复制地址
                    </>
                  )}
                </button>
                <a
                  href={`${item.url}&bg=dark`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 rounded border border-line bg-app-surface-2 px-2 py-1 text-[11.5px] text-ink-secondary hover:text-ink"
                >
                  <ExternalLink className="h-3 w-3" />
                  预览
                </a>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* 最近自动入库记录 */}
      {(status?.recent_records?.length ?? 0) > 0 ? (
        <div className="rounded-lg border border-line bg-app-surface-2 p-3">
          <div className="mb-2 text-[12.5px] font-medium text-ink">
            最近自动入库的 OBS 录屏与回放（{status!.recent_records.length}）
          </div>
          <div className="max-h-44 space-y-1.5 overflow-y-auto">
            {status!.recent_records.map((rec) => (
              <div
                key={rec.id}
                className="flex items-center justify-between gap-2 rounded border border-line bg-app-surface px-2.5 py-1.5 text-[12px]"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="rounded bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] font-medium text-ink-secondary">
                      {rec.kind === 'replay' ? '高光回放' : '录屏'}
                    </span>
                    <span className="truncate font-medium text-ink">
                      {rec.title}
                    </span>
                    <span className="shrink-0 text-[11px] text-ink-muted">
                      {formatBytes(rec.size)}
                    </span>
                  </div>
                  <div className="mt-0.5 truncate font-mono text-[10.5px] text-ink-muted">
                    {rec.path}
                  </div>
                </div>
                <button
                  type="button"
                  title="移除记录"
                  onClick={() =>
                    actionMutation.mutate(() => obsApi.removeRecord(rec.id))
                  }
                  className="rounded p-1 text-ink-muted hover:bg-app-surface-3 hover:text-bad"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  )
}
