import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { getErrorMessage } from '../../api/client'

/**
 * Workspace-wide single active in-place editor.
 *
 * Proposal receipt containers (#64) and D1 draft cards (#65) share this seam so
 * only one Topic/Subtopic/card can be edited at a time across the whole builder.
 * Opening another target replaces the active one without saving; only Save commits.
 */
export interface InPlaceEditTarget {
  /** Unique workspace key for the editable container. */
  key: string
  /** Which surface owns the container. */
  kind: 'proposal' | 'draft'
  proposalId?: string
  container?: 'topic' | 'subtopic' | string
  subtopicId?: string
  /** Draft card identifier used by the D1 sidebar. */
  card?: string
  [key: string]: unknown
}

export interface ActiveInPlaceEdit {
  target: InPlaceEditTarget
  snapshot: unknown
}

export interface InPlaceEditContextValue {
  activeEdit: ActiveInPlaceEdit | null
  editingKey: string | null
  editError: string | null
  saving: boolean
  openEdit: (target: InPlaceEditTarget, snapshot: unknown) => void
  cancelEdit: (key?: string) => void
  clearError: () => void
  saveEdit: (key: string, commit: () => Promise<void>) => Promise<boolean>
}

const InPlaceEditContext = createContext<InPlaceEditContextValue | null>(null)

export function InPlaceEditProvider({ children }: { children: ReactNode }) {
  const [activeEdit, setActiveEdit] = useState<ActiveInPlaceEdit | null>(null)
  const [editError, setEditError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const openEdit = useCallback(
    (target: InPlaceEditTarget, snapshot: unknown) => {
      if (saving) return
      setEditError(null)
      setActiveEdit({ target, snapshot })
    },
    [saving],
  )

  const cancelEdit = useCallback(
    (key?: string) => {
      if (saving) return
      setEditError(null)
      setActiveEdit((current) => {
        if (!current) return null
        if (key && current.target.key !== key) return current
        return null
      })
    },
    [saving],
  )

  const clearError = useCallback(() => setEditError(null), [])

  const saveEdit = useCallback(
    async (key: string, commit: () => Promise<void>): Promise<boolean> => {
      if (saving) return false
      const current = activeEdit
      if (!current || current.target.key !== key) return false
      setSaving(true)
      setEditError(null)
      try {
        await commit()
        setActiveEdit((latest) =>
          latest && latest.target.key === key ? null : latest,
        )
        return true
      } catch (err) {
        setEditError(getErrorMessage(err))
        return false
      } finally {
        setSaving(false)
      }
    },
    [activeEdit, saving],
  )

  const value = useMemo<InPlaceEditContextValue>(
    () => ({
      activeEdit,
      editingKey: activeEdit?.target.key ?? null,
      editError,
      saving,
      openEdit,
      cancelEdit,
      clearError,
      saveEdit,
    }),
    [activeEdit, cancelEdit, clearError, editError, openEdit, saveEdit, saving],
  )

  return (
    <InPlaceEditContext.Provider value={value}>{children}</InPlaceEditContext.Provider>
  )
}

export function useOptionalInPlaceEdit(): InPlaceEditContextValue | null {
  return useContext(InPlaceEditContext)
}

export function useInPlaceEdit(): InPlaceEditContextValue {
  const context = useContext(InPlaceEditContext)
  if (!context) {
    throw new Error('useInPlaceEdit must be used inside an InPlaceEditProvider.')
  }
  return context
}
