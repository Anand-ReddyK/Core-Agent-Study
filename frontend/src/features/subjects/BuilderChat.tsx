import { type ReactNode, type RefObject } from 'react'
import { Send, Sparkles } from 'lucide-react'
import type {
  StageEvent,
  SubjectDraftMessage,
  SubjectDraftProposal,
  ToolCallSummary,
} from '../../api/runtimeTypes'
import { AgentWorkTrace } from '../../components/AgentWorkTrace'
import { UsageFooter, latestDraftAssistantUsage } from '../../components/UsageFooter'
import {
  readDurationMs,
  readStages,
  readToolCalls,
} from '../live_study/LiveTranscript'
import { GrowingTextarea } from '../live_study/GrowingTextarea'

export type BuilderTimelineEntry =
  | { key: string; kind: 'user'; message: SubjectDraftMessage }
  | {
      key: string
      kind: 'assistant'
      message?: SubjectDraftMessage
      proposals: SubjectDraftProposal[]
    }

/**
 * One chronological presentation of persisted messages and proposals.
 * Proposals linked by message metadata stay next to the turn that produced them;
 * proposals without message linkage fall back to the end of the timeline so
 * create and edit builders render the same conversation order after reload.
 */
export function buildBuilderTimeline(
  messages: SubjectDraftMessage[],
  proposals: SubjectDraftProposal[],
): BuilderTimelineEntry[] {
  const sortedMessages = [...messages].sort(
    (a, b) => (a.position ?? 0) - (b.position ?? 0),
  )
  const byId = new Map(proposals.map((proposal) => [proposal.id, proposal]))
  const emitted = new Set<string>()
  const entries: BuilderTimelineEntry[] = []

  sortedMessages.forEach((message, index) => {
    const key = `m-${message.id || index}`
    if (message.role === 'user') {
      entries.push({ key, kind: 'user', message })
      return
    }
    const linked: SubjectDraftProposal[] = []
    const proposalId =
      typeof message.metadata?.proposal_id === 'string'
        ? message.metadata.proposal_id
        : null
    if (proposalId && byId.has(proposalId) && !emitted.has(proposalId)) {
      emitted.add(proposalId)
      linked.push(byId.get(proposalId)!)
    }
    entries.push({
      key,
      kind: 'assistant',
      message,
      proposals: linked,
    })
  })

  const fallback = proposals.filter((proposal) => !emitted.has(proposal.id))
  if (fallback.length > 0) {
    entries.push({
      key: 'proposals-fallback',
      kind: 'assistant',
      proposals: fallback,
    })
  }
  return entries
}

export interface BuilderChatProps {
  messages: SubjectDraftMessage[]
  proposals: SubjectDraftProposal[]
  renderProposal: (proposal: SubjectDraftProposal) => ReactNode
  pendingUserMessage: string | null
  streamingText: string
  busy: boolean
  stages: StageEvent[]
  currentStage: StageEvent | null
  startedAt: string | null
  thinking?: string
  toolCalls?: ToolCallSummary[]
  message: string
  onMessageChange: (next: string) => void
  onSubmit: () => void
  placeholder?: string
  busyLabel?: string
  readOnlyNote?: ReactNode
  notice?: ReactNode
  title?: string
  subtitle?: string
  statusBadge?: ReactNode
  hero?: ReactNode
  emptyState?: ReactNode
  compactChrome?: boolean
  paneRef?: RefObject<HTMLElement | null>
  transcriptRef?: RefObject<HTMLDivElement | null>
  paneTestId?: string
  transcriptTestId?: string
  composerTestId?: string
  className?: string
}

