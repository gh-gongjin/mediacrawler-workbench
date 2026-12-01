/**
 * 跨平台视频全屏控制器（兼容 Chrome / Safari / macOS Tauri WKWebView）
 * 优先调用原生 Fullscreen API / WebKit Video Fullscreen API；
 * 当宿主 WebView 限制原生全屏或处于受限容器内时，自动降级至窗口级沉浸式全屏遮罩层。
 */
export async function toggleVideoFullscreen(
  video: HTMLVideoElement | null,
  onFallbackToggle?: () => void,
): Promise<boolean> {
  if (!video) {
    onFallbackToggle?.()
    return false
  }

  const doc = document as Document & {
    webkitFullscreenElement?: Element | null
    webkitExitFullscreen?: () => Promise<void> | void
  }
  const vid = video as HTMLVideoElement & {
    webkitDisplayingFullscreen?: boolean
    webkitEnterFullscreen?: () => void
    webkitExitFullscreen?: () => void
    webkitRequestFullscreen?: () => Promise<void> | void
  }

  // 若已处于原生全屏状态，则退出全屏
  if (doc.fullscreenElement || doc.webkitFullscreenElement || vid.webkitDisplayingFullscreen) {
    try {
      if (doc.exitFullscreen) {
        await doc.exitFullscreen()
        return false
      }
      if (doc.webkitExitFullscreen) {
        await doc.webkitExitFullscreen()
        return false
      }
      if (vid.webkitExitFullscreen) {
        vid.webkitExitFullscreen()
        return false
      }
    } catch {
      // ignore and fall through
    }
    onFallbackToggle?.()
    return false
  }

  // 尝试进入标准 Fullscreen API
  try {
    if (typeof vid.requestFullscreen === 'function') {
      await vid.requestFullscreen()
      if (doc.fullscreenElement || doc.webkitFullscreenElement) {
        return true
      }
    }
  } catch {
    // 标准 Fullscreen 被拒时继续尝试 WebKit 专属接口
  }

  // 尝试进入 macOS Safari / WKWebView 原生视频全屏
  try {
    if (typeof vid.webkitEnterFullscreen === 'function') {
      vid.webkitEnterFullscreen()
      if (vid.webkitDisplayingFullscreen || doc.webkitFullscreenElement) {
        return true
      }
    } else if (typeof vid.webkitRequestFullscreen === 'function') {
      await vid.webkitRequestFullscreen()
      if (doc.fullscreenElement || doc.webkitFullscreenElement) {
        return true
      }
    }
  } catch {
    // WebKit 全屏被拒时自动降级到应用内沉浸式全屏层
  }

  // 兜底：激活应用内全视口沉浸式全屏播放器
  if (onFallbackToggle) {
    onFallbackToggle()
    return true
  }

  return false
}
