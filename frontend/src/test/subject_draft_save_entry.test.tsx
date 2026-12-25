import { act, cleanup, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect, useState, type ComponentProps } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SubjectCreatorModal as BaseSubjectCreatorModal } from '../features/subjects/SubjectCreatorModal'
import { SubjectBuilderPage } from '../features/subjects/SubjectBuilderPage'
import {
  SUBJECT_DRAFT_STORAGE_KEY,
  useSubjectDraft,
} from '../features/subjects/useSubjectDraft'
import { parseHash } from '../lib/router'
import type {
  SubjectDraftDocument,
  SubjectDraftProposal,
  SubjectDraftState,
} from '../api/runtimeTypes'
import { createControlledSseResponse, sseEvent } from './mockRuntimeApi'

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function draftDoc(title = ''): SubjectDraftDocument {
  return {
    subject: {
      id: '',
      title,
      description: '',
      goal: {
        purpose: '',
        urgency: 'medium',
        target_depth: 'practical',
        target_date: null,
        coaching_profile: '',
      },
      cadence: {
        frequency: 'weekly',
        target_session_minutes: 30,
        days_between_nudges: 7,
        preferred_days: [],
      },
      milestones: [
        { id: 'base', label: 'Base', description: '', default_level: 1.5 },
      ],
    },
    topics: [],
    sources: [],
  }
}

function pendingProposal(id: string): SubjectDraftProposal {
  return {
    id,
    draft_id: 'draft-1',
    base_revision: 1,
    section: 'goal',
    field_key: 'subject.goal',
    topic_id: null,
    value: { purpose: '' },
    summary: `Proposal ${id}`,
    rationale: '',
    source_ids: [],
    status: 'pending',
    stale_reason: null,
    needs_review: false,
    review_reason: null,
    user_value: null,
    accepted_value: null,
    reviewed_source_ids: null,
    effective_source_ids: [],
    created_at: '2026-01-01T00:00:00Z',
    resolved_at: null,
  }
}