export function BuilderChat({
  messages,
  proposals,
  renderProposal,
  pendingUserMessage,
  streamingText,
  busy,
  stages,
  currentStage,
  startedAt,
  thinking = '',
  toolCalls = [],
  message,
  onMessageChange,
  onSubmit,
  placeholder = 'Ask a question or describe what to change…',
  busyLabel = 'Sending…',
  readOnlyNote,
  notice,
  title,
  subtitle,
  statusBadge,
  hero,
  emptyState,
  compactChrome = false,
  paneRef,
  transcriptRef,
  paneTestId = 'subject-builder-chat-pane',
  transcriptTestId = 'subject-draft-conversation',
  composerTestId,
  className = '',
}: BuilderChatProps) {
  const timeline = buildBuilderTimeline(messages, proposals)
  const latestUsage = latestDraftAssistantUsage(messages)
  const hasTimelineContent =
    timeline.length > 0 ||
    Boolean(pendingUserMessage) ||
    busy ||
    Boolean(streamingText) ||
    Boolean(hero)

  return (
    <section
      ref={paneRef}
      aria-label="Subject Builder chat"
      data-testid={paneTestId}
      data-builder-chat="shared"
      className={`flex h-full min-h-0 min-w-0 flex-col overflow-hidden rounded-xl border border-line bg-chat-surface ${className}`}
    >
      {title && (
        <div
          className={`flex shrink-0 min-w-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface ${
            compactChrome ? 'px-3 py-2' : 'px-4 py-3'
          }`}
        >
          <div className="min-w-0">
            <h2 className={`${compactChrome ? 'text-xs' : 'text-sm'} font-semibold text-ink`}>
              {title}
            </h2>
            {!compactChrome && subtitle && (
              <p className="mt-0.5 text-xs leading-relaxed text-ink-subtle">{subtitle}</p>
            )}
          </div>
          {statusBadge}
        </div>
      )}

      {notice}

      <div
        ref={transcriptRef}
        data-testid={transcriptTestId}
        className={`min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto ${
          compactChrome ? 'px-3.5 pt-5 pb-3' : 'px-5 pt-7 pb-5'
        }`}
        style={{
          backgroundImage: 'radial-gradient(var(--wb-dot-grid) 1px, transparent 1px)',
          backgroundSize: '18px 18px',
        }}
      >
        <div
          className={`mx-auto flex w-full max-w-[768px] flex-col gap-[22px] ${
            hero && !hasTimelineContent ? 'min-h-full justify-center' : ''
          }`}
        >
          {hero && !hasTimelineContent && hero}
          {emptyState && !hasTimelineContent && emptyState}

          {timeline.map((entry) =>
            entry.kind === 'user' ? (
              <div
                key={entry.key}
                data-testid="subject-draft-message-user"
                data-chat-turn="user"
                className="flex min-w-0 flex-col"
              >
                <div className="flex justify-end">
                  <div
                    data-chat-bubble="user"
                    className="max-w-[82%] whitespace-pre-wrap break-words rounded-[18px_18px_6px_18px] bg-primary-solid px-[15px] py-[10px] text-sm leading-[1.55] text-on-accent shadow-xs [overflow-wrap:anywhere]"
                  >
                    {entry.message.content}
                  </div>
                </div>
              </div>
            ) : (
              <AssistantTurn
                key={entry.key}
                message={entry.message}
                proposals={entry.proposals}
                renderProposal={renderProposal}
              />
            ),
          )}

          {pendingUserMessage && (
            <div
              data-testid="subject-draft-message-user"
              data-chat-turn="user"
              className="flex min-w-0 flex-col"
            >
              <div className="flex justify-end">
                <div
                  data-chat-bubble="user"
                  className="max-w-[82%] whitespace-pre-wrap break-words rounded-[18px_18px_6px_18px] bg-primary-solid px-[15px] py-[10px] text-sm leading-[1.55] text-on-accent shadow-xs [overflow-wrap:anywhere]"
                >
                  {pendingUserMessage}
                </div>
              </div>
            </div>
          )}

          {busy && (
            <AssistantTurn
              key="builder-busy"
              streamingText={streamingText}
              trace={
                <AgentWorkTrace
                  active
                  stages={stages}
                  currentStage={currentStage}
                  startedAt={startedAt}
                  thinking={thinking}
                  toolCalls={toolCalls}
                />
              }
            />
          )}
        </div>
      </div>

      {readOnlyNote ? (
        <div
          data-testid="subject-edit-readonly-note"
          className="shrink-0 border-t border-line bg-surface-subtle px-4 py-2.5 text-xs leading-relaxed text-ink-muted"
        >
          {readOnlyNote}
        </div>
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            onSubmit()
          }}
          className={`shrink-0 min-w-0 border-t border-line bg-surface ${
            compactChrome ? 'px-3 py-2' : 'space-y-2 px-4 py-3'
          }`}
        >
          <GrowingTextarea
            data-testid={composerTestId}
            rows={2}
            maxHeightPx={160}
            aria-label="Message Subject Builder"
            value={message}
            onChange={(event) => onMessageChange(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                onSubmit()
              }
            }}
            placeholder={placeholder}
            disabled={busy}
            className="w-full min-w-0 resize-none rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm leading-relaxed text-ink focus:border-primary-focus focus:outline-none disabled:bg-surface-subtle disabled:text-ink-muted"
          />
          <div
            className={`flex min-w-0 items-center justify-between gap-2 ${
              compactChrome ? 'mt-1.5' : ''
            }`}
          >
            {!compactChrome && (
              <p className="text-[11px] leading-snug text-ink-subtle">
                Enter to send · Shift+Enter for a new line
              </p>
            )}
            <button
              type="submit"
              disabled={busy || !message.trim()}
              aria-label="Send message"
              className="ml-auto inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-primary-solid px-3.5 py-1.5 text-xs font-medium text-on-accent transition hover:bg-primary-solid-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              {busy ? busyLabel : 'Send'}
            </button>
          </div>
        </form>
      )}
      <UsageFooter usage={latestUsage} ariaLabel="Latest Builder reply usage" />
    </section>
  )
}

