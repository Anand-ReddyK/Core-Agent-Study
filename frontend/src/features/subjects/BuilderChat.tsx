import { type ReactNode, type RefObject } from 'react'
import { ArrowUp, Sparkles } from 'lucide-react'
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
  composerNote?: string
  readOnlyNote?: ReactNode
  notice?: ReactNode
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
  placeholder = 'Message Subject Builder…',
  busyLabel = 'Sending…',
  composerNote = 'One proposal is active at a time. Nothing becomes a live Subject until Create Subject.',
  readOnlyNote,
  notice,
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
    Boolean(streamingText)

  return (
    <section
      ref={paneRef}
      aria-label="Subject Builder chat"
      data-testid={paneTestId}
      data-builder-chat="shared"
      className={`flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-surface ${className}`}
    >
      {notice}

      <div
        ref={transcriptRef}
        data-testid={transcriptTestId}
        className={`min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto ${
          compactChrome ? 'px-3.5 pt-5 pb-3' : 'px-5 pt-7 pb-5'
        }`}
      >
        <div
          className={`mx-auto flex w-full flex-col gap-[22px] ${
            !hasTimelineContent
              ? hero
                ? 'max-w-[820px] min-h-full justify-center pb-2.5'
                : 'max-w-[768px] min-h-full justify-center'
              : 'max-w-[768px]'
          }`}
        >
          {!hasTimelineContent && (hero || emptyState)}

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
        <div
          className={`shrink-0 min-w-0 bg-surface ${
            compactChrome ? 'px-3 pt-2 pb-3' : 'px-5 pt-2.5 pb-3.5'
          }`}
        >
          <div className="mx-auto w-full max-w-[768px]">
            <form
              onSubmit={(event) => {
                event.preventDefault()
                onSubmit()
              }}
              className="builder-composer-box min-w-0"
            >
              <GrowingTextarea
                data-testid={composerTestId}
                rows={1}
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
                className="w-full min-w-0 resize-none border-0 bg-transparent p-0.5 text-sm leading-[1.55] text-ink placeholder:text-ink-subtle focus:outline-none disabled:text-ink-muted"
              />
              <div className="mt-1 flex min-w-0 items-center justify-between gap-2.5">
                {!compactChrome ? (
                  <p className="text-[11px] leading-4 text-ink-subtle">
                    Enter to send · Shift+Enter for a new line
                  </p>
                ) : (
                  <span aria-hidden="true" />
                )}
                <button
                  type="submit"
                  disabled={busy || !message.trim()}
                  aria-label="Send message"
                  title={busy ? busyLabel : 'Send'}
                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary-solid text-on-accent transition hover:bg-primary-solid-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <ArrowUp className="h-[17px] w-[17px]" aria-hidden="true" />
                </button>
              </div>
            </form>
            <p className="mt-[7px] text-center text-[11px] leading-4 text-ink-faint">
              {composerNote}
            </p>
          </div>
        </div>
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
