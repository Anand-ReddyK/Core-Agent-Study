import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { createSeedState, installMockFetch } from './mockApi'

describe('Subject resource workspace', () => {
  beforeEach(() => {
    window.location.hash = '#/'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('groups Knowledge, Wisdom (Communities), and Gaps with source and read status', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/resources'

    render(<App />)

    const knowledge = await screen.findByTestId('resources-knowledge')
    expect(
      server.calls.some(
        (call) =>
          call.method === 'GET' &&
          call.url === '/api/subjects/algorithms-lab/resources?include_archived=true',
      ),
    ).toBe(true)
    expect(within(knowledge).getByRole('heading', { name: /^Knowledge/i })).toBeInTheDocument()
    const knowledgeCard = await within(knowledge).findByTestId('resource-card-res-clrs')
    expect(knowledgeCard).toHaveTextContent('Covers graph traversal proofs and complexity bounds.')
    expect(knowledgeCard).toHaveTextContent('Before designing BFS or DFS lessons.')
    expect(within(knowledgeCard).getByRole('link', { name: /clrs|mitpress/i })).toHaveAttribute(
      'href',
      'https://mitpress.mit.edu/clrs',
    )
    expect(within(knowledgeCard).getByTestId('resource-read-status')).toHaveTextContent(
      /read verified/i,
    )
    expect(within(knowledgeCard).getByText(/Chapter 22 covers graph traversal/)).toBeInTheDocument()

    const wisdom = await screen.findByTestId('resources-wisdom')
    expect(within(wisdom).getByRole('heading', { name: /Wisdom \(Communities\)/i })).toBeInTheDocument()
    const wisdomCard = await within(wisdom).findByTestId('resource-card-res-wisdom')
    expect(wisdomCard).toHaveTextContent('Community advice on interview practice cadence.')
    expect(wisdomCard).toHaveTextContent('Do not treat as factual authority.')
    expect(within(wisdomCard).getByTestId('resource-read-status')).toHaveTextContent(
      /no verified read/i,
    )

    const gaps = await screen.findByTestId('resources-gaps')
    const gapCard = await within(gaps).findByTestId('gap-card-gap-amortized')
    expect(gapCard).toHaveTextContent('Amortized analysis')
    expect(gapCard).toHaveTextContent('open')
    expect(gapCard).toHaveTextContent('No trustworthy source covers amortized analysis yet.')

    // Subject isolation: Speedcubing has no Algorithms Lab resources.
    await user.click(screen.getByRole('button', { name: /switch subject/i }))
    await user.click(await screen.findByRole('menuitem', { name: /speedcubing/i }))
    const cubeKnowledge = await screen.findByTestId('resources-knowledge')
    expect(within(cubeKnowledge).queryByTestId('resource-card-res-clrs')).not.toBeInTheDocument()
    expect(screen.queryByTestId('resource-card-res-wisdom')).not.toBeInTheDocument()
  })

  it('creates, edits, archives, and removes Resources and manages Gaps through workspace APIs', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/resources'

    render(<App />)
    const knowledge = await screen.findByTestId('resources-knowledge')

    // Create a Wisdom resource linked to an existing Source.
    await user.click(screen.getByRole('button', { name: /add resource/i }))
    const resourceForm = await screen.findByTestId('resource-form')
    // Community opt-out note is Wisdom-only.
    expect(
      within(resourceForm).queryByLabelText(/community opt-out note/i),
    ).not.toBeInTheDocument()
    await user.selectOptions(within(resourceForm).getByLabelText(/^source/i), 'clrs-book')
    await user.selectOptions(within(resourceForm).getByLabelText(/^kind/i), 'wisdom')
    await user.type(
      within(resourceForm).getByLabelText(/annotation/i),
      'Real-world indexing trade-offs from practitioners.',
    )
    await user.type(
      within(resourceForm).getByLabelText(/when to use/i),
      'When comparing operational costs.',
    )
    await user.type(
      within(resourceForm).getByLabelText(/community opt-out note/i),
      'Never cite as factual reference.',
    )
    await user.click(within(resourceForm).getByRole('button', { name: /save resource/i }))

    await waitFor(() => {
      expect(
        server.calls.some(
          (call) =>
            call.method === 'POST' &&
            call.url === '/api/subjects/algorithms-lab/resources',
        ),
      ).toBe(true)
    })
    const createCall = server.calls.find(
      (call) =>
        call.method === 'POST' && call.url === '/api/subjects/algorithms-lab/resources',
    )
    expect(createCall?.body).toMatchObject({
      source_id: 'clrs-book',
      kind: 'wisdom',
      annotation: 'Real-world indexing trade-offs from practitioners.',
      when_to_use: 'When comparing operational costs.',
      community_opt_out_note: 'Never cite as factual reference.',
    })

    // Source clrs-book already has a Knowledge resource; duplicate source on another
    // resource is rejected by the mock server and surfaced to the learner.
    expect(await screen.findByRole('alert')).toHaveTextContent(/already exists/i)

    // Add a new Source via Sources panel is out of scope here; remove the seeded
    // Knowledge resource first so the same Source can be curated as Wisdom.
    const existingCard = await within(knowledge).findByTestId('resource-card-res-clrs')
    await user.click(within(existingCard).getByRole('button', { name: /^edit/i }))
    const editForm = await screen.findByTestId('resource-form')
    const annotationInput = within(editForm).getByLabelText(/annotation/i)
    await user.clear(annotationInput)
    await user.type(annotationInput, 'Updated graph traversal annotation.')
    await user.click(within(editForm).getByRole('button', { name: /save resource/i }))
    await waitFor(() => {
      expect(
        server.calls.some(
          (call) =>
            call.method === 'PATCH' &&
            call.url === '/api/subjects/algorithms-lab/resources/res-clrs',
        ),
      ).toBe(true)
    })
    expect(await screen.findByText('Updated graph traversal annotation.')).toBeInTheDocument()

    // Archive the resource: it moves to the Archived section and can be restored.
    const updatedCard = await screen.findByTestId('resource-card-res-clrs')
    await user.click(within(updatedCard).getByRole('button', { name: /archive/i }))
    const archivedSection = await screen.findByTestId('resources-archived')
    const archivedCard = await within(archivedSection).findByTestId('resource-card-res-clrs')
    expect(within(archivedCard).getByRole('button', { name: /restore/i })).toBeInTheDocument()
    expect(
      server.calls.some(
        (call) =>
          call.method === 'PATCH' &&
          call.url === '/api/subjects/algorithms-lab/resources/res-clrs' &&
          (call.body as { archived?: boolean }).archived === true,
      ),
    ).toBe(true)

    // Restoring brings the Resource back into the Knowledge group.
    await user.click(within(archivedCard).getByRole('button', { name: /restore/i }))
    await waitFor(() => {
      expect(
        within(archivedSection).queryByTestId('resource-card-res-clrs'),
      ).not.toBeInTheDocument()
    })
    const restoredKnowledgeCard = await within(knowledge).findByTestId('resource-card-res-clrs')
    expect(
      within(restoredKnowledgeCard).getByRole('button', { name: /archive/i }),
    ).toBeInTheDocument()
    expect(
      server.calls.some(
        (call) =>
          call.method === 'PATCH' &&
          call.url === '/api/subjects/algorithms-lab/resources/res-clrs' &&
          (call.body as { archived?: boolean }).archived === false,
      ),
    ).toBe(true)

    // Switching an edited Wisdom Resource back to Knowledge hides the
    // Wisdom-only note field and sends a null note.
    const existingWisdomCard = await screen.findByTestId('resource-card-res-wisdom')
    await user.click(within(existingWisdomCard).getByRole('button', { name: /^edit/i }))
    const wisdomEditForm = await screen.findByTestId('resource-form')
    expect(
      within(wisdomEditForm).getByLabelText(/community opt-out note/i),
    ).toBeInTheDocument()
    await user.selectOptions(within(wisdomEditForm).getByLabelText(/^kind/i), 'knowledge')
    expect(
      within(wisdomEditForm).queryByLabelText(/community opt-out note/i),
    ).not.toBeInTheDocument()
    await user.click(within(wisdomEditForm).getByRole('button', { name: /save resource/i }))
    await waitFor(() => {
      expect(
        server.calls.some(
          (call) =>
            call.method === 'PATCH' &&
            call.url === '/api/subjects/algorithms-lab/resources/res-wisdom' &&
            (call.body as { kind?: string; community_opt_out_note?: string | null }).kind ===
              'knowledge' &&
            (call.body as { community_opt_out_note?: string | null })
              .community_opt_out_note === null,
        ),
      ).toBe(true)
    })

    // Remove the wisdom resource.
    const wisdomCard = await screen.findByTestId('resource-card-res-wisdom')
    await user.click(within(wisdomCard).getByRole('button', { name: /remove/i }))
    await waitFor(() => {
      expect(screen.queryByTestId('resource-card-res-wisdom')).not.toBeInTheDocument()
    })
    expect(
      server.calls.some(
        (call) =>
          call.method === 'DELETE' &&
          call.url === '/api/subjects/algorithms-lab/resources/res-wisdom',
      ),
    ).toBe(true)

    // Create a gap.
    await user.click(screen.getByRole('button', { name: /add gap/i }))
    const gapForm = await screen.findByTestId('gap-form')
    await user.type(within(gapForm).getByLabelText(/gap title/i), 'Consistent hashing')
    await user.type(within(gapForm).getByLabelText(/description/i), 'No source covers ring math yet.')
    await user.click(within(gapForm).getByRole('button', { name: /save gap/i }))
    await waitFor(() => {
      expect(
        server.calls.some(
          (call) =>
            call.method === 'POST' &&
            call.url === '/api/subjects/algorithms-lab/resource-gaps',
        ),
      ).toBe(true)
    })
    expect(await screen.findByText('Consistent hashing')).toBeInTheDocument()

    // Edit the seeded open gap into covered.
    const seededGap = await screen.findByTestId('gap-card-gap-amortized')
    await user.click(within(seededGap).getByRole('button', { name: /^edit/i }))
    const gapEditForm = await screen.findByTestId('gap-form')
    await user.selectOptions(within(gapEditForm).getByLabelText(/status/i), 'covered')
    await user.click(within(gapEditForm).getByRole('button', { name: /save gap/i }))
    await waitFor(() => {
      expect(
        server.calls.some(
          (call) =>
            call.method === 'PATCH' &&
            call.url === '/api/subjects/algorithms-lab/resource-gaps/gap-amortized',
        ),
      ).toBe(true)
    })
    const amortizedGap = await screen.findByTestId('gap-card-gap-amortized')
    expect(amortizedGap).toHaveTextContent('covered')

    // Delete the newly created gap.
    const createdGapCard = screen
      .getAllByTestId(/^gap-card-/)
      .find((card) => card.textContent?.includes('Consistent hashing'))
    if (!createdGapCard) throw new Error('created gap card not found')
    await user.click(within(createdGapCard).getByRole('button', { name: /remove/i }))
    await waitFor(() => {
      expect(screen.queryByText('Consistent hashing')).not.toBeInTheDocument()
    })
  })

  it('reads a Resource with no verified read from the workspace and shows the verified excerpt', async () => {
    const seed = createSeedState()
    const wisdomSource = seed.sources['algorithms-lab'].find((source) => source.id === 'shared-ref')
    if (!wisdomSource) throw new Error('seed wisdom source missing')
    wisdomSource.local_path = '/docs/community-notes.md'
    const server = installMockFetch(seed)
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/resources'

    render(<App />)
    const wisdom = await screen.findByTestId('resources-wisdom')
    const wisdomCard = await within(wisdom).findByTestId('resource-card-res-wisdom')
    expect(within(wisdomCard).getByTestId('resource-read-status')).toHaveTextContent(
      /no verified read/i,
    )
    expect(within(wisdomCard).queryByText(/Verified excerpt for Shared Study Reference/)).not.toBeInTheDocument()

    await user.click(within(wisdomCard).getByRole('button', { name: /^read source$/i }))
    await waitFor(() => {
      expect(
        server.calls.some(
          (call) =>
            call.method === 'POST' &&
            call.url === '/api/subjects/algorithms-lab/resources/res-wisdom/read',
        ),
      ).toBe(true)
    })

    const updatedCard = await screen.findByTestId('resource-card-res-wisdom')
    await waitFor(() => {
      expect(within(updatedCard).getByTestId('resource-read-status')).toHaveTextContent(
        /read verified/i,
      )
    })
    expect(
      within(updatedCard).getByText(/Verified excerpt for Shared Study Reference/),
    ).toBeInTheDocument()
  })
})
