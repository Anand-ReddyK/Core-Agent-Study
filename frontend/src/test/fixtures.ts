import type {
  LearningRecordDetailResponse,
  LearningRecordResponse,
  LearningRecordSummary,
  VisualArtifactResponse,
} from '../api/types'

export function jsonResponse(data: unknown, status = 200): Response {
  if (status === 204) return new Response(null, { status: 204 })
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function learningRecordDetail(
  record: LearningRecordResponse,
  links: {
    supersedes?: LearningRecordResponse | null
    superseded_by?: LearningRecordResponse | null
    chain?: LearningRecordResponse[]
  } = {},
): LearningRecordDetailResponse {
  const summary = (item: LearningRecordResponse): LearningRecordSummary => ({
    id: item.id,
    record_number: item.record_number,
    display_number: item.display_number,
    display_id: item.display_id,
    slug: item.slug,
    title: item.title,
    status: item.status,
  })
  return {
    ...record,
    supersedes: links.supersedes ? summary(links.supersedes) : null,
    superseded_by: links.superseded_by ? summary(links.superseded_by) : null,
    chain: (links.chain ?? [record]).map(summary),
  }
}

export const ARTIFACT_FIXTURE: VisualArtifactResponse = {
  artifact_id: 'art-bfs',
  subject_id: 'algorithms-lab',
  subtopic_id: 'algo-bfs',
  title: 'BFS Queue State Trace',
  description: 'Step through queue and visited set states.',
  html_content:
    '<div id="stage"><button id="next">Next</button><p id="queue">Queue: A</p></div>',
  css_content: '#stage { padding: 12px; } #queue { font-weight: 700; }',
  js_content:
    "document.getElementById('next').addEventListener('click', () => { document.getElementById('queue').textContent = 'Queue: B'; });",
  shared_css_tokens_enabled: true,
  created_at: '2026-12-23T10:00:00Z',
  updated_at: '2026-12-23T10:00:00Z',
}
