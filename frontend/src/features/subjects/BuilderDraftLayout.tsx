import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react'
import { RefreshCw, X } from 'lucide-react'

export const DEFAULT_DRAFT_WIDTH = 520
export const MIN_DRAFT_WIDTH = 380
export const MAX_DRAFT_WIDTH = 820
const RESIZER_KEYS_STEP = 24

export const DRAFT_RESIZER_ARIA_LABEL =
  'Resize Subject Draft panel — drag, or use left and right arrow keys; double-click resets'

export function draftWidthMax(viewportWidth: number): number {
  return Math.max(MIN_DRAFT_WIDTH, Math.min(MAX_DRAFT_WIDTH, viewportWidth - 340))
}

export function clampDraftWidth(width: number, viewportWidth: number): number {
  const max = draftWidthMax(viewportWidth)
  const numeric = Number.isFinite(width) ? width : DEFAULT_DRAFT_WIDTH
  return Math.min(Math.max(numeric, MIN_DRAFT_WIDTH), max)
}

function readViewportWidth(): number {
  if (typeof window === 'undefined') return 1280
  return window.innerWidth || 1280
}

/**
 * Shared desktop/narrow breakpoint for the builder workspace. At ≤1024px the
 * draft pane becomes a full overlay and the drag handle is hidden.
 */
export function useBuilderWideViewport(): boolean {
  const [isWide, setIsWide] = useState(() => {
    if (typeof window === 'undefined') return true
    if (typeof window.matchMedia !== 'function') return true
    return window.matchMedia('(min-width: 1025px)').matches
  })
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia('(min-width: 1025px)')
    const onChange = () => setIsWide(query.matches)
    onChange()
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', onChange)
      return () => query.removeEventListener('change', onChange)
    }
    query.addListener?.(onChange)
    return () => query.removeListener?.(onChange)
  }, [])
  return isWide
}

interface DragState {
  pointerId: number | undefined
  startX: number
  startWidth: number
}

function useDraftWidth() {
  const [viewportWidth, setViewportWidth] = useState(readViewportWidth)
  const [requestedWidth, setRequestedWidth] = useState(DEFAULT_DRAFT_WIDTH)
  const [dragging, setDragging] = useState(false)
  const dragRef = useRef<DragState | null>(null)

  useEffect(() => {
    const onResize = () => setViewportWidth(readViewportWidth())
    onResize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  useEffect(
    () => () => {
      if (typeof document !== 'undefined') {
        document.body.classList.remove('resizing-draft')
      }
    },
    [],
  )

  const effectiveWidth = clampDraftWidth(requestedWidth, viewportWidth)
  const maxWidth = draftWidthMax(viewportWidth)

  const setWidth = useCallback(
    (next: number) => {
      setRequestedWidth(clampDraftWidth(next, readViewportWidth()))
    },
    [],
  )

  const resetWidth = useCallback(() => {
    setRequestedWidth(DEFAULT_DRAFT_WIDTH)
  }, [])

  const updateDrag = useCallback((clientX: number) => {
    const drag = dragRef.current
    if (!drag) return
    setRequestedWidth(
      clampDraftWidth(drag.startWidth + (drag.startX - clientX), readViewportWidth()),
    )
  }, [])

  const endDrag = useCallback(() => {
    dragRef.current = null
    setDragging(false)
    if (typeof document !== 'undefined') {
      document.body.classList.remove('resizing-draft')
    }
  }, [])

  useEffect(() => {
    if (!dragging) return
    const onMove = (event: PointerEvent) => {
      const drag = dragRef.current
      if (!drag) return
      if (
        drag.pointerId !== undefined &&
        event.pointerId !== undefined &&
        event.pointerId !== drag.pointerId
      ) {
        return
      }
      updateDrag(event.clientX)
    }
    const onEnd = (event: PointerEvent) => {
      const drag = dragRef.current
      if (!drag) return
      if (
        drag.pointerId !== undefined &&
        event.pointerId !== undefined &&
        event.pointerId !== drag.pointerId
      ) {
        return
      }
      endDrag()
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onEnd)
    window.addEventListener('pointercancel', onEnd)
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onEnd)
      window.removeEventListener('pointercancel', onEnd)
    }
  }, [dragging, endDrag, updateDrag])

  const beginDrag = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (typeof window !== 'undefined' && window.innerWidth <= 1024) return
      event.preventDefault()
      const startWidth = effectiveWidth
      dragRef.current = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startWidth,
      }
      try {
        event.currentTarget.setPointerCapture?.(event.pointerId)
      } catch {
        // Pointer capture can be unavailable in tests or older browsers.
      }
      if (typeof document !== 'undefined') {
        document.body.classList.add('resizing-draft')
      }
      setDragging(true)
    },
    [effectiveWidth],
  )

  const handlePointerMove = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current
      if (!drag) return
      if (
        drag.pointerId !== undefined &&
        event.pointerId !== undefined &&
        event.pointerId !== drag.pointerId
      ) {
        return
      }
      updateDrag(event.clientX)
    },
    [updateDrag],
  )

  const handlePointerEnd = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current
      if (!drag) return
      if (
        drag.pointerId !== undefined &&
        event.pointerId !== undefined &&
        event.pointerId !== drag.pointerId
      ) {
        return
      }
      endDrag()
    },
    [endDrag],
  )

  return {
    width: effectiveWidth,
    maxWidth,
    dragging,
    setWidth,
    resetWidth,
    beginDrag,
    handlePointerMove,
    handlePointerEnd,
  }
}

