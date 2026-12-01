import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CalendarDays, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react'
import { cn } from '@/lib/utils'

export interface DatePickerProps {
  /** 'YYYY-MM-DD' 或 ''（未选） */
  value: string
  onChange: (value: string) => void
  /** 'YYYY-MM-DD'，早于该日期的格子禁用 */
  min?: string
  max?: string
  placeholder?: string
  ariaLabel?: string
  className?: string
}

function toKey(date: Date): string {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

/**
 * 应用风格的日期选择器：自绘月历面板，替代操作系统原生的
 * <input type="date"> 弹层（原生控件样式不受主题控制）。
 */
export function DatePicker({ value, onChange, min, max, placeholder, ariaLabel, className }: DatePickerProps) {
  const { t, i18n } = useTranslation('common')
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)

  const initial = useMemo(() => {
    if (value) {
      const [y, m, d] = value.split('-').map(Number)
      return { year: y, month: (m ?? 1) - 1, day: d }
    }
    const now = new Date()
    return { year: now.getFullYear(), month: now.getMonth(), day: now.getDate() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const [view, setView] = useState({ year: initial.year, month: initial.month })

  const todayKey = toKey(new Date())

  // 点外面 / Escape 收起
  useEffect(() => {
    if (!open) return
    const onDown = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false)
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const locale = i18n.language
  const monthTitle = useMemo(
    () =>
      new Intl.DateTimeFormat(locale, { year: 'numeric', month: 'long' }).format(
        new Date(view.year, view.month, 1),
      ),
    [locale, view.year, view.month],
  )
  // 中文/韩文周一起始，其余周日起始
  const weekStart = /^zh|^ja|^ko/.test(locale) ? 1 : 0
  const weekdayLabels = useMemo(() => {
    const fmt = new Intl.DateTimeFormat(locale, { weekday: 'narrow' })
    const base = new Date(2023, 0, 1) // 2023-01-01 是周日
    const order = Array.from({ length: 7 }, (_, i) =>
      fmt.format(new Date(base.getTime() + ((i + weekStart) % 7) * 86400000)),
    )
    return order
  }, [locale, weekStart])

  const cells = useMemo(() => {
    const first = new Date(view.year, view.month, 1)
    const offset = (first.getDay() - weekStart + 7) % 7
    const start = new Date(first.getTime() - offset * 86400000)
    return Array.from({ length: 42 }, (_, i) => {
      const date = new Date(start.getTime() + i * 86400000)
      return { key: toKey(date), date, inMonth: date.getMonth() === view.month }
    })
  }, [view.year, view.month, weekStart])

  const shiftMonth = (delta: number) => {
    setView((prev) => {
      const next = new Date(prev.year, prev.month + delta, 1)
      return { year: next.getFullYear(), month: next.getMonth() }
    })
  }

  const outOfRange = (key: string) => Boolean((min && key < min) || (max && key > max))
  const todayInRange = !outOfRange(todayKey)

  const pick = (key: string) => {
    if (outOfRange(key)) return
    onChange(key)
    setOpen(false)
  }

  return (
    <div ref={wrapRef} className={cn('relative', className)}>
      <button
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={ariaLabel}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          'flex h-9 w-full items-center gap-1.5 rounded-lg border border-line bg-app-surface px-2.5 py-2 text-[12.5px] transition-colors',
          'focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10',
          'hover:border-line-strong',
          value ? 'text-ink' : 'text-ink-faint',
        )}
      >
        <CalendarDays className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
        <span className="min-w-0 flex-1 truncate text-left">{value || placeholder}</span>
        <ChevronDown className={cn('h-3.5 w-3.5 shrink-0 text-ink-muted transition-transform', open && 'rotate-180')} />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label={ariaLabel}
          className="absolute left-0 top-[calc(100%+6px)] z-50 w-[248px] rounded-lg border border-line bg-app-surface p-2 shadow-pop"
        >
          <div className="flex items-center justify-between px-1 pb-1.5">
            <button
              type="button"
              aria-label={t('action.prevMonth')}
              onClick={() => shiftMonth(-1)}
              className="flex h-7 w-7 items-center justify-center rounded-md text-ink-secondary transition-colors hover:bg-app-surface-3 hover:text-ink"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <span className="text-[12.5px] font-medium text-ink">{monthTitle}</span>
            <button
              type="button"
              aria-label={t('action.nextMonth')}
              onClick={() => shiftMonth(1)}
              className="flex h-7 w-7 items-center justify-center rounded-md text-ink-secondary transition-colors hover:bg-app-surface-3 hover:text-ink"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>

          <div className="grid grid-cols-7 px-0.5 pb-1">
            {weekdayLabels.map((label, i) => (
              <span
                key={i}
                className="flex h-6 items-center justify-center text-[10.5px] text-ink-faint"
              >
                {label}
              </span>
            ))}
          </div>

          <div className="grid grid-cols-7 gap-y-0.5 px-0.5">
            {cells.map(({ key, date, inMonth }) => {
              const disabled = outOfRange(key)
              const selected = key === value
              const isToday = key === todayKey
              return (
                <button
                  key={key}
                  type="button"
                  disabled={disabled}
                  onClick={() => pick(key)}
                  aria-pressed={selected}
                  className={cn(
                    'mx-auto flex h-7 w-7 items-center justify-center rounded-md text-[12px] tabular-nums transition-colors',
                    inMonth ? 'text-ink' : 'text-ink-faint/60',
                    !selected && !disabled && 'hover:bg-app-surface-3',
                    selected && 'bg-ink font-medium text-app-surface hover:bg-ink',
                    isToday && !selected && 'font-medium text-ink ring-1 ring-inset ring-ink/30',
                    disabled && 'cursor-not-allowed opacity-30',
                  )}
                >
                  {date.getDate()}
                </button>
              )
            })}
          </div>

          <div className="mt-1.5 flex items-center justify-between border-t border-line px-1 pt-1.5">
            <button
              type="button"
              disabled={!value}
              onClick={() => onChange('')}
              className="text-[11.5px] text-ink-muted transition-colors hover:text-bad disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t('action.clear')}
            </button>
            <button
              type="button"
              disabled={!todayInRange}
              onClick={() => pick(todayKey)}
              className="text-[11.5px] text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t('action.today')}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
