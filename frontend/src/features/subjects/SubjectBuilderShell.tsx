import type { ReactNode } from 'react'

interface SubjectBuilderShellProps {
  compactChrome?: boolean
  editRoot?: boolean
  children: ReactNode
}

/**
 * Full-page shell shared by New Subject and Edit Subject. It owns the app-level
 * full-height builder frame so both routes expose the same header/banner/workspace
 * layout for later sidebar and debug chunks.
 */
export function SubjectBuilderShell({
  compactChrome = false,
  editRoot = false,
  children,
}: SubjectBuilderShellProps) {
  const inner = (
    <div
      data-testid={editRoot ? 'subject-edit-page' : undefined}
      className={`flex h-full min-h-0 min-w-0 flex-col overflow-hidden ${
        compactChrome ? 'gap-2' : 'gap-3'
      }`}
    >
      {children}
    </div>
  )
  return (
    <div
      data-testid="subject-builder-page"
      data-builder-shell="shared"
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden"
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
      className={`flex shrink-0 min-w-0 flex-col rounded-xl border border-line bg-surface shadow-xs ${
        compactChrome ? 'gap-2 px-3 py-2.5' : 'gap-3 px-4 py-3 sm:px-5'
      } lg:flex-row lg:items-center lg:justify-between`}
    >
      {leading}
      {actions}
    </header>
  )
}
