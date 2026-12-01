import { useEffect, useMemo, useRef, useState } from 'react'
import { Check, ChevronDown, Search } from 'lucide-react'
import { cn } from '@/lib/utils'

export interface SearchableSelectOption {
  value: string
  label: string
  count?: number
}

/** 可搜索下拉：trigger + 弹出面板（搜索框 + 选项列表）。
 *  选项量大（如创作者几百个）时用这个，Radix Select 不支持搜索。 */
export function SearchableSelect({
  value,
  options,
  onChange,
  placeholder,
  searchPlaceholder,
  allValue = 'all',
  allLabel,
  className,
  disabled,
}: {
  value: string
  options: SearchableSelectOption[]
  onChange: (value: string) => void
  placeholder: string
  searchPlaceholder: string
  allValue?: string
  allLabel: string
  className?: string
  disabled?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const rootRef = useRef<HTMLDivElement | null>(null)

  // 点外面收起
  useEffect(() => {
    if (!open) return
    const onPointerDown = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    return () => document.removeEventListener('mousedown', onPointerDown)
  }, [open])

  const selected = useMemo(
    () =>
      value === allValue
        ? null
        : (options.find((item) => item.value === value) ?? null),
    [value, options, allValue],
  )

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    if (!keyword) return options
    return options.filter((item) => item.label.toLowerCase().includes(keyword))
  }, [options, query])

  return (
    <div ref={rootRef} className={cn('relative', className)}>
      <button
        type="button"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => {
          setOpen((prev) => !prev)
          setQuery('')
        }}
        className={cn(
          'flex h-9 w-full items-center justify-between gap-2 rounded-lg border border-line bg-app-surface px-3 py-2 text-[12.5px] text-ink transition-colors hover:border-line-strong focus:outline-none disabled:cursor-not-allowed disabled:opacity-50',
          open && 'border-line-strong',
        )}
      >
        <span className={cn('truncate', !selected && 'text-ink-muted')}>
          {selected ? selected.label : placeholder}
        </span>
        <ChevronDown className="h-4 w-4 shrink-0 text-ink-muted" />
      </button>

      {open && (
        <div className="absolute left-0 top-full z-40 mt-1 w-[240px] overflow-hidden rounded-lg border border-line bg-app-surface shadow-lg">
          <div className="flex items-center gap-1.5 border-b border-line px-2.5 py-2">
            <Search className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
            <input
              autoFocus
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={searchPlaceholder}
              className="w-full bg-transparent text-[12.5px] text-ink placeholder:text-ink-faint focus:outline-none"
            />
          </div>
          <div className="max-h-[280px] overflow-y-auto py-1" role="listbox">
            <button
              type="button"
              role="option"
              aria-selected={value === allValue}
              onClick={() => {
                onChange(allValue)
                setOpen(false)
              }}
              className={cn(
                'flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-[12.5px] transition-colors hover:bg-app-surface-2',
                value === allValue ? 'bg-info-soft font-medium text-info' : 'text-ink',
              )}
            >
              <span className="truncate">{allLabel}</span>
              {value === allValue && <Check className="h-3.5 w-3.5 shrink-0" />}
            </button>
            {filtered.map((item) => (
              <button
                key={item.value}
                type="button"
                role="option"
                aria-selected={value === item.value}
                onClick={() => {
                  onChange(item.value)
                  setOpen(false)
                }}
                className={cn(
                  'flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-[12.5px] transition-colors hover:bg-app-surface-2',
                  value === item.value
                    ? 'bg-info-soft font-medium text-info'
                    : 'text-ink',
                )}
              >
                <span className="truncate">{item.label}</span>
                <span className="flex flex-none items-center gap-1.5">
                  {item.count !== undefined && (
                    <span className="num text-[10.5px] text-ink-faint">{item.count}</span>
                  )}
                  {value === item.value && <Check className="h-3.5 w-3.5 shrink-0" />}
                </span>
              </button>
            ))}
            {filtered.length === 0 && (
              <p className="px-3 py-3 text-center text-[11.5px] text-ink-faint">
                {searchPlaceholder}
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
