import { useRef, useState, type ReactNode } from 'react'
import { Quote } from 'lucide-react'
import type { SideQuestionQuote } from './sideQuestions'

interface QuoteableMessageProps {
  children: ReactNode
  content: string
  turnId: string
  onQuote: (quote: SideQuestionQuote) => void
  onSideQuote?: (quote: SideQuestionQuote) => void
  disabled?: boolean
}

export function QuoteableMessage({
  children,
  content,
  turnId,
  onQuote,
  onSideQuote,
  disabled = false,
}: QuoteableMessageProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [selectionText, setSelectionText] = useState('')

  const captureSelection = () => {
    const selection = typeof window !== 'undefined' ? window.getSelection?.() : null
    const text = selection?.toString().trim() ?? ''
    if (!text) {
      setSelectionText('')
      return
    }
    const anchorNode = selection?.anchorNode ?? null
    if (anchorNode && containerRef.current && !containerRef.current.contains(anchorNode)) {
      setSelectionText('')
      return
    }
    setSelectionText(text)
  }

  const clearSelection = () => {
    setSelectionText('')
    try {
      window.getSelection?.()?.removeAllRanges?.()
    } catch {
      // Selection APIs are not available in every test/runtime environment.
    }
  }

  return (
    <div
      ref={containerRef}
      className="min-w-0"
      onMouseUp={disabled ? undefined : captureSelection}
      onKeyUp={disabled ? undefined : captureSelection}
    >
      {children}
      {!disabled && content.trim() && (
        <div className="mt-1 flex flex-wrap justify-end gap-1">
          {selectionText && (
            <>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => {
                  onQuote({ text: selectionText, turn_id: turnId })
                  clearSelection()
                }}
                className="inline-flex items-center gap-1 rounded-md border border-primary-line bg-surface px-2 py-0.5 text-[11px] font-medium text-primary-strong transition hover:bg-primary-soft"
              >
                <Quote className="h-3 w-3" />
                Quote selection
              </button>
              {onSideQuote && (
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => {
                    onSideQuote({ text: selectionText, turn_id: turnId })
                    clearSelection()
                  }}
                  className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-muted transition hover:bg-surface-subtle hover:text-ink-secondary"
                >
                  <Quote className="h-3 w-3" />
                  Ask selection in Side Question
                </button>
              )}
            </>
          )}
          <button
            type="button"
            onClick={() => {
              onQuote({ text: content.trim(), turn_id: turnId })
              clearSelection()
            }}
            className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-muted transition hover:bg-surface-subtle hover:text-ink-secondary"
          >
            <Quote className="h-3 w-3" />
            Quote reply
          </button>
          {onSideQuote && (
            <button
              type="button"
              onClick={() => {
                onSideQuote({ text: content.trim(), turn_id: turnId })
                clearSelection()
              }}
              className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-muted transition hover:bg-surface-subtle hover:text-ink-secondary"
            >
              <Quote className="h-3 w-3" />
              Ask in Side Question
            </button>
          )}
        </div>
      )}
    </div>
  )
}
