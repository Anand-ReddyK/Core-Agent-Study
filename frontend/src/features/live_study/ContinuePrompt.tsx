import { ArrowRight } from 'lucide-react'

interface ContinuePromptProps {
  onContinue: () => void
  disabled?: boolean
}

export function ContinuePrompt({ onContinue, disabled = false }: ContinuePromptProps) {
  return (
    <div
      data-testid="continue-prompt"
      className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-line bg-primary-soft/30 px-3 py-2 text-xs"
    >
      <p className="text-primary-darker">
        <span className="font-semibold">Next lesson chunk is ready.</span>{' '}
        <span className="text-ink-muted">Or ask your own question below.</span>
      </p>
      <button
        type="button"
        disabled={disabled}
        onClick={onContinue}
        className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent transition hover:bg-primary-solid-hover disabled:opacity-50"
      >
        <ArrowRight className="h-3.5 w-3.5" />
        Continue
      </button>
    </div>
  )
}
