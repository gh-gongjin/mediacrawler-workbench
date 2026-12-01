import { Search, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'

interface LibrarySearchProps {
  value: string
  onChange: (next: string) => void
  /** 占位文案；不传则用通用的「搜索创作者或作品名」 */
  placeholder?: string
  className?: string
}

/** 采集结果三个页签共用的搜索框：受控、就地清空，不加任何提示条。 */
export function LibrarySearch({ value, onChange, placeholder, className }: LibrarySearchProps) {
  const { t } = useTranslation('download')
  const label = placeholder ?? t('search.placeholder')
  return (
    <div className={cn('relative flex flex-none items-center', className)}>
      <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-ink-faint" />
      <input
        type="text"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={label}
        aria-label={label}
        data-library-search=""
        className="h-7 w-40 rounded-md border border-line bg-app-surface-2 pl-7 pr-6 text-[11.5px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10 lg:w-52"
      />
      {value.length > 0 && (
        <button
          type="button"
          onClick={() => onChange('')}
          aria-label={t('search.clear')}
          className="absolute right-1.5 flex h-4 w-4 items-center justify-center rounded text-ink-faint transition-colors hover:text-ink"
        >
          <X className="h-3 w-3" />
        </button>
      )}
    </div>
  )
}

/** 统一的模糊匹配：空格分隔的多个词要求全部命中（AND），大小写不敏感。 */
export function matchesQuery(query: string, ...haystack: Array<string | null | undefined>) {
  const needle = query.trim().toLowerCase()
  if (!needle) return true
  const text = haystack.filter(Boolean).join(' ').toLowerCase()
  return needle.split(/\s+/).every((word) => text.includes(word))
}
