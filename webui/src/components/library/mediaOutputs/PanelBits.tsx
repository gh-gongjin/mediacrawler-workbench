import type { ReactNode } from 'react'
import { AlertTriangle, Check, Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** 三个面板共用的排版组件：标题行、提示条、进度卡、空态、错误条。 */

export function Sect({
  label,
  aside,
  children,
}: {
  label: ReactNode
  aside?: ReactNode
  children?: ReactNode
}) {
  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-2.5">
        <span className="text-[11px] font-semibold tracking-[0.01em] text-ink-secondary">
          {label}
        </span>
        {aside ? <span className="text-[10.5px] text-ink-muted">{aside}</span> : null}
      </div>
      {children}
    </section>
  )
}

export function HintBox({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-lg border border-line bg-app-surface-2 px-2.5 py-2 text-[10.5px] leading-[1.7] text-ink-muted">
      {children}
    </p>
  )
}

export function EmptyBlock({
  icon,
  title,
  text,
}: {
  icon: ReactNode
  title: string
  text: string
}) {
  return (
    <div className="flex items-start gap-2.5 rounded-[10px] border border-dashed border-line-strong bg-app-surface-2 px-3 py-3">
      <span className="grid h-7 w-7 flex-none place-items-center rounded-lg bg-app-surface-3 text-ink-muted">
        {icon}
      </span>
      <p className="min-w-0 text-[11.5px] leading-[1.65] text-ink-secondary">
        <b className="block text-[11.5px] font-semibold text-ink">{title}</b>
        <span className="text-ink-muted">{text}</span>
      </p>
    </div>
  )
}

export function ErrorNote({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-start gap-1.5 rounded-lg border border-bad/25 bg-bad-soft px-2.5 py-2 text-[11px] leading-5 text-bad">
      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none" />
      <span className="min-w-0 break-words">{children}</span>
    </p>
  )
}

export function SuccessNote({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-start gap-1.5 rounded-lg border border-good/25 bg-good-soft px-2.5 py-2 text-[11px] leading-5 text-good">
      <Check className="mt-0.5 h-3.5 w-3.5 flex-none" />
      <span className="min-w-0">{children}</span>
    </p>
  )
}

export function LoadingBlock({ label }: { label: string }) {
  return (
    <div className="flex items-center gap-2 text-[12px] text-ink-muted">
      <Loader2 className="h-3.5 w-3.5 animate-spin" />
      {label}
    </div>
  )
}

export function LoadErrorBlock({
  title,
  message,
  retryLabel,
  onRetry,
}: {
  title: string
  message: string
  retryLabel: string
  onRetry: () => void
}) {
  return (
    <div className="rounded-lg border border-bad/25 bg-bad-soft px-3 py-3 text-[12px] text-bad">
      <p className="font-medium">{title}</p>
      <p className="mt-1 break-words text-[11.5px] leading-5">{message}</p>
      <Button variant="outline" size="sm" className="mt-2 h-7 px-2 text-[11px]" onClick={onRetry}>
        {retryLabel}
      </Button>
    </div>
  )
}

export function ProgressCard({
  title,
  progress,
  aside,
  note,
}: {
  title: string
  progress: number
  aside?: string
  note: string
}) {
  return (
    <div className="flex flex-col gap-2.5 rounded-[10px] border border-line bg-app-surface-2 p-3.5">
      <div className="flex items-center gap-2 text-[12px] text-ink">
        <Loader2 className="h-3.5 w-3.5 flex-none animate-spin text-ink-secondary" />
        <b className="min-w-0 truncate font-semibold">{title}</b>
        {aside ? (
          <span className="num ml-auto flex-none text-[10.5px] text-ink-muted">{aside}</span>
        ) : null}
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
        <div
          className="h-full rounded-full bg-ink transition-[width] duration-500"
          style={{ width: `${Math.max(0, Math.min(100, progress))}%` }}
        />
      </div>
      <div className="num flex items-center justify-between text-[10.5px] text-ink-muted">
        <span>{progress}%</span>
      </div>
      <HintBox>{note}</HintBox>
    </div>
  )
}

export function RadioRow({
  active,
  title,
  meta,
  badge,
  disabled,
  onClick,
}: {
  active: boolean
  title: ReactNode
  meta?: ReactNode
  badge?: ReactNode
  disabled?: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'flex items-center gap-2.5 rounded-lg border px-2.5 py-2 text-left transition-colors',
        active
          ? 'border-ink bg-app-surface-2'
          : 'border-line bg-app-surface hover:border-line-strong hover:bg-app-surface-2',
        disabled && 'cursor-not-allowed opacity-50 hover:border-line hover:bg-app-surface',
      )}
    >
      <span
        className={cn(
          'flex h-3.5 w-3.5 flex-none items-center justify-center rounded-full border',
          active ? 'border-ink' : 'border-line-strong',
        )}
      >
        {active && <span className="h-1.5 w-1.5 rounded-full bg-ink" />}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5 text-[12px] font-medium text-ink">
          <span className="truncate">{title}</span>
          {badge}
        </span>
        {meta ? (
          <span className="num mt-0.5 block truncate text-[10.5px] text-ink-muted">{meta}</span>
        ) : null}
      </span>
    </button>
  )
}

export function Chip({
  active,
  badge,
  children,
  onClick,
  disabled,
}: {
  active: boolean
  badge?: ReactNode
  children: ReactNode
  onClick: () => void
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'inline-flex h-[29px] items-center gap-1.5 rounded-[7px] border px-2.5 text-[11.5px] transition-colors',
        active
          ? 'border-ink bg-app-surface-2 font-semibold text-ink'
          : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong hover:bg-app-surface-2',
        disabled && 'cursor-not-allowed opacity-50',
      )}
    >
      {children}
      {badge}
    </button>
  )
}

export function Badge({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex h-[15px] items-center rounded bg-ink px-1 text-[8.5px] font-semibold tracking-[0.02em] text-app-surface">
      {children}
    </span>
  )
}

export function MiniButton({
  icon,
  children,
  onClick,
  disabled,
  href,
  download,
}: {
  icon: ReactNode
  children: ReactNode
  onClick?: () => void
  disabled?: boolean
  href?: string
  download?: boolean
}) {
  const className =
    'inline-flex h-6 flex-none items-center gap-1 rounded-md border border-line-strong bg-app-surface px-2 text-[10.5px] text-ink-secondary transition-colors hover:border-ink-muted hover:text-ink disabled:cursor-not-allowed disabled:opacity-50'
  if (href) {
    return (
      <a href={href} download={download} className={className}>
        {icon}
        {children}
      </a>
    )
  }
  return (
    <button type="button" className={className} onClick={onClick} disabled={disabled}>
      {icon}
      {children}
    </button>
  )
}
