import { useTranslation } from 'react-i18next'

interface AppFooterProps {
  onShowDisclaimer: () => void
}

export function AppFooter({ onShowDisclaimer }: AppFooterProps) {
  const { t } = useTranslation()

  return (
    <footer className="flex h-8 flex-shrink-0 items-center justify-end gap-4 border-t border-line bg-app-surface px-5 text-[11.5px] text-ink-muted">
      <button
        type="button"
        onClick={onShowDisclaimer}
        className="whitespace-nowrap text-ink-faint underline-offset-2 transition-colors hover:text-ink hover:underline"
      >
        {t('footer.terms')}
      </button>
    </footer>
  )
}
