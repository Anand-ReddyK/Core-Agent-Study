import { createElement, useId, useMemo } from 'react'
import {
  Archive,
  CheckCircle2,
  ChevronRight,
  Loader2,
  Minus,
  Plus,
} from 'lucide-react'
import type {
  SubjectEditDiff as SubjectEditDiffData,
  SubjectEditDiffChange,
} from '../../api/runtimeTypes'

type UnknownRecord = Record<string, unknown>
type FieldSide = 'before' | 'after'

export type SubjectEditDiffMode = 'draft' | 'confirm' | 'applied' | 'discarded'

export interface SubjectEditDiffProps {
  diff?: SubjectEditDiffData | null
  mode?: SubjectEditDiffMode
  /** Optional Subject name used in the confirmation copy. */
  subjectTitle?: string
  onConfirmApply?: () => void
  onCancelApply?: () => void
  applying?: boolean
  headingLevel?: 2 | 3 | 4
  /** Set false when the parent already provides the panel surface. */
  framed?: boolean
  className?: string
  testId?: string
}

interface KindInfo {
  key: string
  label: string
  singular: string
  roots: string[]
}

interface ActionInfo {
  key: string
  label: string
  tone: 'added' | 'edited' | 'removed' | 'archived' | 'neutral'
}

interface EntityIdentity {
  key: string
  title: string
  id?: string
  topicId?: string | null
}

interface FieldRowDraft {
  uid: number
  path: string
  label: string
  before: unknown
  after: unknown
  hasBefore: boolean
  hasAfter: boolean
  note?: string
  monospace: boolean
  explicitDepth: number
  order: number
  sourceAction: ActionInfo
}

interface ExtractionContext {
  kindInfo: KindInfo
  entityKey: string
  ignoreKeys?: Set<string>
  explicitDepth: number
  sourceAction: ActionInfo
  rows: FieldRowDraft[]
  counter: { next: number }
}

interface ExtractedChange {
  kindInfo: KindInfo
  action: ActionInfo
  entityKey: string
  entityTitle: string
  entityId?: string
  topicId?: string | null
  archivedOnApply: boolean | null
  rows: FieldRowDraft[]
  fallbackNote: string | null
  order: number
}

interface FieldRowModel extends FieldRowDraft {
  key: string
  effectiveAction: ActionInfo
}

interface EntityModel {
  key: string
  kind: KindInfo
  action: ActionInfo
  title: string
  id?: string
  topicId?: string | null
  archivedOnApply: boolean | null
  rows: FieldRowModel[]
  fallbackNote: string | null
  order: number
}

interface ActionCount {
  action: ActionInfo
  count: number
}

interface DomainModel {
  key: string
  label: string
  count: number
  actionCounts: ActionCount[]
  subjectRows: FieldRowModel[] | null
  entities: EntityModel[]
}

interface DiffModel {
  domains: DomainModel[]
  total: number
}

const FIELD_LABELS: Record<string, string> = {
  id: 'ID',
  url: 'URL',
  uri: 'URI',
  source_id: 'Source ID',
  source_ids: 'Source IDs',
  topic_id: 'Topic ID',
  subtopic_id: 'Subtopic ID',
  order_index: 'Order index',
  target_depth: 'Target depth',
  target_date: 'Target date',
  coaching_profile: 'Coaching profile',
  days_between_nudges: 'Days between nudges',
  target_session_minutes: 'Session minutes',
  sessions_per_week: 'Sessions per week',
  preferred_days: 'Preferred days',
  default_level: 'Default level',
  tier_thresholds: 'Tier thresholds',
  subtopic_thresholds: 'Subtopic thresholds',
  authority_type: 'Authority type',
  evidence_quality: 'Evidence quality',
  local_path: 'Local path',
  accessed_at: 'Accessed at',
  reviewed_at: 'Reviewed at',
  review_by: 'Review by',
  license_name: 'License name',
  prerequisites: 'Prerequisites',
  outcomes: 'Intended Outcomes',
  intended_outcomes: 'Intended Outcomes',
  subtopic_outcomes: 'Intended Outcomes',
  implementation: 'Implementation',
  capabilities: 'Capabilities',
  legacy: 'Legacy',
  apis: 'APIs',
  topics: 'Topics',
  subtopics: 'Subtopics',
  title: 'Title',
  description: 'Description',
  label: 'Label',
  why: 'Why',
  purpose: 'Purpose',
  success_looks_like: 'Success looks like',
  constraints: 'Constraints',
  out_of_scope: 'Out of scope',
  urgency: 'Urgency',
  frequency: 'Frequency',
  tier: 'Tier',
  status: 'Status',
  kind: 'Kind',
  read: 'Read',
}

const SUBJECT_FIELD_LABELS: Record<string, string> = {
  title: 'Subject title',
  id: 'Subject ID',
  description: 'Description',
  order_index: 'Order index',
  goal: 'Subject Goal',
  cadence: 'Study Cadence',
  milestones: 'Mastery Milestones',
}

const KNOWN_KINDS: Record<string, KindInfo> = {
  subject: {
    key: 'subject',
    label: 'Subject',
    singular: 'subject',
    roots: ['subject', 'subjects'],
  },
  topic: {
    key: 'topic',
    label: 'Topics',
    singular: 'topic',
    roots: ['topic', 'topics'],
  },
  subtopic: {
    key: 'subtopic',
    label: 'Subtopics',
    singular: 'subtopic',
    roots: ['subtopic', 'subtopics'],
  },
  source: {
    key: 'source',
    label: 'Sources',
    singular: 'source',
    roots: ['source', 'sources'],
  },
}

const KIND_ALIASES: Record<string, string> = {
  subject: 'subject',
  subjects: 'subject',
  topic: 'topic',
  topics: 'topic',
  subtopic: 'subtopic',
  subtopics: 'subtopic',
  source: 'source',
  sources: 'source',
}

const KNOWN_ACTIONS: Record<string, ActionInfo> = {
  added: { key: 'added', label: 'Added', tone: 'added' },
  edited: { key: 'edited', label: 'Edited', tone: 'edited' },
  removed: { key: 'removed', label: 'Removed', tone: 'removed' },
  archived: { key: 'archived', label: 'Archived', tone: 'archived' },
}

const ACTION_ALIASES: Record<string, string> = {
  add: 'added',
  added: 'added',
  create: 'added',
  created: 'added',
  new: 'added',
  edit: 'edited',
  edited: 'edited',
  update: 'edited',
  updated: 'edited',
  change: 'edited',
  changed: 'edited',
  modify: 'edited',
  modified: 'edited',
  replace: 'edited',
  replaced: 'edited',
  remove: 'removed',
  removed: 'removed',
  delete: 'removed',
  deleted: 'removed',
  archive: 'archived',
  archived: 'archived',
}

const ACTION_RANK: Record<string, number> = {
  added: 0,
  edited: 1,
  removed: 2,
  archived: 3,
}

const ACTION_TONE_CLASSES: Record<
  ActionInfo['tone'],
  { badge: string; chip: string }
> = {
  added: {
    badge: 'border-success-line bg-success-soft text-success-text-strong',
    chip: 'bg-success-soft text-success-text-strong',
  },
  edited: {
    badge: 'border-warning-line bg-warning-soft text-warning-text-darker',
    chip: 'bg-warning-soft text-warning-text-darker',
  },
  removed: {
    badge: 'border-danger-line bg-danger-soft text-danger-text-strong',
    chip: 'bg-danger-soft text-danger-text-strong',
  },
  archived: {
    badge: 'border-line-strong bg-surface-muted text-ink-secondary',
    chip: 'bg-surface-muted text-ink-secondary',
  },
  neutral: {
    badge: 'border-line bg-surface-subtle text-ink-muted',
    chip: 'bg-surface-subtle text-ink-muted',
  },
}

