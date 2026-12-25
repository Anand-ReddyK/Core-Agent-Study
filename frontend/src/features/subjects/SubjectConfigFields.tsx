import { useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import type {
  MasteryMilestoneDef,
  StudyCadence,
  SubjectGoal,
} from '../../api/types'
import { DEFAULT_STUDY_CADENCE } from './subjectCadence'
import { missionTextareaValue, splitMissionTextarea } from './subjectMission'

export function emptyMilestone(index: number): MasteryMilestoneDef {
  return {
    id: index === 0 ? 'primary' : `milestone-${index + 1}`,
    label: index === 0 ? 'Working Proficiency' : `Milestone ${index + 1}`,
    description: '',
    default_level: 2.0,
    tier_thresholds: { core: 2.5, prepared: 2.0, expert: 1.5 },
    subtopic_thresholds: {},
  }
}

export function validateAndCleanMilestones(
  milestones: MasteryMilestoneDef[],
): { cleaned?: MasteryMilestoneDef[]; error?: string } {
  const seen = new Set<string>()
  const cleaned: MasteryMilestoneDef[] = []
  for (let i = 0; i < milestones.length; i++) {
    const m = milestones[i]
    const id = m.id.trim()
    const label = m.label.trim()
    if (!id || !label) {
      return {
        error: `Milestone #${i + 1} requires both a non-empty ID and Label.`,
      }
    }
    if (seen.has(id)) {
      return {
        error: `Duplicate milestone ID “${id}”. Milestone IDs must be unique.`,
      }
    }
    seen.add(id)
    cleaned.push({
      ...m,
      id,
      label,
      description: m.description.trim(),
    })
  }
  return { cleaned }
}

function missionWhy(goal: SubjectGoal): string {
  return goal.why || goal.purpose || ''
}

interface SubjectConfigFieldsProps {
  goal: SubjectGoal
  onGoalChange: (next: SubjectGoal) => void
  cadence: StudyCadence
  onCadenceChange: (next: StudyCadence) => void
  milestones: MasteryMilestoneDef[]
  onMilestonesChange: (next: MasteryMilestoneDef[]) => void
  availableSubtopicIds?: string[]
  requireAtLeastOneMilestone?: boolean
  idPrefix?: string
}

export function SubjectConfigFields({
  goal,
  onGoalChange,
  cadence,
  onCadenceChange,
  milestones,
  onMilestonesChange,
  availableSubtopicIds = [],
  requireAtLeastOneMilestone = false,
  idPrefix = 'cfg',
}: SubjectConfigFieldsProps) {
  const [newOverrideSubId, setNewOverrideSubId] = useState<Record<number, string>>({})
  const [newOverrideLevel, setNewOverrideLevel] = useState<Record<number, number>>({})

  const updateMilestone = (index: number, patch: Partial<MasteryMilestoneDef>) => {
    onMilestonesChange(
      milestones.map((m, i) => (i === index ? { ...m, ...patch } : m)),
    )
  }

  const updateMilestoneTier = (index: number, tier: string, value: number) => {
    onMilestonesChange(
      milestones.map((m, i) =>
        i === index
          ? { ...m, tier_thresholds: { ...m.tier_thresholds, [tier]: value } }
          : m,
      ),
    )
  }

  const addSubtopicThreshold = (index: number) => {
    const sid = (newOverrideSubId[index] ?? '').trim()
    if (!sid) return
    const level = newOverrideLevel[index] ?? milestones[index].default_level
    onMilestonesChange(
      milestones.map((m, i) =>
        i === index
          ? {
              ...m,
              subtopic_thresholds: {
                ...m.subtopic_thresholds,
                [sid]: Number(level),
              },
            }
          : m,
      ),
    )
    setNewOverrideSubId((prev) => ({ ...prev, [index]: '' }))
  }

  const updateSubtopicThreshold = (index: number, sid: string, level: number) => {
    onMilestonesChange(
      milestones.map((m, i) =>
        i === index
          ? {
              ...m,
              subtopic_thresholds: { ...m.subtopic_thresholds, [sid]: level },
            }
          : m,
      ),
    )
  }

  const removeSubtopicThreshold = (index: number, sid: string) => {
    onMilestonesChange(
      milestones.map((m, i) => {
        if (i !== index) return m
        const next = { ...m.subtopic_thresholds }
        delete next[sid]
        return { ...m, subtopic_thresholds: next }
      }),
    )
  }

  const datalistId = `${idPrefix}-subtopic-ids`

  return (
    <>
      {availableSubtopicIds.length > 0 && (
        <datalist id={datalistId}>
          {availableSubtopicIds.map((sid) => (
            <option key={sid} value={sid} />
          ))}
        </datalist>
      )}

      {/* Subject Mission */}
      <fieldset className="rounded-lg border border-line bg-surface-subtle/70 p-3.5">
        <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
          Subject Mission
        </legend>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-sm sm:col-span-2">
            <span className="font-medium text-ink-secondary">Goal Purpose (Why)</span>
            <textarea
              rows={2}
              value={missionWhy(goal)}
              onChange={(e) =>
                onGoalChange({ ...goal, why: e.target.value, purpose: e.target.value })
              }
              placeholder="Why are you studying this Subject?"
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
            />
          </label>
          <label className="block text-sm sm:col-span-2">
            <span className="font-medium text-ink-secondary">Success looks like</span>
            <textarea
              rows={3}
              value={missionTextareaValue(goal.success_looks_like)}
              onChange={(e) =>
                onGoalChange({
                  ...goal,
                  success_looks_like: splitMissionTextarea(e.target.value),
                })
              }
              placeholder="Observable outcomes, one per line"
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
            />
          </label>
          <label className="block text-sm">
            <span className="font-medium text-ink-secondary">Constraints</span>
            <textarea
              rows={2}
              value={missionTextareaValue(goal.constraints)}
              onChange={(e) =>
                onGoalChange({
                  ...goal,
                  constraints: splitMissionTextarea(e.target.value),
                })
              }
              placeholder="Time, tools, or scope constraints, one per line"
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
            />
          </label>
          <label className="block text-sm">
            <span className="font-medium text-ink-secondary">Out of scope</span>
            <textarea
              rows={2}
              value={missionTextareaValue(goal.out_of_scope)}
              onChange={(e) =>
                onGoalChange({
                  ...goal,
                  out_of_scope: splitMissionTextarea(e.target.value),
                })
              }
              placeholder="Explicitly excluded areas, one per line"
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
            />
          </label>
          <label className="block text-sm">
            <span className="font-medium text-ink-secondary">Urgency</span>
            <select
              value={goal.urgency}
              onChange={(e) => onGoalChange({ ...goal, urgency: e.target.value })}
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
            >
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
          </label>
          <label className="block text-sm">
            <span className="font-medium text-ink-secondary">Target Depth</span>
            <input
              type="text"
              value={goal.target_depth}
              onChange={(e) =>
                onGoalChange({ ...goal, target_depth: e.target.value })
              }
              placeholder="practical, deep, hobby…"
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
            />
          </label>
          <label className="block text-sm">
            <span className="font-medium text-ink-secondary">Target Date</span>
            <input
              type="date"
              value={goal.target_date ?? ''}
              onChange={(e) =>
                onGoalChange({
                  ...goal,
                  target_date: e.target.value ? e.target.value : null,
                })
              }
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
            />
          </label>
          <label className="block text-sm">
            <span className="font-medium text-ink-secondary">Coaching Profile</span>
            <input
              type="text"
              value={goal.coaching_profile}
              onChange={(e) =>
                onGoalChange({ ...goal, coaching_profile: e.target.value })
              }
              placeholder="e.g., Hands-on drills"
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
            />
          </label>
        </div>
      </fieldset>

      {/* Study Cadence */}
      <fieldset className="rounded-lg border border-line bg-surface-subtle/70 p-3.5">
        <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
          Study Cadence
        </legend>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Study Frequency</span>
            <input
              type="text"
              value={cadence.frequency}
              onChange={(e) =>
                onCadenceChange({ ...cadence, frequency: e.target.value })
              }
              placeholder="daily, 3x/week, weekly"
              className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm text-ink focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Target Session (minutes)</span>
            <input
              type="number"
              min={5}
              max={240}
              value={cadence.target_session_minutes}
              onChange={(e) =>
                onCadenceChange({
                  ...cadence,
                  target_session_minutes: Number(e.target.value),
                })
              }
              className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm text-ink focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Sessions Per Week</span>
            <input
              type="number"
              min={1}
              max={28}
              value={cadence.sessions_per_week ?? DEFAULT_STUDY_CADENCE.sessions_per_week}
              onChange={(e) =>
                onCadenceChange({
                  ...cadence,
                  sessions_per_week: Number(e.target.value) || null,
                })
              }
              className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm text-ink focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Nudge After (days)</span>
            <input
              type="number"
              min={1}
              max={90}
              value={cadence.days_between_nudges}
              onChange={(e) =>
                onCadenceChange({
                  ...cadence,
                  days_between_nudges: Number(e.target.value),
                })
              }
              className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm text-ink focus:border-primary-focus focus:outline-none"
            />
          </label>
        </div>
      </fieldset>

      {/* Mastery Milestones */}
      <fieldset className="rounded-lg border border-line bg-surface-subtle/70 p-3.5">
        <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
          Mastery Milestones
        </legend>
        <div className="space-y-3">
          {milestones.map((m, idx) => {
            const overrideEntries = Object.entries(m.subtopic_thresholds)
            return (
              <div
                key={idx}
                className="space-y-2.5 rounded-lg border border-line bg-surface p-3"
              >
                <div className="grid gap-2.5 sm:grid-cols-3">
                  <label className="block text-xs">
                    <span className="font-medium text-ink-muted">Milestone ID</span>
                    <input
                      type="text"
                      value={m.id}
                      onChange={(e) => updateMilestone(idx, { id: e.target.value })}
                      className="mt-1 w-full rounded border border-line-strong px-2 py-1 font-mono text-xs text-ink focus:border-primary-focus focus:outline-none"
                    />
                  </label>
                  <label className="block text-xs">
                    <span className="font-medium text-ink-muted">Milestone Label</span>
                    <input
                      type="text"
                      value={m.label}
                      onChange={(e) => updateMilestone(idx, { label: e.target.value })}
                      className="mt-1 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink focus:border-primary-focus focus:outline-none"
                    />
                  </label>
                  <div className="flex items-end gap-2">
                    <label className="block flex-1 text-xs">
                      <span className="font-medium text-ink-muted">Default (1–4)</span>
                      <input
                        type="number"
                        min={1}
                        max={4}
                        step={0.1}
                        value={m.default_level}
                        onChange={(e) =>
                          updateMilestone(idx, {
                            default_level: Number(e.target.value),
                          })
                        }
                        className="mt-1 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink focus:border-primary-focus focus:outline-none"
                      />
                    </label>
                    {(!requireAtLeastOneMilestone || milestones.length > 1) && (
                      <button
                        type="button"
                        onClick={() =>
                          onMilestonesChange(milestones.filter((_, i) => i !== idx))
                        }
                        aria-label={`Remove milestone ${idx + 1}`}
                        className="rounded border border-line p-1.5 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>

                <label className="block text-xs">
                  <span className="font-medium text-ink-muted">Outcome Description</span>
                  <input
                    type="text"
                    value={m.description}
                    onChange={(e) =>
                      updateMilestone(idx, { description: e.target.value })
                    }
                    placeholder="What does achieving this milestone mean?"
                    className="mt-1 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink focus:border-primary-focus focus:outline-none"
                  />
                </label>

                <div className="grid grid-cols-3 gap-2">
                  {(['core', 'prepared', 'expert'] as const).map((tier) => (
                    <label key={tier} className="block text-xs">
                      <span className="capitalize font-medium text-ink-muted">
                        {tier} target
                      </span>
                      <input
                        type="number"
                        min={1}
                        max={4}
                        step={0.1}
                        value={m.tier_thresholds[tier] ?? m.default_level}
                        onChange={(e) =>
                          updateMilestoneTier(idx, tier, Number(e.target.value))
                        }
                        className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink focus:border-primary-focus focus:outline-none"
                      />
                    </label>
                  ))}
                </div>

                <div className="space-y-1.5 border-t border-line-subtle pt-2">
                  <span className="block text-[11px] font-medium text-ink-muted">
                    Subtopic Target Overrides
                  </span>
                  {overrideEntries.length > 0 && (
                    <div className="space-y-1">
                      {overrideEntries.map(([sid, level]) => (
                        <div key={sid} className="flex items-center gap-2 text-xs">
                          <span className="flex-1 truncate rounded bg-surface-muted px-2 py-1 font-mono text-[11px] text-ink-secondary">
                            {sid}
                          </span>
                          <input
                            type="number"
                            aria-label={`Target for ${sid} in ${m.id || idx}`}
                            min={1}
                            max={4}
                            step={0.1}
                            value={level}
                            onChange={(e) =>
                              updateSubtopicThreshold(idx, sid, Number(e.target.value))
                            }
                            className="w-16 rounded border border-line-strong px-1.5 py-0.5 text-xs"
                          />
                          <button
                            type="button"
                            onClick={() => removeSubtopicThreshold(idx, sid)}
                            aria-label={`Remove override ${sid}`}
                            className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      list={availableSubtopicIds.length > 0 ? datalistId : undefined}
                      value={newOverrideSubId[idx] ?? ''}
                      onChange={(e) =>
                        setNewOverrideSubId((prev) => ({
                          ...prev,
                          [idx]: e.target.value,
                        }))
                      }
                      placeholder="Subtopic ID"
                      aria-label={`New override subtopic ID for milestone ${idx + 1}`}
                      className="flex-1 rounded border border-line-strong px-2 py-1 font-mono text-xs"
                    />
                    <input
                      type="number"
                      min={1}
                      max={4}
                      step={0.1}
                      value={newOverrideLevel[idx] ?? m.default_level}
                      onChange={(e) =>
                        setNewOverrideLevel((prev) => ({
                          ...prev,
                          [idx]: Number(e.target.value),
                        }))
                      }
                      aria-label={`New override target for milestone ${idx + 1}`}
                      className="w-16 rounded border border-line-strong px-1.5 py-1 text-xs"
                    />
                    <button
                      type="button"
                      onClick={() => addSubtopicThreshold(idx)}
                      className="rounded border border-line-strong bg-surface px-2 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
                    >
                      Add
                    </button>
                  </div>
                </div>
              </div>
            )
          })}

          <button
            type="button"
            onClick={() =>
              onMilestonesChange([...milestones, emptyMilestone(milestones.length)])
            }
            className="inline-flex items-center gap-1 rounded-md border border-dashed border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:border-primary-line-emphasis hover:text-primary-strong"
          >
            <Plus className="h-3.5 w-3.5" />
            Add Milestone
          </button>
        </div>
      </fieldset>
    </>
  )
}
