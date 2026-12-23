import { Download, RefreshCw } from 'lucide-react'

export function LessonPageActions({
  onRefresh,
  onExport,
  refreshing = false,
  exporting = false,
}: {
  onRefresh: () => void | Promise<void>
  onExport?: () => void | Promise<void>
  refreshing?: boolean
  exporting?: boolean
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        data-testid="lesson-page-refresh"
        disabled={refreshing}
        onClick={() => void onRefresh()}
        className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
      >
        <RefreshCw
          className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`}
        />
        Generate / Refresh Lesson Page
      </button>
      {onExport && (
        <button
          type="button"
          data-testid="lesson-page-export"
          disabled={exporting}
          onClick={() => void onExport()}
          className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          <Download className="h-3.5 w-3.5" />
          Export HTML
        </button>
      )}
    </div>
  )
}