const MONOSPACE_KEYS = new Set([
  'id',
  'url',
  'uri',
  'source_id',
  'source_ids',
  'topic_id',
  'subtopic_id',
  'local_path',
  'path',
  'slug',
])

function cx(...values: Array<string | false | null | undefined>): string {
  return values.filter(Boolean).join(' ')
}

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function hasOwn(record: UnknownRecord, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(record, key)
}

function scalarString(value: unknown): string {
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return ''
}

function firstString(...values: unknown[]): string {
  for (const value of values) {
    const text = scalarString(value)
    if (text) return text
  }
  return ''
}

function canonicalValue(value: unknown): string {
  if (value === undefined) return 'undefined'
  if (value === null || typeof value !== 'object') {
    if (typeof value === 'number' && !Number.isFinite(value)) return String(value)
    if (typeof value === 'string') return JSON.stringify(value)
    if (typeof value === 'boolean') return value ? 'true' : 'false'
    return String(value)
  }
  if (Array.isArray(value)) {
    return `[${value.map(canonicalValue).join(',')}]`
  }
  if (isRecord(value)) {
    const keys = Object.keys(value)
      .filter((key) => value[key] !== undefined)
      .sort()
    return `{${keys
      .map((key) => `${JSON.stringify(key)}:${canonicalValue(value[key])}`)
      .join(',')}}`
  }
  return String(value)
}

function sameValue(left: unknown, right: unknown): boolean {
  return Object.is(left, right) || canonicalValue(left) === canonicalValue(right)
}

function isMeaningfulValue(value: unknown): boolean {
  if (value === null || value === undefined) return false
  if (typeof value === 'string') return value.trim().length > 0
  if (Array.isArray(value)) return value.some((item) => isMeaningfulValue(item))
  if (isRecord(value)) return Object.values(value).some((item) => isMeaningfulValue(item))
  return true
}

function humanizeFieldKey(key: string): string {
  const trimmed = key.trim()
  if (!trimmed) return ''
  const known = FIELD_LABELS[trimmed.toLowerCase()]
  if (known) return known
  const spaced = trimmed
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  if (!spaced) return trimmed
  return spaced
    .split(' ')
    .map((word, index) => {
      const lower = word.toLowerCase()
      if (lower === 'id') return 'ID'
      if (lower === 'url') return 'URL'
      if (lower === 'uri') return 'URI'
      if (lower === 'api' || lower === 'apis') return lower.toUpperCase()
      if (index === 0) return word.charAt(0).toUpperCase() + word.slice(1)
      return word.toLowerCase()
    })
    .join(' ')
}

function pluralizeLabel(singular: string): string {
  if (!singular) return 'Items'
  if (/s$/i.test(singular)) return singular
  if (/[^aeiou]y$/i.test(singular)) return `${singular.slice(0, -1)}ies`
  return `${singular}s`
}

