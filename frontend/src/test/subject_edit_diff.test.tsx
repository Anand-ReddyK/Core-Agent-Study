import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { SubjectEditDiff } from '../features/subjects/SubjectEditDiff'
import type { SubjectEditDiff as SubjectEditDiffData } from '../api/runtimeTypes'

function diffWith(
  changes: unknown[],
  counts?: Record<string, number>,
): SubjectEditDiffData {
  return {
    changes: changes as SubjectEditDiffData['changes'],
    has_changes: changes.length > 0,
    counts: counts ?? {},
  }
}

describe('SubjectEditDiff', () => {
  it('groups changes by domain and renders only changed field-level values', () => {
    const diff = diffWith(
      [
        {
          kind: 'subject',
          action: 'updated',
          path: 'subject.goal',
          label: 'Subject Goal',
          before: {
            purpose: 'Pass interviews',
            urgency: 'high',
            target_depth: 'deep',
          },
          after: {
            purpose: 'Build shipped apps',
            urgency: 'high',
            target_depth: 'deep',
          },
        },
        {
          kind: 'subject',
          action: 'updated',
          path: 'subject.cadence',
          label: 'Study Cadence',
          before: { frequency: 'weekly', target_session_minutes: 30 },
          after: { frequency: 'weekly', target_session_minutes: 45 },
        },
        {
          kind: 'topic',
          action: 'added',
          id: 'graphs',
          title: 'Graphs',
          after: {
            id: 'graphs',
            title: 'Graphs',
            description: 'Graph algorithms',
            order_index: 1,
          },
        },
        {
          kind: 'subtopic',
          action: 'updated',
          id: 'graphs.bfs',
          title: 'BFS',
          before: {
            id: 'graphs.bfs',
            title: 'BFS',
            tier: 'core',
            outcomes: {
              o1: 'Traverse level by level',
              o2: 'Use a queue',
            },
            prerequisites: [],
          },
          after: {
            id: 'graphs.bfs',
            title: 'BFS',
            tier: 'core',
            outcomes: {
              o1: 'Traverse level by level',
              o2: 'Compute distances',
            },
            prerequisites: ['graphs.intro'],
          },
        },
        {
          kind: 'source',
          action: 'added',
          id: 'SRC-1',
          title: 'BFS Notes',
          after: {
            id: 'SRC-1',
            title: 'BFS Notes',
            url: 'https://example.com/bfs',
            authority_type: 'reference',
            read: true,
            snippet: 'Line one\nLine two',
          },
        },
        {
          kind: 'subtopic',
          action: 'removed',
          id: 'graphs.old',
          title: 'Old Subtopic',
          archived_on_apply: true,
          before: { id: 'graphs.old', title: 'Old Subtopic' },
        },
      ],
      // Stale server counts must not drive the review UI.
      { subject: 99, topic: 1 },
    )

    const { container } = render(
      <SubjectEditDiff diff={diff} subjectTitle="Algorithms" />,
    )
    const root = screen.getByTestId('subject-edit-diff')
    expect(root).toHaveAttribute('data-diff-mode', 'draft')
    expect(root).toHaveAttribute('data-change-count', '6')
    expect(root).toHaveTextContent('6 staged')

    const domainOrder = Array.from(
      container.querySelectorAll('[data-diff-domain]'),
    ).map((element) => element.getAttribute('data-diff-domain'))
    expect(domainOrder).toEqual(['subject', 'topic', 'subtopic', 'source'])

    expect(root).toHaveTextContent('Subject')
    expect(root).toHaveTextContent('Topics')
    expect(root).toHaveTextContent('Subtopics')
    expect(root).toHaveTextContent('Sources')

    expect(within(root).getByText('Subject Goal · Purpose')).toBeInTheDocument()
    expect(within(root).getByText(/Pass interviews/)).toBeInTheDocument()
    expect(within(root).getByText(/Build shipped apps/)).toBeInTheDocument()
    expect(within(root).getByText('Study Cadence · Session minutes')).toBeInTheDocument()
    expect(within(root).getByText('Intended Outcomes · O2')).toBeInTheDocument()
    expect(within(root).getByText('Use a queue')).toBeInTheDocument()
    expect(within(root).getByText('Compute distances')).toBeInTheDocument()

    // Unchanged nested values must stay out of the review.
    expect(root).not.toHaveTextContent('urgency')
    expect(root).not.toHaveTextContent('target_depth')
    expect(root).not.toHaveTextContent('Traverse level by level')
    expect(root).not.toHaveTextContent('core')
    expect(root).not.toHaveTextContent('weekly')
    expect(root).not.toHaveTextContent('"purpose"')
    expect(root).not.toHaveTextContent('{"')

    const prerequisitesField = container.querySelector(
      '[data-diff-field="Prerequisites"]',
    )
    expect(prerequisitesField).not.toBeNull()
    expect(
      prerequisitesField?.querySelector('[data-diff-side="before"]'),
    ).toBeNull()
    expect(
      prerequisitesField?.querySelector('[data-diff-side="after"]'),
    ).toHaveTextContent('New')
    expect(
      prerequisitesField?.querySelector('[data-diff-side="after"]'),
    ).toHaveTextContent('graphs.intro')
    const purposeField = container.querySelector(
      '[data-diff-field="Subject Goal · Purpose"]',
    )
    expect(purposeField).toHaveTextContent('Before')
    expect(purposeField).toHaveTextContent('After')

    const subjectDomain = container.querySelector('[data-diff-domain="subject"]')
    expect(subjectDomain).toHaveTextContent('2 edited')
    const topicDomain = container.querySelector('[data-diff-domain="topic"]')
    expect(topicDomain).toHaveTextContent('1 added')
    const subtopicDomain = container.querySelector('[data-diff-domain="subtopic"]')
    expect(subtopicDomain).toHaveTextContent('1 edited')
    expect(subtopicDomain).toHaveTextContent('1 archived')

    expect(root).toHaveTextContent('Archived on apply')
    expect(root).toHaveTextContent(
      'learning history, notes, evidence, packs, and sources are preserved',
    )
    expect(
      within(root).getAllByText('BFS Notes').length,
    ).toBeGreaterThanOrEqual(1)
    expect(
      within(root).getAllByText('Old Subtopic').length,
    ).toBeGreaterThanOrEqual(1)

    const snippetField = container.querySelector('[data-diff-field="Snippet"]')
    expect(snippetField?.querySelector('.whitespace-pre-wrap')).toBeInTheDocument()
    expect(snippetField).toHaveTextContent(/Line one\s+Line two/)
  })

  it('does not duplicate a nested field reported by both parent and child changes', () => {
    const diff = diffWith(
      [
        {
          kind: 'subject',
          action: 'updated',
          path: 'subject.goal',
          label: 'Subject Goal',
          before: { purpose: 'Old purpose', urgency: 'low', target_date: null },
          after: { purpose: 'New purpose', urgency: 'high', target_date: null },
        },
        {
          kind: 'subject',
          action: 'updated',
          path: 'subject.goal.purpose',
          label: 'Purpose',
          before: 'Old purpose',
          after: 'New purpose',
        },
      ],
      { subject: 2 },
    )

    const { container } = render(<SubjectEditDiff diff={diff} />)
    const root = screen.getByTestId('subject-edit-diff')

    expect(root).toHaveTextContent('2 staged')
    const fields = Array.from(container.querySelectorAll('[data-diff-field]')).map(
      (element) => element.getAttribute('data-diff-field'),
    )
    expect(fields).toHaveLength(2)
    expect(fields.filter((label) => label === 'Purpose')).toHaveLength(1)
    expect(fields).toContain('Subject Goal · Urgency')
    expect(within(root).getAllByText('Old purpose')).toHaveLength(1)
    expect(within(root).getAllByText('New purpose')).toHaveLength(1)
  })

  it('renders keyed array item additions and removals as readable field groups', () => {
    const diff = diffWith([
      {
        kind: 'subject',
        action: 'updated',
        path: 'subject.milestones',
        label: 'Mastery Milestones',
        before: [
          {
            id: 'base',
            label: 'Base',
            description: '',
            default_level: 1.5,
          },
          {
            id: 'legacy',
            label: 'Legacy',
            description: 'Retired bar',
            default_level: 1,
          },
        ],
        after: [
          {
            id: 'base',
            label: 'Base',
            description: 'Can explain fundamentals',
            default_level: 2,
          },
          {
            id: 'ready',
            label: 'Ready',
            description: 'Can apply the skill independently',
            default_level: 3,
          },
        ],
      },
    ])

    const { container } = render(<SubjectEditDiff diff={diff} />)
    const root = screen.getByTestId('subject-edit-diff')
    expect(root).toHaveTextContent('4 staged')
    expect(root).toHaveTextContent('Mastery Milestones · Base · Description')
    expect(root).toHaveTextContent('Mastery Milestones · Base · Default level')
    expect(root).toHaveTextContent('Mastery Milestones · Ready')
    expect(root).toHaveTextContent('Mastery Milestones · Legacy')
    expect(root).not.toHaveTextContent('{"')
    expect(root).not.toHaveTextContent('"default_level"')

    const readyField = container.querySelector(
      '[data-diff-field="Mastery Milestones · Ready"]',
    )
    expect(readyField).toHaveTextContent('New')
    expect(readyField).toHaveTextContent('Can apply the skill independently')
    const legacyField = container.querySelector(
      '[data-diff-field="Mastery Milestones · Legacy"]',
    )
    expect(legacyField).toHaveTextContent('Removed')
    expect(legacyField).toHaveTextContent('Retired bar')
  })

  it('skips legacy subtopic payloads on a parent topic when a child subtopic change exists', () => {
    const diff = diffWith([
      {
        kind: 'topic',
        action: 'updated',
        id: 'graphs',
        title: 'Graphs',
        before: {
          id: 'graphs',
          title: 'Graphs',
          description: 'Old description',
          subtopics: [{ id: 'graphs.bfs', title: 'BFS old' }],
        },
        after: {
          id: 'graphs',
          title: 'Graphs',
          description: 'New description',
          subtopics: [{ id: 'graphs.bfs', title: 'BFS new' }],
        },
      },
      {
        kind: 'subtopic',
        action: 'updated',
        id: 'graphs.bfs',
        topic_id: 'graphs',
        title: 'BFS new',
        before: { id: 'graphs.bfs', title: 'BFS old' },
        after: { id: 'graphs.bfs', title: 'BFS new' },
      },
    ])

    const { container } = render(<SubjectEditDiff diff={diff} />)
    const topicDomain = container.querySelector('[data-diff-domain="topic"]')
    expect(topicDomain).not.toBeNull()
    expect(topicDomain).toHaveTextContent('New description')
    expect(
      topicDomain?.querySelector('[data-diff-field="Subtopics"]'),
    ).toBeNull()
    expect(
      topicDomain?.querySelector('[data-diff-field="BFS old"]'),
    ).toBeNull()
    expect(topicDomain).not.toHaveTextContent('BFS old')
    const subtopicDomain = container.querySelector('[data-diff-domain="subtopic"]')
    expect(subtopicDomain).toHaveTextContent('BFS new')
  })

  it('handles empty diffs, removals, multiline values, and legacy changes without values', () => {
    const { rerender, container } = render(<SubjectEditDiff diff={null} />)
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent(
      /No changes staged yet/i,
    )
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent('No changes')

    const legacy = diffWith([
      {
        kind: 'topic',
        action: 'updated',
        id: 'graphs',
        title: 'Graphs',
      },
      {
        kind: 'subtopic',
        action: 'removed',
        id: 'graphs.old',
        title: 'Old Subtopic',
        archived_on_apply: false,
      },
      {
        path: 'subject.description',
        before: 'First line\nSecond line',
        after: 'New first\nNew second',
      },
    ])
    rerender(<SubjectEditDiff diff={legacy} />)
    const root = screen.getByTestId('subject-edit-diff')
    expect(root).toHaveTextContent('3 staged')
    expect(root).toHaveTextContent('Removed on apply')
    expect(within(root).getByText(/Graphs/)).toBeInTheDocument()
    expect(root).toHaveTextContent('No field-level details were provided.')
    expect(root).not.toHaveTextContent('{"')

    // Missing action and kind infer from values and path.
    expect(root).toHaveTextContent('Description')
    expect(root).toHaveTextContent(/First line\s+Second line/)
    expect(root).toHaveTextContent(/New first\s+New second/)
    expect(container.querySelector('.whitespace-pre-wrap')).toBeInTheDocument()

    const beforeOnly = diffWith([
      { path: 'subject.title', before: 'Old title' },
    ])
    rerender(<SubjectEditDiff diff={beforeOnly} />)
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent('1 staged')
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent('1 removed')
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent('Old title')
  })

  it('supports apply confirmation and a read-only applied record', async () => {
    const user = userEvent.setup()
    const diff = diffWith([
      {
        kind: 'subtopic',
        action: 'removed',
        id: 'graphs.old',
        title: 'Old Subtopic',
        archived_on_apply: true,
      },
    ])
    const onConfirmApply = vi.fn()
    const onCancelApply = vi.fn()

    const { rerender } = render(
      <SubjectEditDiff
        diff={diff}
        mode="confirm"
        subjectTitle="Algorithms"
        onConfirmApply={onConfirmApply}
        onCancelApply={onCancelApply}
      />,
    )

    expect(
      screen.getByRole('heading', { name: 'Confirm apply' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/Review these changes before applying them to Algorithms/),
    ).toBeInTheDocument()
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent(
      'Archived on apply',
    )
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent(
      'Studied Subtopics are archived rather than deleted',
    )
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent(
      'this edit session becomes read-only',
    )

    await user.click(screen.getByRole('button', { name: /^Cancel$/i }))
    expect(onCancelApply).toHaveBeenCalledTimes(1)
    await user.click(screen.getByRole('button', { name: /^Apply changes$/i }))
    expect(onConfirmApply).toHaveBeenCalledTimes(1)

    rerender(
      <SubjectEditDiff
        diff={diff}
        mode="confirm"
        subjectTitle="Algorithms"
        onConfirmApply={onConfirmApply}
        onCancelApply={onCancelApply}
        applying
      />,
    )
    const applyingButton = screen.getByRole('button', {
      name: /Applying changes/i,
    })
    expect(applyingButton).toBeDisabled()
    expect(applyingButton).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByRole('button', { name: /^Cancel$/i })).toBeDisabled()
    expect(screen.getByTestId('subject-edit-diff')).toHaveAttribute(
      'aria-busy',
      'true',
    )

    rerender(
      <SubjectEditDiff
        diff={{ changes: [], has_changes: false }}
        mode="confirm"
        onConfirmApply={onConfirmApply}
      />,
    )
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent(
      'No changes to apply.',
    )
    expect(
      screen.getByRole('button', { name: /^Apply changes$/i }),
    ).toBeDisabled()

    rerender(<SubjectEditDiff diff={diff} mode="applied" />)
    expect(
      screen.getByRole('heading', { name: 'Applied changes' }),
    ).toBeInTheDocument()
    const applied = screen.getByTestId('subject-edit-diff')
    expect(applied).toHaveTextContent('Read-only')
    expect(applied).toHaveTextContent(
      'Archived — learning history, notes, evidence, packs, and sources are preserved.',
    )
    expect(applied).not.toHaveTextContent('Archived on apply')
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('SubjectEditDiff Mission fields', () => {
  it('labels Mission Why, Success looks like, Constraints, and Out of scope changes', () => {
    const diff = diffWith(
      [
        {
          kind: 'subject',
          action: 'updated',
          path: 'subject.goal',
          label: 'Subject Goal',
          before: {
            why: 'Old why',
            purpose: 'Old why',
            success_looks_like: ['Old outcome'],
            constraints: [],
            out_of_scope: ['Old exclusion'],
          },
          after: {
            why: 'New why',
            purpose: 'New why',
            success_looks_like: ['New outcome'],
            constraints: ['Time-boxed'],
            out_of_scope: ['New exclusion'],
          },
        },
      ],
      { subject: 1 },
    )
    render(<SubjectEditDiff diff={diff} />)
    const fields = Array.from(document.querySelectorAll('[data-diff-field]')).map((element) =>
      element.getAttribute('data-diff-field'),
    )
    expect(fields).toContain('Subject Goal · Why')
    expect(fields).not.toContain('Subject Goal · Purpose')
    expect(fields).toContain('Subject Goal · Success looks like')
    expect(fields).toContain('Subject Goal · Constraints')
    expect(fields).toContain('Subject Goal · Out of scope')
    expect(screen.getByText('Old why')).toBeInTheDocument()
    expect(screen.getByText('New outcome')).toBeInTheDocument()
    expect(screen.getByText('Time-boxed')).toBeInTheDocument()
    expect(screen.getByText('New exclusion')).toBeInTheDocument()
  })
})
