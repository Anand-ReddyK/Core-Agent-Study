import { useEffect, useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import type {
  KnowledgePackClaim,
  KnowledgePackLocator,
  KnowledgePackMisconception,
} from '../api/runtimeTypes'
import { linesToOutcomes, outcomesToLines, splitCommaList } from '../lib/format'

export const CLAIM_TYPE_OPTIONS = [
  'technical_semantics',
  'implementation_behavior',
  'default_value',
  'exclusivity',
  'performance',
  'fact',
  'definition',
  'invariant',
  'tradeoff',
  'procedure',
] as const

export function cloneLocator(loc: KnowledgePackLocator | string): KnowledgePackLocator | string {
  return typeof loc === 'string' ? loc : { ...loc }
}

export function formatLocatorDisplay(loc: KnowledgePackLocator | string): string {
  if (typeof loc === 'string') return loc
  return [
    loc.source_id,
    loc.section,
    loc.page !== undefined ? `p.${String(loc.page)}` : undefined,
    loc.anchor,
    loc.section_or_anchor,
    loc.url,
    loc.quote,
  ]
    .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    .join(' · ')
}

export function locatorsToText(
  locators: Array<KnowledgePackLocator | string> | undefined,
): string {
  if (!locators || locators.length === 0) return ''
  return locators
    .map((loc) => {
      if (typeof loc === 'string') return loc
      const slots = [
        typeof loc.source_id === 'string' ? loc.source_id : '',
        typeof loc.section === 'string' ? loc.section : '',
        typeof loc.url === 'string' ? loc.url : '',
        typeof loc.quote === 'string' ? loc.quote : '',
      ]
      while (slots.length > 0 && !slots[slots.length - 1].trim()) {
        slots.pop()
      }
      if (slots.length === 0) {
        const fallback = loc.section_or_anchor ?? loc.anchor ?? (loc.page !== undefined ? String(loc.page) : '')
        return typeof fallback === 'string' ? fallback : ''
      }
      return slots.join(' | ')
    })
    .join('\n')
}

export function textToLocators(
  raw: string,
  prevLocators: Array<KnowledgePackLocator | string> = [],
  fallbackSourceId?: string,
): Array<KnowledgePackLocator | string> {
  return raw
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line, idx) => {
      const prev = prevLocators[idx]
      const hasPipe = line.includes('|')

      if (!hasPipe && typeof prev === 'string') {
        return line
      }

      if (hasPipe) {
        const parts = line.split('|').map((p) => p.trim())
        const base: KnowledgePackLocator =
          prev && typeof prev === 'object' ? { ...prev } : {}
        const sourceId = parts[0] || (typeof base.source_id === 'string' ? base.source_id : fallbackSourceId)
        if (sourceId) base.source_id = sourceId
        else delete base.source_id

        if (parts[1]) base.section = parts[1]
        else if (parts.length >= 2) delete base.section

        if (parts.length >= 3) {
          if (parts[2]) base.url = parts[2]
          else delete base.url
        }
        if (parts.length >= 4) {
          if (parts[3]) base.quote = parts[3]
          else delete base.quote
        }
        return base
      }

      if (prev && typeof prev === 'object') {
        const updated: KnowledgePackLocator = { ...prev }
        if (updated.section === undefined && updated.section_or_anchor !== undefined) {
          updated.section_or_anchor = line
        } else if (updated.section === undefined && updated.anchor !== undefined && !updated.url) {
          updated.anchor = line
        } else {
          updated.section = line
        }
        return updated
      }

      return line
    })
}

export function OutcomesTextarea({
  ariaLabel,
  outcomes,
  onChange,
  rows = 2,
}: {
  ariaLabel: string
  outcomes: Record<string, string> | string[] | undefined
  onChange: (next: Record<string, string>) => void
  rows?: number
}) {
  const [text, setText] = useState(() => outcomesToLines(outcomes))
  const [lastEmitted, setLastEmitted] = useState<string>(() => outcomesToLines(outcomes))

  useEffect(() => {
    const formatted = outcomesToLines(outcomes)
    if (formatted !== lastEmitted) {
      setText(formatted)
      setLastEmitted(formatted)
    }
  }, [outcomes, lastEmitted])

  return (
    <textarea
      rows={rows}
      aria-label={ariaLabel}
      value={text}
      onChange={(e) => {
        const nextText = e.target.value
        setText(nextText)
        const parsed = linesToOutcomes(nextText)
        setLastEmitted(outcomesToLines(parsed))
        onChange(parsed)
      }}
      className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs focus:border-primary-focus focus:outline-none"
    />
  )
}

function LocatorsTextarea({
  ariaLabel,
  locators,
  fallbackSourceId,
  onChange,
}: {
  ariaLabel: string
  locators: Array<KnowledgePackLocator | string>
  fallbackSourceId?: string
  onChange: (next: Array<KnowledgePackLocator | string>) => void
}) {
  const [text, setText] = useState(() => locatorsToText(locators))
  const [lastEmitted, setLastEmitted] = useState(() => locatorsToText(locators))

  useEffect(() => {
    const formatted = locatorsToText(locators)
    if (formatted !== lastEmitted) {
      setText(formatted)
      setLastEmitted(formatted)
    }
  }, [locators, lastEmitted])

  return (
    <textarea
      rows={1}
      aria-label={ariaLabel}
      value={text}
      onChange={(e) => {
        const nextText = e.target.value
        setText(nextText)
        const parsed = textToLocators(nextText, locators, fallbackSourceId)
        setLastEmitted(locatorsToText(parsed))
        onChange(parsed)
      }}
      className="mt-0.5 w-full rounded border border-line-strong bg-surface px-2 py-1 font-mono text-[11px] focus:border-primary-focus focus:outline-none"
    />
  )
}

