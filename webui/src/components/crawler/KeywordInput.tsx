import { useState } from 'react'
import { X } from 'lucide-react'
import { cn } from '@/lib/utils'

interface KeywordInputProps {
  id?: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
  disabled?: boolean
  hint?: string
  invalid?: boolean
}

function splitKeywords(value: string): string[] {
  return value.split(',').map((item) => item.trim()).filter(Boolean)
}

export function KeywordInput({
  id,
  value,
  onChange,
  placeholder,
  disabled,
  hint,
  invalid,
}: KeywordInputProps) {
  const [draft, setDraft] = useState('')
  const keywords = splitKeywords(value)

  const commit = () => {
    const additions = draft
      .split(/[,\n]+/)
      .map((item) => item.trim())
      .filter(Boolean)
      .filter((item) => !keywords.includes(item))
    if (additions.length > 0) {
      onChange([...keywords, ...additions].join(','))
    }
    setDraft('')
  }

  const removeKeyword = (keyword: string) => {
    onChange(keywords.filter((item) => item !== keyword).join(','))
  }

  return (
    <div className="space-y-1.5">
      <div
        className={cn(
          'flex min-h-[42px] w-full flex-wrap items-center gap-1.5 rounded-lg border bg-app-surface px-2 py-1.5 transition-colors focus-within:ring-2',
          invalid
            ? 'border-bad/50 focus-within:border-bad focus-within:ring-bad/10'
            : 'border-line focus-within:border-line-strong focus-within:ring-ink/10',
          disabled && 'bg-app-surface-2',
        )}
      >
        {keywords.map((keyword) => (
          <span
            key={keyword}
            className="inline-flex items-center gap-1 rounded-md border border-line bg-app-surface-3 px-2 py-1 text-[11.5px] text-ink-secondary"
          >
            {keyword}
            {!disabled && (
              <button
                type="button"
                onClick={() => removeKeyword(keyword)}
                className="text-ink-muted transition-colors hover:text-ink"
                aria-label={`Remove ${keyword}`}
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </span>
        ))}
        <input
          id={id}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              commit()
            } else if (event.key === 'Backspace' && !draft && keywords.length > 0) {
              onChange(keywords.slice(0, -1).join(','))
            }
          }}
          onBlur={commit}
          placeholder={placeholder}
          disabled={disabled}
          className="min-w-[140px] flex-1 border-0 bg-transparent px-1 py-1 text-[12.5px] text-ink outline-none placeholder:text-ink-faint disabled:cursor-not-allowed disabled:text-ink-muted"
        />
      </div>
      {hint && <p className="field-hint">{hint}</p>}
    </div>
  )
}