function normalizePathSegment(segment: string): string {
  return segment.trim().replace(/^['"]|['"]$/g, '').toLowerCase()
}

function pathSegments(path: string | undefined | null): string[] {
  if (!path) return []
  return path
    .replace(/\[([^\]]*)\]/g, '.$1.')
    .split(/[./\\]+/)
    .map((segment) => segment.trim())
    .filter(Boolean)
}

function normalizeSegmentList(segments: string[]): string[] {
  return segments.map(normalizePathSegment).filter(Boolean)
}

function entityKeyParts(entity: EntityIdentity): string[] {
  const source = entity.id || entity.key
  return normalizeSegmentList(source.split(/[.\s/_]+/))
}

function stripKindRoot(segments: string[], kindInfo: KindInfo): string[] {
  if (!segments.length) return segments
  const roots = new Set(kindInfo.roots.map(normalizePathSegment))
  if (roots.has(normalizePathSegment(segments[0]))) return segments.slice(1)
  return segments
}

function stripEntitySegments(
  segments: string[],
  parts: string[],
  kindInfo: KindInfo,
): string[] {
  if (kindInfo.key === 'subject' || !parts.length || segments.length < parts.length) {
    return segments
  }
  const matches = parts.every(
    (part, index) => normalizePathSegment(segments[index]) === part,
  )
  return matches ? segments.slice(parts.length) : segments
}

function fieldPathIdentity(
  kindInfo: KindInfo,
  entityKey: string,
  rawPath: string | undefined,
): string {
  let segments = pathSegments(rawPath)
  if (!segments.length) return ''
  segments = stripKindRoot(segments, kindInfo)
  const entityParts = normalizeSegmentList(entityKey.split(/[.\s/_]+/))
  segments = stripEntitySegments(segments, entityParts, kindInfo)
  return normalizeSegmentList(segments).join('.')
}

function labelFromPath(
  rawPath: string | undefined,
  kindInfo: KindInfo,
  entity: EntityIdentity,
): string {
  let segments = pathSegments(rawPath)
  if (!segments.length) return ''
  segments = stripKindRoot(segments, kindInfo)
  segments = stripEntitySegments(segments, entityKeyParts(entity), kindInfo)
  if (
    kindInfo.key !== 'subject' &&
    segments.length > 1 &&
    /^\d+$/.test(segments[0])
  ) {
    segments = segments.slice(1)
  }
  if (!segments.length) return ''
  if (kindInfo.key === 'subject' && segments.length === 1) {
    const known = SUBJECT_FIELD_LABELS[segments[0].toLowerCase()]
    if (known) return known
  }
  return segments.map(humanizeFieldKey).filter(Boolean).join(' · ')
}

function inferKindFromPath(path: string): KindInfo | null {
  const first = normalizePathSegment(pathSegments(path)[0] ?? '')
  if (!first) return null
  if (first === 'subject' || first === 'subjects') return KNOWN_KINDS.subject
  if (first === 'topic' || first === 'topics') return KNOWN_KINDS.topic
  if (first === 'subtopic' || first === 'subtopics') return KNOWN_KINDS.subtopic
  if (first === 'source' || first === 'sources') return KNOWN_KINDS.source
  return null
}

function inferKindFromShape(before: unknown, after: unknown): KindInfo {
  const records = [before, after].filter(isRecord)
  if (records.some((record) => 'topic_id' in record || 'outcomes' in record || 'prerequisites' in record)) {
    return KNOWN_KINDS.subtopic
  }
  if (records.some((record) => 'subtopics' in record)) return KNOWN_KINDS.topic
  if (
    records.some(
      (record) =>
        'url' in record ||
        'authority_type' in record ||
        'evidence_quality' in record ||
        'local_path' in record,
    )
  ) {
    return KNOWN_KINDS.source
  }
  return KNOWN_KINDS.subject
}

function resolveKind(
  rawKind: unknown,
  path: unknown,
  before: unknown,
  after: unknown,
): KindInfo {
  const kindText = typeof rawKind === 'string' ? rawKind.trim().toLowerCase() : ''
  if (kindText) {
    const canonical = KIND_ALIASES[kindText] ?? kindText
    const known = KNOWN_KINDS[canonical]
    if (known) return known
    const slug = kindText.replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'other'
    if (slug === 'other') {
      return { key: 'other', label: 'Other', singular: 'item', roots: ['other'] }
    }
    const singular = humanizeFieldKey(kindText) || 'Item'
    return {
      key: slug,
      label: pluralizeLabel(singular),
      singular: singular.toLowerCase(),
      roots: [kindText, slug],
    }
  }
  const pathKind = typeof path === 'string' ? inferKindFromPath(path) : null
  if (pathKind) return pathKind
  const hasBefore = before !== undefined && before !== null
  const hasAfter = after !== undefined && after !== null
  if (!hasBefore && !hasAfter) {
    return { key: 'other', label: 'Other', singular: 'item', roots: ['other'] }
  }
  return inferKindFromShape(before, after)
}

function resolveAction(
  rawAction: unknown,
  hasBefore: boolean,
  hasAfter: boolean,
  archivedOnApply: boolean | null,
): ActionInfo {
  const raw = typeof rawAction === 'string' ? rawAction.trim().toLowerCase() : ''
  let mapped = ACTION_ALIASES[raw] ?? null
  if (!mapped && !raw) {
    if (!hasBefore && hasAfter) mapped = 'added'
    else if (hasBefore && !hasAfter) mapped = archivedOnApply === true ? 'archived' : 'removed'
    else mapped = 'edited'
  }
  if (mapped === 'removed' && archivedOnApply === true) mapped = 'archived'
  if (mapped && KNOWN_ACTIONS[mapped]) return KNOWN_ACTIONS[mapped]
  const labelSource = raw || 'changed'
  return {
    key: `custom:${labelSource.replace(/[^a-z0-9]+/g, '-')}`,
    label: humanizeFieldKey(labelSource) || 'Changed',
    tone: 'neutral',
  }
}

function pathEntityHint(path: unknown, kindInfo: KindInfo): string {
  if (typeof path !== 'string' || kindInfo.key === 'subject') return ''
  const segments = stripKindRoot(pathSegments(path), kindInfo)
  if (segments.length < 2) return ''
  return segments.slice(0, -1).join('.')
}

function resolveEntity(
  change: SubjectEditDiffChange,
  kindInfo: KindInfo,
  beforeRecord: UnknownRecord | undefined,
  afterRecord: UnknownRecord | undefined,
  index: number,
): EntityIdentity {
  const explicitId = firstString(change.id, afterRecord?.id, beforeRecord?.id)
  const id = explicitId || pathEntityHint(change.path, kindInfo)
  const rawTitle = firstString(
    change.title,
    afterRecord?.title,
    beforeRecord?.title,
    kindInfo.key === 'source' ? afterRecord?.url : '',
    kindInfo.key === 'source' ? beforeRecord?.url : '',
  )
  const topicId =
    firstString(change.topic_id, afterRecord?.topic_id, beforeRecord?.topic_id) || null
  const fallbackTitle =
    kindInfo.key === 'subject'
      ? 'Subject'
      : id || humanizeFieldKey(kindInfo.singular) || 'Item'
  const title = rawTitle || fallbackTitle
  const key =
    kindInfo.key === 'subject'
      ? 'subject'
      : (
          id ||
          rawTitle ||
          firstString(change.path) ||
          `${kindInfo.key}:${index}`
        ).toLowerCase()
  return { key, title, id: id || undefined, topicId }
}

interface ActionAndKindPreparation {
  change: SubjectEditDiffChange
  index: number
  kindInfo: KindInfo
  beforeRecord?: UnknownRecord
  afterRecord?: UnknownRecord
  action: ActionInfo
  entity: EntityIdentity
  archivedOnApply: boolean | null
}

function prepareRawChanges(rawChanges: SubjectEditDiffChange[]): ActionAndKindPreparation[] {
  return rawChanges.map((change, index) => {
    const beforeRecord = isRecord(change.before) ? change.before : undefined
    const afterRecord = isRecord(change.after) ? change.after : undefined
    const kindInfo = resolveKind(change.kind, change.path, change.before, change.after)
    const hasBefore = change.before !== undefined
    const hasAfter = change.after !== undefined
    const archivedOnApply =
      typeof change.archived_on_apply === 'boolean' ? change.archived_on_apply : null
    const action = resolveAction(change.action, hasBefore, hasAfter, archivedOnApply)
    const entity = resolveEntity(change, kindInfo, beforeRecord, afterRecord, index)
    return {
      change,
      index,
      kindInfo,
      beforeRecord,
      afterRecord,
      action,
      entity,
      archivedOnApply,
    }
  })
}

function joinPath(base: string, key: string): string {
  return base ? `${base}.${key}` : key
}

function joinArrayPath(base: string, index: number): string {
  return `${base || 'items'}[${index}]`
}

function joinLabel(prefix: string, key: string): string {
  if (!prefix) return key
  if (!key) return prefix
  if (prefix.toLowerCase() === key.toLowerCase()) return key
  return `${prefix} · ${key}`
}

function inferMonospace(
  keyHint: string | undefined,
  path: string,
  label: string,
): boolean {
  if (keyHint && MONOSPACE_KEYS.has(keyHint.toLowerCase())) return true
  const lastPath = pathSegments(path).at(-1)
  if (lastPath && MONOSPACE_KEYS.has(lastPath.toLowerCase())) return true
  return /(?:^|\s)(?:ID|URL|URI)$/.test(label.trim())
}

function pushRow(
  ctx: ExtractionContext,
  data: {
    path: string
    label: string
    before?: unknown
    after?: unknown
    hasBefore: boolean
    hasAfter: boolean
    note?: string
    keyHint?: string
  },
): void {
  const uid = ctx.counter.next++
  const label = data.label || (data.keyHint ? humanizeFieldKey(data.keyHint) : 'Value')
  ctx.rows.push({
    uid,
    path: data.path,
    label,
    before: data.before,
    after: data.after,
    hasBefore: data.hasBefore,
    hasAfter: data.hasAfter,
    note: data.note,
    monospace: inferMonospace(data.keyHint, data.path, label),
    explicitDepth: ctx.explicitDepth,
    order: uid,
    sourceAction: ctx.sourceAction,
  })
}

function collectOneSided(
  ctx: ExtractionContext,
  value: unknown,
  side: FieldSide,
  path: string,
  label: string,
  keyHint: string | undefined,
  applyIgnoreKeys: boolean,
): void {
  if (isRecord(value)) {
    for (const [key, child] of Object.entries(value)) {
      if (child === undefined) continue
      if (applyIgnoreKeys && ctx.ignoreKeys?.has(key)) continue
      if (!isMeaningfulValue(child)) continue
      const childPath = joinPath(path, key)
      const childLabel = joinLabel(label, humanizeFieldKey(key))
      if (isRecord(child)) {
        collectOneSided(ctx, child, side, childPath, childLabel, key, false)
      } else {
        pushRow(ctx, {
          path: childPath,
          label: childLabel,
          before: side === 'before' ? child : undefined,
          after: side === 'after' ? child : undefined,
          hasBefore: side === 'before',
          hasAfter: side === 'after',
          keyHint: key,
        })
      }
    }
    return
  }
  if (!isMeaningfulValue(value)) return
  pushRow(ctx, {
    path,
    label,
    before: side === 'before' ? value : undefined,
    after: side === 'after' ? value : undefined,
    hasBefore: side === 'before',
    hasAfter: side === 'after',
    keyHint,
  })
}

function multisetDifference(
  before: unknown[],
  after: unknown[],
): { removed: unknown[]; added: unknown[] } {
  const beforeItems = before.filter(isMeaningfulValue)
  const afterItems = after.filter(isMeaningfulValue)
  const remainingAfter = afterItems.slice()
  const removed: unknown[] = []
  for (const item of beforeItems) {
    const match = remainingAfter.findIndex((candidate) => sameValue(candidate, item))
    if (match >= 0) remainingAfter.splice(match, 1)
    else removed.push(item)
  }
  return { removed, added: remainingAfter }
}

function itemDisplayName(
  item: unknown,
  keyField: string | null,
  fallback: string,
): string {
  if (isRecord(item)) {
    const fields = ['label', 'title', 'name', 'id']
    if (keyField && !fields.includes(keyField)) fields.push(keyField)
    for (const field of fields) {
      const value = item[field]
      if (typeof value === 'string' && value.trim()) return value.trim()
      if (typeof value === 'number' || typeof value === 'boolean') return String(value)
    }
  }
  if (typeof item === 'string' && item.trim()) return item.trim()
  return fallback
}

function stableArrayKeyField(before: unknown[], after: unknown[]): string | null {
  const all = [...before, ...after]
  if (!all.length || !all.every(isRecord)) return null
  for (const field of ['id', 'label', 'name', 'title']) {
    if (
      all.every(
        (item) =>
          isRecord(item) &&
          isMeaningfulValue(item[field]) &&
          (typeof item[field] === 'string' ||
            typeof item[field] === 'number' ||
            typeof item[field] === 'boolean'),
      )
    ) {
      return field
    }
  }
  return null
}

function diffArrays(
  ctx: ExtractionContext,
  before: unknown[],
  after: unknown[],
  path: string,
  label: string,
  keyHint: string | undefined,
  depth: number,
): void {
  if (before.every((item) => !isRecord(item) && !Array.isArray(item)) &&
      after.every((item) => !isRecord(item) && !Array.isArray(item))) {
    const { removed, added } = multisetDifference(before, after)
    if (removed.length || added.length) {
      pushRow(ctx, {
        path,
        label,
        before: removed.length ? removed : undefined,
        after: added.length ? added : undefined,
        hasBefore: removed.length > 0,
        hasAfter: added.length > 0,
        keyHint,
      })
    } else if (!sameValue(before, after)) {
      pushRow(ctx, {
        path,
        label,
        hasBefore: false,
        hasAfter: false,
        note: 'Order changed.',
        keyHint,
      })
    }
    return
  }

  const keyField = stableArrayKeyField(before, after)
  const startCount = ctx.rows.length

  if (keyField) {
    const beforeByKey = new Map<string, { item: UnknownRecord; index: number }>()
    for (let index = 0; index < before.length; index += 1) {
      const item = before[index]
      if (!isRecord(item)) continue
      const key = scalarString(item[keyField])
      if (key && !beforeByKey.has(key)) beforeByKey.set(key, { item, index })
    }
    const afterKeys = new Set<string>()
    for (let index = 0; index < after.length; index += 1) {
      const item = after[index]
      if (!isRecord(item)) continue
      const key = scalarString(item[keyField])
      if (!key) continue
      afterKeys.add(key)
      const displayName = itemDisplayName(item, keyField, key)
      const itemLabel = joinLabel(label, displayName)
      const itemPath = joinArrayPath(path, index)
      const prior = beforeByKey.get(key)
      if (!prior) {
        pushRow(ctx, {
          path: itemPath,
          label: itemLabel,
          after: item,
          hasBefore: false,
          hasAfter: true,
          keyHint: keyField,
        })
      } else if (!sameValue(prior.item, item)) {
        diffPresence(
          ctx,
          true,
          prior.item,
          true,
          item,
          itemPath,
          itemLabel,
          keyField,
          depth + 1,
        )
      }
    }
    for (let index = 0; index < before.length; index += 1) {
      const item = before[index]
      if (!isRecord(item)) continue
      const key = scalarString(item[keyField])
      if (!key || afterKeys.has(key)) continue
      const displayName = itemDisplayName(item, keyField, key)
      pushRow(ctx, {
        path: joinArrayPath(path, index),
        label: joinLabel(label, displayName),
        before: item,
        hasBefore: true,
        hasAfter: false,
        keyHint: keyField,
      })
    }
  } else {
    const maxLength = Math.max(before.length, after.length)
    for (let index = 0; index < maxLength; index += 1) {
      const hasBefore = index < before.length
      const hasAfter = index < after.length
      if (hasBefore && hasAfter && sameValue(before[index], after[index])) continue
      const beforeItem = hasBefore ? before[index] : undefined
      const afterItem = hasAfter ? after[index] : undefined
      const candidate = isRecord(afterItem)
        ? afterItem
        : isRecord(beforeItem)
          ? beforeItem
          : afterItem ?? beforeItem
      const displayName = itemDisplayName(
        candidate,
        null,
        `Item ${index + 1}`,
      )
      const itemLabel = joinLabel(label, displayName)
      const itemPath = joinArrayPath(path, index)
      if (hasBefore && hasAfter && isRecord(beforeItem) && isRecord(afterItem)) {
        diffPresence(
          ctx,
          true,
          beforeItem,
          true,
          afterItem,
          itemPath,
          itemLabel,
          undefined,
          depth + 1,
        )
      } else {
        pushRow(ctx, {
          path: itemPath,
          label: itemLabel,
          before: hasBefore ? beforeItem : undefined,
          after: hasAfter ? afterItem : undefined,
          hasBefore,
          hasAfter,
        })
      }
    }
  }

  if (ctx.rows.length === startCount && !sameValue(before, after)) {
    pushRow(ctx, {
      path,
      label,
      hasBefore: false,
      hasAfter: false,
      note: 'Order changed.',
      keyHint,
    })
  }
}

function diffPresence(
  ctx: ExtractionContext,
  hasBefore: boolean,
  before: unknown,
  hasAfter: boolean,
  after: unknown,
  path: string,
  label: string,
  keyHint: string | undefined,
  depth: number,
): void {
  if (!hasBefore && !hasAfter) return
  if (!hasBefore) {
    collectOneSided(ctx, after, 'after', path, label, keyHint, false)
    return
  }
  if (!hasAfter) {
    collectOneSided(ctx, before, 'before', path, label, keyHint, false)
    return
  }
  if (sameValue(before, after)) return

  if (isRecord(before) && isRecord(after)) {
    const keys = [
      ...Object.keys(before),
      ...Object.keys(after).filter((key) => !hasOwn(before, key)),
    ]
    for (const key of keys) {
      if (depth === 0 && ctx.ignoreKeys?.has(key)) continue
      // Mission Why mirrors legacy purpose; show one row when both stayed synced.
      if (
        key === 'purpose' &&
        hasOwn(before, 'why') &&
        hasOwn(after, 'why') &&
        sameValue(before.why, before.purpose) &&
        sameValue(after.why, after.purpose)
      ) {
        continue
      }
      const childHasBefore = hasOwn(before, key) && before[key] !== undefined
      const childHasAfter = hasOwn(after, key) && after[key] !== undefined
      if (!childHasBefore && !childHasAfter) continue
      const beforeValue = childHasBefore ? before[key] : undefined
      const afterValue = childHasAfter ? after[key] : undefined
      if (
        childHasBefore &&
        childHasAfter &&
        sameValue(beforeValue, afterValue)
      ) {
        continue
      }
      diffPresence(
        ctx,
        childHasBefore,
        beforeValue,
        childHasAfter,
        afterValue,
        joinPath(path, key),
        joinLabel(label, humanizeFieldKey(key)),
        key,
        depth + 1,
      )
    }
    return
  }

  if (Array.isArray(before) && Array.isArray(after)) {
    diffArrays(ctx, before, after, path, label, keyHint, depth)
    return
  }

  pushRow(ctx, {
    path,
    label,
    before,
    after,
    hasBefore: true,
    hasAfter: true,
    keyHint,
  })
}

function extractChange(
  prepared: ActionAndKindPreparation,
  subtopicRefs: Array<{ topicId: string; id: string }>,
  counter: { next: number },
): ExtractedChange {
  const {
    change,
    index,
    kindInfo,
    action,
    entity,
    archivedOnApply,
  } = prepared
  const hasBefore = change.before !== undefined
  const hasAfter = change.after !== undefined
  const rawPath = firstString(change.path)
  const explicitLabel = firstString(change.label)
  const explicitDepth = pathSegments(rawPath).length
  const basePath =
    rawPath ||
    (kindInfo.key === 'subject'
      ? 'subject'
      : `${kindInfo.key}.${entity.key}`)
  const derivedLabel = labelFromPath(rawPath, kindInfo, entity)
  const explicitIsEntityName =
    Boolean(explicitLabel) &&
    (explicitLabel === entity.title || explicitLabel === entity.id)
  const useExplicitLabel =
    Boolean(explicitLabel) &&
    !(
      explicitIsEntityName &&
      (action.key === 'added' || action.key === 'removed' || action.key === 'archived')
    )
  const labelBase = useExplicitLabel ? explicitLabel : derivedLabel

  const topicSubtopicIds = new Set<string>()
  if (kindInfo.key === 'topic') {
    for (const record of [prepared.beforeRecord, prepared.afterRecord]) {
      if (!record || !Array.isArray(record.subtopics)) continue
      for (const item of record.subtopics) {
        if (!isRecord(item)) continue
        const subtopicId = firstString(item.id)
        if (subtopicId) topicSubtopicIds.add(subtopicId)
      }
    }
  }
  const topicIdentity = entity.id || entity.key
  const relatedSubtopicChanges =
    kindInfo.key === 'topic' &&
    subtopicRefs.some(
      (ref) =>
        (Boolean(ref.topicId) && ref.topicId === topicIdentity) ||
        (Boolean(ref.id) &&
          Boolean(topicIdentity) &&
          ref.id.startsWith(`${topicIdentity}.`)) ||
        (Boolean(ref.id) && topicSubtopicIds.has(ref.id)),
    )

  const ctx: ExtractionContext = {
    kindInfo,
    entityKey: entity.key,
    ignoreKeys: relatedSubtopicChanges ? new Set(['subtopics']) : undefined,
    explicitDepth,
    sourceAction: action,
    rows: [],
    counter,
  }

  let fallbackNote: string | null = null
  const topKeyHint = rawPath ? pathSegments(rawPath).at(-1) : undefined

  if (action.key === 'added') {
    if (hasAfter) {
      collectOneSided(
        ctx,
        change.after,
        'after',
        basePath,
        labelBase,
        topKeyHint,
        true,
      )
    }
  } else if (action.key === 'removed' || action.key === 'archived') {
    if (hasBefore) {
      collectOneSided(
        ctx,
        change.before,
        'before',
        basePath,
        labelBase,
        topKeyHint,
        true,
      )
    }
  } else if (hasBefore && hasAfter) {
    if (!sameValue(change.before, change.after)) {
      diffPresence(
        ctx,
        true,
        change.before,
        true,
        change.after,
        basePath,
        labelBase,
        topKeyHint,
        0,
      )
    }
  } else if (hasBefore) {
    collectOneSided(
      ctx,
      change.before,
      'before',
      basePath,
      labelBase,
      topKeyHint,
      true,
    )
  } else if (hasAfter) {
    collectOneSided(
      ctx,
      change.after,
      'after',
      basePath,
      labelBase,
      topKeyHint,
      true,
    )
  } else {
    fallbackNote = 'No field-level details were provided.'
    if (kindInfo.key === 'subject') {
      pushRow(ctx, {
        path: basePath,
        label: labelBase || 'Subject',
        hasBefore: false,
        hasAfter: false,
        note: fallbackNote,
        keyHint: topKeyHint,
      })
      fallbackNote = null
    }
  }

  return {
    kindInfo,
    action,
    entityKey: entity.key,
    entityTitle: entity.title,
    entityId: entity.id,
    topicId: entity.topicId,
    archivedOnApply,
    rows: ctx.rows,
    fallbackNote,
    order: index,
  }
}

function labelKey(label: string): string {
  return label.trim().toLowerCase().replace(/\s+/g, ' ')
}

function dedupeRows(changes: ExtractedChange[]): Set<number> {
  const candidates: Array<{
    row: FieldRowDraft
    primaryKey: string
    secondaryKey: string
    explicitDepth: number
    derivedExtra: number
  }> = []

  for (const change of changes) {
    const scopeKey = `${change.kindInfo.key}|${change.entityKey}`
    for (const row of change.rows) {
      const pathKey = fieldPathIdentity(change.kindInfo, change.entityKey, row.path)
      const rowLabelKey = labelKey(row.label)
      const primaryTarget = pathKey ? `path:${pathKey}` : `label:${rowLabelKey}`
      const sideMode =
        row.hasBefore && row.hasAfter
          ? 'both'
          : row.hasBefore
            ? 'before'
            : row.hasAfter
              ? 'after'
              : 'note'
      const sideFingerprint = [
        row.hasBefore ? `B:${canonicalValue(row.before)}` : 'B:absent',
        row.hasAfter ? `A:${canonicalValue(row.after)}` : 'A:absent',
        row.note ? `N:${row.note}` : '',
      ].join('|')
      candidates.push({
        row,
        primaryKey: `${scopeKey}|${sideMode}|${primaryTarget}`,
        secondaryKey: `${scopeKey}|${rowLabelKey}|${sideFingerprint}`,
        explicitDepth: row.explicitDepth,
        derivedExtra: Math.max(
          0,
          pathSegments(row.path).length - row.explicitDepth,
        ),
      })
    }
  }

  candidates.sort(
    (left, right) =>
      right.explicitDepth - left.explicitDepth ||
      left.derivedExtra - right.derivedExtra ||
      left.row.order - right.row.order,
  )

  const kept = new Set<number>()
  const seenPrimary = new Set<string>()
  const seenSecondary = new Set<string>()
  for (const candidate of candidates) {
    if (
      seenPrimary.has(candidate.primaryKey) ||
      seenSecondary.has(candidate.secondaryKey)
    ) {
      continue
    }
    seenPrimary.add(candidate.primaryKey)
    seenSecondary.add(candidate.secondaryKey)
    kept.add(candidate.row.uid)
  }
  return kept
}

function rowEffectiveAction(row: FieldRowDraft): ActionInfo {
  if (row.hasBefore && row.hasAfter) return KNOWN_ACTIONS.edited
  if (!row.hasBefore && row.hasAfter) return KNOWN_ACTIONS.added
  if (row.hasBefore && !row.hasAfter) {
    return row.sourceAction.key === 'archived'
      ? KNOWN_ACTIONS.archived
      : KNOWN_ACTIONS.removed
  }
  if (row.sourceAction.key === 'edited' || row.sourceAction.key in KNOWN_ACTIONS) {
    return row.sourceAction
  }
  return KNOWN_ACTIONS.edited
}

function summarizeActionCounts(actions: ActionInfo[]): ActionCount[] {
  const counts = new Map<string, ActionCount>()
  for (const action of actions) {
    const current = counts.get(action.key)
    if (current) current.count += 1
    else counts.set(action.key, { action, count: 1 })
  }
  return [...counts.values()].sort((left, right) => {
    const leftRank = ACTION_RANK[left.action.key] ?? 4
    const rightRank = ACTION_RANK[right.action.key] ?? 4
    if (leftRank !== rightRank) return leftRank - rightRank
    return left.action.label.localeCompare(right.action.label)
  })
}

interface DomainAccumulator {
  kindInfo: KindInfo
  order: number
  subjectRows: FieldRowDraft[]
  entities: Map<
    string,
    {
      key: string
      action: ActionInfo
      title: string
      id?: string
      topicId?: string | null
      archivedOnApply: boolean | null
      rows: FieldRowDraft[]
      fallbackNote: string | null
      order: number
    }
  >
}

function buildModel(diff: SubjectEditDiffData | null | undefined): DiffModel {
  const rawList: unknown[] = Array.isArray(diff?.changes) ? diff.changes : []
  const rawChanges = rawList.filter(
    (entry): entry is SubjectEditDiffChange =>
      typeof entry === 'object' && entry !== null && !Array.isArray(entry),
  )
  if (!rawChanges.length) return { domains: [], total: 0 }

  const prepared = prepareRawChanges(rawChanges)
  const subtopicRefs = prepared
    .filter((item) => item.kindInfo.key === 'subtopic')
    .map((item) => ({
      topicId:
        firstString(
          item.change.topic_id,
          item.afterRecord?.topic_id,
          item.beforeRecord?.topic_id,
        ) || '',
      id:
        firstString(
          item.change.id,
          item.afterRecord?.id,
          item.beforeRecord?.id,
        ) || '',
    }))

  const counter = { next: 0 }
  const extracted = prepared.map((item) =>
    extractChange(item, subtopicRefs, counter),
  )
  const keptRowIds = dedupeRows(extracted)

  const domains = new Map<string, DomainAccumulator>()
  const getDomain = (kindInfo: KindInfo, order: number): DomainAccumulator => {
    const existing = domains.get(kindInfo.key)
    if (existing) return existing
    const created: DomainAccumulator = {
      kindInfo,
      order,
      subjectRows: [],
      entities: new Map(),
    }
    domains.set(kindInfo.key, created)
    return created
  }

  for (const change of extracted) {
    change.rows = change.rows.filter((row) => keptRowIds.has(row.uid))
    const domain = getDomain(change.kindInfo, change.order)

    if (change.kindInfo.key === 'subject') {
      domain.subjectRows.push(...change.rows)
      continue
    }

    if (
      change.action.key === 'edited' &&
      change.rows.length === 0 &&
      !change.fallbackNote
    ) {
      continue
    }

    const entityKey = `${change.action.key}|${change.entityKey}`
    const existing = domain.entities.get(entityKey)
    if (existing) {
      existing.rows.push(...change.rows)
      if (change.fallbackNote) {
        existing.fallbackNote = existing.fallbackNote
          ? `${existing.fallbackNote} ${change.fallbackNote}`
          : change.fallbackNote
      }
      if (change.archivedOnApply === true) existing.archivedOnApply = true
      else if (existing.archivedOnApply === null) {
        existing.archivedOnApply = change.archivedOnApply
      }
      if (!existing.id && change.entityId) existing.id = change.entityId
      if (!existing.topicId && change.topicId) existing.topicId = change.topicId
      if (change.entityTitle && existing.title !== change.entityTitle) {
        existing.title = change.entityTitle
      }
      existing.order = Math.min(existing.order, change.order)
    } else {
      domain.entities.set(entityKey, {
        key: entityKey,
        action: change.action,
        title: change.entityTitle,
        id: change.entityId,
        topicId: change.topicId,
        archivedOnApply: change.archivedOnApply,
        rows: [...change.rows],
        fallbackNote: change.fallbackNote,
        order: change.order,
      })
    }
  }

  const domainModels: DomainModel[] = []
  for (const accumulator of domains.values()) {
    const hasSubject =
      accumulator.kindInfo.key === 'subject' && accumulator.subjectRows.length > 0
    const entities = [...accumulator.entities.values()]
      .map((entity) => {
        const rows: FieldRowModel[] = [...entity.rows]
          .sort((left, right) => left.order - right.order)
          .map((row) => ({
            ...row,
            key: `row-${row.uid}`,
            effectiveAction: rowEffectiveAction(row),
          }))
        return {
          key: entity.key,
          kind: accumulator.kindInfo,
          action: entity.action,
          title: entity.title,
          id: entity.id,
          topicId: entity.topicId,
          archivedOnApply: entity.archivedOnApply,
          rows,
          fallbackNote: entity.fallbackNote,
          order: entity.order,
        }
      })
      .sort((left, right) => {
        const leftRank = ACTION_RANK[left.action.key] ?? 4
        const rightRank = ACTION_RANK[right.action.key] ?? 4
        if (leftRank !== rightRank) return leftRank - rightRank
        return left.order - right.order
      })

    if (hasSubject) {
      const rows: FieldRowModel[] = [...accumulator.subjectRows]
        .sort((left, right) => left.order - right.order)
        .map((row) => ({
          ...row,
          key: `row-${row.uid}`,
          effectiveAction: rowEffectiveAction(row),
        }))
      const actionCounts = summarizeActionCounts(
        rows.map((row) => row.effectiveAction),
      )
      domainModels.push({
        key: accumulator.kindInfo.key,
        label: accumulator.kindInfo.label,
        count: rows.length,
        actionCounts,
        subjectRows: rows,
        entities: [],
      })
      continue
    }

    if (!entities.length) continue
    domainModels.push({
      key: accumulator.kindInfo.key,
      label: accumulator.kindInfo.label,
      count: entities.length,
      actionCounts: summarizeActionCounts(entities.map((entity) => entity.action)),
      subjectRows: null,
      entities,
    })
  }

  const knownDomainRank: Record<string, number> = {
    subject: 0,
    topic: 1,
    subtopic: 2,
    source: 3,
  }
  domainModels.sort(
    (left, right) =>
      (knownDomainRank[left.key] ?? 4) - (knownDomainRank[right.key] ?? 4) ||
      left.label.localeCompare(right.label),
  )
  return {
    domains: domainModels,
    total: domainModels.reduce((sum, domain) => sum + domain.count, 0),
  }
}

function formatPrimitive(value: unknown): string {
  if (value === null || value === undefined) return 'Empty'
  if (typeof value === 'string') return value.length === 0 ? 'Empty' : value
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'number') {
    return Number.isFinite(value) ? String(value) : String(value)
  }
  if (typeof value === 'bigint') return value.toString()
  return String(value)
}