function makeState(overrides: Partial<SubjectDraftState> = {}): SubjectDraftState {
  const doc = draftDoc()
  return {
    id: 'draft-1',
    draft_id: 'draft-1',
    thread_id: 'draft-1',
    status: 'draft',
    revision: 1,
    draft: doc,
    subject: doc.subject,
    topics: doc.topics,
    sources: doc.sources,
    proposals: [],
    pending_proposals: [],
    latest_proposal: null,
    messages: [],
    conversation: [],
    grounding_ready: false,
    search_primary_ok: false,
    read_sources: [],
    search_sources: [],
    search_errors: [],
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    created_subject_id: null,
    handoff: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('Subject Draft save concurrency', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    window.localStorage.clear()
  })

  it('does not lose an explicit full-document save while an earlier flush is in flight', async () => {
    let serverState = makeState()
    const requests: Array<{ method: string; path: string; body: any }> = []
    const patchDeferreds: Array<ReturnType<typeof deferred<Response>>> = []
    const pendingPatches = (): number =>
      requests.filter((item) => item.method === 'PATCH').length

    const applyPatch = (body: any): Response => {
      if (body?.revision !== serverState.revision) {
        return json(
          {
            detail: `Subject Draft 'draft-1' is at revision ${serverState.revision}; reload before applying edits.`,
            error: { code: 'DRAFT_REVISION_CONFLICT', message: 'Conflict' },
          },
          409,
        )
      }
      const next: SubjectDraftState = {
        ...serverState,
        revision: serverState.revision + 1,
        draft: body.draft,
        subject: body.draft.subject,
        topics: body.draft.topics,
        sources: body.draft.sources,
      }
      serverState = next
      return json(next)
    }

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
        'http://localhost',
      )
      const method = (init?.method || 'GET').toUpperCase()
      let body: any
      if (typeof init?.body === 'string' && init.body) body = JSON.parse(init.body)
      requests.push({ method, path: url.pathname, body })
      if (url.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
        return json(serverState)
      }
      if (url.pathname === '/api/subject-drafts/draft-1' && method === 'PATCH') {
        if (pendingPatches() === 1) {
          const wait = deferred<Response>()
          patchDeferreds.push(wait)
          return wait.promise
        }
        return applyPatch(body)
      }
      return json({ detail: 'Not found' }, 404)
    })

    const { result } = renderHook(() =>
      useSubjectDraft({ enabled: true, draftId: 'draft-1' }),
    )
    await waitFor(() => expect(result.current.draft?.draft_id).toBe('draft-1'))

    const docA = draftDoc('Earlier title')
    const docB = draftDoc('Newer explicit title')
    act(() => {
      result.current.updateLocalDraft(docA)
    })
    let flushPromise!: Promise<SubjectDraftState | null>
    act(() => {
      flushPromise = result.current.flushEdits()
    })
    await waitFor(() => expect(pendingPatches()).toBe(1))

    let savePromise!: Promise<void>
    act(() => {
      savePromise = result.current.saveDraftDocument(docB)
    })
    expect(result.current.localDoc?.subject.title).toBe('Newer explicit title')

    await act(async () => {
      patchDeferreds[0].resolve(applyPatch(requests.filter((r) => r.method === 'PATCH')[0].body))
    })
    await act(async () => {
      await Promise.all([flushPromise, savePromise])
    })

    const patches = requests.filter((r) => r.method === 'PATCH')
    await waitFor(() => expect(patches).toHaveLength(2))
    expect(patches[1].body.revision).toBe(2)
    expect(patches[1].body.draft.subject.title).toBe('Newer explicit title')
    expect(serverState.draft.subject.title).toBe('Newer explicit title')
    expect(result.current.localDoc?.subject.title).toBe('Newer explicit title')
    expect(result.current.draft?.revision).toBe(3)
  })

  it('keeps a newer local edit made during an in-flight flush and saves it next', async () => {
    let serverState = makeState()
    const requests: Array<{ method: string; path: string; body: any }> = []
    const patchDeferreds: Array<ReturnType<typeof deferred<Response>>> = []

    const applyPatch = (body: any): Response => {
      if (body?.revision !== serverState.revision) {
        return json(
          {
            detail: 'Conflict',
            error: { code: 'DRAFT_REVISION_CONFLICT', message: 'Conflict' },
          },
          409,
        )
      }
      const next: SubjectDraftState = {
        ...serverState,
        revision: serverState.revision + 1,
        draft: body.draft,
        subject: body.draft.subject,
        topics: body.draft.topics,
        sources: body.draft.sources,
      }
      serverState = next
      return json(next)
    }

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
        'http://localhost',
      )
      const method = (init?.method || 'GET').toUpperCase()
      let body: any
      if (typeof init?.body === 'string' && init.body) body = JSON.parse(init.body)
      requests.push({ method, path: url.pathname, body })
      if (url.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
        return json(serverState)
      }
      if (url.pathname === '/api/subject-drafts/draft-1' && method === 'PATCH') {
        const index = requests.filter((item) => item.method === 'PATCH').length
        if (index === 1) {
          const wait = deferred<Response>()
          patchDeferreds.push(wait)
          return wait.promise
        }
        return applyPatch(body)
      }
      return json({ detail: 'Not found' }, 404)
    })

    const { result } = renderHook(() =>
      useSubjectDraft({ enabled: true, draftId: 'draft-1' }),
    )
    await waitFor(() => expect(result.current.draft?.draft_id).toBe('draft-1'))

    act(() => {
      result.current.updateLocalDraft(draftDoc('First edit'))
    })
    let flushPromise!: Promise<SubjectDraftState | null>
    act(() => {
      flushPromise = result.current.flushEdits()
    })
    await waitFor(() => expect(patchDeferreds).toHaveLength(1))

    act(() => {
      result.current.updateLocalDraft(draftDoc('Typed while first save was pending'))
    })
    expect(result.current.localDoc?.subject.title).toBe('Typed while first save was pending')

    await act(async () => {
      patchDeferreds[0].resolve(applyPatch(requests.filter((r) => r.method === 'PATCH')[0].body))
    })
    await act(async () => {
      await flushPromise
    })

    expect(result.current.localDoc?.subject.title).toBe('Typed while first save was pending')
    const patches = requests.filter((r) => r.method === 'PATCH')
    await waitFor(() => expect(patches).toHaveLength(2))
    expect(patches[1].body.revision).toBe(2)
    expect(patches[1].body.draft.subject.title).toBe('Typed while first save was pending')
    expect(serverState.draft.subject.title).toBe('Typed while first save was pending')
    expect(result.current.localDoc?.subject.title).toBe('Typed while first save was pending')
  })

  it('serializes a newer explicit proposal save queued while a debounced edit is in flight', async () => {
    let serverState = makeState({ proposals: [pendingProposal('p1')] })
    const requests: Array<{ method: string; path: string; body: any }> = []
    const firstEdit = deferred<Response>()
    const editRequests = () =>
      requests.filter((item) => /\/proposals\/[^/]+\/edit$/.test(item.path))

    const applyEdit = (proposalId: string, body: any): Response => {
      if (body?.revision !== serverState.revision) {
        return json(
          { detail: 'Conflict', error: { code: 'DRAFT_REVISION_CONFLICT' } },
          409,
        )
      }
      const next: SubjectDraftState = {
        ...serverState,
        revision: serverState.revision + 1,
        proposals: serverState.proposals.map((proposal) =>
          proposal.id === proposalId ? { ...proposal, user_value: body.value } : proposal,
        ),
      }
      serverState = next
      return json(next)
    }

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
        'http://localhost',
      )
      const method = (init?.method || 'GET').toUpperCase()
      let body: any
      if (typeof init?.body === 'string' && init.body) body = JSON.parse(init.body)
      requests.push({ method, path: url.pathname, body })
      if (url.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
        return json(serverState)
      }
      const match = url.pathname.match(
        /^\/api\/subject-drafts\/draft-1\/proposals\/([^/]+)\/edit$/,
      )
      if (match && method === 'POST') {
        if (editRequests().length === 1) return firstEdit.promise
        return applyEdit(match[1], body)
      }
      return json({ detail: 'Not found' }, 404)
    })

    const { result } = renderHook(() =>
      useSubjectDraft({ enabled: true, draftId: 'draft-1' }),
    )
    await waitFor(() => expect(result.current.draft?.draft_id).toBe('draft-1'))

    act(() => {
      result.current.editProposalValue('p1', { purpose: 'Debounced old value' })
    })
    await waitFor(() => expect(editRequests()).toHaveLength(1))
    expect(editRequests()[0].body).toMatchObject({
      revision: 1,
      value: { purpose: 'Debounced old value' },
    })

    let explicitPromise!: Promise<void>
    act(() => {
      explicitPromise = result.current.saveProposalValue('p1', {
        purpose: 'Explicit newer value',
      })
    })
    // The explicit save must wait for the in-flight edit instead of racing it.
    expect(editRequests()).toHaveLength(1)

    await act(async () => {
      firstEdit.resolve(applyEdit('p1', editRequests()[0].body))
    })
    await act(async () => {
      await explicitPromise
    })

    await waitFor(() => expect(editRequests()).toHaveLength(2))
    expect(editRequests()[1].body).toMatchObject({
      revision: 2,
      value: { purpose: 'Explicit newer value' },
    })
    expect(serverState.proposals[0].user_value).toEqual({
      purpose: 'Explicit newer value',
    })
    expect(result.current.draft?.proposals[0].user_value).toEqual({
      purpose: 'Explicit newer value',
    })
  })

  it('keeps a newer debounced proposal edit made while an earlier proposal flush is in flight', async () => {
    let serverState = makeState({ proposals: [pendingProposal('p1')] })
    const requests: Array<{ method: string; path: string; body: any }> = []
    const firstEdit = deferred<Response>()
    const editRequests = () =>
      requests.filter((item) => /\/proposals\/[^/]+\/edit$/.test(item.path))

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
        'http://localhost',
      )
      const method = (init?.method || 'GET').toUpperCase()
      let body: any
      if (typeof init?.body === 'string' && init.body) body = JSON.parse(init.body)
      requests.push({ method, path: url.pathname, body })
      if (url.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
        return json(serverState)
      }
      const match = url.pathname.match(
        /^\/api\/subject-drafts\/draft-1\/proposals\/([^/]+)\/edit$/,
      )
      if (match && method === 'POST') {
        if (editRequests().length === 1) return firstEdit.promise
        if (body?.revision !== serverState.revision) {
          return json({ detail: 'Conflict', error: { code: 'DRAFT_REVISION_CONFLICT' } }, 409)
        }
        const next: SubjectDraftState = {
          ...serverState,
          revision: serverState.revision + 1,
          proposals: serverState.proposals.map((proposal) =>
            proposal.id === match[1] ? { ...proposal, user_value: body.value } : proposal,
          ),
        }
        serverState = next
        return json(next)
      }
      return json({ detail: 'Not found' }, 404)
    })

    const { result } = renderHook(() =>
      useSubjectDraft({ enabled: true, draftId: 'draft-1' }),
    )
    await waitFor(() => expect(result.current.draft?.draft_id).toBe('draft-1'))

    act(() => {
      result.current.editProposalValue('p1', { purpose: 'First value' })
    })
    await waitFor(() => expect(editRequests()).toHaveLength(1))

    act(() => {
      result.current.editProposalValue('p1', { purpose: 'Newer value while saving' })
    })
    await act(async () => {
      firstEdit.resolve(
        json(
          makeState({
            revision: 2,
            proposals: [
              {
                ...pendingProposal('p1'),
                user_value: { purpose: 'First value' },
              },
            ],
          }),
        ),
      )
    })

    await waitFor(() => expect(editRequests()).toHaveLength(2))
    expect(editRequests()[1].body).toMatchObject({
      revision: 2,
      value: { purpose: 'Newer value while saving' },
    })
  })

  it('flushes other pending debounced proposal entries instead of stranding them on explicit save', async () => {
    let serverState = makeState({
      proposals: [pendingProposal('p1'), pendingProposal('p2')],
    })
    const requests: Array<{ method: string; path: string; body: any }> = []
    const editRequests = () =>
      requests.filter((item) => /\/proposals\/[^/]+\/edit$/.test(item.path))

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
        'http://localhost',
      )
      const method = (init?.method || 'GET').toUpperCase()
      let body: any
      if (typeof init?.body === 'string' && init.body) body = JSON.parse(init.body)
      requests.push({ method, path: url.pathname, body })
      if (url.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
        return json(serverState)
      }
      const match = url.pathname.match(
        /^\/api\/subject-drafts\/draft-1\/proposals\/([^/]+)\/edit$/,
      )
      if (match && method === 'POST') {
        if (body?.revision !== serverState.revision) {
          return json({ detail: 'Conflict', error: { code: 'DRAFT_REVISION_CONFLICT' } }, 409)
        }
        const next: SubjectDraftState = {
          ...serverState,
          revision: serverState.revision + 1,
          proposals: serverState.proposals.map((proposal) =>
            proposal.id === match[1] ? { ...proposal, user_value: body.value } : proposal,
          ),
        }
        serverState = next
        return json(next)
      }
      return json({ detail: 'Not found' }, 404)
    })

    const { result } = renderHook(() =>
      useSubjectDraft({ enabled: true, draftId: 'draft-1' }),
    )
    await waitFor(() => expect(result.current.draft?.draft_id).toBe('draft-1'))

    act(() => {
      result.current.editProposalValue('p1', { purpose: 'Pending debounce' })
    })
    await act(async () => {
      await result.current.saveProposalValue('p2', { purpose: 'Explicit save' })
    })

    await waitFor(() => expect(editRequests()).toHaveLength(2))
    const savedByProposal = new Map(
      editRequests().map((request) => [
        request.path.split('/proposals/')[1].split('/')[0],
        request.body,
      ]),
    )
    expect(savedByProposal.get('p1')).toMatchObject({
      value: { purpose: 'Pending debounce' },
    })
    expect(savedByProposal.get('p2')).toMatchObject({
      value: { purpose: 'Explicit save' },
    })
    expect(serverState.proposals.find((p) => p.id === 'p1')?.user_value).toEqual({
      purpose: 'Pending debounce',
    })
    expect(serverState.proposals.find((p) => p.id === 'p2')?.user_value).toEqual({
      purpose: 'Explicit save',
    })
  })
})

