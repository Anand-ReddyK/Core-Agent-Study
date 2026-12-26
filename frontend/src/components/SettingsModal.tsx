import { useCallback, useEffect, useRef, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Switch } from '@base-ui/react/switch'
import { Tabs } from '@base-ui/react/tabs'
import {
  Check,
  CheckCircle2,
  FlaskConical,
  KeyRound,
  MessageSquare,
  Palette,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Trash2,
  X,
} from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import type {
  ApplicationPolicy,
  DiscoveryStatus,
  ProviderKind,
  ProviderModelOut,
  ProviderOut,
  ProviderTestResult,
  SearchProvider,
  SearchSettingsOut,
  SearchTestResult,
  SideQuestionTitleSettings,
} from '../api/runtimeTypes'
import { FeedbackBanner } from './ui/FeedbackBanner'
import {
  applyTheme,
  persistTheme,
  readStoredTheme,
  THEMES,
  type ThemeId,
} from '../theme/theme'

type SettingsTab = 'providers' | 'search' | 'side-questions' | 'appearance' | 'policy'

interface SettingsModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  initialTab?: SettingsTab
  onProvidersChanged?: () => void
  theme?: ThemeId
  onThemeChange?: (theme: ThemeId) => void
}

interface HeaderRow {
  key: string
  value: string
}

const PROVIDER_KIND_OPTIONS: Array<{ value: ProviderKind; label: string }> = [
  { value: 'google', label: 'Google Gemini' },
  { value: 'openai', label: 'OpenAI' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'openai_compatible', label: 'OpenAI-compatible (Custom / Zen / Groq / Ollama)' },
  { value: 'anthropic_compatible', label: 'Anthropic-compatible (Custom)' },
]

const KIND_BADGE_LABELS: Record<ProviderKind, string> = {
  google: 'Google',
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  openai_compatible: 'OpenAI-compat',
  anthropic_compatible: 'Anthropic-compat',
}

const COMPAT_PRESETS = [
  { label: 'OpenCode Zen', url: 'https://opencode.ai/zen/v1' },
  { label: 'Groq', url: 'https://api.groq.com/openai/v1' },
  { label: 'OpenRouter', url: 'https://openrouter.ai/api/v1' },
  { label: 'Ollama', url: 'http://localhost:11434/v1' },
  { label: 'Command Code', url: 'https://api.commandcode.ai/provider/v1' },
]

const SEARCH_PROVIDER_OPTIONS: Array<{ value: SearchProvider; label: string }> = [
  { value: 'tavily', label: 'Tavily' },
  { value: 'brave', label: 'Brave Search' },
  { value: 'serper', label: 'Serper' },
  { value: 'exa', label: 'Exa' },
]

function isCompatibleKind(kind: ProviderKind): boolean {
  return kind === 'openai_compatible' || kind === 'anthropic_compatible'
}

