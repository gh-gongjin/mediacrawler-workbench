import { formatNumber } from '@/lib/format'

export function EstimateFigure({ value, label }: { value: string; label: string }) {
  return (
    <div>
      <div className="num font-mono text-[26px] font-semibold leading-8 text-ink">{value}</div>
      <div className="text-[10.5px] text-ink-muted">{label}</div>
    </div>
  )
}

export function LiveCount({
  label,
  value,
  max,
  locale,
  noLimit,
  maxHint,
}: {
  label: string
  value: number
  max: number
  locale: string
  noLimit: string
  maxHint?: string
}) {
  const known = max > 0
  const effective = value > 0 ? Math.max(0, Math.min(max, value) - 1) + 0.55 : 0
  const percent = known ? Math.min(92, Math.round((effective / max) * 100)) : 0
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[11px] text-ink-muted">{label}</span>
        <span className="num text-[11.5px] text-ink">
          <span className="font-mono text-[15px] font-semibold">
            {formatNumber(value, locale)}
          </span>
          <span className="ml-1 text-ink-faint" title={maxHint}>
            / {known ? formatNumber(max, locale) : noLimit}
          </span>
        </span>
      </div>
      {known && (
        <div className="mt-1 h-1 overflow-hidden rounded-full bg-app-surface-3">
          <div
            className="h-full rounded-full bg-ink/60 transition-[width] duration-300"
            style={{ width: `${percent}%` }}
          />
        </div>
      )}
    </div>
  )
}