function meaningfulEntries(record: UnknownRecord): Array<[string, unknown]> {
  return Object.entries(record).filter(
    ([, value]) => value !== undefined && isMeaningfulValue(value),
  )
}

function formatObjectInline(record: UnknownRecord): string {
  const entries = meaningfulEntries(record)
  if (!entries.length) return 'Empty'
  return entries
    .map(([key, value]) => `${humanizeFieldKey(key)}: ${formatInlineValue(value)}`)
    .join(' · ')
}

function formatInlineValue(value: unknown): string {
  if (isRecord(value)) return formatObjectInline(value)
  if (Array.isArray(value)) return formatArrayValue(value, true)
  return formatPrimitive(value)
}

function formatArrayValue(values: unknown[], inline: boolean): string {
  if (!values.length) return 'Empty'
  if (values.every((item) => !isRecord(item) && !Array.isArray(item))) {
    return values.map(formatPrimitive).join(', ')
  }
  return values
    .map((item) => {
      if (isRecord(item)) return formatObjectInline(item)
      if (Array.isArray(item)) return formatArrayValue(item, true)
      return formatPrimitive(item)
    })
    .join(inline ? ' · ' : '\n')
}

function formatDisplayValue(value: unknown): string {
  if (value === null || value === undefined) return 'Empty'
  if (typeof value === 'string') return value.length === 0 ? 'Empty' : value
  if (typeof value === 'number' || typeof value === 'boolean' || typeof value === 'bigint') {
    return formatPrimitive(value)
  }
  if (Array.isArray(value)) return formatArrayValue(value, false)
  if (isRecord(value)) {
    if (!meaningfulEntries(value).length) return 'Empty'
    const lines: string[] = []
    const walk = (record: UnknownRecord, prefix: string): void => {
      for (const [key, child] of meaningfulEntries(record)) {
        const keyLabel = prefix
          ? `${prefix} · ${humanizeFieldKey(key)}`
          : humanizeFieldKey(key)
        if (isRecord(child) && meaningfulEntries(child).length > 0) {
          walk(child, keyLabel)
        } else if (Array.isArray(child)) {
          lines.push(`${keyLabel}: ${formatArrayValue(child, false)}`)
        } else {
          lines.push(`${keyLabel}: ${formatPrimitive(child)}`)
        }
      }
    }
    walk(value, '')
    return lines.join('\n')
  }
  return String(value)
}

