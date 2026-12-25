import {
  useEffect,
  useState,
  type ReactNode,
  type RefObject,
} from 'react'
import {
  ArrowLeft,
  Bug,
  CheckCircle2,
  FileText,
  RefreshCw,
  Settings,
  Sparkles,
  X,
} from 'lucide-react'

const PROVIDER_ERROR_CODES = new Set([
  'MODEL_NOT_SPECIFIED',
  'PROVIDER_NOT_FOUND',
  'PROVIDER_DISABLED',
  'MISSING_API_KEY',
  'INVALID_API_KEY',
])

export function isProviderErrorCode(code?: string | null): boolean {
  return Boolean(code && PROVIDER_ERROR_CODES.has(code))
}

export function useViewportHeight(): number {
  const [height, setHeight] = useState(() => {
    if (typeof window === 'undefined') return 900
    return window.innerHeight || 900
  })
  useEffect(() => {
    if (typeof window === 'undefined') return
    const onResize = () => setHeight(window.innerHeight || 900)
    onResize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  return height
}

interface SubjectBuilderShellProps {
  editRoot?: boolean
  children: ReactNode
}

/**
 * Full-page shell shared by New Subject and Edit Subject. It owns the app-level
 * full-height builder frame so both routes expose the same header/banner/workspace
 * layout for later sidebar and debug chunks.
 */
export function SubjectBuilderShell({
  editRoot = false,
  children,
}: SubjectBuilderShellProps) {
  const inner = (
    <div
      data-testid={editRoot ? 'subject-edit-page' : undefined}
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden"
    >
      {children}
    </div>
  )
  return (
    <div
      data-testid="subject-builder-page"
      data-builder-shell="shared"
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-surface"
    >
      {inner}
    </div>
  )
}

interface SubjectBuilderHeaderProps {
  testId: string
  compactChrome?: boolean
  leading: ReactNode
  actions: ReactNode
}

export function SubjectBuilderHeader({
  testId,
  compactChrome = false,
  leading,
  actions,
}: SubjectBuilderHeaderProps) {
  return (
    <header
      data-testid={testId}
      className={`flex min-h-14 shrink-0 min-w-0 flex-wrap items-center justify-between gap-x-3 gap-y-1.5 border-b border-line bg-surface ${
        compactChrome ? 'px-2 py-2' : 'px-4 py-2'
      }`}
    >
      {leading}
      {actions}
    </header>
  )
}

export function BuilderHeaderLeading({
  compactChrome = false,
  children,
}: {
  compactChrome?: boolean
  children: ReactNode
}) {
  return (
    <div
      className={`${
        compactChrome ? 'gap-1.5' : 'gap-2 sm:gap-3'
      } flex min-w-0 flex-1 items-center`}
    >
      {children}
    </div>
  )
}

export function BuilderHeaderActions({ children }: { children: ReactNode }) {
  return (
    <div className="flex shrink-0 items-center justify-end gap-1.5 sm:gap-2">
      {children}
    </div>
  )
}

export function BuilderHeaderBackButton({
  label,
  onClick,
  disabled = false,
  compactChrome = false,
}: {
  label: string
  onClick: () => void
  disabled?: boolean
  compactChrome?: boolean
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className={`${
        compactChrome ? 'h-7 w-7' : 'h-8 w-8'
      } inline-flex shrink-0 items-center justify-center rounded-lg text-ink-muted transition hover:bg-surface-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:opacity-50`}
    >
      <ArrowLeft className="h-[18px] w-[18px]" />
    </button>
  )
}

export function BuilderHeaderTitle({
  title,
  compactChrome = false,
}: {
  title: string
  compactChrome?: boolean
}) {
  return (
    <h1
      className={`inline-flex shrink-0 items-center gap-[7px] font-semibold tracking-[-0.01em] whitespace-nowrap text-ink ${
        compactChrome ? 'text-[13px]' : 'text-[15px] leading-[22px]'
      }`}
    >
      <Sparkles className="h-4 w-4 shrink-0 text-primary" />
      {title}
    </h1>
  )
}

export function BuilderHeaderDraftDetails({ children }: { children: ReactNode }) {
  return <div className="flex min-w-0 items-center gap-2">{children}</div>
}

export function BuilderHeaderSkeleton() {
  return <span className="h-4 w-28 animate-pulse rounded-full bg-surface-muted" />
}

export function BuilderHeaderStatusChip({
  testId,
  label,
  tone,
  compactChrome = false,
  showDot = false,
}: {
  testId: string
  label: string
  tone: 'success' | 'warning' | 'neutral'
  compactChrome?: boolean
  showDot?: boolean
}) {
  const toneClass =
    tone === 'success'
      ? 'border-success-line bg-success-soft text-success-text-strong'
      : tone === 'warning'
        ? 'border-warning-line-strong bg-warning-soft-hover text-warning-text-darkest'
        : 'border-line bg-surface-muted text-ink-muted'
  return (
    <span
      data-testid={testId}
      className={`${
        compactChrome ? 'hidden' : 'inline-flex'
      } shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] leading-4 font-semibold whitespace-nowrap ${toneClass}`}
    >
      {showDot && (
        <span
          aria-hidden="true"
          className="h-1.5 w-1.5 rounded-full bg-success-text-strong"
        />
      )}
      {label}
    </span>
  )
}

export function BuilderHeaderDebugButton({
  onOpen,
  compactChrome = false,
}: {
  onOpen: () => void
  compactChrome?: boolean
}) {
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label="Open builder debug inspector"
      title="Open builder debug inspector"
      className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus"
    >
      <Bug className="h-3.5 w-3.5" />
      <span className={compactChrome ? 'sr-only' : ''}>Debug</span>
    </button>
  )
}

export function BuilderHeaderDraftToggle({
  pressed,
  onToggle,
  badgeCount = 0,
  compactChrome = false,
}: {
  pressed: boolean
  onToggle: () => void
  badgeCount?: number
  compactChrome?: boolean
}) {
  return (
    <button
      type="button"
      aria-label="Draft"
      aria-pressed={pressed}
      onClick={onToggle}
      className={`${
        compactChrome ? 'min-h-7 px-2 text-[11px]' : 'min-h-8 px-2.5 text-xs'
      } inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface py-1.5 font-medium text-ink-secondary transition hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus`}
    >
      <FileText className="h-3.5 w-3.5" />
      Draft
      {badgeCount > 0 && (
        <span className="rounded-full bg-warning-soft-hover px-1.5 py-0.5 text-[10px] font-semibold text-warning-text-darkest">
          {badgeCount}
        </span>
      )}
    </button>
  )
}

export function BuilderHeaderReason({
  id,
  tone = 'warning',
  compactChrome = false,
  children,
}: {
  id: string
  tone?: 'warning' | 'neutral'
  compactChrome?: boolean
  children: ReactNode
}) {
  return (
    <p
      id={id}
      className={`${
        compactChrome ? 'hidden' : 'block'
      } text-right text-[11px] leading-4 font-medium whitespace-nowrap ${
        tone === 'neutral' ? 'text-ink-subtle' : 'text-warning-text-darkest'
      }`}
    >
      {children}
    </p>
  )
}

export function BuilderHeaderCancelButton({
  onClick,
  disabled = false,
  compactChrome = false,
  buttonRef,
}: {
  onClick: () => void
  disabled?: boolean
  compactChrome?: boolean
  buttonRef?: RefObject<HTMLButtonElement | null>
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      aria-label="Cancel"
      title="Cancel"
      onClick={onClick}
      disabled={disabled}
      className={`${
        compactChrome ? 'min-h-7 px-2 text-[11px]' : 'min-h-8 px-2.5 text-xs'
      } inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-danger-line-strong bg-surface py-1.5 font-medium text-danger-text-strong transition hover:bg-danger-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:cursor-not-allowed disabled:opacity-50`}
    >
      <X className="h-3.5 w-3.5" />
      <span className={compactChrome ? 'sr-only' : ''}>Cancel</span>
    </button>
  )
}

export function BuilderHeaderPrimaryAction({
  onClick,
  disabled = false,
  describedBy,
  title,
  compactChrome = false,
  buttonRef,
  children,
}: {
  onClick: () => void
  disabled?: boolean
  describedBy?: string
  title?: string
  compactChrome?: boolean
  buttonRef?: RefObject<HTMLButtonElement | null>
  children: ReactNode
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-describedby={describedBy}
      title={title}
      className={`${
        compactChrome ? 'min-h-7 px-2.5 text-[11px]' : 'min-h-8 px-3.5 text-xs'
      } inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-primary-solid py-1.5 font-medium whitespace-nowrap text-on-accent shadow-xs transition hover:bg-primary-solid-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:cursor-default disabled:opacity-50 sm:px-4 sm:py-2 sm:text-sm`}
    >
      <CheckCircle2 className="h-4 w-4" />
      {children}
    </button>
  )
}

export function ProviderSettingsAction({
  onOpenSettings,
  tab = 'providers',
  label = 'Open Settings',
}: {
  onOpenSettings: (tab?: 'providers' | 'search') => void
  tab?: 'providers' | 'search'
  label?: string
}) {
  return (
    <button
      type="button"
      onClick={() => onOpenSettings(tab)}
      className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
    >
      <Settings className="h-3.5 w-3.5" />
      {label}
    </button>
  )
}

export function builderSettingsAction(
  errorCode: string | null | undefined,
  onOpenSettings?: (tab?: 'providers' | 'search') => void,
): ReactNode {
  if (!onOpenSettings || !errorCode) return undefined
  if (isProviderErrorCode(errorCode)) {
    return <ProviderSettingsAction onOpenSettings={onOpenSettings} />
  }
  if (errorCode === 'GROUNDING_REQUIRED' || errorCode.startsWith('SEARCH_')) {
    return (
      <ProviderSettingsAction
        onOpenSettings={onOpenSettings}
        tab="search"
        label="Open Search Settings"
      />
    )
  }
  return undefined
}

export function BuilderLoadError({
  testId,
  title,
  description,
  backLabel,
  onRetry,
  onLeave,
}: {
  testId: string
  title: string
  description: string
  backLabel: string
  onRetry: () => void
  onLeave: () => void
}) {
  return (
    <div
      data-testid={testId}
      className="flex min-h-0 flex-1 items-center justify-center rounded-xl border border-line bg-surface p-6"
    >
      <div className="max-w-md space-y-3 text-center">
        <p className="text-sm font-medium text-ink">{title}</p>
        <p className="text-xs leading-relaxed text-ink-subtle">{description}</p>
        <div className="flex flex-wrap justify-center gap-2">
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Try again
          </button>
          <button
            type="button"
            onClick={onLeave}
            className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent transition hover:bg-primary-solid-hover"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            {backLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