function SubjectCreatorModal(props: ComponentProps<typeof BaseSubjectCreatorModal>) {
  const [hash, setHash] = useState(() => window.location.hash)
  useEffect(() => {
    const onHashChange = () => setHash(window.location.hash)
    window.addEventListener('hashchange', onHashChange)
    onHashChange()
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])
  const route = parseHash(hash)
  if (route.view === 'builder') {
    return (
      <SubjectBuilderPage
        key={route.draftId ?? 'new-subject-builder'}
        draftId={route.draftId}
        onLeave={() => {
          window.location.hash = '#/'
        }}
        onCreated={() => {}}
      />
    )
  }
  return <BaseSubjectCreatorModal {...props} />
}

describe('Subject Builder save and entry', () => {
  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    window.localStorage.clear()
    window.location.hash = '#/'
  })

  it('opens a fresh empty full-page hero before any model call and starts the first turn with live trace there', async () => {
    const requests: Array<{ method: string; path: string; body: any }> = []
    const empty = makeState()
    let serverState: SubjectDraftState | null = null
    const controlled = { push: null as ((text: string) => void) | null, close: null as (() => void) | null }

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
        'http://localhost',
      )
      const method = (init?.method || 'GET').toUpperCase()
      let body: any
      if (typeof init?.body === 'string' && init.body) body = JSON.parse(init.body)
      requests.push({ method, path: url.pathname, body })
      if (url.pathname === '/api/subject-drafts' && method === 'GET') {
        return json(serverState ? [serverState] : [])
      }
      if (url.pathname === '/api/subject-drafts' && method === 'POST') {
        serverState = empty
        return json(empty, 201)
      }
      if (url.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
        return serverState ? json(serverState) : json({ detail: 'Not found' }, 404)
      }
      if (url.pathname === '/api/subject-drafts/draft-1/messages' && method === 'POST') {
        const stream = createControlledSseResponse(init?.signal ?? undefined)
        controlled.push = stream.push
        controlled.close = stream.close
        return stream.response
      }
      return json({ detail: 'Not found' }, 404)
    })

    const user = userEvent.setup()
    const { unmount } = render(
      <SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />,
    )
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { name: /ai builder/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(requests.some((item) => item.method === 'POST')).toBe(false)

    await user.click(within(dialog).getByRole('button', { name: /open ai builder/i }))
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-1'))
    await screen.findByTestId('subject-draft-workspace')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'What do you want to learn?' })).toBeInTheDocument()
    expect(
      requests.filter((item) => item.method === 'POST' && item.path === '/api/subject-drafts'),
    ).toHaveLength(1)
    expect(requests.some((item) => item.path === '/api/subject-drafts/stream')).toBe(false)
    expect(requests.some((item) => item.path.endsWith('/messages'))).toBe(false)
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-1')

    const composer = screen.getByLabelText('Message Subject Builder')
    await user.type(composer, 'Learn Python iterators')
    await user.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() =>
      expect(
        requests.some(
          (item) =>
            item.method === 'POST' &&
            item.path === '/api/subject-drafts/draft-1/messages',
        ),
      ).toBe(true),
    )
    const messageRequest = requests.find(
      (item) =>
        item.method === 'POST' &&
        item.path === '/api/subject-drafts/draft-1/messages',
    )
    expect(messageRequest?.body).toMatchObject({
      message: 'Learn Python iterators',
      action: null,
      use_web_search: true,
    })
    expect(requests.some((item) => item.path === '/api/subject-drafts/stream')).toBe(false)
    await waitFor(() => expect(controlled.push).not.toBeNull())

    controlled.push!(
      sseEvent('stage', {
        stage: 'research_sources',
        label: 'Researching Grounded Sources',
        status: 'running',
        detail: 'Searching for source material...',
        timestamp: '2026-01-01T00:00:01Z',
        thread_id: 'draft-1',
      }),
    )
    controlled.push!(
      sseEvent('thinking', {
        text: 'Planning the first curriculum turn.',
        thread_id: 'draft-1',
      }),
    )
    controlled.push!(
      sseEvent('tool:start', {
        call_id: 'call-1',
        name: 'search_web',
        input: { query: 'Python iterators' },
        thread_id: 'draft-1',
      }),
    )

    const chatPane = screen.getByTestId('subject-builder-chat-pane')
    const liveCard = await within(chatPane).findByTestId('live-progress-card')
    expect(liveCard).toHaveTextContent('Researching Grounded Sources')
    expect(within(liveCard).getByTestId('thinking-line')).toHaveTextContent(
      'Planning the first curriculum turn.',
    )
    expect(within(liveCard).getByTestId('tool-line-search_web')).toHaveTextContent('search_web')
    expect(within(chatPane).getByText('Learn Python iterators')).toBeInTheDocument()

    const finalState = makeState({
      revision: 1,
      messages: [
        {
          id: 'msg-u-0',
          draft_id: 'draft-1',
          role: 'user',
          content: 'Learn Python iterators',
          metadata: {},
          position: 0,
          created_at: '2026-01-01T00:00:00Z',
        },
        {
          id: 'msg-a-1',
          draft_id: 'draft-1',
          role: 'assistant',
          content: 'Great starting point.',
          metadata: {
            thinking: 'Planning the first curriculum turn.',
            stages: [
              {
                stage: 'draft_section',
                label: 'Drafting Draft Section',
                status: 'done',
                timestamp: '2026-01-01T00:00:02Z',
              },
            ],
            tool_calls: [
              {
                call_id: 'call-1',
                name: 'search_web',
                input: { query: 'Python iterators' },
                output: { result_count: 1 },
                status: 'ok',
              },
            ],
          },
          position: 1,
          created_at: '2026-01-01T00:00:02Z',
        },
      ],
      conversation: [],
      grounding_ready: true,
      search_primary_ok: true,
    })
    finalState.conversation = finalState.messages
    serverState = finalState
    controlled.push!(sseEvent('token', { text: 'Great starting point.', thread_id: 'draft-1' }))
    controlled.push!(
      sseEvent('final', {
        ...finalState,
        assistant_message: 'Great starting point.',
        proposal: null,
      }),
    )
    controlled.push!(
      sseEvent('done', {
        thread_id: 'draft-1',
        draft_id: 'draft-1',
        interrupted: false,
        aborted: false,
        created_subject_id: null,
      }),
    )
    controlled.close!()

    await waitFor(() =>
      expect(within(chatPane).queryByTestId('live-progress-card')).not.toBeInTheDocument(),
    )
    const assistant = await within(chatPane).findByTestId('subject-draft-message-assistant')
    expect(assistant).toHaveTextContent('Great starting point.')
    expect(assistant).toHaveTextContent('Planning the first curriculum turn.')
    expect(requests.some((item) => item.path === '/api/subject-drafts/stream')).toBe(false)

    const messageCount = requests.filter((item) => item.path.endsWith('/messages')).length
    unmount()
    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)
    await screen.findByText('Learn Python iterators')
    expect(screen.getByText('Great starting point.')).toBeInTheDocument()
    expect(screen.getByTestId('subject-builder-page')).toBeInTheDocument()
    expect(requests.filter((item) => item.path.endsWith('/messages'))).toHaveLength(
      messageCount,
    )
  })

  it('keeps Manual Form and JSON Import working in the modal without creating a draft', async () => {
    const requests: Array<{ method: string; path: string }> = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
        'http://localhost',
      )
      const method = (init?.method || 'GET').toUpperCase()
      requests.push({ method, path: url.pathname })
      if (url.pathname === '/api/subject-drafts' && method === 'GET') return json([])
      return json({ detail: 'Not found' }, 404)
    })

    const user = userEvent.setup()
    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('tab', { name: /manual form/i }))
    expect(within(dialog).getByLabelText(/subject title/i)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('tab', { name: /json import/i }))
    expect(within(dialog).getByPlaceholderText(/"subject"/i)).toBeInTheDocument()
    expect(window.location.hash).toBe('#/')
    expect(requests.some((item) => item.method === 'POST')).toBe(false)
    expect(requests.some((item) => item.path === '/api/subject-drafts/stream')).toBe(false)
  })
})
