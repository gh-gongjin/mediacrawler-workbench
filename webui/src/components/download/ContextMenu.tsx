import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'

/** 分组 / 素材行上的「…」浮层菜单：点外部或按 Esc 关闭，超出窗口时自动回退。 */
export function ContextMenu({
  x,
  y,
  onClose,
  children,
}: {
  x: number
  y: number
  onClose: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ top: y, left: x })

  useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    const rect = element.getBoundingClientRect()
    let top = y
    let left = x
    if (left + rect.width > window.innerWidth - 8) {
      left = Math.max(8, window.innerWidth - rect.width - 8)
    }
    if (top + rect.height > window.innerHeight - 8) {
      top = Math.max(8, y - rect.height)
    }
    setPos({ top, left })
  }, [x, y, children])

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose()
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [onClose])

  return (
    <div
      ref={ref}
      role="menu"
      style={{ top: pos.top, left: pos.left }}
      className="fixed z-50 min-w-[172px] rounded-lg border border-line bg-app-surface py-1 shadow-pop"
    >
      {children}
    </div>
  )
}

export function MenuItem({
  children,
  icon: Icon,
  active,
  danger,
  disabled,
  hint,
  onClick,
}: {
  children: ReactNode
  icon?: typeof Check
  active?: boolean
  danger?: boolean
  disabled?: boolean
  hint?: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      role="menuitem"
      disabled={disabled}
      title={disabled ? hint : undefined}
      onClick={onClick}
      className={cn(
        'flex w-full items-center gap-2 px-2.5 py-1.5 text-left text-[12px] transition-colors',
        disabled
          ? 'cursor-not-allowed text-ink-faint'
          : danger
            ? 'text-bad hover:bg-bad-soft'
            : active
              ? 'bg-app-surface-2 font-medium text-ink'
              : 'text-ink-secondary hover:bg-app-surface-2 hover:text-ink',
      )}
    >
      {Icon && <Icon className="h-3.5 w-3.5 flex-none" />}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {disabled && hint && (
        <span className="flex-none text-[10.5px] text-ink-faint">{hint}</span>
      )}
      {active && !disabled && <Check className="h-3.5 w-3.5 flex-none text-ink" />}
    </button>
  )
}

export function MenuDivider() {
  return <div className="my-1 border-t border-line" />
}
