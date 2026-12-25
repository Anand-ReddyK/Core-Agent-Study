import type { ReactNode } from 'react'

export type PromptView = 'rendered' | 'raw'

export interface PromptSection {
  id: string
  title: string
  content: string
}

export function PromptViewToggle({
  view,
  viewLabel,
  onChange,
}: {
  view: PromptView
  viewLabel: string
  onChange: (view: PromptView) => void
}) {
  return (
    <div
      role="group"
      aria-label={viewLabel}
      className="inline-flex rounded-lg border border-line bg-surface-subtle p-0.5"
    >
      {(
        [
          { id: 'rendered' as const, label: 'Rendered sections' },
          { id: 'raw' as const, label: 'Raw request' },
        ]
      ).map((option) => (
        <button
          key={option.id}
          type="button"
          aria-pressed={view === option.id}
          onClick={() => onChange(option.id)}
          className={`rounded-md px-3 py-1 text-[11px] font-medium transition ${
            view === option.id
              ? 'bg-surface text-ink shadow-xs ring-1 ring-line'
              : 'text-ink-subtle hover:text-ink-secondary'
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

export function PromptSections({
  sections,
  testIdPrefix,
  emptyMessage,
  headerExtra,
}: {
  sections: PromptSection[]
  testIdPrefix: string
  emptyMessage: string
  headerExtra?: ReactNode
}) {
  return (
    <div data-testid={`${testIdPrefix}-rendered-view`} className="space-y-2.5">
      {headerExtra}
      {sections.length === 0 ? (
        <p className="text-xs text-ink-faint">{emptyMessage}</p>
      ) : (
        sections.map((section) => (
          <details
            key={section.id}
            open
            data-testid={`${testIdPrefix}-section-${section.id}`}
            className="group rounded-xl border border-line bg-surface"
          >
            <summary className="flex cursor-pointer list-none items-center justify-between gap-2 rounded-xl px-3.5 py-2.5 text-xs font-semibold text-ink-secondary transition hover:bg-surface-subtle [&::-webkit-details-marker]:hidden">
              <span className="min-w-0 truncate">{section.title}</span>
              <span className="shrink-0 font-mono text-[10px] font-normal text-ink-faint">
                {section.content.length.toLocaleString('en-US')} chars
              </span>
            </summary>
            <pre
              data-testid={`${testIdPrefix}-section-content-${section.id}`}
              className="max-h-[38vh] overflow-auto whitespace-pre-wrap break-words border-t border-line-subtle bg-surface-subtle px-3.5 py-3 font-mono text-[11px] leading-relaxed text-ink-secondary"
            >
              {section.content}
            </pre>
          </details>
        ))
      )}
    </div>
  )
}

export function PromptRawView({
  rawText,
  testIdPrefix,
}: {
  rawText: string
  testIdPrefix: string
}) {
  return (
    <pre
      data-testid={`${testIdPrefix}-raw-view`}
      className="max-h-[55vh] overflow-auto whitespace-pre-wrap break-words rounded-xl border border-line bg-surface-subtle p-4 font-mono text-[11px] leading-relaxed text-ink-secondary"
    >
      {rawText}
    </pre>
  )
}
