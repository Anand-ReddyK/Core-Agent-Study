export function slugify(input: string): string {
  return input
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
}

export function isEmptySession(session: {
  turn_count?: number
  active_seconds?: number
  summary?: string | null
  is_running?: boolean
}): boolean {
  if (session.is_running) return false
  if ((session.turn_count ?? 0) > 0) return false
  if ((session.active_seconds ?? 0) > 0) return false
  if (session.summary && session.summary.trim().length > 0) return false
  return true
}

export function formatSessionDuration(totalSeconds: number | null | undefined): string {
  const secs = Math.max(0, Math.floor(totalSeconds ?? 0))
  if (secs < 60) return `${secs}s`
  const hours = Math.floor(secs / 3600)
  const mins = Math.floor((secs % 3600) / 60)
  const remSecs = secs % 60
  if (hours > 0) return mins > 0 ? `${hours}h ${mins}m` : `${hours}h`
  return remSecs > 0 && mins < 10 ? `${mins}m ${remSecs}s` : `${mins}m`
}

export function formatRelativeDate(iso: string | null | undefined): string {
  if (!iso) return 'No activity yet'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const diffMs = Date.now() - date.getTime()
  const absMins = Math.round(Math.abs(diffMs) / 60_000)
  const isFuture = diffMs < 0

  if (absMins < 1) return 'Just now'
  if (absMins < 60) return isFuture ? `In ${absMins}m` : `${absMins}m ago`
  const absHours = Math.round(absMins / 60)
  if (absHours < 24) return isFuture ? `In ${absHours}h` : `${absHours}h ago`
  const absDays = Math.round(absHours / 24)
  if (absDays < 30) return isFuture ? `In ${absDays}d` : `${absDays}d ago`

  return date.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
  })
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function urgencyBadgeClass(urgency: string): string {
  switch (urgency.toLowerCase()) {
    case 'critical':
    case 'urgent':
    case 'high':
      return 'bg-danger-soft text-danger-text-strong ring-1 ring-inset ring-danger-line'
    case 'medium':
    case 'normal':
      return 'bg-warning-soft text-warning-text-strong ring-1 ring-inset ring-warning-line'
    case 'low':
    case 'relaxed':
    case 'hobby':
      return 'bg-success-soft text-success-text-strong ring-1 ring-inset ring-success-line'
    default:
      return 'bg-surface-muted text-ink-secondary ring-1 ring-inset ring-line'
  }
}

export function tierBadgeClass(tier: string): string {
  switch (tier) {
    case 'core':
    case 'must-know':
      return 'bg-primary-soft text-primary-strong ring-1 ring-inset ring-primary-line'
    case 'prepared':
    case 'recognise':
      return 'bg-info-soft text-info-text ring-1 ring-inset ring-info-line'
    case 'expert':
      return 'bg-secondary-soft text-secondary-text ring-1 ring-inset ring-secondary-line'
    default:
      return 'bg-surface-muted text-ink-muted ring-1 ring-inset ring-line'
  }
}

export function statusBadgeClass(status: string): string {
  switch (status) {
    case 'active':
      return 'bg-success-soft text-success-text-strong ring-1 ring-inset ring-success-line'
    case 'paused':
    case 'draft':
      return 'bg-warning-soft text-warning-text-strong ring-1 ring-inset ring-warning-line'
    case 'closed':
    case 'deprecated':
    case 'superseded':
      return 'bg-surface-muted text-ink-muted ring-1 ring-inset ring-line'
    case 'quarantined':
      return 'bg-danger-soft text-danger-text-strong ring-1 ring-inset ring-danger-line'
    default:
      return 'bg-surface-muted text-ink-secondary ring-1 ring-inset ring-line'
  }
}

export function qualityBadgeClass(quality: string): string {
  switch (quality) {
    case 'primary':
      return 'bg-success-soft text-success-text-strong ring-1 ring-inset ring-success-line'
    case 'company-guidance':
      return 'bg-info-soft text-info-text ring-1 ring-inset ring-info-line'
    case 'reference':
      return 'bg-primary-soft text-primary-strong ring-1 ring-inset ring-primary-line'
    case 'aggregator':
      return 'bg-warning-soft text-warning-text-strong ring-1 ring-inset ring-warning-line'
    case 'anecdote':
      return 'bg-danger-soft text-danger-text-strong ring-1 ring-inset ring-danger-line'
    default:
      return 'bg-surface-muted text-ink-muted ring-1 ring-inset ring-line'
  }
}

export function masteryBarClass(value: number): string {
  if (value >= 3.0) return 'bg-success'
  if (value >= 2.0) return 'bg-primary-bright'
  if (value >= 1.0) return 'bg-warning'
  return 'bg-surface-active'
}

export function formatMasteryPercent(mastery: number): number {
  const clamped = Math.max(0, Math.min(4, mastery))
  return Math.round((clamped / 4) * 100)
}

export function isCardDue(dueAt: string | null): boolean {
  if (!dueAt) return true
  const t = new Date(dueAt).getTime()
  if (Number.isNaN(t)) return true
  return t <= Date.now()
}

export function splitCommaList(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

export function safeHttpUrl(url: string | null | undefined): string | null {
  if (!url) return null
  const trimmed = url.trim()
  if (!trimmed) return null
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.href
    }
    return null
  } catch {
    return null
  }
}

export function isSafeHttpUrl(url: string | null | undefined): boolean {
  return safeHttpUrl(url) !== null
}

export function outcomesToLines(
  outcomes: Record<string, string> | string[] | undefined,
): string {
  if (!outcomes) return ''
  if (Array.isArray(outcomes)) return outcomes.join('\n')
  return Object.entries(outcomes)
    .map(([k, v]) => (v ? `${k}: ${v}` : k))
    .join('\n')
}

export function linesToOutcomes(raw: string): Record<string, string> {
  const out: Record<string, string> = {}
  const lines = raw.split('\n')
  lines.forEach((rawLine, idx) => {
    const line = rawLine.trim()
    if (!line) return
    const colonIdx = line.indexOf(':')
    if (colonIdx > 0) {
      const key = line.slice(0, colonIdx).trim()
      const val = line.slice(colonIdx + 1).trim()
      if (key) {
        out[key] = val
        return
      }
    }
    out[`o${idx + 1}`] = line
  })
  return out
}
