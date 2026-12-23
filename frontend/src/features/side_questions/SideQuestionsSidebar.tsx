import type { ReactNode } from 'react'
import { Send, X } from 'lucide-react'
import type { SessionTurnOut } from '../../api/runtimeTypes'
import {
  AssistantMessageBody,
  readArtifacts,
  readDurationMs,
  readStages,
  readToolCalls,
  readVerification,
} from '../live_study/LiveTranscript'
import { QuoteableMessage } from './QuoteableMessage'
import {
  quoteForTurn,
  type SideQuestionGroup,
  type SideQuestionQuote,
} from './sideQuestions'

interface SideQuestionsSidebarProps {
  subjectId: string
  sessionId: string
  sessionStatus: string
  group: SideQuestionGroup
  isDraft?: boolean
  turns: SessionTurnOut[]
  liveElement?: ReactNode
  streaming: boolean
  pendingInterrupt: boolean
  draft: string
  onDraftChange: (value: string) => void
  pendingQuote: SideQuestionQuote | null
  onClearPendingQuote: () => void
  onSend: () => void
  onQuoteSideTurn: (quote: SideQuestionQuote) => void
  onClose: () => void
}

export function SideQuestionsSidebar({
  subjectId,
  sessionId,
  sessionStatus,
  group,
  isDraft = false,
  turns,
  liveElement = null,
  streaming,
  pendingInterrupt,
  draft,
  onDraftChange,
  pendingQuote,
  onClearPendingQuote,
  onSend,
  onQuoteSideTurn,
  onClose,
}: SideQuestionsSidebarProps) {
  const sessionClosed = sessionStatus === 'closed'
  const readOnly = sessionClosed || group.status === 'frozen' || group.frozen
  const readOnlyReason = sessionClosed
    ? 'This session is closed, so this side question is read-only. Its turns stay available from history.'
    : 'This side question is read-only because the main conversation moved on. Reopen it from its timeline marker or Sessions history to reread it.'
  const title = group.title?.trim() || (isDraft ? 'New side question' : 'Side question')
  const canSend = !readOnly && !streaming && !pendingInterrupt && draft.trim().length > 0

  return (
    <aside
      aria-label="Side questions sidebar"
      data-testid="side-questions-sidebar"
      className="flex min-h-0 w-full shrink-0 flex-col overflow-hidden rounded-xl border border-line bg-surface shadow-xs lg:h-full lg:w-[360px] lg:max-w-[380px]"
    >
      <div className="flex shrink-0 items-start justify-between gap-2 border-b border-line bg-surface-subtle px-3.5 py-2.5">
        <div className="min-w-0">
          <h2 className="truncate text-sm font-semibold text-ink">{title}</h2>
          <p className="mt-0.5 text-[11px] text-ink-subtle">
            Same tutor, model, context, and study tools — a detour inside this conversation.
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {readOnly && (
            <span className="rounded-full bg-surface-muted px-2 py-0.5 text-[10px] font-medium text-ink-muted">
              Read-only
            </span>
          )}
          <button
            type="button"
            aria-label="Close side question sidebar"
            title="Close side questions"
            onClick={onClose}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-line bg-surface text-ink-muted transition hover:bg-surface-subtle hover:text-ink-secondary"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="min-h-0 min-w-0 flex-1 space-y-3 overflow-x-hidden overflow-y-auto px-3.5 py-3">
        {readOnly && (
          <div
            role="status"
            data-testid="side-question-read-only"
            className="rounded-lg border border-info-line bg-info-soft px-3 py-2 text-xs text-info-text-deep"
          >
            {readOnlyReason}
          </div>
        )}
        {turns.length === 0 && !liveElement && !streaming ? (
          <p className="py-6 text-center text-xs text-ink-subtle">
            Your side question will stay in this sidebar without interrupting the main lesson.
          </p>
        ) : (
          turns.map((turn) => {
            if (turn.role === 'user') {
              const quote = quoteForTurn(turn)
              return (
                <div key={turn.id} className="flex justify-end">
                  <div className="max-w-[92%] space-y-1.5 rounded-2xl rounded-tr-sm bg-primary-solid px-3.5 py-2.5 text-sm text-on-accent shadow-xs">
                    {quote && (
                      <blockquote
                        data-testid="side-question-turn-quote"
                        className="whitespace-pre-wrap border-l-2 border-on-accent/40 pl-2 text-[11px] italic text-on-accent/85"
                      >
                        Quoted: {quote.text}
                      </blockquote>
                    )}
                    <p className="whitespace-pre-wrap">{turn.content}</p>
                  </div>
                </div>
              )
            }
            const body = (
              <AssistantMessageBody
                subjectId={subjectId}
                sessionId={sessionId}
                turnId={turn.id}
                content={turn.content}
                thinking={turn.thinking}
                toolCalls={readToolCalls(turn.tool_calls)}
                artifacts={readArtifacts(turn.metadata)}
                verification={readVerification(turn.metadata)}
                stages={readStages(turn.metadata)}
                durationMs={readDurationMs(turn.metadata)}
                providerId={turn.provider_id}
                modelId={turn.model_id}
                aborted={Boolean(turn.metadata?.aborted)}
                stoppedAtStage={
                  typeof turn.metadata?.stopped_at_stage === 'string'
                    ? turn.metadata.stopped_at_stage
                    : null
                }
                errorCode={
                  typeof turn.metadata?.error_code === 'string'
                    ? turn.metadata.error_code
                    : null
                }
              />
            )
            if (readOnly) {
              return <div key={turn.id}>{body}</div>
            }
            return (
              <QuoteableMessage
                key={turn.id}
                content={turn.content}
                turnId={turn.id}
                onQuote={(quote) => onQuoteSideTurn(quote)}
              >
                {body}
              </QuoteableMessage>
            )
          })
        )}
        {liveElement}
        {streaming && !liveElement && (
          <div className="rounded-xl border border-line bg-surface-subtle px-3 py-2 text-xs text-ink-muted">
            Asking the same tutor…
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (canSend) onSend()
        }}
        className="shrink-0 space-y-2 border-t border-line bg-surface p-3"
      >
        {pendingQuote && !readOnly && (
          <div
            data-testid="side-question-pending-quote"
            className="flex items-start justify-between gap-2 rounded-lg border border-line-strong bg-surface-subtle px-2.5 py-2 text-[11px] text-ink-secondary"
          >
            <div className="min-w-0">
              <p className="font-semibold text-ink-muted">Quoted</p>
              <p className="mt-0.5 whitespace-pre-wrap break-words">{pendingQuote.text}</p>
            </div>
            <button
              type="button"
              aria-label="Remove quote"
              onClick={onClearPendingQuote}
              className="shrink-0 rounded p-1 text-ink-faint transition hover:bg-surface hover:text-ink-secondary"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        )}
        <textarea
          aria-label="Side question message"
          rows={2}
          disabled={readOnly || streaming || pendingInterrupt}
          value={draft}
          onChange={(e) => onDraftChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              if (canSend) onSend()
            }
          }}
          placeholder={
            readOnly
              ? 'This side question is read-only.'
              : pendingInterrupt
                ? 'Resolve the pending interrupt before sending a new message.'
                : streaming
                  ? 'Wait for the current reply to finish…'
                  : pendingQuote
                    ? 'Ask about the quoted text…'
                    : 'Ask a side question…'
          }
          className="w-full resize-none rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none disabled:bg-surface-subtle disabled:text-ink-subtle"
        />
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] text-ink-faint">
            {readOnly ? 'Reopen anytime from history.' : 'Same study session and tools.'}
          </span>
          <button
            type="submit"
            disabled={!canSend}
            className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            {streaming ? 'Waiting…' : 'Send side question'}
          </button>
        </div>
      </form>
    </aside>
  )
}
