import { useEffect, useMemo, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import {
  BarChart3,
  Bug,
  RefreshCw,
  ShieldCheck,
  X,
} from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type {
  OpeningPromptResponse,
  OpeningPromptSnapshot,
  SessionTurnOut,
  SessionUsageResponse,
} from '../../api/runtimeTypes'
import type { SessionResponse } from '../../api/types'
import { formatDateTime } from '../../lib/format'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import {
  PromptRawView,
  PromptSections,
  PromptViewToggle,
  type PromptView,
} from '../../components/InspectorPrompt'
import {
  UsageInspectorPanel,
  workSplitRowsFromKind,
} from '../../components/InspectorUsage'
import { readVerification } from './LiveTranscript'

interface SessionInspectorProps {
  open: boolean
  onClose: () => void
  session: SessionResponse
  turns: SessionTurnOut[]
  promptCaptureEnabled: boolean
  onPromptCaptureChange?: (enabled: boolean) => Promise<unknown> | void
}

type InspectorTab = 'prompt' | 'usage' | 'verifier'

const VERIFICATION_STATUS_META: Record<string, { label: string; badgeClass: string }> = {
  verified: {
    label: 'Verified',
    badgeClass: 'bg-success-soft text-success-text-deep ring-1 ring-inset ring-success-line',
  },
  caution: {
    label: 'Caution',
    badgeClass: 'bg-warning-soft text-warning-text-deep ring-1 ring-inset ring-warning-line',
  },
  correction_needed: {
    label: 'Correction needed',
    badgeClass: 'bg-danger-soft text-danger-text-deep ring-1 ring-inset ring-danger-line',
  },
  running: {
    label: 'Running',
    badgeClass: 'bg-primary-soft text-primary-deep ring-1 ring-inset ring-primary-line',
  },
  unavailable: {
    label: 'Unavailable',
    badgeClass: 'bg-surface-muted text-ink-muted ring-1 ring-inset ring-line',
  },
}

function titleCaseIdentifier(value: string): string {
  return value
    .split(/[_-]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ')
}

function verificationStatusMeta(status: string): { label: string; badgeClass: string } {
  return (
    VERIFICATION_STATUS_META[status] ?? {
      label: titleCaseIdentifier(status),
      badgeClass: 'bg-surface-muted text-ink-muted ring-1 ring-inset ring-line',
    }
  )
}

function PromptSnapshotCard({
  snapshot,
  view,
  onViewChange,
  testIdPrefix,
  viewLabel,
  title,
}: {
  snapshot: OpeningPromptSnapshot
  view: PromptView
  onViewChange: (view: PromptView) => void
  testIdPrefix: string
  viewLabel: string
  title?: string
}) {
  return (
    <div className="space-y-3">
      {title && <h3 className="text-xs font-semibold text-ink">{title}</h3>}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border border-line bg-surface-subtle px-3.5 py-2.5 text-[11px] text-ink-muted">
        <span>
          Provider:{' '}
          <strong className="font-mono text-ink-secondary">
            {snapshot.provider_id || '—'}
          </strong>
        </span>
        <span>
          Model:{' '}
          <strong className="font-mono text-ink-secondary">
            {snapshot.model_id || '—'}
          </strong>
        </span>
        <span>
          Captured:{' '}
          <strong className="text-ink-secondary">
            {formatDateTime(snapshot.captured_at)}
          </strong>
        </span>
        <span>
          {snapshot.messages.length} message
          {snapshot.messages.length === 1 ? '' : 's'}
        </span>
      </div>

      <PromptViewToggle view={view} viewLabel={viewLabel} onChange={onViewChange} />

      {view === 'raw' ? (
        <PromptRawView rawText={snapshot.raw_text} testIdPrefix={testIdPrefix} />
      ) : (
        <PromptSections
          sections={snapshot.sections}
          testIdPrefix={testIdPrefix}
          emptyMessage="No readable sections were found in the captured prompt."
        />
      )}
    </div>
  )
}

export function SessionInspector({
  open,
  onClose,
  session,
  turns,
  promptCaptureEnabled,
  onPromptCaptureChange,
}: SessionInspectorProps) {
  const [activeTab, setActiveTab] = useState<InspectorTab>('prompt')
  const [promptView, setPromptView] = useState<PromptView>('rendered')
  const [latestPromptView, setLatestPromptView] = useState<PromptView>('rendered')
  const [promptData, setPromptData] = useState<OpeningPromptResponse | null>(null)
  const [usageData, setUsageData] = useState<SessionUsageResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [captureChecked, setCaptureChecked] = useState(promptCaptureEnabled)
  const [captureSaving, setCaptureSaving] = useState(false)
  const [captureError, setCaptureError] = useState<string | null>(null)

  useEffect(() => {
    setCaptureChecked(promptCaptureEnabled)
  }, [promptCaptureEnabled])

  useEffect(() => {
    if (!open) return
    setLoading(true)
    setLoadError(null)
    const controller = new AbortController()
    Promise.all([
      api.sessions.openingPrompt(session.id, controller.signal),
      api.sessions.usage(session.id, controller.signal),
    ])
      .then(([prompt, usage]) => {
        if (controller.signal.aborted) return
        setPromptData(prompt)
        setUsageData(usage)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setLoadError(getErrorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [open, session.id, reloadToken, turns.length])

  useEffect(() => {
    if (!open) return
    setCaptureError(null)
  }, [open, session.id])

  const handleCaptureToggle = async (next: boolean) => {
    const previous = captureChecked
    setCaptureChecked(next)
    setCaptureSaving(true)
    setCaptureError(null)
    try {
      await onPromptCaptureChange?.(next)
    } catch (err) {
      setCaptureChecked(previous)
      setCaptureError(getErrorMessage(err))
    } finally {
      setCaptureSaving(false)
    }
  }

  const usage = usageData
  const workSplitRows = useMemo(
    () =>
      workSplitRowsFromKind(usage?.by_kind, {
        foreground: 'Tutor · Foreground',
        background: 'Background work',
      }),
    [usage],
  )

  const verifierItems = useMemo(
    () =>
      turns
        .map((turn) => ({ turn, verification: readVerification(turn.metadata ?? {}) }))
        .filter(
          (
            item,
          ): item is {
            turn: SessionTurnOut
            verification: NonNullable<ReturnType<typeof readVerification>>
          } => Boolean(item.verification),
        )
        .reverse(),
    [turns],
  )

  const prompt = promptData
  const latestPrompt = prompt?.latest?.captured ? prompt.latest : null
  const notCaptured = !loading && prompt ? !prompt.captured : false
  const captureEligible = session.mode === 'learn' || session.mode === 'revise'
  const captureModeLabel =
    session.mode === 'learn' ? 'Learn' : session.mode === 'revise' ? 'Revise' : 'Learn/Revise'
  const capturePromptLabel = `Capture opening ${captureModeLabel} prompt`
  const latestPromptTitle =
    session.mode === 'revise'
      ? 'Latest Revise request'
      : session.mode === 'learn'
        ? 'Latest Learn request'
        : 'Latest request'

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose()
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex justify-end">
          <Dialog.Popup
            data-testid="session-inspector"
            className="flex h-full w-full max-w-3xl flex-col border-l border-line bg-surface shadow-2xl outline-none"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-5 py-4 sm:px-6">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <Bug className="h-4 w-4 shrink-0 text-warning-text-strong" />
                  <Dialog.Title className="text-base font-semibold text-ink">
                    Session Inspector
                  </Dialog.Title>
                </div>
                <Dialog.Description className="mt-0.5 truncate font-mono text-xs text-ink-subtle">
                  {session.mode} · {session.id}
                  {session.targets.length > 0 ? ` · ${session.targets.join(', ')}` : ''}
                </Dialog.Description>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  onClick={() => setReloadToken((value) => value + 1)}
                  aria-label="Refresh inspector data"
                  title="Refresh inspector data"
                  className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
                >
                  <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
                </button>
                <Dialog.Close
                  aria-label="Close session inspector"
                  className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
                >
                  <X className="h-4 w-4" />
                </Dialog.Close>
              </div>
            </div>

            <div
              role="tablist"
              aria-label="Session inspector sections"
              className="flex shrink-0 gap-1 border-b border-line bg-surface-subtle px-4 sm:px-6"
            >
              {(
                [
                  { id: 'prompt' as const, label: 'Opening Prompt', icon: Bug },
                  { id: 'usage' as const, label: 'Usage', icon: BarChart3 },
                  {
                    id: 'verifier' as const,
                    label: `Verifier${verifierItems.length > 0 ? ` (${verifierItems.length})` : ''}`,
                    icon: ShieldCheck,
                  },
                ]
              ).map((tab) => {
                const Icon = tab.icon
                const selected = activeTab === tab.id
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    id={`inspector-tab-${tab.id}`}
                    aria-selected={selected}
                    aria-controls={`inspector-panel-${tab.id}`}
                    onClick={() => setActiveTab(tab.id)}
                    className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-medium transition ${
                      selected
                        ? 'border-primary text-primary-strong'
                        : 'border-transparent text-ink-subtle hover:text-ink-soft'
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    {tab.label}
                  </button>
                )
              })}
            </div>

            <div
              id={`inspector-panel-${activeTab}`}
              role="tabpanel"
              aria-labelledby={`inspector-tab-${activeTab}`}
              className="min-h-0 flex-1 overflow-y-auto px-5 py-4 sm:px-6"
            >
              {loadError && (
                <div className="mb-4">
                  <FeedbackBanner
                    tone="error"
                    message={loadError}
                    onDismiss={() => setLoadError(null)}
                  />
                </div>
              )}

              {activeTab === 'prompt' && (
                <div className="space-y-4">
                  <section className="rounded-xl border border-warning-line bg-warning-soft/40 p-3.5">
                    <label
                      htmlFor="inspector-prompt-capture"
                      className="flex cursor-pointer items-start gap-2.5"
                    >
                      <input
                        id="inspector-prompt-capture"
                        type="checkbox"
                        aria-label={capturePromptLabel}
                        checked={captureChecked}
                        disabled={captureSaving}
                        onChange={(event) => void handleCaptureToggle(event.target.checked)}
                        className="mt-0.5 h-4 w-4 rounded border-line-strong"
                      />
                      <span className="min-w-0 space-y-0.5">
                        <span className="block text-xs font-semibold text-ink">
                          {capturePromptLabel}
                        </span>
                        <span className="block text-[11px] text-ink-muted">
                          Opt-in snapshots of actual Learn and Revise requests sent to the model:
                          the opening request and the latest request are kept separately. Existing
                          snapshots persist when capture is turned off.
                        </span>
                      </span>
                    </label>
                    {captureError && (
                      <p role="alert" className="mt-2 text-[11px] text-danger-text-deep">
                        {captureError}
                      </p>
                    )}
                  </section>

                  {loading && !prompt ? (
                    <p className="py-8 text-center text-xs text-ink-subtle">
                      Loading opening prompt…
                    </p>
                  ) : (
                    <div className="space-y-4">
                      {prompt?.captured && (
                        <PromptSnapshotCard
                          snapshot={prompt}
                          view={promptView}
                          onViewChange={setPromptView}
                          testIdPrefix="opening-prompt"
                          viewLabel="Opening prompt view"
                        />
                      )}

                      {latestPrompt && (
                        <PromptSnapshotCard
                          snapshot={latestPrompt}
                          view={latestPromptView}
                          onViewChange={setLatestPromptView}
                          testIdPrefix="latest-prompt"
                          viewLabel="Latest request view"
                          title={latestPromptTitle}
                        />
                      )}

                      {notCaptured && !latestPrompt && (
                        <div
                          data-testid="opening-prompt-empty"
                          className="space-y-2 rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5"
                        >
                          <p className="text-sm font-medium text-ink-secondary">
                            No opening prompt snapshot captured
                          </p>
                          <p className="text-xs leading-relaxed text-ink-subtle">
                            Turn on <strong>{capturePromptLabel}</strong> before starting a new{' '}
                            {captureEligible ? captureModeLabel : 'Learn or Revise'} session. The
                            opening snapshot is taken at the model-call seam from the exact request
                            sent and is never reconstructed from later database state; the latest
                            request snapshot is refreshed while capture is enabled.
                          </p>
                          {!captureEligible && (
                            <p className="text-xs text-ink-faint">
                              This {session.mode} session is not eligible — only Learn and Revise
                              sessions capture an opening prompt.
                            </p>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}

              {activeTab === 'usage' && (
                <UsageInspectorPanel
                  usage={usage}
                  loading={loading}
                  loadingLabel="Loading session usage…"
                  workSplitRows={workSplitRows}
                  legendNote={
                    <>
                      <strong>—</strong> means the provider did not report that metric (missing
                      usage). <strong>0</strong> or <strong>0%</strong> means a real reported zero.
                      Foreground bars are tutor work; background bars are verifier and helper work.
                    </>
                  }
                  scopeNote="Usage is stored separately from opening prompt capture and stays available even when prompt capture is off."
                />
              )}

              {activeTab === 'verifier' && (
                <div className="space-y-3">
                  <div className="rounded-lg border border-line-subtle bg-surface-subtle px-3.5 py-2.5 text-[11px] text-ink-subtle">
                    Verifier diagnostics are saved on turns independently of the opening prompt
                    capture setting.
                  </div>
                  {verifierItems.length === 0 ? (
                    <div
                      data-testid="verifier-diagnostics-empty"
                      className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5 text-xs text-ink-faint"
                    >
                      No verifier diagnostics recorded for this session.
                    </div>
                  ) : (
                    <div className="space-y-2.5">
                      {verifierItems.map(({ turn, verification }) => (
                        <article
                          key={turn.id}
                          data-testid="verifier-diagnostic"
                          className="rounded-xl border border-line bg-surface p-3.5"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span
                              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${verificationStatusMeta(verification.status).badgeClass}`}
                            >
                              {verificationStatusMeta(verification.status).label}
                            </span>
                            <span className="font-mono text-[10px] text-ink-faint">
                              {formatDateTime(turn.created_at)} · {turn.id}
                            </span>
                          </div>
                          <p className="mt-2 whitespace-pre-wrap text-xs text-ink-secondary">
                            {verification.note || 'No diagnostic note recorded.'}
                          </p>
                          {verification.pointer && (
                            <p className="mt-1.5 text-[11px] text-ink-muted">
                              Pointer: {verification.pointer}
                            </p>
                          )}
                          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-ink-faint">
                            {verification.claim_id && (
                              <span>
                                Claim:{' '}
                                <span className="font-mono text-ink-muted">
                                  {verification.claim_id}
                                </span>
                              </span>
                            )}
                            {verification.source_ids && verification.source_ids.length > 0 && (
                              <span>
                                Sources:{' '}
                                <span className="font-mono text-ink-muted">
                                  {verification.source_ids.join(', ')}
                                </span>
                              </span>
                            )}
                            {verification.error_code && (
                              <span className="font-mono">{verification.error_code}</span>
                            )}
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
