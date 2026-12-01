import { cn } from '@/lib/utils'

export function BrandMark({ className, markClassName }: { className?: string; markClassName?: string }) {
  return (
    <span
      className={cn(
        'flex h-[34px] w-[34px] flex-shrink-0 items-center justify-center rounded-[9px] bg-ink',
        className,
      )}
    >
      <svg
        viewBox="0 0 24 24"
        className={cn('h-[18px] w-[18px]', markClassName)}
        fill="none"
        aria-hidden="true"
      >
        <path
          d="M12 4.5v10.5M6 6.2c0 4.3 6 4.8 6 8.8M18 6.2c0 4.3-6 4.8-6 8.8"
          stroke="rgb(var(--app-surface))"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <rect x="5" y="17.8" width="14" height="2.2" rx="1.1" fill="rgb(var(--app-surface))" />
      </svg>
    </span>
  )
}
