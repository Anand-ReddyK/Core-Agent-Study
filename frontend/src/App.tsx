import { useCallback, useEffect, useState } from 'react'
import { Button } from '@base-ui/react/button'
import { Activity, Database, RefreshCw, ShieldCheck } from 'lucide-react'
import ReactMarkdown from 'react-markdown'

interface HealthResponse {
  status: string
  db: {
    ready: boolean
    foreign_keys: boolean
    journal_mode: string
    schema_version: number
  }
  checkpointer: {
    ready: boolean
  }
}

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  const checkHealth = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const response = await fetch('/api/health')
      if (!response.ok) {
        throw new Error(`Health check failed with HTTP ${response.status}`)
      }
      const data: HealthResponse = await response.json()
      setHealth(data)
    } catch (err) {
      setHealth(null)
      setError(err instanceof Error ? err.message : 'Unable to reach backend API')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void checkHealth()
  }, [checkHealth])

  const isHealthy = health?.status === 'ok'

  return (
    <main className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-6">
      <section className="w-full max-w-xl rounded-2xl border border-slate-800 bg-slate-900/80 p-8 shadow-2xl">
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="rounded-xl bg-indigo-500/15 p-2.5 text-indigo-400">
              <Activity className="h-6 w-6" />
            </div>
            <div>
              <h1 className="text-xl font-semibold tracking-tight">Core Study Workbench</h1>
              <p className="text-sm text-slate-400">Local-first multi-Subject study runtime</p>
            </div>
          </div>

          <Button
            onClick={() => void checkHealth()}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-sm font-medium text-slate-100 hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        </div>

        <div className="mt-6 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
          {loading && !health && !error && (
            <p className="text-sm text-slate-400">Checking backend health…</p>
          )}

          {error && (
            <div className="text-sm text-rose-400">
              <ReactMarkdown>{`**Backend unreachable:** ${error}`}</ReactMarkdown>
            </div>
          )}

          {health && (
            <div className="space-y-3 text-sm">
              <div className="flex items-center justify-between">
                <span className="text-slate-400">API Status</span>
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${
                    isHealthy
                      ? 'bg-emerald-500/15 text-emerald-300'
                      : 'bg-amber-500/15 text-amber-300'
                  }`}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  {health.status}
                </span>
              </div>

              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-slate-400">
                  <Database className="h-4 w-4" />
                  SQLite Store
                </span>
                <span className="font-mono text-xs text-slate-200">
                  schema v{health.db.schema_version} · {health.db.journal_mode} · fk=
                  {health.db.foreign_keys ? 'on' : 'off'}
                </span>
              </div>

              <div className="flex items-center justify-between">
                <span className="text-slate-400">LangGraph Checkpointer</span>
                <span className="font-mono text-xs text-slate-200">
                  {health.checkpointer.ready ? 'ready' : 'unavailable'}
                </span>
              </div>
            </div>
          )}
        </div>
      </section>
    </main>
  )
}
