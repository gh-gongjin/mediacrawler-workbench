import * as React from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const badgeVariants = cva(
  'inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-medium leading-4 transition-colors focus:outline-none',
  {
    variants: {
      variant: {
        default: 'border-line bg-app-surface-3 text-ink-secondary',
        secondary: 'border-line bg-app-surface-2 text-ink-secondary',
        destructive: 'border-bad/20 bg-bad-soft text-bad',
        outline: 'border-line-strong text-ink-secondary',
        success: 'border-good/20 bg-good-soft text-good',
        warning: 'border-warn/20 bg-warn-soft text-warn',
        info: 'border-info/20 bg-info-soft text-info',
        idle: 'border-line bg-app-surface-3 text-ink-muted',
        running: 'border-good/20 bg-good-soft text-good',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  },
)

export interface BadgeProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, variant, ...props }: BadgeProps) {
  return <div className={cn(badgeVariants({ variant }), className)} {...props} />
}

export { Badge, badgeVariants }
