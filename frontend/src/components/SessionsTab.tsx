import { useEffect, useState } from 'react'
import { AlertTriangle, MessageSquare, Pause, Play, Plus, Sparkles, Square } from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import type { ReadinessResult, ResearchBatchContext } from '../api/runtimeTypes'
import type { SessionResponse, SubjectResponse } from '../api/types'
import { formatDateTime, splitCommaList, statusBadgeClass } from '../lib/format'
import { SessionChatView } from './SessionChatView'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface SessionsTabProps {
  subject: SubjectResponse
  sessions: SessionResponse[]
  providersVersion?: number
  focusSessionId?: string | null
  researchContextBySession?: Record<string, ResearchBatchContext>
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSessionUpdated?: (session: SessionResponse) => void
  onLaunchResearchBatch?: (ctx: ResearchBatchContext) => Promise<void> | void
  onRefresh: () => Promise<void>
}

export function SessionsTab({
  subject,
  sessions,
  providersVersion,
  focusSessionId = null,
  researchContextBySession = {},
  onOpenSettings,
  onSessionUpdated,
  onLaunchResearchBatch,
  onRefresh,
}: SessionsTabProps) {
  const [mode, setMode] = useState('learn')
  const [targetsText, setTargetsText] = useState('')
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(focusSessionId)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [blockedReadiness, setBlockedReadiness] = useState<ReadinessResult | null>(null)

  useEffect(() => {
    if (focusSessionId) {
      setSelectedSessionId(focusSessionId)
    }
  }, [focusSessionId])

  const selectedSession =
    sessions.find((s) => s.id === selectedSessionId) ??
    sessions.find((s) => s.status === 'active' || s.status === 'paused') ??
    sessions[0] ??
    null

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    setBlockedReadiness(null)
    try {
      const created = await api.sessions.create({
        subject_id: subject.id,
        mode: mode.trim() || 'study',
        targets: splitCommaList(targetsText),
      })
      setTargetsText('')
      setSelectedSessionId(created.id)
      await onRefresh()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'pack_missing' && err.readiness) {
        setBlockedReadiness(err.readiness)
      } else {
        setError(getErrorMessage(err))
      }
    } finally {
      setBusy(false)
    }
  }

  const handleAction = async (
    sessionId: string,
    action: 'pause' | 'resume' | 'close',
  ) => {
    setBusy(true)
    setError(null)
    try {
      if (action === 'pause') await api.sessions.pause(sessionId)
      else if (action === 'resume') await api.sessions.resume(sessionId)
      else await api.sessions.close(sessionId)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Study Sessions</h2>
          <p className="text-xs text-slate-500">
            Deterministic session lifecycle scoped to {subject.title}.
          </p>
        </div>

        <form
          onSubmit={(e) => void handleStart(e)}
          className="flex flex-wrap items-center gap-2"
        >
          <select
            aria-label="Session mode"
            value={mode}
            onChange={(e) => setMode(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          >
            <option value="learn">learn</option>
            <option value="research">research</option>
            <option value="revise">revise</option>
            <option value="interview">interview</option>
            <option value="study">study</option>
          </select>
          <input
            type="text"
            value={targetsText}
            onChange={(e) => setTargetsText(e.target.value)}
            placeholder="Targets (comma-separated)"
            className="w-48 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            <Plus className="h-4 w-4" />
            Start Session
          </button>
        </form>
      </div>

      {error && (
        <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
      )}

      {blockedReadiness && (
        <div
          role="alert"
          data-testid="session-pack-missing-prompt"
          className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
            <div className="space-y-1">
              <p className="font-semibold text-amber-950">
                Cannot start learn session: Knowledge Pack missing
              </p>
              <p className="text-amber-900">
                Topic <strong>{blockedReadiness.topic_title || blockedReadiness.topic_id}</strong>{' '}
                needs Knowledge Packs for:{' '}
                {Array.from(
                  new Set([
                    ...blockedReadiness.missing_subtopics.map((s) => s.title),
                    ...blockedReadiness.sibling_unpacked.map((s) => s.title),
                  ]),
                ).join(', ') || blockedReadiness.subtopic_id}
                .
              </p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {onLaunchResearchBatch && (
              <button
                type="button"
                onClick={() => {
                  const uniqueIds = Array.from(
                    new Set([
                      ...blockedReadiness.missing_subtopics.map((s) => s.id),
                      ...blockedReadiness.sibling_unpacked.map((s) => s.id),
                    ]),
                  )
                  void onLaunchResearchBatch({
                    topicId: blockedReadiness.topic_id ?? undefined,
                    topicTitle: blockedReadiness.topic_title ?? undefined,
                    subtopicIds: uniqueIds.length > 0 ? uniqueIds : undefined,
                  })
                  setBlockedReadiness(null)
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white shadow-xs hover:bg-indigo-700"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Research Topic Batch
              </button>
            )}
            <button
              type="button"
              onClick={() => setBlockedReadiness(null)}
              className="rounded-md border border-amber-300 bg-white px-2.5 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {sessions.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
          No sessions recorded for this Subject yet.
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2.5">Session</th>
                <th className="px-4 py-2.5">Status</th>
                <th className="px-4 py-2.5">Started</th>
                <th className="px-4 py-2.5">Targets</th>
                <th className="px-4 py-2.5 text-right">Controls</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {sessions.map((session) => {
                const isSelected = selectedSession?.id === session.id
                return (
                <tr
                  key={session.id}
                  data-testid={`session-row-${session.id}`}
                  className={isSelected ? 'bg-indigo-50/40' : undefined}
                >
                  <td className="px-4 py-3">
                    <div className="font-medium capitalize text-slate-900">
                      {session.mode}
                    </div>
                    <div className="font-mono text-xs text-slate-400">
                      {session.id}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium capitalize ${statusBadgeClass(
                        session.status,
                      )}`}
                    >
                      {session.status}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-600">
                    {formatDateTime(session.started_at)}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap gap-1">
                      {session.targets.length > 0 ? (
                        session.targets.map((t) => (
                          <span
                            key={t}
                            className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600"
                          >
                            {t}
                          </span>
                        ))
                      ) : (
                        <span className="text-xs text-slate-400">—</span>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setSelectedSessionId(session.id)}
                        className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs font-medium ${
                          isSelected
                            ? 'border-indigo-300 bg-indigo-100 text-indigo-800'
                            : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                        }`}
                      >
                        <MessageSquare className="h-3 w-3" />
                        Chat
                      </button>
                      {session.status === 'active' && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleAction(session.id, 'pause')}
                          className="inline-flex items-center gap-1 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-800 hover:bg-amber-100 disabled:opacity-50"
                        >
                          <Pause className="h-3 w-3" />
                          Pause
                        </button>
                      )}
                      {session.status === 'paused' && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleAction(session.id, 'resume')}
                          className="inline-flex items-center gap-1 rounded-md border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-800 hover:bg-emerald-100 disabled:opacity-50"
                        >
                          <Play className="h-3 w-3" />
                          Resume
                        </button>
                      )}
                      {session.status !== 'closed' && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleAction(session.id, 'close')}
                          className="inline-flex items-center gap-1 rounded-md border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100 disabled:opacity-50"
                        >
                          <Square className="h-3 w-3" />
                          Close
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {selectedSession && (
        <SessionChatView
          key={selectedSession.id}
          session={selectedSession}
          providersVersion={providersVersion}
          initialResearchContext={researchContextBySession[selectedSession.id] ?? null}
          onOpenSettings={onOpenSettings}
          onSessionUpdated={onSessionUpdated}
          onResearchApproved={onRefresh}
        />
      )}
    </div>
  )
}
