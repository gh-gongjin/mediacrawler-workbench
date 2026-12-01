import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent } from 'react'

/** 拖动窗口时至少留在视口内的像素数，防止一把拖出屏幕再也抓不回来 */
const MIN_VISIBLE = 140

/**
 * 按在这些元素上时直接让给浏览器：用户要的是选字复制，不是拖窗口。
 * 拖窗口走标题条留白，或者挂 `[data-drag-handle]` 的显式抓手。
 */
const TEXT_TARGET = 'h1, h2, h3, h4, p, span, strong, em, b, i, code, li'

type DragState = {
  pointerId: number
  startX: number
  startY: number
  originX: number
  originY: number
  /** 按下那一刻卡片在视口里的位置，用来算边界夹取 */
  rect: DOMRect
  /** 卡片本体：拖动期间直接写它的 style，不经 React */
  card: HTMLElement
}

/** 传给标题条的四个指针事件，组件之间转手时用这个类型 */
export type DraggableHandleProps = {
  onPointerDown: (event: ReactPointerEvent<HTMLElement>) => void
  onPointerMove: (event: ReactPointerEvent<HTMLElement>) => void
  onPointerUp: (event: ReactPointerEvent<HTMLElement>) => void
  onPointerCancel: (event: ReactPointerEvent<HTMLElement>) => void
}

/**
 * 把指针位移夹在「卡片至少留 keep 像素在视口内」的范围里。
 * 抽成纯函数是为了能离线断言边界行为，拖动时每帧都会调它。
 */
export function clampDragDelta(
  deltaX: number,
  deltaY: number,
  rect: Pick<DOMRect, 'left' | 'right' | 'top'>,
  viewportW: number,
  viewportH: number,
  keep = MIN_VISIBLE,
): { x: number; y: number } {
  return {
    x: Math.min(viewportW - keep - rect.left, Math.max(keep - rect.right, deltaX)),
    y: Math.min(viewportH - keep - rect.top, Math.max(-rect.top, deltaY)),
  }
}

/**
 * 弹窗的静态样式：提升成合成层，拖动时浏览器只重合成、不重绘。
 *
 * 这里**故意不写 translate**。位置由 pointermove 直接写到 DOM 的 inline style 上，
 * React 完全不知道有这个属性 —— 于是父组件因为别的原因重渲染时（比如拖完松手
 * 那次 setDragging(false)），React 的 style diff 也不会把窗口冲回居中。
 * 模块级常量保证引用恒定，不会被当成「style 变了」重新应用。
 */
const DIALOG_STYLE: CSSProperties = { willChange: 'translate' }

/**
 * 让预览弹窗像桌面窗口一样拖着走：把返回的 handleProps 挂到标题条上即可。
 *
 * 性能上的关键取舍：**拖动期间不触发任何 React 渲染**。react-draggable /
 * react-rnd / interact.js 这些成熟库跟手的原因都一样 —— pointermove 里直接改
 * DOM 的 transform，把命令式的位移留在渲染管线之外，只在停手时才落一次状态。
 * 早先这版在 onPointerMove 里 setState，而 hook 又挂在下载库根组件上，等于
 * 每帧重渲染整棵组件树，鼠标一动就掉帧。
 *
 * 位置用 CSS 的 `translate` 属性表达：它是**独立的变换属性**，和 DialogContent
 * 居中用的 `transform: translate(-50%, -50%)` 互不覆盖、叠加生效，不必重算居中。
 *
 * 把手必须在 `[role="dialog"]` 内部：找不到弹窗元素（比如同一个组件在侧栏里
 * 内联渲染）时静默不响应，组件可以一处两用。
 *
 * 把手压着文字时**不能抢走文字选择**：早先的实现在 pointerdown 里直接
 * preventDefault 并开始拖动，结果标题和作者行一按就被判成拖窗，弹窗里的字
 * 选不中、复制不了。现在按在文字上直接让给浏览器；要拖窗口请按标题条留白，
 * 或者挂一个 `[data-drag-handle]` 的显式抓手（那条横杠上没有可选的文字）。
 *
 * @param active 弹窗是否打开。关掉时清掉内部状态；位置不用手动复位 —— Radix
 *               会卸载 DOM，下次打开是个全新的、没有 inline translate 的元素。
 */
export function useDraggableDialog(active: boolean) {
  const [dragging, setDragging] = useState(false)
  const state = useRef<DragState | null>(null)
  const offset = useRef({ x: 0, y: 0 })

  useEffect(() => {
    if (active) return
    state.current = null
    offset.current.x = 0
    offset.current.y = 0
    setDragging(false)
  }, [active])

  // 拖动过程中禁掉文字选中：否则手一歪就把标题、参数行里的字刷成蓝色
  useEffect(() => {
    if (!dragging) return
    const previous = document.body.style.userSelect
    document.body.style.userSelect = 'none'
    return () => {
      document.body.style.userSelect = previous
    }
  }, [dragging])

  const onPointerDown = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    // 只认左键；右键留给上下文菜单
    if (event.button !== 0) return
    const target = event.target as HTMLElement
    // 标题条上层压着收藏、关闭、分组这类按钮，按在它们上面时不该开始拖动
    if (target.closest('button, a, input, textarea, select, [role="button"]')) return
    const card = event.currentTarget.closest('[role="dialog"]')
    if (!(card instanceof HTMLElement)) return
    // 显式抓手（[data-drag-handle]）：那里没有任何可选文字，按下去就是要拖
    // 压在标题、作者行这类文字上：**直接让给浏览器**，不 preventDefault、不开始拖动。
    // 这里不能用「移动超过阈值再看有没有选区」来判断 —— 浏览器是先派 pointermove、
    // 后派 mousemove 的，阈值那一刻选区还没生成，判定必然落空，结果就是既拖了窗口又选中了字。
    // 按住拖窗口请走标题条留白或显式抓手。
    if (!target.closest('[data-drag-handle]') && target.closest(TEXT_TARGET)) return
    state.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originX: offset.current.x,
      originY: offset.current.y,
      rect: card.getBoundingClientRect(),
      card,
    }
    event.currentTarget.setPointerCapture(event.pointerId)
    event.preventDefault()
    setDragging(true)
  }, [])

  const onPointerMove = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    const current = state.current
    if (!current || current.pointerId !== event.pointerId) return
    const delta = clampDragDelta(
      event.clientX - current.startX,
      event.clientY - current.startY,
      current.rect,
      window.innerWidth,
      window.innerHeight,
    )
    const x = current.originX + delta.x
    const y = current.originY + delta.y
    offset.current.x = x
    offset.current.y = y
    // 唯一的热路径写入：同步落到 DOM，不 setState、不重渲染、不排队等下一帧
    current.card.style.translate = `${x}px ${y}px`
  }, [])

  const endDrag = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    const current = state.current
    if (!current || current.pointerId !== event.pointerId) return
    state.current = null
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
    // 只在这里落一次状态（切光标 / 恢复文字选择），终态位置已经在 DOM 上
    setDragging(false)
  }, [])

  // 三个 handler 都是稳定引用，这个对象也保持恒定，拖动时不会反复换事件处理器
  const handleProps = useMemo<DraggableHandleProps>(
    () => ({ onPointerDown, onPointerMove, onPointerUp: endDrag, onPointerCancel: endDrag }),
    [onPointerDown, onPointerMove, endDrag],
  )

  return {
    /** 传给 DialogContent 的 style，引用恒定 */
    style: DIALOG_STYLE,
    dragging,
    handleProps,
  }
}
