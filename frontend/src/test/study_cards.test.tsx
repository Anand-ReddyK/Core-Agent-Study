import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import { SessionChatView } from '../components/SessionChatView'
import {
  createControlledSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'

const LEARN_SESSION: SessionResponse = {
  id: 'sess-learn-1',
  subject_id: 'db',
  mode: 'learn',
  targets: ['db.mvcc'],
  status: 'active',
  provider_id: 'openai',
  model_id: 'gpt-4o-mini',
  thread_id: 'sess-learn-1',
  started_at: '2026-04-01T10:00:00Z',
  ended_at: null,
  closed_at: null,
  active_seconds: 0,
  wall_seconds: 0,
  summary: null,
  created_at: '2026-04-01T10:00:00Z',
  updated_at: '2026-04-01T10:00:00Z',
}

function makeAllFourToolCalls() {
  return [
    {
      call_id: 'call-anchor',
      name: 'save_teaching_anchor',
      status: 'ok',
      output: JSON.stringify({
        entity_type: 'teaching_anchor',
        entity_id: 'anc-1',
        action: 'created',
        subject_id: 'db',
        subtopic_id: 'db.mvcc',
        previous_state: null,
        current_state: {
          id: 'anc-1',
          title: 'Library Checkout Ledger',
          scenario: 'Readers inspect a pinned ledger edition.',
          explanation_hook: 'Version chain stamped at BEGIN.',
          mental_model: 'Immutable snapshot per transaction.',
          subtopic_id: 'db.mvcc',
        },
      }),
    },
    {
      call_id: 'call-note',
      name: 'upsert_note',
      status: 'ok',
      output: JSON.stringify({
        entity_type: 'note',
        entity_id: 'note-1',
        action: 'updated',
        subject_id: 'db',
        subtopic_id: 'db.mvcc',
        previous_state: {
          title: 'Original MVCC Note',
          content_markdown: 'Initial draft.',
        },
        current_state: {
          id: 'note-1',
          title: 'MVCC Revised Note',
          content_markdown: '## Snapshot Rules\nCheck xmin/xmax.',
          subtopic_id: 'db.mvcc',
        },
      }),
    },
    {
      call_id: 'call-card',
      name: 'create_flashcard',
      status: 'ok',
      output: {
        entity_type: 'flashcard',
        entity_id: 'card-1',
        action: 'created',
        subject_id: 'db',
        subtopic_id: 'db.mvcc',
        previous_state: null,
        current_state: {
          id: 'card-1',
          front: 'Why does SI allow write skew?',
          back: 'Disjoint row updates on overlapping snapshots.',
          subtopic_id: 'db.mvcc',
        },
      },
    },
    {
      call_id: 'call-gloss',
      name: 'add_glossary_term',
      status: 'ok',
      output: JSON.stringify({
        entity_type: 'glossary_term',
        entity_id: 7,
        action: 'updated',
        subject_id: 'db',
        subtopic_id: 'db.mvcc',
        previous_state: {
          term: 'Write Skew',
          definition: 'Old brief definition.',
          tier: 'recognise',
          aliases: ['old alias'],
          avoid: [],
        },
        current_state: {
          id: 7,
          term: 'Write Skew',
          definition: 'Disjoint writes violating a multi-row invariant.',
          tier: 'must-know',
          aliases: ['disjoint write anomaly'],
          avoid: [{ term: 'dirty write', why: 'Overwrites uncommitted data' }],
        },
      }),
    },
    {
      call_id: 'call-other',
      name: 'get_topic_context',
      status: 'ok',
      output: JSON.stringify({ subtopic_id: 'db.mvcc' }),
    },
  ]
}

function installMockWithStudyRoutes() {
  const controller = installRuntimeMockFetch()
  controller.baseState.sessions.push(LEARN_SESSION)
  const studyRequests: Array<{ method: string; url: string; body: unknown }> = []
  const origFetch = controller.fetchMock

  const wrappedFetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const urlStr =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url
    const parsedUrl = new URL(urlStr, 'http://localhost')
    const method = (init?.method || 'GET').toUpperCase()
    const path = parsedUrl.pathname
    const body =
      typeof init?.body === 'string' && init.body ? (JSON.parse(init.body) as unknown) : undefined

    if (
      path.includes('/teaching-anchors/') ||
      path.includes('/notes/') ||
      path.startsWith('/api/flashcards/') ||
      path.includes('/glossary/terms/') ||
      path.includes('/tool-calls/') ||
      path.startsWith('/api/chat/')
    ) {
      studyRequests.push({ method, url: path, body })
    }

    if (path.match(/^\/api\/sessions\/[^/]+\/turns\/[^/]+\/tool-calls\/[^/]+$/)) {
      if (method === 'PATCH') {
        return new Response(
          JSON.stringify({ call_id: path.split('/').pop(), ...(body as Record<string, unknown>) }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
    }

    if (path.match(/^\/api\/subjects\/[^/]+\/teaching-anchors\/[^/]+$/)) {
      if (method === 'PATCH') {
        return new Response(
          JSON.stringify({
            id: 'anc-1',
            subject_id: 'db',
            subtopic_id: 'db.mvcc',
            session_id: 'sess-learn-1',
            ...(body as Record<string, unknown>),
            created_at: '2026-04-01T10:00:00Z',
            updated_at: '2026-04-01T10:01:00Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (method === 'DELETE') {
        return new Response(JSON.stringify({ deleted: true, id: 'anc-1' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
    }

    if (path.match(/^\/api\/subjects\/[^/]+\/notes\/[^/]+$/)) {
      if (method === 'PUT') {
        return new Response(
          JSON.stringify({
            id: 'note-1',
            subject_id: 'db',
            subtopic_id: 'db.mvcc',
            ...(body as Record<string, unknown>),
            source_path: null,
            created_at: '2026-04-01T10:00:00Z',
            updated_at: '2026-04-01T10:01:00Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
    }

    if (path.match(/^\/api\/flashcards\/[^/]+$/)) {
      if (method === 'PATCH') {
        return new Response(
          JSON.stringify({
            id: 'card-1',
            subject_id: 'db',
            subtopic_id: 'db.mvcc',
            front: 'Updated front',
            back: 'Updated back',
            ...(body as Record<string, unknown>),
            interval_days: 1,
            streak: 0,
            due_at: '2026-04-01T10:00:00Z',
            last_score: null,
            last_reviewed_at: null,
            archived: false,
            created_at: '2026-04-01T10:00:00Z',
            updated_at: '2026-04-01T10:01:00Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (method === 'DELETE') {
        return new Response(null, { status: 204 })
      }
    }

    if (path.match(/^\/api\/subjects\/[^/]+\/glossary\/terms\/\d+$/)) {
      if (method === 'PATCH') {
        return new Response(
          JSON.stringify({
            id: 7,
            subject_id: 'db',
            term_key: 'write skew',
            term: 'Write Skew',
            definition: '',
            tier: 'must-know',
            card_id: null,
            introduced_subtopic_id: 'db.mvcc',
            archived: false,
            aliases: [],
            avoid: [],
            source_ids: [],
            used_in: [],
            ...(body as Record<string, unknown>),
            created_at: '2026-04-01T10:00:00Z',
            updated_at: '2026-04-01T10:01:00Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (method === 'DELETE') {
        return new Response(null, { status: 204 })
      }
    }

    return origFetch(input, init)
  }

  vi.stubGlobal('fetch', vi.fn(wrappedFetch))
  return { controller, studyRequests }
}

describe('StudyToolCard integration in SessionChatView', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('renders StudyToolCard for all four study tools and falls back to generic ToolCallCard for others', async () => {
    const { controller } = installMockWithStudyRoutes()
    controller.runtime.turnsBySession['sess-learn-1'] = [
      {
        id: 't-1',
        session_id: 'sess-learn-1',
        role: 'assistant',
        content: 'Saved your study artifacts.',
        thinking: null,
        tool_calls: makeAllFourToolCalls(),
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-04-01T10:00:00Z',
      },
    ]

    render(<SessionChatView session={LEARN_SESSION} />)

    expect(await screen.findByTestId('study-tool-card-save_teaching_anchor')).toBeInTheDocument()
    expect(screen.getByTestId('study-tool-card-upsert_note')).toBeInTheDocument()
    expect(screen.getByTestId('study-tool-card-create_flashcard')).toBeInTheDocument()
    expect(screen.getByTestId('study-tool-card-add_glossary_term')).toBeInTheDocument()

    expect(screen.getByText('Library Checkout Ledger')).toBeInTheDocument()
    expect(screen.getByText('MVCC Revised Note')).toBeInTheDocument()
    expect(screen.getByText('Why does SI allow write skew?')).toBeInTheDocument()
    expect(screen.getByText('Write Skew')).toBeInTheDocument()

    // Generic tool still falls back to collapsible ToolCallCard
    expect(screen.getByText('get_topic_context')).toBeInTheDocument()
  })

  it('1-click Undo deletes newly created items and restores previous_state for updated notes/terms without LLM calls', async () => {
    const user = userEvent.setup()
    const { controller, studyRequests } = installMockWithStudyRoutes()
    controller.runtime.turnsBySession['sess-learn-1'] = [
      {
        id: 't-1',
        session_id: 'sess-learn-1',
        role: 'assistant',
        content: 'Saved your study artifacts.',
        thinking: null,
        tool_calls: makeAllFourToolCalls(),
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-04-01T10:00:00Z',
      },
    ]

    render(<SessionChatView session={LEARN_SESSION} />)

    const anchorCard = await screen.findByTestId('study-tool-card-save_teaching_anchor')
    await user.click(within(anchorCard).getByRole('button', { name: /Undo/i }))
    await waitFor(() => {
      expect(within(anchorCard).getByText(/Removed teaching anchor/i)).toBeInTheDocument()
    })

    const cardCard = screen.getByTestId('study-tool-card-create_flashcard')
    await user.click(within(cardCard).getByRole('button', { name: /Undo/i }))
    await waitFor(() => {
      expect(within(cardCard).getByText(/Removed flashcard/i)).toBeInTheDocument()
    })

    const noteCard = screen.getByTestId('study-tool-card-upsert_note')
    await user.click(within(noteCard).getByRole('button', { name: /Undo/i }))
    await waitFor(() => {
      expect(within(noteCard).getByText(/Restored previous agent note/i)).toBeInTheDocument()
    })

    const glossCard = screen.getByTestId('study-tool-card-add_glossary_term')
    await user.click(within(glossCard).getByRole('button', { name: /Undo/i }))
    await waitFor(() => {
      expect(within(glossCard).getByText(/Restored previous glossary term/i)).toBeInTheDocument()
    })

    expect(studyRequests).toEqual([
      { method: 'DELETE', url: '/api/subjects/db/teaching-anchors/anc-1', body: undefined },
      {
        method: 'PATCH',
        url: '/api/sessions/sess-learn-1/turns/t-1/tool-calls/call-anchor',
        body: { undone: true, undone_message: 'Removed teaching anchor.' },
      },
      { method: 'DELETE', url: '/api/flashcards/card-1', body: undefined },
      {
        method: 'PATCH',
        url: '/api/sessions/sess-learn-1/turns/t-1/tool-calls/call-card',
        body: { undone: true, undone_message: 'Removed flashcard.' },
      },
      {
        method: 'PUT',
        url: '/api/subjects/db/notes/db.mvcc',
        body: {
          title: 'Original MVCC Note',
          content_markdown: 'Initial draft.',
        },
      },
      {
        method: 'PATCH',
        url: '/api/sessions/sess-learn-1/turns/t-1/tool-calls/call-note',
        body: { undone: true, undone_message: 'Restored previous agent note.' },
      },
      {
        method: 'PATCH',
        url: '/api/subjects/db/glossary/terms/7',
        body: {
          term: 'Write Skew',
          definition: 'Old brief definition.',
          tier: 'recognise',
          aliases: ['old alias'],
          avoid: [],
        },
      },
      {
        method: 'PATCH',
        url: '/api/sessions/sess-learn-1/turns/t-1/tool-calls/call-gloss',
        body: { undone: true, undone_message: 'Restored previous glossary term.' },
      },
    ])
  })

  it('inline Edit persists updated fields directly via REST with zero LLM calls', async () => {
    const user = userEvent.setup()
    const { controller, studyRequests } = installMockWithStudyRoutes()
    controller.runtime.turnsBySession['sess-learn-1'] = [
      {
        id: 't-1',
        session_id: 'sess-learn-1',
        role: 'assistant',
        content: 'Saved your study artifacts.',
        thinking: null,
        tool_calls: makeAllFourToolCalls(),
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-04-01T10:00:00Z',
      },
    ]

    render(<SessionChatView session={LEARN_SESSION} />)

    // Edit Teaching Anchor
    const anchorCard = await screen.findByTestId('study-tool-card-save_teaching_anchor')
    await user.click(within(anchorCard).getByRole('button', { name: /Edit/i }))
    const anchorTitle = within(anchorCard).getByLabelText('Title')
    await user.clear(anchorTitle)
    await user.type(anchorTitle, 'Museum Ledger Editions')
    await user.click(within(anchorCard).getByRole('button', { name: /Save/i }))
    await waitFor(() => {
      expect(within(anchorCard).getByText('Museum Ledger Editions')).toBeInTheDocument()
    })

    // Edit Note
    const noteCard = screen.getByTestId('study-tool-card-upsert_note')
    await user.click(within(noteCard).getByRole('button', { name: /Edit/i }))
    const noteContent = within(noteCard).getByLabelText('Content')
    await user.clear(noteContent)
    await user.type(noteContent, 'Updated note body')
    await user.click(within(noteCard).getByRole('button', { name: /Save/i }))
    await waitFor(() => {
      expect(within(noteCard).getByText('Updated note body')).toBeInTheDocument()
    })

    // Edit Flashcard
    const cardCard = screen.getByTestId('study-tool-card-create_flashcard')
    await user.click(within(cardCard).getByRole('button', { name: /Edit/i }))
    const cardFront = within(cardCard).getByLabelText('Front')
    await user.clear(cardFront)
    await user.type(cardFront, 'How does SSI prevent write skew?')
    await user.click(within(cardCard).getByRole('button', { name: /Save/i }))
    await waitFor(() => {
      expect(within(cardCard).getByText('How does SSI prevent write skew?')).toBeInTheDocument()
    })

    // Edit Glossary Term
    const glossCard = screen.getByTestId('study-tool-card-add_glossary_term')
    await user.click(within(glossCard).getByRole('button', { name: /Edit/i }))
    const glossDef = within(glossCard).getByLabelText('Definition')
    await user.clear(glossDef)
    await user.type(glossDef, 'Crisp write skew definition')
    await user.selectOptions(within(glossCard).getByLabelText('Tier'), 'recognise')
    await user.click(within(glossCard).getByRole('button', { name: /Save/i }))
    await waitFor(() => {
      expect(within(glossCard).getByText('Crisp write skew definition')).toBeInTheDocument()
    })

    expect(studyRequests).toEqual([
      {
        method: 'PATCH',
        url: '/api/subjects/db/teaching-anchors/anc-1',
        body: {
          title: 'Museum Ledger Editions',
          scenario: 'Readers inspect a pinned ledger edition.',
          explanation_hook: 'Version chain stamped at BEGIN.',
          mental_model: 'Immutable snapshot per transaction.',
        },
      },
      {
        method: 'PUT',
        url: '/api/subjects/db/notes/db.mvcc',
        body: {
          title: 'MVCC Revised Note',
          content_markdown: 'Updated note body',
        },
      },
      {
        method: 'PATCH',
        url: '/api/flashcards/card-1',
        body: {
          front: 'How does SSI prevent write skew?',
          back: 'Disjoint row updates on overlapping snapshots.',
        },
      },
      {
        method: 'PATCH',
        url: '/api/subjects/db/glossary/terms/7',
        body: {
          term: 'Write Skew',
          definition: 'Crisp write skew definition',
          tier: 'recognise',
          aliases: ['disjoint write anomaly'],
          avoid: [{ term: 'dirty write', why: 'Overwrites uncommitted data' }],
        },
      },
    ])
  })

  it('renders live StudyToolCard from tool:end SSE events', async () => {
    const user = userEvent.setup()
    const { controller } = installMockWithStudyRoutes()
    controller.runtime.turnsBySession['sess-learn-1'] = []
    let sseControls: ReturnType<typeof createControlledSseResponse> | null = null
    const payloadJson = JSON.stringify({
      entity_type: 'teaching_anchor',
      entity_id: 'anc-live-1',
      action: 'created',
      subject_id: 'db',
      subtopic_id: 'db.mvcc',
      previous_state: null,
      current_state: {
        id: 'anc-live-1',
        title: 'Live Anchor',
        scenario: 'Streaming scenario',
        explanation_hook: 'Streaming hook',
        mental_model: 'Streaming model',
      },
    })
    controller.runtime.onChatStream = (_body, signal) => {
      const sse = createControlledSseResponse(signal)
      sseControls = sse
      sse.push(
        sseEvent('tool:start', {
          call_id: 'live-anc-1',
          name: 'save_teaching_anchor',
          input: { title: 'Live Anchor' },
          turn_id: 't-live',
        }),
      )
      sse.push(
        sseEvent('tool:end', {
          call_id: 'live-anc-1',
          name: 'save_teaching_anchor',
          status: 'ok',
          output: payloadJson,
          turn_id: 't-live',
        }),
      )
      return sse.response
    }

    render(<SessionChatView session={LEARN_SESSION} />)

    const input = await screen.findByLabelText('Chat message')
    await user.type(input, 'Teach me MVCC')
    await user.click(screen.getByRole('button', { name: /Send/i }))

    const card = await screen.findByTestId('study-tool-card-save_teaching_anchor')
    expect(within(card).getByText('Live Anchor')).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: /Edit/i })).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: /Undo/i })).toBeInTheDocument()

    expect(sseControls).not.toBeNull()
    const stream = sseControls!
    stream.push(
      sseEvent('final', {
        turn: {
          id: 't-live',
          session_id: 'sess-learn-1',
          role: 'assistant',
          content: 'Created a live anchor.',
          thinking: null,
          tool_calls: [
            {
              call_id: 'live-anc-1',
              name: 'save_teaching_anchor',
              status: 'ok',
              output: payloadJson,
            },
          ],
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          metadata: {},
          position: 0,
          created_at: '2026-04-01T10:00:00Z',
        },
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        thread_id: 'sess-learn-1',
      }),
    )
    stream.push(
      sseEvent('done', {
        session_id: 'sess-learn-1',
        thread_id: 'sess-learn-1',
        interrupted: false,
        aborted: false,
      }),
    )
    stream.close()

    await waitFor(() => {
      expect(screen.getByText('Created a live anchor.')).toBeInTheDocument()
    })
    expect(screen.getByTestId('study-tool-card-save_teaching_anchor')).toBeInTheDocument()
  })

  it('persists undone flag via PATCH and renders reloaded undone tool calls as undone', async () => {
    const user = userEvent.setup()
    const { controller, studyRequests } = installMockWithStudyRoutes()
    const calls = makeAllFourToolCalls()
    controller.runtime.turnsBySession['sess-learn-1'] = [
      {
        id: 't-persist-1',
        session_id: 'sess-learn-1',
        role: 'assistant',
        content: 'Saved artifacts.',
        thinking: null,
        tool_calls: calls,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-04-01T10:00:00Z',
      },
    ]

    const { unmount } = render(<SessionChatView session={LEARN_SESSION} />)
    const anchorCard = await screen.findByTestId('study-tool-card-save_teaching_anchor')
    await user.click(within(anchorCard).getByRole('button', { name: /Undo/i }))

    await waitFor(() => {
      expect(studyRequests).toContainEqual({
        method: 'PATCH',
        url: '/api/sessions/sess-learn-1/turns/t-persist-1/tool-calls/call-anchor',
        body: { undone: true, undone_message: 'Removed teaching anchor.' },
      })
    })
    unmount()

    // Reload with the persisted undone flag from GET /api/sessions/{id}/turns
    controller.runtime.turnsBySession['sess-learn-1'] = [
      {
        id: 't-persist-1',
        session_id: 'sess-learn-1',
        role: 'assistant',
        content: 'Saved artifacts.',
        thinking: null,
        tool_calls: calls.map((c) =>
          c.call_id === 'call-anchor'
            ? { ...c, undone: true, undone_message: 'Removed teaching anchor.' }
            : c,
        ),
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-04-01T10:00:00Z',
      },
    ]
    render(<SessionChatView session={LEARN_SESSION} />)

    const reloadedAnchor = await screen.findByTestId('study-tool-card-save_teaching_anchor')
    expect(within(reloadedAnchor).getByText('Removed teaching anchor.')).toBeInTheDocument()
    expect(within(reloadedAnchor).getByText('undone')).toBeInTheDocument()
    expect(within(reloadedAnchor).queryByRole('button', { name: /Undo/i })).not.toBeInTheDocument()
    expect(within(reloadedAnchor).queryByRole('button', { name: /Edit/i })).not.toBeInTheDocument()
  })
})
