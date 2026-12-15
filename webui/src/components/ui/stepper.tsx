// 从 SettingsPage.tsx 提取的共享 Stepper：下载通道与直播设置页共用同一份实现。
// 不得在页面里再复制一份（docs/10 §2.6 / §12）。

interface StepperProps {
  value: number
  min: number
  max: number
  step?: number
  onChange: (value: number) => void
  label: string
}

export function Stepper({ value, min, max, step = 1, onChange, label }: StepperProps) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex h-8 items-center overflow-hidden rounded-md border border-line bg-app-surface"
    >
      <button
        type="button"
        onClick={() => onChange(Math.max(min, value - step))}
        disabled={value <= min}
        aria-label="−"
        className="h-full w-8 text-[15px] leading-none text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-30"
      >
        −
      </button>
      <span className="num h-full min-w-[52px] border-x border-line px-2 text-center font-mono text-[13px] font-semibold leading-8 tabular-nums text-ink">
        {value}
      </span>
      <button
        type="button"
        onClick={() => onChange(Math.min(max, value + step))}
        disabled={value >= max}
        aria-label="+"
        className="h-full w-8 text-[15px] leading-none text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-30"
      >
        +
      </button>
    </div>
  )
}
