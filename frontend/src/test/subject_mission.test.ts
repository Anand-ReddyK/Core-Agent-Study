import { describe, expect, it } from 'vitest'
import {
  missionTextareaValue,
  normalizeMissionGoal,
  parseMissionLines,
  renderMissionMarkdown,
  splitMissionTextarea,
} from '../features/subjects/subjectMission'

describe('subjectMission canonical normalization', () => {
  it('normalizes legacy aliases, whitespace, and lists like the backend', () => {
    const normalized = normalizeMissionGoal({
      why: '   ',
      purpose: '  Legacy reason  ',
      success_looks_like: '  Explain indexes \n\n Explain B-trees  ',
      constraints: ['  Weekday study ', '', 7],
      out_of_scope: ['  Consensus  '],
      urgency: ' high ',
      target_depth: ' deep ',
      target_date: ' 2027-02-01 ',
      coaching_profile: '  direct  ',
      legacy_default_target: '  safe  ',
    } as unknown as Parameters<typeof normalizeMissionGoal>[0])
    expect(normalized).toMatchObject({
      why: 'Legacy reason',
      purpose: 'Legacy reason',
      success_looks_like: ['Explain indexes', 'Explain B-trees'],
      constraints: ['Weekday study'],
      out_of_scope: ['Consensus'],
      urgency: 'high',
      target_depth: 'deep',
      target_date: '2027-02-01',
      coaching_profile: 'direct',
      legacy_default_target: 'safe',
    })

    const summaryFallback = normalizeMissionGoal({
      summary: '  Legacy summary  ',
    } as unknown as Parameters<typeof normalizeMissionGoal>[0])
    expect(summaryFallback.why).toBe('Legacy summary')
    expect(summaryFallback.purpose).toBe('Legacy summary')
  })

  it('renders canonical Markdown and parses committed textarea lines', () => {
    const markdown = renderMissionMarkdown({
      why: ' Reason ',
      success_looks_like: [' Outcome ', ''],
      constraints: [' Constraint '],
      out_of_scope: [],
    })
    expect(markdown).toBe(
      [
        '# Mission',
        '',
        '## Why',
        'Reason',
        '',
        '## Success looks like',
        '- Outcome',
        '',
        '## Constraints',
        '- Constraint',
        '',
        '## Out of scope',
        '- None recorded.',
      ].join('\n'),
    )
    expect(parseMissionLines(' Outcome one \n\n  Outcome two  ')).toEqual([
      'Outcome one',
      'Outcome two',
    ])
    expect(splitMissionTextarea(' Outcome one \n\nOutcome two')).toEqual([
      ' Outcome one ',
      '',
      'Outcome two',
    ])
    expect(missionTextareaValue(['Outcome one', ' Outcome two'])).toBe(
      'Outcome one\n Outcome two',
    )
  })
})
