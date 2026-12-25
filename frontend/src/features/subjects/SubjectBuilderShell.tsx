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
  compactChrome: _compactChrome = false,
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
