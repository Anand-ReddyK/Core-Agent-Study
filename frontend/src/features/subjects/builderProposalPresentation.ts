import type {
  BuilderDecisionRequest,
  BuilderProposalDecisionChoice,
  SubjectDraftProposal,
  SubjectDraftProposalStatus,
} from '../../api/runtimeTypes'

export type ProposalDataState = 'pending' | 'accepted' | 'declined'
export type ProposalBadgeTone = 'warning' | 'danger' | 'success' | 'neutral'

export interface ProposalStatusMeta {
  label: string
  dataState: ProposalDataState
  badgeTone: ProposalBadgeTone
  p2ResolvedState?: 'accepted' | 'declined'
  p2ResolvedLabel?: string
  footerPill?: string
  footerDetail?: string
}

export const PROPOSAL_STATUS_META: Record<SubjectDraftProposalStatus, ProposalStatusMeta> = {
  pending: {
    label: 'Pending approval',
    dataState: 'pending',
    badgeTone: 'warning',
  },
  stale: {
    label: 'Stale — needs review',
    dataState: 'pending',
    badgeTone: 'danger',
  },
  accepted: {
    label: 'Accepted',
    dataState: 'accepted',
    badgeTone: 'success',
    p2ResolvedState: 'accepted',
    p2ResolvedLabel: 'Accepted',
    footerPill: '✓ Accepted',
    footerDetail: 'Decision recorded · read-only in history',
  },
  declined: {
    label: 'Declined',
    dataState: 'declined',
    badgeTone: 'neutral',
    p2ResolvedState: 'declined',
    p2ResolvedLabel: 'Declined',
    footerPill: 'Declined',
    footerDetail: 'Decision recorded · draft unchanged',
  },
  changes_requested: {
    label: 'Changes requested',
    dataState: 'declined',
    badgeTone: 'neutral',
    p2ResolvedState: 'declined',
    p2ResolvedLabel: 'Changes requested',
    footerPill: 'Changes requested',
    footerDetail: 'Decision recorded · revision requested',
  },
  superseded: {
    label: 'Superseded',
    dataState: 'declined',
    badgeTone: 'neutral',
    p2ResolvedState: 'declined',
    p2ResolvedLabel: 'Superseded',
    footerPill: 'Superseded',
    footerDetail: 'Decision recorded · draft unchanged',
  },
}

export const PROPOSAL_BADGE_CLASS: Record<ProposalBadgeTone, string> = {
  danger: 'bg-danger-soft text-danger-text-strong ring-danger-line',
  warning: 'bg-warning-soft-hover text-warning-text-darker ring-warning-line',
  success: 'bg-success-soft text-success-text-strong ring-success-line',
  neutral: 'bg-surface-muted text-ink-muted ring-line',
}

export const PROPOSAL_DECISION_LABELS: Record<BuilderProposalDecisionChoice['decision'], string> = {
  accept: 'Accept',
  decline: 'Decline',
  request_changes: 'Request changes',
}

export function buildBuilderDecisionRequest(
  proposal: Pick<SubjectDraftProposal, 'proposal_revision'>,
  revision: number,
  choice: BuilderProposalDecisionChoice,
): BuilderDecisionRequest {
  if (proposal.proposal_revision === undefined) {
    throw new Error('Builder proposal revision is required for a revision-bound decision.')
  }
  const payload: BuilderDecisionRequest = {
    decision: choice.decision,
    revision,
    proposal_revision: proposal.proposal_revision,
    feedback: choice.feedback ?? '',
  }
  if ('value' in choice) payload.value = choice.value
  if ('source_ids' in choice) payload.source_ids = choice.source_ids
  return payload
}