function archiveNoticeFor(
  entity: EntityModel,
  mode: SubjectEditDiffMode,
): string | null {
  if (
    entity.kind.key === 'subtopic' &&
    (entity.action.key === 'archived' || entity.action.key === 'removed')
  ) {
    const archived =
      entity.action.key === 'archived' || entity.archivedOnApply === true
    if (archived) {
      return mode === 'applied'
        ? 'Archived — learning history, notes, evidence, packs, and sources are preserved.'
        : 'Archived on apply — learning history, notes, evidence, packs, and sources are preserved.'
    }
    return mode === 'applied'
      ? 'Removed — this subtopic had no study history to archive.'
      : 'Removed on apply — this subtopic had no study history to archive.'
  }
  if (entity.action.key === 'archived') {
    return mode === 'applied'
      ? 'Archived — existing learning history is preserved.'
      : 'Archived on apply — existing learning history is preserved.'
  }
  return null
}

function FieldValue({
  side,
  label,
  value,
  monospace,
}: {
  side: FieldSide
  label: string
  value: unknown
  monospace: boolean
}) {
  const isBefore = side === 'before'
  const text = formatDisplayValue(value)
  return (
    <div
      data-diff-side={side}
      className={cx(
        'flex min-w-0 items-start gap-1.5 rounded-md border px-2 py-1.5 text-xs leading-relaxed',
        isBefore
          ? 'border-danger-line bg-danger-soft/70 text-danger-text-deep'
          : 'border-success-line bg-success-soft/70 text-success-text-deep',
      )}
    >
      {isBefore ? (
        <Minus className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
      ) : (
        <Plus className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
      )}
      <div className="min-w-0 flex-1">
        <span
          className={cx(
            'block text-[10px] font-semibold uppercase leading-none tracking-wide',
            isBefore ? 'text-danger-text-strong' : 'text-success-text-strong',
          )}
        >
          {label}
        </span>
        <span className="mt-1 block whitespace-pre-wrap [overflow-wrap:anywhere]">
          {text === 'Empty' ? (
            <span className="italic">Empty</span>
          ) : (
            <span className={monospace ? 'font-mono text-[11px]' : undefined}>
              {text}
            </span>
          )}
        </span>
      </div>
    </div>
  )
}

