import { useId } from 'react'
import type { ProgressSnapshot, ProgressStatus } from '../api/progress'

const statusText: Record<ProgressStatus, { label: string; color: string }> = {
  not_started: { label: 'Not started', color: 'bg-surface-muted text-ink-secondary' },
  in_progress: { label: 'In progress', color: 'bg-primary-soft text-primary-strong' },
  completed: { label: 'Completed', color: 'bg-success-soft text-success-text-strong' },
  skipped: { label: 'Skipped', color: 'bg-surface-muted text-ink-secondary' },
  blocked: { label: 'Blocked', color: 'bg-warning-soft text-warning-text-darkest' },
}

export function ProgressList({
  snapshot, title, announce = false,
}: { snapshot: ProgressSnapshot; title?: string; announce?: boolean }) {
  const headingId = useId()
  const heading = title ?? snapshot.objective
  const tasks = [...snapshot.tasks].sort((a, b) => a.order - b.order)
  const taskLabels = new Map(tasks.map((task) => [task.id, task.label]))
  const required = tasks.filter((task) => task.required)
  const completed = required.filter((task) => task.status === 'completed').length

  return (
    <section aria-labelledby={headingId} className="min-w-0 rounded-xl border border-line bg-surface px-3.5 py-3">
      <h4 id={headingId} className="wrap-anywhere text-sm font-semibold text-ink">{heading}</h4>
      {title && (
        <p className="mt-1 whitespace-pre-wrap wrap-anywhere text-sm text-ink-secondary">{snapshot.objective}</p>
      )}
      <p className="mt-1 text-xs text-ink-muted" aria-live={announce ? 'polite' : undefined}>
        {completed} of {required.length} required milestones completed
      </p>
      <ol
        aria-label={`${heading} milestones`}
        tabIndex={0}
        className="mt-2 max-h-56 list-decimal divide-y divide-line overflow-y-auto overscroll-contain ps-6 pe-1 text-sm text-ink-secondary focus-visible:rounded-md focus-visible:outline-2 focus-visible:outline-primary-focus"
      >
        {tasks.map((task) => {
          const { label, color } = statusText[task.status]
          return (
            <li key={task.id} className="py-2 ps-1 marker:text-xs marker:font-medium">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <span className="min-w-0 wrap-anywhere font-medium text-ink">{task.label}</span>
                <span className={`rounded-md px-1.5 py-0.5 text-xs font-medium ${color}`}>
                  <span>{label}</span>{task.required && task.status === 'skipped' && ' · Requirement unmet'}
                </span>
              </div>
              {task.reason && <p className="mt-1 wrap-anywhere text-xs text-ink-secondary">{task.reason}</p>}
              {task.depends_on.length > 0 && (
                <p className="mt-1 wrap-anywhere text-xs text-ink-muted">
                  Depends on: {task.depends_on.map((id) => taskLabels.get(id)).join(', ')}
                </p>
              )}
            </li>
          )
        })}
      </ol>
    </section>
  )
}