export function SettingsModal({
  open,
  onOpenChange,
  initialTab = 'providers',
  onProvidersChanged,
  theme: controlledTheme,
  onThemeChange,
}: SettingsModalProps) {
  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTab)
  const [localTheme, setLocalTheme] = useState<ThemeId>(() => readStoredTheme())
  const activeTheme = controlledTheme ?? localTheme
  const handleThemeChange = (next: ThemeId) => {
    if (onThemeChange) {
      onThemeChange(next)
      return
    }
    applyTheme(next)
    persistTheme(next)
    setLocalTheme(next)
  }
  const [providers, setProviders] = useState<ProviderOut[]>([])
  const [loadingProviders, setLoadingProviders] = useState(false)
  const [providerError, setProviderError] = useState<string | null>(null)
  const [providerNotice, setProviderNotice] = useState<string | null>(null)

  // Add/Edit form state
  const [formMode, setFormMode] = useState<'closed' | 'create' | 'edit'>('closed')
  const [editingId, setEditingId] = useState<string | null>(null)
  const [kind, setKind] = useState<ProviderKind>('openai_compatible')
  const [name, setName] = useState('')
  const [providerId, setProviderId] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [apiKeyInput, setApiKeyInput] = useState('')
  const [clearSavedKey, setClearSavedKey] = useState(false)
  const [defaultModel, setDefaultModel] = useState('')
  const [headers, setHeaders] = useState<HeaderRow[]>([])
  const [isEnabled, setIsEnabled] = useState(true)
  const [savingProvider, setSavingProvider] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [formModels, setFormModels] = useState<ProviderModelOut[]>([])
  const [modelFilter, setModelFilter] = useState('')
  const [customDefaultModel, setCustomDefaultModel] = useState(false)
  const [loadingFormModels, setLoadingFormModels] = useState(false)
  const [formModelsStatus, setFormModelsStatus] = useState<DiscoveryStatus | null>(null)
  const [formModelsError, setFormModelsError] = useState<string | null>(null)
  const formModelsAbortRef = useRef<AbortController | null>(null)

  // Per-provider test & delete state
  const [testingId, setTestingId] = useState<string | null>(null)
  const [testResults, setTestResults] = useState<Record<string, ProviderTestResult>>({})
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)

  // Web search state
  const [searchSettings, setSearchSettings] = useState<SearchSettingsOut | null>(null)
  const [loadingSearch, setLoadingSearch] = useState(false)
  const [searchProvider, setSearchProvider] = useState<SearchProvider>('tavily')
  const [searchBaseUrl, setSearchBaseUrl] = useState('')
  const [searchApiKeyInput, setSearchApiKeyInput] = useState('')
  const [searchEnabled, setSearchEnabled] = useState(true)
  const [searchFallbackEnabled, setSearchFallbackEnabled] = useState(false)
  const [savingSearch, setSavingSearch] = useState(false)
  const [testingSearch, setTestingSearch] = useState(false)
  const [searchTestResult, setSearchTestResult] = useState<SearchTestResult | null>(null)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [searchNotice, setSearchNotice] = useState<string | null>(null)

  // Side Question title helper state
  const [sideTitleSettings, setSideTitleSettings] = useState<SideQuestionTitleSettings | null>(null)
  const [loadingSideTitle, setLoadingSideTitle] = useState(false)
  const [sideTitleProviderId, setSideTitleProviderId] = useState('')
  const [sideTitleModelId, setSideTitleModelId] = useState('')
  const [savingSideTitle, setSavingSideTitle] = useState(false)
  const [sideTitleError, setSideTitleError] = useState<string | null>(null)
  const [sideTitleNotice, setSideTitleNotice] = useState<string | null>(null)
  const [policy, setPolicy] = useState<ApplicationPolicy | null>(null)
  const [loadingPolicy, setLoadingPolicy] = useState(false)
  const [savingPolicy, setSavingPolicy] = useState(false)
  const [policyError, setPolicyError] = useState<string | null>(null)
  const [policyNotice, setPolicyNotice] = useState<string | null>(null)

  const loadProviders = useCallback(async (signal?: AbortSignal) => {
    setLoadingProviders(true)
    try {
      const list = await api.providers.list(signal)
      setProviders(list)
      setProviderError(null)
    } catch (err) {
      if (signal?.aborted) return
      setProviderError(getErrorMessage(err))
    } finally {
      if (!signal?.aborted) setLoadingProviders(false)
    }
  }, [])

  const loadSearch = useCallback(async (signal?: AbortSignal) => {
    setLoadingSearch(true)
    try {
      const data = await api.searchSettings.get(signal)
      setSearchSettings(data)
      setSearchProvider(data.provider)
      setSearchBaseUrl(data.base_url ?? '')
      setSearchEnabled(data.is_enabled)
      setSearchFallbackEnabled(Boolean(data.fallback_enabled))
      setSearchApiKeyInput('')
      setSearchError(null)
    } catch (err) {
      if (signal?.aborted) return
      setSearchError(getErrorMessage(err))
    } finally {
      if (!signal?.aborted) setLoadingSearch(false)
    }
  }, [])

  const loadSideTitle = useCallback(async (signal?: AbortSignal) => {
    setLoadingSideTitle(true)
    try {
      const data = await api.sideQuestionSettings.get(signal)
      setSideTitleSettings(data)
      setSideTitleProviderId(data.provider_id ?? '')
      setSideTitleModelId(data.model_id ?? '')
      setSideTitleError(null)
    } catch (err) {
      if (signal?.aborted) return
      setSideTitleError(getErrorMessage(err))
    } finally {
      if (!signal?.aborted) setLoadingSideTitle(false)
    }
  }, [])

  const loadPolicy = useCallback(async (signal?: AbortSignal) => {
    setLoadingPolicy(true)
    try {
      const data = await api.policySettings.get(signal)
      setPolicy(data)
      setPolicyError(null)
    } catch (err) {
      if (signal?.aborted) return
      setPolicyError(getErrorMessage(err))
    } finally {
      if (!signal?.aborted) setLoadingPolicy(false)
    }
  }, [])

  const resetFormModels = useCallback(() => {
    formModelsAbortRef.current?.abort()
    formModelsAbortRef.current = null
    setFormModels([])
    setModelFilter('')
    setCustomDefaultModel(false)
    setLoadingFormModels(false)
    setFormModelsStatus(null)
    setFormModelsError(null)
  }, [])

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setActiveTab(initialTab)
    setFormMode('closed')
    setEditingId(null)
    setConfirmDeleteId(null)
    setProviderNotice(null)
    setSearchNotice(null)
    setSearchTestResult(null)
    setSideTitleNotice(null)
    setSideTitleError(null)
    setPolicyNotice(null)
    setPolicyError(null)
    setFormError(null)
    resetFormModels()
    void loadProviders(controller.signal)
    void loadSearch(controller.signal)
    void loadSideTitle(controller.signal)
    void loadPolicy(controller.signal)
    return () => {
      controller.abort()
      formModelsAbortRef.current?.abort()
    }
  }, [open, initialTab, loadProviders, loadSearch, loadSideTitle, loadPolicy, resetFormModels])

  const editingProvider = editingId
    ? providers.find((p) => p.id === editingId) ?? null
    : null

  const collectExtraHeaders = useCallback((): Record<string, string> => {
    const extraHeaders: Record<string, string> = {}
    for (const row of headers) {
      const k = row.key.trim()
      if (k) extraHeaders[k] = row.value.trim()
    }
    return extraHeaders
  }, [headers])

  const fetchFormModels = useCallback(
    async (opts: {
      mode: 'create' | 'edit'
      provider?: ProviderOut | null
      refresh?: boolean
      draftKind?: ProviderKind
      draftBaseUrl?: string
      draftApiKey?: string
      draftClearKey?: boolean
      draftHeaders?: Record<string, string>
    }) => {
      const targetKind = opts.draftKind ?? kind
      const targetBaseUrl = (opts.draftBaseUrl ?? baseUrl).trim()
      const targetKey = (opts.draftApiKey ?? apiKeyInput).trim()
      const targetClear = opts.draftClearKey ?? clearSavedKey
      const targetHeaders = opts.draftHeaders ?? collectExtraHeaders()
      const savedProvider = opts.provider ?? editingProvider

      if (opts.mode === 'create') {
        if (isCompatibleKind(targetKind) && !targetBaseUrl) return
        if (targetKind !== 'openai_compatible' && !targetKey) return
      } else if (savedProvider) {
        if (targetClear && targetKind !== 'openai_compatible') {
          setFormModelsError('MISSING_API_KEY: Enter an API key before fetching models.')
          return
        }
      }

      formModelsAbortRef.current?.abort()
      const controller = new AbortController()
      formModelsAbortRef.current = controller
      setLoadingFormModels(true)
      setFormModelsError(null)

      try {
        let res
        const draftChanged =
          opts.mode === 'edit' &&
          savedProvider !== null &&
          (Boolean(targetKey) ||
            targetKind !== savedProvider.kind ||
            (targetBaseUrl || null) !== (savedProvider.base_url || null) ||
            targetClear)

        if (opts.mode === 'edit' && savedProvider && !draftChanged) {
          res = await api.providers.listModels(savedProvider.id, {
            refresh: Boolean(opts.refresh),
            signal: controller.signal,
          })
          if (opts.refresh && res.discovery_status === 'ok') {
            onProvidersChanged?.()
          }
        } else {
          res = await api.providers.previewModels(
            {
              provider_id:
                opts.mode === 'edit' && savedProvider && !targetClear
                  ? savedProvider.id
                  : null,
              kind: targetKind,
              base_url: targetBaseUrl || null,
              api_key: targetClear ? '' : targetKey || null,
              extra_headers: targetHeaders,
            },
            controller.signal,
          )
        }
        if (controller.signal.aborted) return
        setFormModels(res.models)
        setFormModelsStatus(res.discovery_status)
        if (res.error) {
          setFormModelsError(`${res.error.code}: ${res.error.message}`)
        } else if (res.discovery_status === 'unsupported') {
          setFormModelsError(
            'This endpoint does not expose /models. Enter a default model ID manually.',
          )
        } else {
          setFormModelsError(null)
        }
        if (res.models.length > 0) {
          setCustomDefaultModel(false)
        }
      } catch (err) {
        if (controller.signal.aborted) return
        if (err instanceof ApiError && err.code) {
          setFormModelsError(`${err.code}: ${err.detail}`)
        } else {
          setFormModelsError(getErrorMessage(err))
        }
      } finally {
        if (!controller.signal.aborted) setLoadingFormModels(false)
      }
    },
    [
      apiKeyInput,
      baseUrl,
      clearSavedKey,
      collectExtraHeaders,
      editingProvider,
      kind,
      onProvidersChanged,
    ],
  )

  const openCreateForm = () => {
    resetFormModels()
    setFormMode('create')
    setEditingId(null)
    setKind('openai_compatible')
    setName('')
    setProviderId('')
    setBaseUrl('')
    setApiKeyInput('')
    setClearSavedKey(false)
    setDefaultModel('')
    setHeaders([])
    setIsEnabled(true)
    setFormError(null)
    setProviderNotice(null)
  }

  const openEditForm = (provider: ProviderOut) => {
    resetFormModels()
    setFormMode('edit')
    setEditingId(provider.id)
    setKind(provider.kind)
    setName(provider.name)
    setProviderId(provider.id)
    setBaseUrl(provider.base_url ?? '')
    setApiKeyInput('')
    setClearSavedKey(false)
    setDefaultModel(provider.default_model ?? '')
    const initialHeaders = Object.entries(provider.extra_headers ?? {}).map(
      ([key, value]) => ({ key, value }),
    )
    setHeaders(initialHeaders)
    setIsEnabled(provider.is_enabled)
    setFormError(null)
    setProviderNotice(null)
    if (provider.has_key || provider.kind === 'openai_compatible') {
      void fetchFormModels({
        mode: 'edit',
        provider,
        refresh: false,
        draftKind: provider.kind,
        draftBaseUrl: provider.base_url ?? '',
        draftApiKey: '',
        draftClearKey: false,
        draftHeaders: provider.extra_headers ?? {},
      })
    }
  }

  const handleSaveProvider = async (e: React.FormEvent) => {
    e.preventDefault()
    setFormError(null)
    setProviderNotice(null)

    if (!name.trim()) {
      setFormError('Display name is required.')
      return
    }
    if (isCompatibleKind(kind) && !baseUrl.trim()) {
      setFormError('Base URL is required for compatible endpoints.')
      return
    }

    const extraHeaders = collectExtraHeaders()

    setSavingProvider(true)
    try {
      if (formMode === 'create') {
        const created = await api.providers.create({
          id: providerId.trim() || undefined,
          name: name.trim(),
          kind,
          base_url: baseUrl.trim() || null,
          api_key: apiKeyInput.trim() || null,
          extra_headers: extraHeaders,
          default_model: defaultModel.trim() || null,
          is_enabled: isEnabled,
        })
        setProviders((prev) => [...prev, created])
        setProviderNotice(`Saved provider “${created.name}”.`)
      } else if (formMode === 'edit' && editingId) {
        const payload: {
          name: string
          kind: ProviderKind
          base_url: string | null
          extra_headers: Record<string, string>
          default_model: string | null
          is_enabled: boolean
          api_key?: string
        } = {
          name: name.trim(),
          kind,
          base_url: baseUrl.trim() || null,
          extra_headers: extraHeaders,
          default_model: defaultModel.trim() || null,
          is_enabled: isEnabled,
        }
        if (clearSavedKey) payload.api_key = ''
        else if (apiKeyInput.trim()) payload.api_key = apiKeyInput.trim()

        const updated = await api.providers.update(editingId, payload)
        setProviders((prev) => prev.map((p) => (p.id === updated.id ? updated : p)))
        setTestResults((prev) => {
          if (!(editingId in prev)) return prev
          const next = { ...prev }
          delete next[editingId]
          return next
        })
        setProviderNotice(`Updated provider “${updated.name}”.`)
      }
      setApiKeyInput('')
      setClearSavedKey(false)
      resetFormModels()
      setFormMode('closed')
      setEditingId(null)
      onProvidersChanged?.()
    } catch (err) {
      if (err instanceof ApiError && err.code) {
        setFormError(`${err.code}: ${err.detail}`)
      } else {
        setFormError(getErrorMessage(err))
      }
    } finally {
      setSavingProvider(false)
    }
  }

  const handleToggleEnabled = async (provider: ProviderOut, nextEnabled: boolean) => {
    setBusyId(provider.id)
    setProviderError(null)
    try {
      const updated = await api.providers.update(provider.id, { is_enabled: nextEnabled })
      setProviders((prev) => prev.map((p) => (p.id === updated.id ? updated : p)))
      onProvidersChanged?.()
    } catch (err) {
      if (err instanceof ApiError && err.code) {
        setProviderError(`${err.code}: ${err.detail}`)
      } else {
        setProviderError(getErrorMessage(err))
      }
    } finally {
      setBusyId(null)
    }
  }

  const handleTestProvider = async (provider: ProviderOut) => {
    setTestingId(provider.id)
    try {
      const res = await api.providers.test(provider.id)
      setTestResults((prev) => ({ ...prev, [provider.id]: res }))
      if (res.ok) onProvidersChanged?.()
    } catch (err) {
      if (err instanceof ApiError) {
        setTestResults((prev) => ({
          ...prev,
          [provider.id]: {
            ok: false,
            provider_id: provider.id,
            latency_ms: null,
            model_count: null,
            detail: err.detail,
            error: {
              code: err.code ?? 'TEST_FAILED',
              message: err.detail,
              provider_id: provider.id,
            },
          },
        }))
      } else {
        setTestResults((prev) => ({
          ...prev,
          [provider.id]: {
            ok: false,
            provider_id: provider.id,
            latency_ms: null,
            model_count: null,
            detail: getErrorMessage(err),
            error: { code: 'TEST_FAILED', message: getErrorMessage(err) },
          },
        }))
      }
    } finally {
      setTestingId(null)
    }
  }

  const handleDeleteProvider = async (id: string) => {
    setBusyId(id)
    setProviderError(null)
    try {
      await api.providers.delete(id)
      setProviders((prev) => prev.filter((p) => p.id !== id))
      setTestResults((prev) => {
        if (!(id in prev)) return prev
        const next = { ...prev }
        delete next[id]
        return next
      })
      setConfirmDeleteId(null)
      if (editingId === id) {
        setFormMode('closed')
        setEditingId(null)
      }
      onProvidersChanged?.()
    } catch (err) {
      setProviderError(getErrorMessage(err))
    } finally {
      setBusyId(null)
    }
  }

  const handleSaveSearch = async (e: React.FormEvent) => {
    e.preventDefault()
    setSavingSearch(true)
    setSearchError(null)
    setSearchNotice(null)
    try {
      const payload: {
        provider: SearchProvider
        base_url: string | null
        is_enabled: boolean
        fallback_enabled: boolean
        api_key?: string
      } = {
        provider: searchProvider,
        base_url: searchBaseUrl.trim() || null,
        is_enabled: searchEnabled,
        fallback_enabled: searchFallbackEnabled,
      }
      if (searchApiKeyInput.trim()) payload.api_key = searchApiKeyInput.trim()

      const updated = await api.searchSettings.update(payload)
      setSearchSettings(updated)
      setSearchApiKeyInput('')
      setSearchTestResult(null)
      setSearchNotice('Web search settings saved.')
    } catch (err) {
      if (err instanceof ApiError && err.code) {
        setSearchError(`${err.code}: ${err.detail}`)
      } else {
        setSearchError(getErrorMessage(err))
      }
    } finally {
      setSavingSearch(false)
    }
  }

  const handleSaveSideTitle = async (e: React.FormEvent) => {
    e.preventDefault()
    setSavingSideTitle(true)
    setSideTitleError(null)
    setSideTitleNotice(null)
    try {
      const providerId = sideTitleProviderId.trim() || null
      const modelId = providerId ? sideTitleModelId.trim() || null : null
      const updated = await api.sideQuestionSettings.update({
        provider_id: providerId,
        model_id: modelId,
      })
      setSideTitleSettings(updated)
      setSideTitleProviderId(updated.provider_id ?? '')
      setSideTitleModelId(updated.model_id ?? '')
      setSideTitleNotice(
        updated.configured
          ? 'Side question title model saved.'
          : 'Title helper disabled. Side question titles will derive from the question.',
      )
    } catch (err) {
      if (err instanceof ApiError && err.code) {
        setSideTitleError(`${err.code}: ${err.detail}`)
      } else {
        setSideTitleError(getErrorMessage(err))
      }
    } finally {
      setSavingSideTitle(false)
    }
  }

  const handleSavePolicy = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!policy) return
    setSavingPolicy(true)
    setPolicyError(null)
    setPolicyNotice(null)
    try {
      const updated = await api.policySettings.update({
        response: {
          ordinary_answer: {
            min_words: policy.response.ordinary_answer.min_words,
            max_words: policy.response.ordinary_answer.max_words,
          },
          worked_example: {
            max_words: policy.response.worked_example.max_words,
          },
        },
        study_time: {
          max_credited_interval_seconds: policy.study_time.max_credited_interval_seconds,
        },
        compaction: {
          trigger_input_tokens: policy.compaction.trigger_input_tokens,
          reserved_output_tokens: policy.compaction.reserved_output_tokens,
          keep_recent_turns: policy.compaction.keep_recent_turns,
          summary_max_tokens: policy.compaction.summary_max_tokens,
        },
      })
      setPolicy(updated)
      setPolicyNotice('Application policy saved.')
    } catch (err) {
      if (err instanceof ApiError && err.code) {
        setPolicyError(`${err.code}: ${err.detail}`)
      } else {
        setPolicyError(getErrorMessage(err))
      }
    } finally {
      setSavingPolicy(false)
    }
  }

  const handleTestSearch = async () => {
    setTestingSearch(true)
    setSearchError(null)
    try {
      const payload: {
        provider: SearchProvider
        base_url: string | null
        api_key?: string
      } = {
        provider: searchProvider,
        base_url: searchBaseUrl.trim() || null,
      }
      if (searchApiKeyInput.trim()) payload.api_key = searchApiKeyInput.trim()
      const res = await api.searchSettings.test(payload)
      setSearchTestResult(res)
    } catch (err) {
      if (err instanceof ApiError) {
        setSearchTestResult({
          ok: false,
          provider: searchProvider,
          latency_ms: null,
          result_count: null,
          detail: err.detail,
          error: {
            code: err.code ?? 'TEST_FAILED',
            message: err.detail,
            field: err.field,
          },
        })
      } else {
        const message = getErrorMessage(err)
        setSearchTestResult({
          ok: false,
          provider: searchProvider,
          latency_ms: null,
          result_count: null,
          detail: message,
          error: { code: 'TEST_FAILED', message },
        })
      }
    } finally {
      setTestingSearch(false)
    }
  }

  const handleClearSearchKey = async () => {
    setSavingSearch(true)
    setSearchError(null)
    setSearchNotice(null)
    try {
      const updated = await api.searchSettings.clearKey()
      setSearchSettings(updated)
      setSearchApiKeyInput('')
      setSearchTestResult(null)
      setSearchNotice('Search API key cleared.')
    } catch (err) {
      setSearchError(getErrorMessage(err))
    } finally {
      setSavingSearch(false)
    }
  }

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <Dialog.Popup className="flex max-h-[90vh] w-full min-w-0 max-w-3xl flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-2xl outline-none">
            <div className="flex items-start justify-between border-b border-line px-6 py-4">
              <div>
                <Dialog.Title className="text-lg font-semibold text-ink">
                  Settings
                </Dialog.Title>
                <Dialog.Description className="mt-0.5 text-xs text-ink-subtle">
                  Manage LLM provider profiles, web search API keys, side-question titles, response/timing/compaction policy, and workspace appearance. Keys are always masked after saving.
                </Dialog.Description>
              </div>
              <Dialog.Close
                aria-label="Close settings modal"
                className="rounded-md p-1.5 text-ink-faint hover:bg-surface-muted hover:text-ink-secondary"
              >
                <X className="h-4 w-4" />
              </Dialog.Close>
            </div>

            <Tabs.Root
              value={activeTab}
              onValueChange={(v) => setActiveTab(v as SettingsTab)}
              className="flex min-h-0 min-w-0 flex-1 flex-col"
            >
              <Tabs.List className="flex gap-1 overflow-x-auto border-b border-line bg-surface-subtle/70 px-4 pt-2 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden sm:px-6">
                <Tabs.Tab
                  value="providers"
                  className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 border-transparent px-3 py-2 text-sm font-medium text-ink-muted transition hover:text-ink data-[active]:border-primary data-[active]:text-primary-strong sm:px-3.5"
                >
                  <KeyRound className="h-4 w-4" />
                  LLM Providers
                </Tabs.Tab>
                <Tabs.Tab
                  value="search"
                  className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 border-transparent px-3 py-2 text-sm font-medium text-ink-muted transition hover:text-ink data-[active]:border-primary data-[active]:text-primary-strong sm:px-3.5"
                >
                  <Search className="h-4 w-4" />
                  Web Search
                </Tabs.Tab>
                <Tabs.Tab
                  value="side-questions"
                  className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 border-transparent px-3 py-2 text-sm font-medium text-ink-muted transition hover:text-ink data-[active]:border-primary data-[active]:text-primary-strong sm:px-3.5"
                >
                  <MessageSquare className="h-4 w-4" />
                  Side Questions
                </Tabs.Tab>
                <Tabs.Tab
                  value="policy"
                  className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 border-transparent px-3 py-2 text-sm font-medium text-ink-muted transition hover:text-ink data-[active]:border-primary data-[active]:text-primary-strong sm:px-3.5"
                >
                  <SlidersHorizontal className="h-4 w-4" />
                  Policy
                </Tabs.Tab>
                <Tabs.Tab
                  value="appearance"
                  className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 border-transparent px-3 py-2 text-sm font-medium text-ink-muted transition hover:text-ink data-[active]:border-primary data-[active]:text-primary-strong sm:px-3.5"
                >
                  <Palette className="h-4 w-4" />
                  Appearance
                </Tabs.Tab>
              </Tabs.List>

              <Tabs.Panel
                value="providers"
                className="flex-1 space-y-4 overflow-y-auto px-6 py-5"
              >
                {providerError && (
                  <FeedbackBanner
                    tone="error"
                    message={providerError}
                    onDismiss={() => setProviderError(null)}
                  />
                )}
                {providerNotice && (
                  <FeedbackBanner
                    tone="success"
                    message={providerNotice}
                    onDismiss={() => setProviderNotice(null)}
                  />
                )}

                <div className="flex items-center justify-between">
                  <p className="text-xs text-ink-subtle">
                    {providers.length} configured {providers.length === 1 ? 'provider' : 'providers'}
                  </p>
                  {formMode === 'closed' && (
                    <button
                      type="button"
                      onClick={openCreateForm}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-primary-solid-hover"
                    >
                      <Plus className="h-4 w-4" />
                      Add Provider
                    </button>
                  )}
                </div>

                {formMode !== 'closed' && (
                  <form
                    onSubmit={(e) => void handleSaveProvider(e)}
                    className="space-y-4 rounded-xl border border-primary-line bg-primary-soft/40 p-4"
                  >
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-ink">
                        {formMode === 'create' ? 'Add Provider Profile' : `Edit ${editingProvider?.name ?? editingId}`}
                      </h3>
                      <button
                        type="button"
                        onClick={() => {
                          resetFormModels()
                          setFormMode('closed')
                          setEditingId(null)
                          setFormError(null)
                        }}
                        className="rounded px-2 py-1 text-xs font-medium text-ink-muted hover:bg-surface"
                      >
                        Cancel
                      </button>
                    </div>

                    {formError && (
                      <FeedbackBanner
                        tone="error"
                        message={formError}
                        onDismiss={() => setFormError(null)}
                      />
                    )}

                    <div className="grid gap-3 sm:grid-cols-2">
                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">Provider Kind</span>
                        <select
                          aria-label="Provider Kind"
                          value={kind}
                          onChange={(e) => setKind(e.target.value as ProviderKind)}
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                        >
                          {PROVIDER_KIND_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">Display Name</span>
                        <input
                          required
                          type="text"
                          value={name}
                          onChange={(e) => setName(e.target.value)}
                          placeholder="e.g. OpenCode Zen"
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                        />
                      </label>

                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">
                          Provider ID <span className="font-normal text-ink-faint">(optional slug)</span>
                        </span>
                        <input
                          type="text"
                          disabled={formMode === 'edit'}
                          value={providerId}
                          onChange={(e) => setProviderId(e.target.value)}
                          placeholder="opencode-zen"
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 font-mono text-sm focus:border-primary-focus focus:outline-none disabled:bg-surface-muted disabled:text-ink-subtle"
                        />
                      </label>

                      <div className="space-y-1.5 sm:col-span-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-sm font-medium text-ink-secondary">
                            Default Model
                          </span>
                          <div className="flex items-center gap-2">
                            {formModels.length > 0 && (
                              <button
                                type="button"
                                onClick={() => setCustomDefaultModel((prev) => !prev)}
                                className="text-xs font-medium text-primary-strong hover:underline"
                              >
                                {customDefaultModel
                                  ? 'Choose from fetched list'
                                  : 'Enter custom ID'}
                              </button>
                            )}
                            <button
                              type="button"
                              disabled={
                                loadingFormModels ||
                                (formMode === 'create'
                                  ? (isCompatibleKind(kind) && !baseUrl.trim()) ||
                                    (kind !== 'openai_compatible' && !apiKeyInput.trim())
                                  : clearSavedKey &&
                                    kind !== 'openai_compatible' &&
                                    !apiKeyInput.trim())
                              }
                              onClick={() => {
                                if (formMode === 'create' || formMode === 'edit') {
                                  void fetchFormModels({
                                    mode: formMode,
                                    provider: editingProvider,
                                    refresh: true,
                                  })
                                }
                              }}
                              className="inline-flex items-center gap-1 rounded-md border border-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
                            >
                              <RefreshCw
                                className={`h-3 w-3 ${loadingFormModels ? 'animate-spin' : ''}`}
                              />
                              {loadingFormModels
                                ? 'Fetching…'
                                : formModels.length > 0
                                  ? 'Refresh Models'
                                  : 'Fetch Models'}
                            </button>
                          </div>
                        </div>

                        {formModels.length > 0 && !customDefaultModel ? (
                          <div className="space-y-1.5">
                            {formModels.length > 8 && (
                              <input
                                type="search"
                                aria-label="Filter default models"
                                value={modelFilter}
                                onChange={(e) => setModelFilter(e.target.value)}
                                placeholder={`Filter ${formModels.length} models…`}
                                className="w-full rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs focus:border-primary-focus focus:outline-none"
                              />
                            )}
                            <select
                              aria-label="Default Model"
                              value={defaultModel}
                              onChange={(e) => setDefaultModel(e.target.value)}
                              className="w-full rounded-lg border border-line-strong bg-surface px-3 py-2 font-mono text-sm focus:border-primary-focus focus:outline-none"
                            >
                              <option value="">— No default model —</option>
                              {(() => {
                                const q = modelFilter.trim().toLowerCase()
                                const filtered = q
                                  ? formModels.filter(
                                      (m) =>
                                        m.model_id.toLowerCase().includes(q) ||
                                        (m.display_name ?? '').toLowerCase().includes(q),
                                    )
                                  : formModels
                                const hasCurrent =
                                  !defaultModel ||
                                  filtered.some((m) => m.model_id === defaultModel)
                                return (
                                  <>
                                    {!hasCurrent && (
                                      <option value={defaultModel}>
                                        {defaultModel} (current)
                                      </option>
                                    )}
                                    {filtered.map((m) => (
                                      <option key={m.model_id} value={m.model_id}>
                                        {m.display_name && m.display_name !== m.model_id
                                          ? `${m.display_name} (${m.model_id})`
                                          : m.model_id}
                                      </option>
                                    ))}
                                  </>
                                )
                              })()}
                            </select>
                          </div>
                        ) : (
                          <input
                            type="text"
                            aria-label="Default Model"
                            value={defaultModel}
                            onChange={(e) => setDefaultModel(e.target.value)}
                            placeholder="e.g. gpt-4o-mini or qwen3-coder"
                            className="w-full rounded-lg border border-line-strong bg-surface px-3 py-2 font-mono text-sm focus:border-primary-focus focus:outline-none"
                          />
                        )}

                        {formModelsError ? (
                          <p className="text-xs text-danger-text-strong" role="alert">
                            {formModelsError}
                          </p>
                        ) : formModels.length > 0 ? (
                          <p className="text-xs text-ink-subtle">
                            {formModels.length}{' '}
                            {formModels.length === 1 ? 'model' : 'models'} loaded
                            {formModelsStatus === 'cached' ? ' (cached)' : ''}.
                          </p>
                        ) : null}
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">
                          Base URL{' '}
                          {isCompatibleKind(kind) ? (
                            <span className="text-danger-text">*</span>
                          ) : (
                            <span className="font-normal text-ink-faint">(optional)</span>
                          )}
                        </span>
                        <input
                          type="url"
                          required={isCompatibleKind(kind)}
                          value={baseUrl}
                          onChange={(e) => setBaseUrl(e.target.value)}
                          onBlur={() => {
                            if (
                              formMode === 'create' &&
                              kind === 'openai_compatible' &&
                              baseUrl.trim() &&
                              formModels.length === 0
                            ) {
                              void fetchFormModels({ mode: 'create', refresh: true })
                            }
                          }}
                          placeholder="https://opencode.ai/zen/v1"
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 font-mono text-sm focus:border-primary-focus focus:outline-none"
                        />
                      </label>
                      {isCompatibleKind(kind) && (
                        <div className="flex flex-wrap items-center gap-1.5 text-xs text-ink-subtle">
                          <span>Presets:</span>
                          {COMPAT_PRESETS.map((preset) => (
                            <button
                              key={preset.label}
                              type="button"
                              onClick={() => setBaseUrl(preset.url)}
                              className="rounded border border-line bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-muted hover:border-primary-line-strong hover:text-primary-strong"
                            >
                              {preset.label}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>

                    <div className="space-y-1.5">
                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">API Key</span>
                        <input
                          type="password"
                          autoComplete="new-password"
                          disabled={clearSavedKey}
                          value={apiKeyInput}
                          onChange={(e) => setApiKeyInput(e.target.value)}
                          onBlur={() => {
                            if (
                              (formMode === 'create' || formMode === 'edit') &&
                              apiKeyInput.trim() &&
                              (!isCompatibleKind(kind) || baseUrl.trim())
                            ) {
                              void fetchFormModels({ mode: formMode, refresh: true })
                            }
                          }}
                          placeholder={
                            formMode === 'edit' && editingProvider?.has_key
                              ? `Saved (${editingProvider.api_key_masked}) — leave blank to keep`
                              : 'Paste API key (optional for keyless Ollama)'
                          }
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 font-mono text-sm focus:border-primary-focus focus:outline-none disabled:bg-surface-muted"
                        />
                      </label>
                      {formMode === 'edit' && editingProvider?.has_key && (
                        <label className="inline-flex items-center gap-2 text-xs text-ink-muted">
                          <input
                            type="checkbox"
                            checked={clearSavedKey}
                            onChange={(e) => {
                              setClearSavedKey(e.target.checked)
                              if (e.target.checked) setApiKeyInput('')
                            }}
                            className="rounded border-line-strong"
                          />
                          Clear saved key ({editingProvider.api_key_masked})
                        </label>
                      )}
                    </div>

                    <div className="space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-sm font-medium text-ink-secondary">Extra Headers</span>
                        <button
                          type="button"
                          onClick={() => setHeaders((prev) => [...prev, { key: '', value: '' }])}
                          className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
                        >
                          <Plus className="h-3 w-3" />
                          Add Header
                        </button>
                      </div>
                      {headers.map((row, idx) => (
                        <div key={idx} className="flex items-center gap-2">
                          <input
                            type="text"
                            aria-label={`Header name ${idx + 1}`}
                            value={row.key}
                            onChange={(e) =>
                              setHeaders((prev) =>
                                prev.map((item, i) =>
                                  i === idx ? { ...item, key: e.target.value } : item,
                                ),
                              )
                            }
                            placeholder="Header name"
                            className="w-1/2 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs"
                          />
                          <input
                            type="text"
                            aria-label={`Header value ${idx + 1}`}
                            value={row.value}
                            onChange={(e) =>
                              setHeaders((prev) =>
                                prev.map((item, i) =>
                                  i === idx ? { ...item, value: e.target.value } : item,
                                ),
                              )
                            }
                            placeholder="Value"
                            className="w-1/2 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs"
                          />
                          <button
                            type="button"
                            aria-label={`Remove header ${idx + 1}`}
                            onClick={() =>
                              setHeaders((prev) => prev.filter((_, i) => i !== idx))
                            }
                            className="rounded p-1.5 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ))}
                    </div>

                    <div className="flex items-center justify-between pt-1">
                      <label className="inline-flex items-center gap-2.5 text-sm font-medium text-ink-secondary">
                        <Switch.Root
                          checked={isEnabled}
                          onCheckedChange={setIsEnabled}
                          className="relative inline-flex h-5 w-9 shrink-0 items-center rounded-full bg-surface-active transition data-[checked]:bg-primary-solid"
                        >
                          <Switch.Thumb className="inline-block h-3.5 w-3.5 translate-x-0.5 rounded-full bg-on-accent shadow transition data-[checked]:translate-x-[18px]" />
                        </Switch.Root>
                        Enabled
                      </label>

                      <button
                        type="submit"
                        disabled={savingProvider}
                        className="rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                      >
                        {savingProvider ? 'Saving…' : 'Save Provider'}
                      </button>
                    </div>
                  </form>
                )}

                {loadingProviders ? (
                  <p className="py-6 text-center text-sm text-ink-subtle">Loading providers…</p>
                ) : providers.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-line-strong p-8 text-center text-sm text-ink-subtle">
                    No providers configured yet. Add an LLM provider to start chatting.
                  </div>
                ) : (
                  <ul className="space-y-2.5">
                    {providers.map((provider) => {
                      const testRes = testResults[provider.id]
                      return (
                        <li
                          key={provider.id}
                          data-testid={`provider-card-${provider.id}`}
                          className="rounded-xl border border-line bg-surface p-4 shadow-xs"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-3">
                            <div className="min-w-0 space-y-1">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="font-semibold text-ink">
                                  {provider.name}
                                </span>
                                <span className="rounded-full bg-surface-muted px-2 py-0.5 text-[11px] font-medium text-ink-secondary">
                                  {KIND_BADGE_LABELS[provider.kind]}
                                </span>
                                <span className="font-mono text-xs text-ink-faint">
                                  {provider.id}
                                </span>
                              </div>
                              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-subtle">
                                <span className="font-mono">
                                  {provider.has_key && provider.api_key_masked
                                    ? provider.api_key_masked
                                    : 'No key'}
                                </span>
                                {provider.default_model && (
                                  <span className="rounded bg-primary-soft px-1.5 py-0.5 font-mono text-[11px] text-primary-strong">
                                    {provider.default_model}
                                  </span>
                                )}
                                {provider.base_url && (
                                  <span className="truncate font-mono text-[11px] text-ink-faint">
                                    {provider.base_url}
                                  </span>
                                )}
                              </div>
                            </div>

                            <div className="flex flex-wrap items-center gap-1.5">
                              <Switch.Root
                                aria-label={`Enable ${provider.name}`}
                                checked={provider.is_enabled}
                                disabled={busyId === provider.id}
                                onCheckedChange={(checked) =>
                                  void handleToggleEnabled(provider, checked)
                                }
                                className="relative mr-1 inline-flex h-5 w-9 shrink-0 items-center rounded-full bg-surface-active transition data-[checked]:bg-primary-solid disabled:opacity-50"
                              >
                                <Switch.Thumb className="inline-block h-3.5 w-3.5 translate-x-0.5 rounded-full bg-on-accent shadow transition data-[checked]:translate-x-[18px]" />
                              </Switch.Root>

                              <button
                                type="button"
                                disabled={testingId === provider.id}
                                onClick={() => void handleTestProvider(provider)}
                                className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
                              >
                                <FlaskConical className="h-3.5 w-3.5" />
                                {testingId === provider.id ? 'Testing…' : 'Test'}
                              </button>

                              <button
                                type="button"
                                onClick={() => openEditForm(provider)}
                                className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
                              >
                                <Pencil className="h-3.5 w-3.5" />
                                Edit
                              </button>

                              {confirmDeleteId === provider.id ? (
                                <>
                                  <button
                                    type="button"
                                    disabled={busyId === provider.id}
                                    onClick={() => void handleDeleteProvider(provider.id)}
                                    className="rounded-md bg-danger px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-danger-hover disabled:opacity-50"
                                  >
                                    Confirm Delete
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setConfirmDeleteId(null)}
                                    className="rounded-md border border-line bg-surface px-2 py-1 text-xs font-medium text-ink-muted hover:bg-surface-subtle"
                                  >
                                    Cancel
                                  </button>
                                </>
                              ) : (
                                <button
                                  type="button"
                                  aria-label={`Delete ${provider.name}`}
                                  onClick={() => setConfirmDeleteId(provider.id)}
                                  className="inline-flex items-center gap-1 rounded-md border border-danger-line bg-danger-soft px-2 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft-hover"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                  Delete
                                </button>
                              )}
                            </div>
                          </div>

                          {testRes && (
                            <div
                              role={testRes.ok ? 'status' : 'alert'}
                              className={`mt-2.5 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
                                testRes.ok
                                  ? 'border-success-line bg-success-soft text-success-text-deep'
                                  : 'border-danger-line bg-danger-soft text-danger-text-deep'
                              }`}
                            >
                              {testRes.ok && (
                                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                              )}
                              <span>
                                {testRes.ok
                                  ? `${testRes.detail}${testRes.latency_ms !== null ? ` (${testRes.latency_ms} ms)` : ''}`
                                  : `${testRes.error?.code ? `${testRes.error.code}: ` : ''}${testRes.detail}`}
                              </span>
                            </div>
                          )}
                        </li>
                      )
                    })}
                  </ul>
                )}
              </Tabs.Panel>

              <Tabs.Panel
                value="search"
                className="flex-1 space-y-4 overflow-y-auto px-6 py-5"
              >
                {searchError && (
                  <FeedbackBanner
                    tone="error"
                    message={searchError}
                    onDismiss={() => setSearchError(null)}
                  />
                )}
                {searchNotice && (
                  <FeedbackBanner
                    tone="success"
                    message={searchNotice}
                    onDismiss={() => setSearchNotice(null)}
                  />
                )}

                {loadingSearch ? (
                  <p className="py-6 text-center text-sm text-ink-subtle">
                    Loading search settings…
                  </p>
                ) : (
                  <form onSubmit={(e) => void handleSaveSearch(e)} className="space-y-4">
                    <div className="rounded-xl border border-line bg-surface-subtle/70 px-4 py-3 text-xs text-ink-muted">
                      Current saved key:{' '}
                      <span className="font-mono font-semibold text-ink">
                        {searchSettings?.has_key && searchSettings.api_key_masked
                          ? searchSettings.api_key_masked
                          : 'No key saved'}
                      </span>
                    </div>

                    <div className="grid gap-4 sm:grid-cols-2">
                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">Search Provider</span>
                        <select
                          aria-label="Search Provider"
                          value={searchProvider}
                          onChange={(e) => {
                            setSearchProvider(e.target.value as SearchProvider)
                            setSearchTestResult(null)
                          }}
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                        >
                          {SEARCH_PROVIDER_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">
                          Base URL <span className="font-normal text-ink-faint">(optional)</span>
                        </span>
                        <input
                          type="url"
                          value={searchBaseUrl}
                          onChange={(e) => {
                            setSearchBaseUrl(e.target.value)
                            setSearchTestResult(null)
                          }}
                          placeholder="Default provider endpoint"
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 font-mono text-sm focus:border-primary-focus focus:outline-none"
                        />
                      </label>
                    </div>

                    <label className="block text-sm">
                      <span className="font-medium text-ink-secondary">Search API Key</span>
                      <input
                        type="password"
                        autoComplete="new-password"
                        value={searchApiKeyInput}
                        onChange={(e) => {
                          setSearchApiKeyInput(e.target.value)
                          setSearchTestResult(null)
                        }}
                        placeholder={
                          searchSettings?.has_key
                            ? `Saved (${searchSettings.api_key_masked}) — leave blank to keep`
                            : 'Paste search API key'
                        }
                        className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 font-mono text-sm focus:border-primary-focus focus:outline-none"
                      />
                    </label>

                    <label className="flex items-start gap-2.5 rounded-lg border border-line bg-surface-subtle/70 p-3 text-xs text-ink-secondary">
                      <Switch.Root
                        aria-label="Enable DuckDuckGo fallback when primary search fails or is unconfigured"
                        checked={searchFallbackEnabled}
                        onCheckedChange={setSearchFallbackEnabled}
                        className="relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full bg-surface-active transition data-[checked]:bg-primary-solid"
                      >
                        <Switch.Thumb className="inline-block h-3.5 w-3.5 translate-x-0.5 rounded-full bg-on-accent shadow transition data-[checked]:translate-x-[18px]" />
                      </Switch.Root>
                      <span>
                        <span className="block font-medium text-ink-soft">
                          Enable DuckDuckGo fallback when primary search fails or is unconfigured
                        </span>
                        <span className="text-ink-subtle">
                          Uses zero-key HTML search only when the primary provider returns an error or has no API key saved.
                        </span>
                      </span>
                    </label>

                    <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
                      <label className="inline-flex items-center gap-2.5 text-sm font-medium text-ink-secondary">
                        <Switch.Root
                          checked={searchEnabled}
                          onCheckedChange={setSearchEnabled}
                          className="relative inline-flex h-5 w-9 shrink-0 items-center rounded-full bg-surface-active transition data-[checked]:bg-primary-solid"
                        >
                          <Switch.Thumb className="inline-block h-3.5 w-3.5 translate-x-0.5 rounded-full bg-on-accent shadow transition data-[checked]:translate-x-[18px]" />
                        </Switch.Root>
                        Enabled
                      </label>

                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          disabled={testingSearch || savingSearch}
                          onClick={() => void handleTestSearch()}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-2 text-sm font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
                        >
                          <FlaskConical className="h-4 w-4" />
                          {testingSearch ? 'Testing…' : 'Test Search'}
                        </button>
                        {searchSettings?.has_key && (
                          <button
                            type="button"
                            disabled={savingSearch}
                            onClick={() => void handleClearSearchKey()}
                            className="rounded-lg border border-danger-line bg-danger-soft px-3 py-2 text-sm font-medium text-danger-text-strong hover:bg-danger-soft-hover disabled:opacity-50"
                          >
                            Clear Saved Key
                          </button>
                        )}
                        <button
                          type="submit"
                          disabled={savingSearch}
                          className="rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                        >
                          {savingSearch ? 'Saving…' : 'Save Search Settings'}
                        </button>
                      </div>
                    </div>

                    {searchTestResult && (
                      <div
                        role={searchTestResult.ok ? 'status' : 'alert'}
                        className={`flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
                          searchTestResult.ok
                            ? 'border-success-line bg-success-soft text-success-text-deep'
                            : 'border-danger-line bg-danger-soft text-danger-text-deep'
                        }`}
                      >
                        {searchTestResult.ok && (
                          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        )}
                        <span>
                          {searchTestResult.ok
                            ? `${searchTestResult.detail}${searchTestResult.latency_ms !== null ? ` (${searchTestResult.latency_ms} ms)` : ''}`
                            : `${searchTestResult.error?.code ? `${searchTestResult.error.code}: ` : ''}${searchTestResult.detail}`}
                        </span>
                      </div>
                    )}
                  </form>
                )}
              </Tabs.Panel>

              <Tabs.Panel
                value="side-questions"
                className="flex-1 space-y-4 overflow-y-auto px-6 py-5"
              >
                {sideTitleError && (
                  <FeedbackBanner
                    tone="error"
                    message={sideTitleError}
                    onDismiss={() => setSideTitleError(null)}
                  />
                )}
                {sideTitleNotice && (
                  <FeedbackBanner
                    tone="success"
                    message={sideTitleNotice}
                    onDismiss={() => setSideTitleNotice(null)}
                  />
                )}

                {loadingSideTitle ? (
                  <p className="py-6 text-center text-sm text-ink-subtle">
                    Loading side-question title settings…
                  </p>
                ) : (
                  <form onSubmit={(e) => void handleSaveSideTitle(e)} className="space-y-4">
                    <div className="rounded-xl border border-line bg-surface-subtle/70 px-4 py-3 text-xs text-ink-muted">
                      <p className="font-medium text-ink-secondary">Optional title helper</p>
                      <p className="mt-1">
                        Uses a separate provider and model to name new Side Question detours. When unset or
                        unavailable, titles are derived from the question with no model call.
                      </p>
                      <p className="mt-2">
                        Current:{' '}
                        <span className="font-mono text-ink">
                          {sideTitleSettings?.configured
                            ? `${sideTitleSettings.provider_id} / ${sideTitleSettings.model_id}`
                            : 'Not configured (derive from question)'}
                        </span>
                      </p>
                    </div>

                    <div className="grid gap-4 sm:grid-cols-2">
                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">Title provider</span>
                        <select
                          aria-label="Side question title provider"
                          value={sideTitleProviderId}
                          onChange={(e) => {
                            const nextId = e.target.value
                            setSideTitleProviderId(nextId)
                            if (!nextId) {
                              setSideTitleModelId('')
                              return
                            }
                            const provider = providers.find((item) => item.id === nextId)
                            if (!sideTitleModelId.trim() && provider?.default_model) {
                              setSideTitleModelId(provider.default_model)
                            }
                          }}
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                        >
                          <option value="">None (derive from question)</option>
                          {providers.map((provider) => (
                            <option key={provider.id} value={provider.id}>
                              {provider.name} ({provider.id})
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">Title model</span>
                        <input
                          aria-label="Side question title model"
                          value={sideTitleModelId}
                          disabled={!sideTitleProviderId}
                          onChange={(e) => setSideTitleModelId(e.target.value)}
                          placeholder={
                            sideTitleProviderId
                              ? 'Leave blank to derive titles from the question'
                              : 'Select a provider first'
                          }
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 font-mono text-sm focus:border-primary-focus focus:outline-none disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-ink-faint"
                        />
                      </label>
                    </div>

                    <div className="flex justify-end pt-1">
                      <button
                        type="submit"
                        disabled={savingSideTitle}
                        className="rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                      >
                        {savingSideTitle ? 'Saving…' : 'Save Title Settings'}
                      </button>
                    </div>
                  </form>
                )}
              </Tabs.Panel>

              <Tabs.Panel
                value="policy"
                data-testid="policy-panel"
                className="flex-1 space-y-4 overflow-y-auto px-6 py-5"
              >
                {policyError && (
                  <FeedbackBanner
                    tone="error"
                    message={policyError}
                    onDismiss={() => setPolicyError(null)}
                  />
                )}
                {policyNotice && (
                  <FeedbackBanner
                    tone="success"
                    message={policyNotice}
                    onDismiss={() => setPolicyNotice(null)}
                  />
                )}
                {loadingPolicy ? (
                  <p className="py-6 text-center text-sm text-ink-subtle">
                    Loading application policy…
                  </p>
                ) : policy ? (
                  <form onSubmit={(e) => void handleSavePolicy(e)} className="space-y-4">
                    <div className="rounded-xl border border-line bg-surface-subtle/70 px-4 py-3 text-xs text-ink-muted">
                      <p className="font-medium text-ink-secondary">Editable behavior policy</p>
                      <p className="mt-1">
                        Tune response ranges, the study-time interval cap, and context compaction
                        thresholds in one place without editing feature literals.
                      </p>
                    </div>

                    <fieldset className="space-y-3 rounded-xl border border-line bg-surface p-4">
                      <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                        Response pacing
                      </legend>
                      <div className="grid gap-3 sm:grid-cols-3">
                        <label className="block text-sm">
                          <span className="font-medium text-ink-secondary">Ordinary answer min words</span>
                          <input
                            type="number"
                            min={1}
                            max={10000}
                            value={policy.response.ordinary_answer.min_words}
                            onChange={(e) =>
                              setPolicy({
                                ...policy,
                                response: {
                                  ...policy.response,
                                  ordinary_answer: {
                                    ...policy.response.ordinary_answer,
                                    min_words: Number(e.target.value),
                                  },
                                },
                              })
                            }
                            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-ink-secondary">Ordinary answer max words</span>
                          <input
                            type="number"
                            min={1}
                            max={10000}
                            value={policy.response.ordinary_answer.max_words}
                            onChange={(e) =>
                              setPolicy({
                                ...policy,
                                response: {
                                  ...policy.response,
                                  ordinary_answer: {
                                    ...policy.response.ordinary_answer,
                                    max_words: Number(e.target.value),
                                  },
                                },
                              })
                            }
                            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-ink-secondary">Worked example max words</span>
                          <input
                            type="number"
                            min={1}
                            max={10000}
                            value={policy.response.worked_example.max_words}
                            onChange={(e) =>
                              setPolicy({
                                ...policy,
                                response: {
                                  ...policy.response,
                                  worked_example: { max_words: Number(e.target.value) },
                                },
                              })
                            }
                            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                      </div>
                    </fieldset>

                    <fieldset className="space-y-3 rounded-xl border border-line bg-surface p-4">
                      <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                        Study time
                      </legend>
                      <label className="block max-w-sm text-sm">
                        <span className="font-medium text-ink-secondary">
                          Max credited interval (seconds)
                        </span>
                        <input
                          type="number"
                          min={1}
                          max={86400}
                          step="any"
                          value={policy.study_time.max_credited_interval_seconds}
                          onChange={(e) =>
                            setPolicy({
                              ...policy,
                              study_time: {
                                max_credited_interval_seconds: Number(e.target.value),
                              },
                            })
                          }
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                        />
                      </label>
                    </fieldset>

                    <fieldset className="space-y-3 rounded-xl border border-line bg-surface p-4">
                      <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                        Context compaction
                      </legend>
                      <div className="grid gap-3 sm:grid-cols-3">
                        <label className="block text-sm">
                          <span className="font-medium text-ink-secondary">Trigger input tokens</span>
                          <input
                            type="number"
                            min={1000}
                            value={policy.compaction.trigger_input_tokens}
                            onChange={(e) =>
                              setPolicy({
                                ...policy,
                                compaction: {
                                  ...policy.compaction,
                                  trigger_input_tokens: Number(e.target.value),
                                },
                              })
                            }
                            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-ink-secondary">Reserved output tokens</span>
                          <input
                            type="number"
                            min={128}
                            value={policy.compaction.reserved_output_tokens}
                            onChange={(e) =>
                              setPolicy({
                                ...policy,
                                compaction: {
                                  ...policy.compaction,
                                  reserved_output_tokens: Number(e.target.value),
                                },
                              })
                            }
                            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-ink-secondary">Keep recent turns</span>
                          <input
                            type="number"
                            min={0}
                            max={50}
                            value={policy.compaction.keep_recent_turns}
                            onChange={(e) =>
                              setPolicy({
                                ...policy,
                                compaction: {
                                  ...policy.compaction,
                                  keep_recent_turns: Number(e.target.value),
                                },
                              })
                            }
                            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-ink-secondary">Summary max tokens</span>
                          <input
                            type="number"
                            min={1}
                            value={policy.compaction.summary_max_tokens}
                            onChange={(e) =>
                              setPolicy({
                                ...policy,
                                compaction: {
                                  ...policy.compaction,
                                  summary_max_tokens: Number(e.target.value),
                                },
                              })
                            }
                            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                      </div>
                    </fieldset>

                    <div className="flex justify-end">
                      <button
                        type="submit"
                        disabled={savingPolicy}
                        className="rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                      >
                        {savingPolicy ? 'Saving…' : 'Save Policy'}
                      </button>
                    </div>
                  </form>
                ) : (
                  <p className="py-6 text-center text-sm text-ink-subtle">
                    Application policy is unavailable.
                  </p>
                )}
              </Tabs.Panel>

              <Tabs.Panel
                value="appearance"
                className="min-w-0 flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-6"
              >
                <div className="space-y-1">
                  <h3 className="text-sm font-semibold text-ink">Color theme</h3>
                  <p className="text-xs text-ink-subtle">
                    Choose how the workbench looks. Your selection applies instantly and is saved in this browser.
                  </p>
                </div>

                <fieldset className="space-y-2.5">
                  <legend className="sr-only">Color theme</legend>
                  <div className="grid gap-3 sm:grid-cols-2">
                    {THEMES.map((option) => {
                      const selected = activeTheme === option.id
                      return (
                        <label
                          key={option.id}
                          className={`group relative flex cursor-pointer flex-col gap-3 rounded-xl border p-3.5 transition focus-within:ring-2 focus-within:ring-primary-focus focus-within:ring-offset-2 focus-within:ring-offset-surface ${
                            selected
                              ? 'border-primary-line-strong bg-primary-soft/40 ring-1 ring-primary-line'
                              : 'border-line bg-surface hover:border-line-strong hover:bg-surface-subtle/60'
                          }`}
                        >
                          <input
                            type="radio"
                            name="workbench-theme"
                            value={option.id}
                            checked={selected}
                            onChange={() => handleThemeChange(option.id)}
                            aria-labelledby={`theme-name-${option.id}`}
                            aria-describedby={`theme-description-${option.id}`}
                            className="sr-only"
                          />
                          <span className="flex items-start justify-between gap-2">
                            <span className="min-w-0">
                              <span
                                id={`theme-name-${option.id}`}
                                className="block text-sm font-semibold text-ink"
                              >
                                {option.name}
                              </span>
                              <span
                                id={`theme-description-${option.id}`}
                                className="mt-0.5 block text-xs leading-relaxed text-ink-subtle"
                              >
                                {option.description}
                              </span>
                            </span>
                            <span
                              aria-hidden="true"
                              className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                                selected
                                  ? 'border-primary-solid bg-primary-solid text-on-accent'
                                  : 'border-line-strong bg-surface'
                              }`}
                            >
                              {selected && <Check className="h-2.5 w-2.5" strokeWidth={3} />}
                            </span>
                          </span>

                          <div
                            data-theme={option.id}
                            aria-hidden="true"
                            className="overflow-hidden rounded-lg border border-line bg-canvas"
                          >
                            <div className="flex items-center gap-1.5 border-b border-line bg-surface px-2.5 py-2">
                              <span className="h-2.5 w-2.5 rounded-full bg-primary-solid" />
                              <span className="h-2.5 w-2.5 rounded-full bg-secondary" />
                              <span className="h-2.5 w-2.5 rounded-full bg-info" />
                              <span className="ml-auto h-2 w-12 rounded-full bg-surface-muted" />
                            </div>
                            <div className="space-y-1.5 p-2.5">
                              <div className="flex items-center gap-2">
                                <span className="h-4 w-4 rounded-md bg-primary-soft ring-1 ring-inset ring-primary-line" />
                                <span className="h-1.5 w-20 rounded-full bg-ink" />
                                <span className="ml-auto h-3 w-10 rounded-full bg-success-soft ring-1 ring-inset ring-success-line" />
                              </div>
                              <div className="flex items-center gap-1.5">
                                <span className="h-1.5 w-24 rounded-full bg-ink-subtle" />
                                <span className="ml-auto h-3 w-8 rounded-full bg-warning-soft ring-1 ring-inset ring-warning-line" />
                                <span className="h-3 w-8 rounded-full bg-danger-soft ring-1 ring-inset ring-danger-line" />
                              </div>
                              <div className="flex items-center gap-1.5 pt-0.5">
                                <span className="h-3 w-12 rounded-md bg-primary-solid" />
                                <span className="h-3 w-9 rounded-md border border-line bg-surface-elevated" />
                                <span className="ml-auto h-2 w-2 rounded-full bg-secondary" />
                              </div>
                            </div>
                          </div>
                        </label>
                      )
                    })}
                  </div>
                </fieldset>

                <p className="rounded-lg border border-line bg-surface-subtle/70 px-3 py-2 text-xs text-ink-subtle">
                  Theme choice is stored locally on this device. It does not change your Subjects, data, or provider settings.
                </p>
              </Tabs.Panel>
            </Tabs.Root>

            <div className="flex justify-end border-t border-line bg-surface-subtle/70 px-6 py-3">
              <Dialog.Close className="rounded-lg border border-line-strong bg-surface px-4 py-1.5 text-sm font-medium text-ink-secondary hover:bg-surface-subtle">
                Done
              </Dialog.Close>
            </div>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