function FieldRowView({ row }: { row: FieldRowModel }) {
  const bothSides = row.hasBefore && row.hasAfter
  const hasValues = row.hasBefore || row.hasAfter
  return (
    <div data-diff-field={row.label} className="space-y-1">
      <dt className="break-words text-[11px] font-semibold leading-snug text-ink-secondary [overflow-wrap:anywhere]">
        {row.label}
      </dt>
      <dd className="m-0 min-w-0">
        {hasValues ? (
          <div className={cx('grid gap-1', bothSides ? '@md:grid-cols-2' : '')}>
            {row.hasBefore && (
              <FieldValue
                side="before"
                label={row.hasAfter ? 'Before' : 'Removed'}
                value={row.before}
                monospace={row.monospace}
              />
            )}
            {row.hasAfter && (
              <FieldValue
                side="after"
                label={row.hasBefore ? 'After' : 'New'}
                value={row.after}
                monospace={row.monospace}
              />
            )}
          </div>
        ) : row.note ? (
          <p className="rounded-md border border-line bg-surface-subtle px-2 py-1.5 text-[11px] text-ink-muted">
            {row.note}
          </p>
        ) : null}
        {row.note && hasValues && (
          <p className="mt-1 text-[11px] text-ink-muted">{row.note}</p>
        )}
      </dd>
    </div>
  )
}

