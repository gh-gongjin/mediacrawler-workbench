import { useCallback, useEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, RefObject, WheelEvent as ReactWheelEvent } from 'react'
import { clamp, fitScale } from './utils'

interface UseCanvasViewportOptions {
  containerRef: RefObject<HTMLDivElement | null>
  itemId?: string
  width: number
  height: number
}

/**
 * 统一的画布视口控制：自适应基准缩放、滚轮放大缩小（0.2x–4x）与空格/中键拖拽平移。
 */
export function useCanvasViewport({ containerRef, itemId, width, height }: UseCanvasViewportOptions) {
  const [baseScale, setBaseScale] = useState(1)
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [spacePressed, setSpacePressed] = useState(false)
  const [panning, setPanning] = useState(false)
  const panDragRef = useRef<{ startX: number; startY: number; panX: number; panY: number } | null>(null)

  useEffect(() => {
    setZoom(1)
    setPan({ x: 0, y: 0 })
  }, [itemId])

  useEffect(() => {
    const element = containerRef.current
    if (!element || !width || !height) return
    const measure = () => {
      setBaseScale(fitScale(element.clientWidth - 64, element.clientHeight - 64, width, height))
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [containerRef, itemId, width, height])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.code !== 'Space') return
      const tag = (event.target as HTMLElement | null)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || (event.target as HTMLElement | null)?.isContentEditable) {
        return
      }
      setSpacePressed(true)
    }
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.code === 'Space') setSpacePressed(false)
    }
    const onBlur = () => setSpacePressed(false)
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('keyup', onKeyUp)
    window.addEventListener('blur', onBlur)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('keyup', onKeyUp)
      window.removeEventListener('blur', onBlur)
    }
  }, [])

  const scale = baseScale * zoom

  const zoomBy = useCallback(
    (factor: number) => {
      setZoom((prev) => {
        const minZoom = Math.min(0.4, 0.25 / Math.max(baseScale, 0.1))
        const maxZoom = Math.max(4, 4 / Math.max(baseScale, 0.1))
        return clamp(Number((prev * factor).toFixed(3)), minZoom, maxZoom)
      })
    },
    [baseScale],
  )

  const resetView = useCallback(() => {
    setZoom(1)
    setPan({ x: 0, y: 0 })
  }, [])

  const onWheel = useCallback(
    (event: ReactWheelEvent<HTMLDivElement>) => {
      if (!width || !height) return
      event.preventDefault()
      const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12
      zoomBy(factor)
    },
    [width, height, zoomBy],
  )

  const beginPan = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>, allowLeftPan = false) => {
      if ((event.target as HTMLElement | null)?.closest('button, input, a, [role="button"]')) {
        return false
      }
      const isMiddle = event.button === 1
      const isLeft = event.button === 0 && (spacePressed || allowLeftPan)
      if (!isMiddle && !isLeft) return false
      event.preventDefault()
      event.stopPropagation()
      event.currentTarget.setPointerCapture(event.pointerId)
      panDragRef.current = {
        startX: event.clientX,
        startY: event.clientY,
        panX: pan.x,
        panY: pan.y,
      }
      setPanning(true)
      return true
    },
    [spacePressed, pan.x, pan.y],
  )

  const movePan = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = panDragRef.current
    if (!drag) return false
    setPan({
      x: drag.panX + (event.clientX - drag.startX),
      y: drag.panY + (event.clientY - drag.startY),
    })
    return true
  }, [])

  const endPan = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    if (!panDragRef.current) return false
    panDragRef.current = null
    setPanning(false)
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
    return true
  }, [])

  return {
    scale,
    zoom,
    pan,
    spacePressed,
    panning,
    zoomBy,
    resetView,
    onWheel,
    beginPan,
    movePan,
    endPan,
  }
}
