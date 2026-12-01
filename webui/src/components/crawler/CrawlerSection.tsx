import type { ComponentType, ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'

interface CrawlerSectionProps {
  icon: ComponentType<{ className?: string }>
  title: string
  description: string
  children: ReactNode
  className?: string
}

export function CrawlerSection({ icon: Icon, title, description, children, className = '' }: CrawlerSectionProps) {
  return (
    <section className={`panel overflow-hidden ${className}`}>
      <header className="panel-header py-3">
        <div className="flex min-w-0 items-start gap-3">
          <div className="mt-0.5 flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-lg border border-line bg-app-surface-2 text-ink-secondary">
            <Icon className="h-3.5 w-3.5" />
          </div>
          <div className="min-w-0">
            <h2 className="text-[13.5px] font-semibold leading-5 text-ink">{title}</h2>
            <p className="mt-0.5 text-[11.5px] leading-4 text-ink-muted">{description}</p>
          </div>
        </div>
      </header>
      <div className="space-y-4 p-4">{children}</div>
    </section>
  )
}

interface FieldProps {
  label: string
  hint?: string
  optional?: string
  htmlFor?: string
  children: ReactNode
  className?: string
}

export function Field({ label, hint, optional, htmlFor, children, className = '' }: FieldProps) {
  return (
    <div className={`space-y-1.5 ${className}`}>
      <div className="flex items-baseline justify-between gap-3">
        {htmlFor ? (
          <label htmlFor={htmlFor} className="field-label">{label}</label>
        ) : (
          <span className="field-label">{label}</span>
        )}
        {optional && <span className="text-[10.5px] text-ink-faint">{optional}</span>}
      </div>
      {children}
      {hint && <p className="field-hint">{hint}</p>}
    </div>
  )
}

export function FieldWarning({ children }: { children: ReactNode }) {
  return (
    <div className="mt-2 flex items-start gap-2 rounded-lg border border-warn/20 bg-warn-soft px-2.5 py-2 text-[11.5px] leading-[1.6] text-warn">
      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
      <span>{children}</span>
    </div>
  )
}