function FieldList({ rows }: { rows: FieldRowModel[] }) {
  return (
    <dl className="space-y-2.5">
      {rows.map((row) => (
        <FieldRowView key={row.key} row={row} />
      ))}
    </dl>
  )
}

function ArchiveNote({ text }: { text: string }) {
  return (
    <p className="flex items-start gap-1.5 rounded-md border border-warning-line bg-warning-soft px-2 py-1.5 text-[11px] font-medium leading-relaxed text-warning-text-darkest">
      <Archive className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
      <span className="min-w-0 break-words">{text}</span>
    </p>
  )
}

function EntityCard({
  entity,
  mode,
}: {
  entity: EntityModel
  mode: SubjectEditDiffMode
}) {
  const archiveNotice = archiveNoticeFor(entity, mode)
  const showId = Boolean(entity.id && entity.id !== entity.title)
  return (
    <li
      data-diff-kind={entity.kind.key}
      data-diff-action={entity.action.key}
      className="min-w-0 rounded-lg border border-line bg-surface"
    >
      <div className="flex flex-wrap items-start justify-between gap-1.5 border-b border-line px-2.5 py-2 @sm:px-3">
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            <span
              className={cx(
                'shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide',
                ACTION_TONE_CLASSES[entity.action.tone].badge,
              )}
            >
              {entity.action.label}
            </span>
            <span className="min-w-0 break-words text-xs font-semibold text-ink [overflow-wrap:anywhere]">
              {entity.title}
            </span>
          </div>
          {showId && (
            <p className="mt-0.5 break-all font-mono text-[10px] text-ink-subtle">
              {entity.id}
            </p>
          )}
        </div>
      </div>
      <div className="space-y-2 px-2.5 py-2.5 @sm:px-3">
        {archiveNotice && <ArchiveNote text={archiveNotice} />}
        {entity.rows.length > 0 && <FieldList rows={entity.rows} />}
        {entity.rows.length > 0 && entity.fallbackNote && (
          <p className="text-[11px] text-ink-muted">{entity.fallbackNote}</p>
        )}
        {entity.rows.length === 0 && !archiveNotice && (
          <p className="rounded-md border border-line bg-surface-subtle px-2 py-1.5 text-[11px] text-ink-muted">
            {entity.fallbackNote ?? 'No field-level details were provided.'}
          </p>
        )}
      </div>
    </li>
  )
}