export function KnowledgePackClaimsEditor({
  claims,
  defaultSourceId,
  onChange,
}: {
  claims: KnowledgePackClaim[]
  defaultSourceId?: string
  onChange: (next: KnowledgePackClaim[]) => void
}) {
  const updateClaim = (idx: number, patch: Partial<KnowledgePackClaim>) => {
    onChange(claims.map((c, ci) => (ci === idx ? { ...c, ...patch } : c)))
  }

  const addClaim = () => {
    onChange([
      ...claims,
      {
        claim_id: `c${claims.length + 1}`,
        statement: '',
        claim_type: 'fact',
        source_ids: defaultSourceId ? [defaultSourceId] : [],
        locators: defaultSourceId ? [{ source_id: defaultSourceId, section: 'Section' }] : [],
      },
    ])
  }

  const removeClaim = (idx: number) => {
    onChange(claims.filter((_, ci) => ci !== idx))
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold text-ink-secondary">
          Claims ({claims.length})
        </span>
        <button
          type="button"
          onClick={addClaim}
          className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
        >
          <Plus className="h-3 w-3" />
          Add Claim
        </button>
      </div>

      {claims.map((claim, claimIdx) => {
        const currentType = claim.claim_type || 'fact'
        const hasKnownType = (CLAIM_TYPE_OPTIONS as readonly string[]).includes(currentType)
        return (
          <div
            key={`${claim.claim_id}-${claimIdx}`}
            className="space-y-2 rounded-md border border-line bg-surface p-2.5"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[11px] font-semibold text-ink-muted">
                {claim.claim_id}
              </span>
              <div className="flex items-center gap-2">
                <select
                  aria-label={`Claim type for ${claim.claim_id}`}
                  value={currentType}
                  onChange={(e) => updateClaim(claimIdx, { claim_type: e.target.value })}
                  className="rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px]"
                >
                  {!hasKnownType && <option value={currentType}>{currentType}</option>}
                  {CLAIM_TYPE_OPTIONS.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  aria-label={`Remove claim ${claim.claim_id}`}
                  onClick={() => removeClaim(claimIdx)}
                  className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <label className="block text-[11px]">
              <span className="font-medium text-ink-muted">Statement</span>
              <textarea
                rows={2}
                aria-label={`Claim statement for ${claim.claim_id}`}
                value={claim.statement ?? ''}
                onChange={(e) => updateClaim(claimIdx, { statement: e.target.value })}
                className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs focus:border-primary-focus focus:outline-none"
              />
            </label>

            <div className="grid gap-2 sm:grid-cols-2">
              <label className="block text-[11px]">
                <span className="font-medium text-ink-muted">
                  Source IDs (comma-separated)
                </span>
                <input
                  type="text"
                  aria-label={`Source IDs for ${claim.claim_id}`}
                  value={(claim.source_ids ?? []).join(', ')}
                  onChange={(e) =>
                    updateClaim(claimIdx, { source_ids: splitCommaList(e.target.value) })
                  }
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px] focus:border-primary-focus focus:outline-none"
                />
              </label>
              <label className="block text-[11px]">
                <span className="font-medium text-ink-muted">
                  Locators (source | section | url | quote)
                </span>
                <LocatorsTextarea
                  ariaLabel={`Locators for ${claim.claim_id}`}
                  locators={claim.locators ?? []}
                  fallbackSourceId={claim.source_ids?.[0]}
                  onChange={(nextLocs) =>
                    updateClaim(claimIdx, {
                      locators: nextLocs as KnowledgePackLocator[],
                    })
                  }
                />
              </label>
            </div>
          </div>
        )
      })}
    </div>
  )
}

export function KnowledgePackMisconceptionsEditor({
  subtopicId,
  misconceptions,
  onChange,
}: {
  subtopicId: string
  misconceptions: KnowledgePackMisconception[]
  onChange: (next: KnowledgePackMisconception[]) => void
}) {
  const addMisconception = () => {
    onChange([
      ...misconceptions,
      {
        misconception_id: `m${misconceptions.length + 1}`,
        misconception: '',
        correction: '',
      },
    ])
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold text-ink-secondary">
          Misconceptions ({misconceptions.length})
        </span>
        <button
          type="button"
          onClick={addMisconception}
          className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
        >
          <Plus className="h-3 w-3" />
          Add Misconception
        </button>
      </div>
      {misconceptions.map((m, mIdx) => (
        <div
          key={`${m.misconception_id ?? mIdx}-${mIdx}`}
          className="grid gap-2 rounded-md border border-line bg-surface p-2.5 sm:grid-cols-[1fr_1fr_auto]"
        >
          <input
            type="text"
            aria-label={`Misconception ${mIdx + 1} for ${subtopicId}`}
            placeholder="Misconception"
            value={m.misconception ?? ''}
            onChange={(e) =>
              onChange(
                misconceptions.map((item, i) =>
                  i === mIdx ? { ...item, misconception: e.target.value } : item,
                ),
              )
            }
            className="rounded border border-line-strong px-2 py-1 text-xs focus:border-primary-focus focus:outline-none"
          />
          <input
            type="text"
            aria-label={`Correction ${mIdx + 1} for ${subtopicId}`}
            placeholder="Correction"
            value={m.correction ?? ''}
            onChange={(e) =>
              onChange(
                misconceptions.map((item, i) =>
                  i === mIdx ? { ...item, correction: e.target.value } : item,
                ),
              )
            }
            className="rounded border border-line-strong px-2 py-1 text-xs focus:border-primary-focus focus:outline-none"
          />
          <button
            type="button"
            aria-label={`Remove misconception ${mIdx + 1}`}
            onClick={() => onChange(misconceptions.filter((_, i) => i !== mIdx))}
            className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  )
}
