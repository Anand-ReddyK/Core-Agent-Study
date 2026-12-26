import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { AgentWorkTrace } from '../components/AgentWorkTrace'

describe('Resource Agent tool trace and stage rendering', () => {
  it('renders the neutral local lookup stage and tool activity rows in the work trace', async () => {
    const user = userEvent.setup()
    render(
      <AgentWorkTrace
        active={false}
        stages={[
          {
            stage: 'resource_lookup',
            label: 'Checking local material',
            status: 'done',
            timestamp: '2026-12-26T10:00:00Z',
            detail: 'Found 2 local match(es).',
          },
        ]}
        toolCalls={[
          {
            call_id: 'call-consult',
            name: 'consult_resource_agent',
            input: { question: 'MVCC snapshot visibility' },
            output: { match_type: 'local', changed: false },
            status: 'ok',
          },
          {
            call_id: 'call-local',
            name: 'resource_local_search',
            input: { material_types: ['claims', 'notes'] },
            output: { match_count: 2 },
            status: 'ok',
          },
        ]}
      />,
    )

    const trace = await screen.findByTestId('agent-steps-history')
    await user.click(within(trace).getByText(/Worked/i))
    expect(screen.getByText('Checking local material')).toBeInTheDocument()
    expect(screen.getByText('Found 2 local match(es).')).toBeInTheDocument()
    expect(screen.getByText('consult_resource_agent')).toBeInTheDocument()
    expect(screen.getByText('resource_local_search')).toBeInTheDocument()
  })

  it('shows the active lookup stage as the live progress headline', () => {
    render(
      <AgentWorkTrace
        active
        stages={[
          {
            stage: 'resource_lookup',
            label: 'Checking local material',
            status: 'running',
            timestamp: '2026-12-26T10:00:00Z',
          },
        ]}
        currentStage={{
          stage: 'resource_lookup',
          label: 'Checking local material',
          status: 'running',
          timestamp: '2026-12-26T10:00:00Z',
        }}
      />,
    )
    const card = screen.getByTestId('live-progress-card')
    expect(within(card).getAllByText('Checking local material')).toHaveLength(2)
  })
})