function DomainSection({
  domain,
  mode,
}: {
  domain: DomainModel
  mode: SubjectEditDiffMode
}) {
  return (
    <details
      open
      data-diff-domain={domain.key}
      data-diff-kind={domain.key}
      data-diff-count={domain.count}
      className="group border-t border-line first:border-t-0"
    >
      <summary className="flex cursor-pointer list-none items-start gap-2 bg-surface-subtle/50 px-3 py-2.5 hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-focus @sm:px-4 [&::-webkit-details-marker]:hidden">
        <ChevronRight
          className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle transition-transform group-open:rotate-90"
          aria-hidden="true"
        />
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="text-xs font-semibold text-ink">
              {domain.label}
            </span>
            <span className="text-[11px] text-ink-subtle">
              {domain.count} {domain.count === 1 ? 'change' : 'changes'}
            </span>
            <span className="flex flex-wrap items-center gap-1">
              {domain.actionCounts.map(({ action, count }) => (
                <span
                  key={action.key}
                  className={cx(
                    'rounded px-1.5 py-0.5 text-[10px] font-semibold',
                    ACTION_TONE_CLASSES[action.tone].chip,
                  )}
                >
                  {count} {action.label.toLowerCase()}
                </span>
              ))}
            </span>
          </span>
        </span>
      </summary>
      <div className="space-y-2.5 px-3 py-3 @sm:px-4">
        {domain.subjectRows ? (
          <FieldList rows={domain.subjectRows} />
        ) : (
          <ul className="space-y-2.5">
            {domain.entities.map((entity) => (
              <EntityCard
                key={`${entity.action.key}-${entity.key}`}
                entity={entity}
                mode={mode}
              />
            ))}
          </ul>
        )}
      </div>
    </details>
  )
}

export function SubjectEditDiff({
  diff,
  mode = 'draft',
  subjectTitle,
  onConfirmApply,
  onCancelApply,
  applying = false,
  headingLevel = 3,
  framed = true,
  className,
  testId = 'subject-edit-diff',
}: SubjectEditDiffProps) {
  const reactId = useId()
  const headingId = `${reactId}-heading`
  const descriptionId = `${reactId}-description`
  const model = useMemo(() => buildModel(diff), [diff])
  const headingTag = `h${headingLevel}`
  const isDraft = mode === 'draft'
  const isConfirm = mode === 'confirm'
  const isApplied = mode === 'applied'

  const title = isDraft
    ? 'Staged changes'
    : isConfirm
      ? 'Confirm apply'
      : isApplied
        ? 'Applied changes'
        : 'Discarded changes'

  const description = isDraft
    ? 'Nothing changes in the Subject until you apply these changes.'
    : isConfirm
      ? subjectTitle
        ? `Review these changes before applying them to ${subjectTitle}.`
        : 'Review these changes before applying them to the Subject.'
      : isApplied
        ? 'Read-only record of the changes applied to the Subject.'
        : 'Read-only record of staged changes that were never applied to the Subject.'

  const headerBadge = isDraft
    ? model.total > 0
      ? `${model.total} staged`
      : 'No changes'
    : isConfirm
      ? model.total > 0
        ? `${model.total} ${model.total === 1 ? 'change' : 'changes'}`
        : 'Nothing to apply'
      : isApplied
        ? 'Read-only'
        : 'Never applied'

  const headerBadgeClasses = isDraft
    ? model.total > 0
      ? 'border-warning-line bg-warning-soft-hover text-warning-text-darker'
      : 'border-line bg-surface-muted text-ink-muted'
    : isConfirm
      ? model.total > 0
        ? 'border-primary-line bg-primary-soft text-primary-strong'
        : 'border-line bg-surface-muted text-ink-muted'
      : 'border-line-strong bg-surface-muted text-ink-secondary'

  const emptyCopy = isDraft
    ? 'No changes staged yet. Ask the Builder to propose a change, then accept it to stage it for review.'
    : isConfirm
      ? 'No changes to apply.'
      : isApplied
        ? 'No changes were applied.'
        : 'No changes were staged before this edit was discarded.'

  return (
    <section
      aria-labelledby={headingId}
      aria-describedby={descriptionId}
      aria-busy={isConfirm && applying ? true : undefined}
      data-testid={testId}
      data-diff-mode={mode}
      data-change-count={model.total}
      className={cx(
        '@container min-w-0 text-ink',
        isConfirm ? 'flex min-h-0 flex-1 flex-col overflow-hidden' : '',
        framed ? 'overflow-hidden rounded-xl border border-line bg-surface' : '',
        className,
      )}
    >
      <div className="flex shrink-0 flex-wrap items-start justify-between gap-2 border-b border-line p-3 @sm:p-4">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            {isApplied && (
              <CheckCircle2
                className="h-4 w-4 shrink-0 text-success-text-strong"
                aria-hidden="true"
              />
            )}
            {createElement(
              headingTag,
              { id: headingId, className: 'text-sm font-semibold text-ink' },
              title,
            )}
          </div>
          <p id={descriptionId} className="mt-0.5 text-xs text-ink-subtle">
            {description}
          </p>
        </div>
        <span
          className={cx(
            'shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-semibold',
            headerBadgeClasses,
          )}
        >
          {headerBadge}
        </span>
      </div>

      <div
        data-testid={isConfirm ? 'subject-edit-confirm-diff-scroll' : undefined}
        className={cx(
          'min-w-0',
          isConfirm ? 'min-h-0 flex-1 overflow-y-auto' : '',
        )}
      >
        {isConfirm && (
          <div
            data-testid="subject-edit-confirm-impact"
            className="flex items-start gap-2.5 border-b border-line bg-surface-subtle px-3 py-2 text-xs leading-relaxed text-ink-secondary @sm:px-4 @sm:py-2.5"
          >
            <Archive className="mt-0.5 h-4 w-4 shrink-0 text-ink-subtle" aria-hidden="true" />
            <div className="min-w-0 space-y-0.5">
              <p className="font-semibold text-ink">
                The live Subject updates immediately when you confirm.
              </p>
              <p>
                Studied Subtopics are archived rather than deleted, with their learning history
                preserved, and this edit session becomes read-only.
              </p>
            </div>
          </div>
        )}
        {model.domains.length === 0 ? (
          <div className="p-3 @sm:p-4">
            <p className="rounded-lg border border-dashed border-line-strong bg-surface-subtle/50 px-3 py-4 text-xs leading-relaxed text-ink-subtle">
              {emptyCopy}
            </p>
          </div>
        ) : (
          <div>
            {model.domains.map((domain) => (
              <DomainSection key={domain.key} domain={domain} mode={mode} />
            ))}
          </div>
        )}
      </div>

      {isConfirm && (
        <div
          data-testid="subject-edit-confirm-footer"
          className="flex shrink-0 flex-col gap-1.5 border-t border-line bg-surface px-3 py-2 @sm:flex-row @sm:items-center @sm:justify-between @sm:gap-2 @sm:px-4 @sm:py-3"
        >
          <p className="text-[10px] leading-snug text-ink-subtle @sm:hidden">
            Applying uses the exact reviewed revision only.
          </p>
          <p className="hidden text-[11px] leading-relaxed text-ink-subtle @sm:block">
            Applying uses the exact revision you reviewed and cannot be undone from here.
          </p>
          <div className="flex min-w-0 shrink-0 flex-row items-center justify-end gap-2">
            {onCancelApply && (
              <button
                type="button"
                onClick={onCancelApply}
                disabled={applying}
                className="inline-flex min-h-9 items-center justify-center rounded-lg border border-line-strong bg-surface px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:opacity-50"
              >
                Cancel
              </button>
            )}
            <button
              type="button"
              onClick={onConfirmApply}
              disabled={applying || model.total === 0 || !onConfirmApply}
              aria-busy={applying || undefined}
              className="inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg bg-primary-solid px-4 py-2 text-xs font-medium text-on-accent shadow-xs hover:bg-primary-solid-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:opacity-50"
            >
              {applying ? (
                <Loader2
                  className="h-3.5 w-3.5 animate-spin"
                  aria-hidden="true"
                />
              ) : (
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {applying ? 'Applying changes…' : 'Apply changes'}
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
