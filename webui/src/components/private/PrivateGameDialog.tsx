import { useMemo, useRef, useState } from 'react'
import { ExternalLink, Gamepad2, Maximize2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

interface PrivateGameDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  gameUrl: string
  gameKind?: string
  playerScriptUrl?: string
}

function sanitizeExternalUrl(rawValue?: string): string {
  const raw = String(rawValue || '').trim()
  if (!raw) return ''
  try {
    const parsed = new URL(raw)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return ''
    if (typeof window !== 'undefined' && parsed.origin === window.location.origin) {
      return ''
    }
    return parsed.toString()
  } catch {
    return ''
  }
}

export function PrivateGameDialog({
  open,
  onOpenChange,
  title,
  gameUrl,
  gameKind,
  playerScriptUrl,
}: PrivateGameDialogProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const [showKeypad, setShowKeypad] = useState(false)

  const safeGameUrl = sanitizeExternalUrl(gameUrl)
  const safePlayerUrl = sanitizeExternalUrl(playerScriptUrl)
  const isFlash =
    Boolean(safeGameUrl) && (gameKind === 'flash' || /\.swf(\?|$)/i.test(safeGameUrl))

  const ruffleSrcDoc = useMemo(() => {
    if (!isFlash || !safeGameUrl || !safePlayerUrl) return ''
    const escapedPlayer = JSON.stringify(safePlayerUrl).replace(/</g, '\\u003c')
    const escapedGame = JSON.stringify(safeGameUrl).replace(/</g, '\\u003c')
    const safeScriptSrc = safePlayerUrl
      .replace(/&/g, '&amp;')
      .replace(/"/g, '&quot;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
    return `<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width,initial-scale=1" />
    <style>
      html, body { margin: 0; padding: 0; width: 100%; height: 100%; background: #000; overflow: hidden; }
      #player-root { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; }
      ruffle-player { width: 100% !important; height: 100% !important; }
      .msg { color: #ccc; font: 13px/1.6 system-ui, sans-serif; padding: 16px; text-align: center; }
    </style>
    <script src="${safeScriptSrc}"></script>
  </head>
  <body>
    <div id="player-root"><div class="msg">正在加载 Ruffle Flash 模拟器...</div></div>
    <script>
      (function () {
        var root = document.getElementById('player-root');
        var gameUrl = ${escapedGame};
        var scriptUrl = ${escapedPlayer};
        function showErr(text) {
          root.textContent = '';
          var box = document.createElement('div');
          box.className = 'msg';
          box.textContent = String(text);
          root.appendChild(box);
        }
        try {
          if (!window.RufflePlayer) {
            showErr('无法加载模拟器脚本（' + scriptUrl + '），请确认网络或代理后重试，或点击右上角「新窗口」。');
            return;
          }
          var ruffle = window.RufflePlayer.newest();
          var player = ruffle.createPlayer();
          player.style.width = '100%';
          player.style.height = '100%';
          root.innerHTML = '';
          root.appendChild(player);
          player.load({ url: gameUrl, autoplay: 'on', unmuteOverlay: 'visible' });
        } catch (err) {
          showErr('Flash 启动失败：' + (err && err.message ? err.message : String(err)));
        }
      })();
    </script>
  </body>
</html>`
  }, [isFlash, safeGameUrl, safePlayerUrl])

  const dispatchVirtualKey = (key: string, type: 'keydown' | 'keyup') => {
    try {
      const win = iframeRef.current?.contentWindow
      if (!win) return
      win.focus()
      win.dispatchEvent(new KeyboardEvent(type, { key, bubbles: true, cancelable: true }))
      win.document?.dispatchEvent(
        new KeyboardEvent(type, { key, bubbles: true, cancelable: true }),
      )
    } catch {
      // Cross-origin iframe prevents synthetic KeyboardEvent injection
    }
  }

  const handleFullscreen = () => {
    const el = containerRef.current
    if (!el) return
    if (document.fullscreenElement) {
      void document.exitFullscreen()
    } else {
      void el.requestFullscreen?.()
    }
  }

  const renderKey = (label: string, keyName: string) => (
    <button
      type="button"
      onPointerDown={() => dispatchVirtualKey(keyName, 'keydown')}
      onPointerUp={() => dispatchVirtualKey(keyName, 'keyup')}
      onPointerLeave={() => dispatchVirtualKey(keyName, 'keyup')}
      className="flex h-9 min-w-[40px] select-none items-center justify-center rounded border border-line bg-app-surface px-2.5 text-[12px] font-medium text-ink active:bg-ink active:text-app-surface"
    >
      {label}
    </button>
  )

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[calc(100vw-1rem)] max-w-5xl border-line bg-app-surface p-3 text-ink sm:p-6">
        <DialogHeader>
          <div className="flex flex-wrap items-center justify-between gap-2 pr-6">
            <div className="min-w-0">
              <DialogTitle className="flex items-center gap-2 text-[15px]">
                <Gamepad2 className="h-4 w-4 shrink-0 text-ink-muted" />
                <span className="truncate">{title || '网页在线游戏'}</span>
              </DialogTitle>
              <DialogDescription className="text-[11.5px] text-ink-muted">
                HTML5/Flash 沙箱运行 · 若黑屏或加载缓慢可点右上角「新窗口」直接游玩（海外游戏需设备可直连或开启代理）
              </DialogDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setShowKeypad((v) => !v)}
                className={cn(showKeypad && 'border-ink bg-app-surface-2')}
              >
                虚拟按键：{showKeypad ? '开' : '关'}
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={handleFullscreen}>
                <Maximize2 className="mr-1.5 h-3.5 w-3.5" />
                全屏
              </Button>
              {safeGameUrl && (
                <a
                  href={safeGameUrl}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="inline-flex h-8 items-center gap-1 rounded-md border border-line bg-app-surface px-2.5 text-[12px] text-ink hover:bg-app-surface-2"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  新窗口
                </a>
              )}
            </div>
          </div>
        </DialogHeader>

        <div ref={containerRef} className="space-y-3 bg-app-surface">
          {!safeGameUrl ? (
            <div className="flex h-[50vh] items-center justify-center rounded-md border border-line bg-app-surface-2 px-4 text-center text-[12.5px] text-ink-muted">
              {gameUrl ? '已拦截不安全或同源的游戏地址（仅允许外部 http/https 页面）' : '暂无可用的游戏页面地址'}
            </div>
          ) : isFlash ? (
            safePlayerUrl ? (
              <iframe
                ref={iframeRef}
                srcDoc={ruffleSrcDoc}
                title={title || 'Flash Game'}
                sandbox="allow-scripts allow-pointer-lock"
                allow="autoplay; fullscreen; gamepad; pointer-lock"
                allowFullScreen
                className="h-[65dvh] w-full rounded-md border border-line bg-black sm:h-[70vh]"
              />
            ) : (
              <div className="flex h-[50vh] flex-col items-center justify-center gap-3 rounded-md border border-line bg-app-surface-2 px-4 text-center text-[12.5px] text-ink-muted">
                <span>该 Flash 游戏（.swf）缺少 Ruffle 模拟器脚本，无法在页面内直接嵌入运行（直接打开会触发文件下载）。</span>
                <a
                  href={safeGameUrl}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="inline-flex h-8 items-center gap-1 rounded-md border border-line bg-app-surface px-3 text-[12px] font-medium text-ink hover:bg-app-surface-3"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  新窗口打开
                </a>
              </div>
            )
          ) : (
            <iframe
              ref={iframeRef}
              src={safeGameUrl}
              title={title || 'HTML5 Game'}
              sandbox="allow-scripts allow-same-origin allow-pointer-lock allow-forms allow-modals allow-popups"
              allow="autoplay; fullscreen; gamepad; pointer-lock"
              allowFullScreen
              className="h-[65dvh] w-full rounded-md border border-line bg-black sm:h-[70vh]"
            />
          )}

          {showKeypad && (
            <div className="flex flex-wrap items-center justify-between gap-4 rounded-md border border-line bg-app-surface-2 px-4 py-2.5">
              <div className="flex items-center gap-1.5">
                {renderKey('←', 'ArrowLeft')}
                <div className="flex flex-col gap-1">
                  {renderKey('↑', 'ArrowUp')}
                  {renderKey('↓', 'ArrowDown')}
                </div>
                {renderKey('→', 'ArrowRight')}
              </div>
              <div className="flex items-center gap-2">
                {renderKey('Z (确认)', 'z')}
                {renderKey('X (取消)', 'x')}
                {renderKey('Space', ' ')}
                {renderKey('Enter', 'Enter')}
              </div>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