function readPersistedThinking(metadata: Record<string, unknown>): string | null {
  const raw = metadata.thinking ?? metadata.reasoning
  return typeof raw === 'string' && raw.trim() ? raw : null
}

function readPersistedToolCalls(metadata: Record<string, unknown>): ToolCallSummary[] {
  const raw = metadata.tool_calls
  if (!Array.isArray(raw)) return []
  return readToolCalls(
    raw.filter((item): item is Record<string, unknown> =>
      Boolean(item && typeof item === 'object'),
    ),
  )
}

function AssistantTurn({
  message,
  proposals = [],
  streamingText,
  trace,
  renderProposal,
}: {
  message?: SubjectDraftMessage
  proposals?: SubjectDraftProposal[]
  streamingText?: string
  trace?: ReactNode
  renderProposal?: (proposal: SubjectDraftProposal) => ReactNode
}) {
  const content = message?.content ?? streamingText ?? ''
  const isStreaming = Boolean(streamingText) || Boolean(trace)
  const metadata = message?.metadata ?? {}
  const persistedThinking = message ? readPersistedThinking(metadata) : null
  const persistedToolCalls = message ? readPersistedToolCalls(metadata) : []
  const persistedStages = message ? readStages(metadata) : []
  const hasPersistedTrace =
    Boolean(message) &&
    (Boolean(persistedThinking) ||
      persistedToolCalls.length > 0 ||
      persistedStages.length > 0)
  return (
    <div
      data-testid="subject-draft-message-assistant"
      data-chat-turn="assistant"
      data-streaming={isStreaming ? 'true' : undefined}
      className="flex min-w-0 flex-col"
    >
      <div className="flex min-w-0 items-start gap-3">
        <div
          data-builder-avatar
          aria-hidden="true"
          className="mt-px flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-[9px] bg-primary-soft text-primary-strong"
        >
          <Sparkles className="h-[15px] w-[15px]" />
        </div>
        <div className="min-w-0 flex-1 pt-px">
          <p className="mb-1 text-xs leading-4 font-semibold text-ink-soft">
            Subject Builder
          </p>
          {hasPersistedTrace && (
            <div className="mb-1.5 space-y-1.5">
              <AgentWorkTrace
                active={false}
                thinking={persistedThinking}
                toolCalls={persistedToolCalls}
                stages={persistedStages}
                durationMs={readDurationMs(metadata)}
              />
            </div>
          )}
          {trace && <div className="space-y-2">{trace}</div>}
          {content && (
            <p
              data-chat-bubble="assistant"
              className="m-0 whitespace-pre-wrap break-words text-sm leading-[1.65] text-ink [overflow-wrap:anywhere]"
            >
              {content}
            </p>
          )}
          {proposals.map((proposal) =>
            renderProposal ? (
              <div
                key={proposal.id}
                data-proposal-slot
                className="mt-3.5 first:mt-3.5"
              >
                {renderProposal(proposal)}
              </div>
            ) : null,
          )}
        </div>
      </div>
    </div>
  )
}