interface BuilderDraftSplitProps {
  open: boolean
  isWide: boolean
  chat: ReactNode
  draft: ReactNode
  testId?: string
  draftPaneTestId?: string
  draftAriaLabel?: string
  draftMode?: 'view' | 'edit'
  className?: string
}

/**
 * Shared resizable right-hand Subject Draft pane used by both New Subject and
 * Edit Subject. Width is in-memory for this builder session and clamps against
 * the viewport; ≤1024px renders the pane as an overlay with the resizer hidden.
 */
export function BuilderDraftSplit({
  open,
  isWide,
  chat,
  draft,
  testId,
  draftPaneTestId,
  draftAriaLabel = 'Subject Draft',
  draftMode = 'view',
  className = '',
}: BuilderDraftSplitProps) {
  const { width, maxWidth, setWidth, resetWidth, beginDrag, handlePointerMove, handlePointerEnd } =
    useDraftWidth()

  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Home') {
      event.preventDefault()
      resetWidth()
      return
    }
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault()
      const delta = event.key === 'ArrowLeft' ? RESIZER_KEYS_STEP : -RESIZER_KEYS_STEP
      setWidth(width + delta)
    }
  }

  return (
    <div
      data-testid={testId}
      className={`creator-body builder-draft-split${open ? ' draft-open' : ''}${
        className ? ` ${className}` : ''
      }`}
      style={{ '--draft-width': `${width}px` } as CSSProperties}
    >
      {chat}
      <aside
        className="draft-pane"
        aria-label={draftAriaLabel}
        data-testid={draftPaneTestId}
        data-mode={draftMode}
        hidden={!open}
      >
        {isWide && open && (
          <div
            className="draft-resizer"
            data-draft-resizer
            role="separator"
            aria-orientation="vertical"
            aria-label={DRAFT_RESIZER_ARIA_LABEL}
            aria-valuemin={MIN_DRAFT_WIDTH}
            aria-valuemax={Math.round(maxWidth)}
            aria-valuenow={Math.round(width)}
            tabIndex={0}
            onPointerDown={beginDrag}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerEnd}
            onPointerCancel={handlePointerEnd}
            onDoubleClick={(event) => {
              event.preventDefault()
              resetWidth()
            }}
            onKeyDown={onKeyDown}
          />
        )}
        {draft}
      </aside>
    </div>
  )
}

interface DraftPaneHeaderProps {
  draftId: string
  revision: number
  statusLabel: string
  statusTone?: 'success' | 'warning' | 'neutral'
  onClose?: () => void
  tabs?: ReactNode
  testId?: string
}

export function DraftPaneHeader({
  draftId,
  revision,
  statusLabel,
  statusTone = 'success',
  onClose,
  tabs,
  testId,
}: DraftPaneHeaderProps) {
  const pillClass =
    statusTone === 'success'
      ? 'pill pill-success'
      : statusTone === 'warning'
        ? 'pill pill-warning'
        : 'pill pill-soft'
  return (
    <div className={`draft-head${tabs ? ' has-tabs' : ''}`} data-testid={testId}>
      <div className="draft-head-title">
        <h2>Subject Draft</h2>
        <p>
          <span className="mono">{draftId}</span> · rev {revision} · staged only
        </p>
      </div>
      {tabs ? <div className="draft-head-tabs">{tabs}</div> : null}
      <div className="draft-head-actions">
        <span className={pillClass}>
          {statusTone === 'success' && <span className="dot-success" aria-hidden="true" />}
          {statusLabel}
        </span>
        {onClose && (
          <button
            type="button"
            className="draft-close"
            aria-label="Close draft panel"
            title="Close draft panel"
            onClick={onClose}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  )
}

interface DraftPaneFooterProps {
  note?: string
  editing?: boolean
  onRefresh?: () => void
  refreshDisabled?: boolean
  busy?: boolean
}

export function DraftPaneFooter({
  note = 'Staged only — live Subject unchanged',
  editing = false,
  onRefresh,
  refreshDisabled = false,
  busy = false,
}: DraftPaneFooterProps) {
  return (
    <div className="draft-foot">
      <span className="note">
        {editing ? `Editing staged draft · ${note}` : note}
      </span>
      {onRefresh && (
        <button
          type="button"
          className="p2-btn p2-btn-outline p2-btn-xs draft-refresh"
          disabled={Boolean(busy) || refreshDisabled}
          onClick={onRefresh}
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          Refresh research
        </button>
      )}
    </div>
  )
}
