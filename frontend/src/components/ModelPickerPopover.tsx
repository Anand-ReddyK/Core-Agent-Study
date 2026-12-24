import { useCallback, useEffect, useMemo, useState } from 'react'
import { Popover } from '@base-ui/react/popover'
import {
  Check,
  ChevronDown,
  Plus,
  RefreshCw,
  Search,
  Settings,
  Trash2,
} from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import type {
  DiscoveryStatus,
  ProviderModelOut,
  ProviderModelsResponse,
  ProviderOut,
} from '../api/runtimeTypes'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface ModelPickerPopoverProps {
  providers: ProviderOut[]
  providersVersion?: number
  selectedProviderId: string | null
  selectedModelId: string | null
  disabled?: boolean
  onSelect: (providerId: string, modelId: string) => void
  onOpenSettings?: () => void
}

function discoveryBadgeClass(status: DiscoveryStatus): string {
  switch (status) {
    case 'ok':
      return 'bg-success-soft text-success-text-strong ring-1 ring-inset ring-success-line'
    case 'cached':
      return 'bg-surface-muted text-ink-muted ring-1 ring-inset ring-line'
    case 'unsupported':
      return 'bg-warning-soft text-warning-text-strong ring-1 ring-inset ring-warning-line'
    case 'error':
      return 'bg-danger-soft text-danger-text-strong ring-1 ring-inset ring-danger-line'
  }
}

export function ModelPickerPopover({
  providers,
  providersVersion = 0,
  selectedProviderId,
  selectedModelId,
  disabled = false,
  onSelect,
  onOpenSettings,
}: ModelPickerPopoverProps) {
  const enabledProviders = useMemo(
    () => providers.filter((p) => p.is_enabled),
    [providers],
  )
  const [open, setOpen] = useState(false)
  const [activeProviderId, setActiveProviderId] = useState<string | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const [modelsByProvider, setModelsByProvider] = useState<
    Record<string, ProviderModelsResponse>
  >({})
  const [loadingProviderId, setLoadingProviderId] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [manualModelId, setManualModelId] = useState('')
  const [addingManual, setAddingManual] = useState(false)

  const selectedProvider = selectedProviderId
    ? providers.find((p) => p.id === selectedProviderId) ?? null
    : null
  const activeLabel =
    selectedProvider && selectedModelId
      ? `${selectedProvider.name} · ${selectedModelId}`
      : selectedModelId
        ? selectedModelId
        : null

  const fetchModels = useCallback(
    async (providerId: string, refresh = false, signal?: AbortSignal) => {
      if (refresh) setRefreshing(true)
      else setLoadingProviderId(providerId)
      setErrorMsg(null)
      try {
        const res = await api.providers.listModels(providerId, { refresh, signal })
        setModelsByProvider((prev) => ({ ...prev, [providerId]: res }))
      } catch (err) {
        if (signal?.aborted) return
        if (err instanceof ApiError && err.code) {
          setErrorMsg(`${err.code}: ${err.detail}`)
        } else {
          setErrorMsg(getErrorMessage(err))
        }
      } finally {
        if (!signal?.aborted) {
          setLoadingProviderId((curr) => (curr === providerId ? null : curr))
          if (refresh) setRefreshing(false)
        }
      }
    },
    [],
  )

  useEffect(() => {
    setModelsByProvider({})
  }, [providersVersion])

  useEffect(() => {
    if (!open) return
    const nextProviderId =
      enabledProviders.find((p) => p.id === selectedProviderId)?.id ??
      enabledProviders[0]?.id ??
      null
    setActiveProviderId(nextProviderId)
    setSearchQuery('')
    setErrorMsg(null)
    setManualModelId('')
  }, [open, enabledProviders, selectedProviderId])

  useEffect(() => {
    if (!open || !activeProviderId) return
    if (modelsByProvider[activeProviderId]) return
    const controller = new AbortController()
    void fetchModels(activeProviderId, false, controller.signal)
    return () => controller.abort()
  }, [open, activeProviderId, modelsByProvider, fetchModels])

  const activeResponse = activeProviderId
    ? modelsByProvider[activeProviderId] ?? null
    : null
  const activeModels: ProviderModelOut[] = activeResponse?.models ?? []

  const filteredModels = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return activeModels
    return activeModels.filter(
      (m) =>
        m.model_id.toLowerCase().includes(q) ||
        (m.display_name ?? '').toLowerCase().includes(q),
    )
  }, [activeModels, searchQuery])

  const handleAddManualModel = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!activeProviderId) return
    const trimmed = manualModelId.trim()
    if (!trimmed) return
    setAddingManual(true)
    setErrorMsg(null)
    try {
      const added = await api.providers.addModel(activeProviderId, {
        model_id: trimmed,
        display_name: trimmed,
      })
      setModelsByProvider((prev) => {
        const curr = prev[activeProviderId]
        const nextModels = curr
          ? [
              ...curr.models.filter((m) => m.model_id !== added.model_id),
              added,
            ]
          : [added]
        return {
          ...prev,
          [activeProviderId]: {
            provider_id: activeProviderId,
            models: nextModels,
            discovered_count: nextModels.filter((m) => m.source === 'discovered').length,
            manual_count: nextModels.filter((m) => m.source === 'manual').length,
            discovery_status: curr?.discovery_status ?? 'cached',
            error: curr?.error ?? null,
            fetched_at: added.fetched_at,
          },
        }
      })
      setManualModelId('')
    } catch (err) {
      setErrorMsg(getErrorMessage(err))
    } finally {
      setAddingManual(false)
    }
  }

  const handleDeleteManualModel = async (modelId: string) => {
    if (!activeProviderId) return
    setErrorMsg(null)
    try {
      await api.providers.deleteModel(activeProviderId, modelId)
      setModelsByProvider((prev) => {
        const curr = prev[activeProviderId]
        if (!curr) return prev
        const nextModels = curr.models.filter(
          (m) => !(m.model_id === modelId && m.source === 'manual'),
        )
        return {
          ...prev,
          [activeProviderId]: {
            ...curr,
            models: nextModels,
            manual_count: nextModels.filter((m) => m.source === 'manual').length,
          },
        }
      })
    } catch (err) {
      setErrorMsg(getErrorMessage(err))
    }
  }

  const handlePick = (providerId: string, modelId: string) => {
    onSelect(providerId, modelId)
    setOpen(false)
  }

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger
        disabled={disabled}
        aria-label={activeLabel ? `Select model: ${activeLabel}` : 'Select model'}
        className="inline-flex max-w-[260px] items-center gap-1.5 rounded-lg border border-line bg-surface-subtle px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-line-strong hover:bg-surface-muted disabled:opacity-50"
      >
        <span className="truncate">{activeLabel ?? 'Select model'}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
      </Popover.Trigger>

      <Popover.Portal>
        <Popover.Positioner side="top" align="start" sideOffset={8} className="z-50">
          <Popover.Popup className="w-[460px] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-line bg-surface shadow-2xl outline-none">
            {enabledProviders.length === 0 ? (
              <div className="space-y-3 p-5 text-center">
                <p className="text-sm font-medium text-ink-soft">
                  No enabled LLM providers
                </p>
                <p className="text-xs text-ink-subtle">
                  Add and enable a provider in Settings to discover and select models.
                </p>
                {onOpenSettings && (
                  <button
                    type="button"
                    onClick={() => {
                      setOpen(false)
                      onOpenSettings()
                    }}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
                  >
                    <Settings className="h-3.5 w-3.5" />
                    Open Settings
                  </button>
                )}
              </div>
            ) : (
              <div className="flex h-[340px]">
                {/* Left scrollable provider sidebar */}
                <div
                  aria-label="Providers"
                  className="w-36 shrink-0 overflow-y-auto border-r border-line bg-surface-subtle p-1.5"
                >
                  <ul className="space-y-0.5">
                    {enabledProviders.map((provider) => {
                      const isActive = provider.id === activeProviderId
                      return (
                        <li key={provider.id}>
                          <button
                            type="button"
                            aria-current={isActive ? 'true' : undefined}
                            onClick={() => {
                              setActiveProviderId(provider.id)
                              setErrorMsg(null)
                            }}
                            className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-xs font-medium transition ${
                              isActive
                                ? 'bg-primary-solid text-on-accent'
                                : 'text-ink-secondary hover:bg-surface-strong/70'
                            }`}
                          >
                            <span className="truncate">{provider.name}</span>
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                </div>

                {/* Right pane: search + models + manual add */}
                <div className="flex min-w-0 flex-1 flex-col">
                  {/* Top model search input */}
                  <div className="flex items-center gap-2 border-b border-line px-3 py-2">
                    <Search className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
                    <input
                      type="search"
                      aria-label="Search models"
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      placeholder="Search models…"
                      className="min-w-0 flex-1 bg-transparent text-xs text-ink placeholder:text-ink-subtle focus:outline-none"
                    />
                  </div>

                  {/* Discovery status & refresh bar */}
                  <div className="flex items-center justify-between border-b border-line-subtle px-3 py-1.5 text-[11px] text-ink-subtle">
                    <div className="flex items-center gap-2">
                      {activeResponse ? (
                        <span
                          className={`rounded-full px-1.5 py-0.5 font-medium ${discoveryBadgeClass(
                            activeResponse.discovery_status,
                          )}`}
                        >
                          {activeResponse.discovery_status}
                        </span>
                      ) : (
                        <span>Loading…</span>
                      )}
                      {activeResponse && (
                        <span>
                          {activeResponse.models.length}{' '}
                          {activeResponse.models.length === 1 ? 'model' : 'models'}
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      aria-label="Refresh models"
                      disabled={!activeProviderId || refreshing}
                      onClick={() =>
                        activeProviderId && void fetchModels(activeProviderId, true)
                      }
                      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-medium text-ink-muted hover:bg-surface-muted disabled:opacity-50"
                    >
                      <RefreshCw
                        className={`h-3 w-3 ${refreshing ? 'animate-spin' : ''}`}
                      />
                      Refresh
                    </button>
                  </div>

                  {/* Inline discovery errors (while keeping manual models visible) */}
                  {(errorMsg || activeResponse?.error) && (
                    <div className="px-3 pt-2">
                      <FeedbackBanner
                        tone="error"
                        message={
                          errorMsg ??
                          `${activeResponse?.error?.code}: ${activeResponse?.error?.message}`
                        }
                        onDismiss={errorMsg ? () => setErrorMsg(null) : undefined}
                      />
                    </div>
                  )}

                  {/* Scrollable model list */}
                  <div className="flex-1 overflow-y-auto p-1.5">
                    {loadingProviderId === activeProviderId && !activeResponse ? (
                      <p className="py-6 text-center text-xs text-ink-subtle">
                        Loading models…
                      </p>
                    ) : filteredModels.length === 0 ? (
                      <p className="py-6 text-center text-xs text-ink-faint">
                        {activeResponse?.discovery_status === 'unsupported'
                          ? 'Endpoint does not expose /models. Add a custom model ID below.'
                          : 'No matching models.'}
                      </p>
                    ) : (
                      <ul className="space-y-0.5">
                        {filteredModels.map((model) => {
                          const isSelected =
                            selectedProviderId === activeProviderId &&
                            selectedModelId === model.model_id
                          return (
                            <li
                              key={`${model.source}:${model.model_id}`}
                              className="flex items-center gap-1"
                            >
                              <button
                                type="button"
                                onClick={() =>
                                  activeProviderId &&
                                  handlePick(activeProviderId, model.model_id)
                                }
                                className={`flex min-w-0 flex-1 items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition ${
                                  isSelected
                                    ? 'bg-primary-soft font-medium text-primary-deep'
                                    : 'text-ink-secondary hover:bg-surface-muted'
                                }`}
                              >
                                <span className="flex min-w-0 flex-col">
                                  <span className="truncate">
                                    {model.display_name || model.model_id}
                                  </span>
                                  {model.display_name &&
                                    model.display_name !== model.model_id && (
                                      <span className="truncate font-mono text-[10px] text-ink-faint">
                                        {model.model_id}
                                      </span>
                                    )}
                                </span>
                                <span className="flex shrink-0 items-center gap-1.5">
                                  {model.source === 'manual' && (
                                    <span className="rounded bg-surface-muted px-1.5 py-0.5 text-[10px] font-medium text-ink-muted">
                                      manual
                                    </span>
                                  )}
                                  {isSelected && (
                                    <Check className="h-3.5 w-3.5 text-primary" />
                                  )}
                                </span>
                              </button>
                              {model.source === 'manual' && (
                                <button
                                  type="button"
                                  aria-label={`Remove ${model.model_id}`}
                                  onClick={() => void handleDeleteManualModel(model.model_id)}
                                  className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              )}
                            </li>
                          )
                        })}
                      </ul>
                    )}
                  </div>

                  {/* Manual model ID entry */}
                  <form
                    onSubmit={(e) => void handleAddManualModel(e)}
                    className="flex items-center gap-1.5 border-t border-line bg-surface-subtle px-2.5 py-2"
                  >
                    <input
                      type="text"
                      aria-label="Custom model ID"
                      value={manualModelId}
                      onChange={(e) => setManualModelId(e.target.value)}
                      placeholder="Add custom model ID…"
                      className="min-w-0 flex-1 rounded-md border border-line-strong bg-surface px-2 py-1 font-mono text-xs focus:border-primary-focus focus:outline-none"
                    />
                    <button
                      type="submit"
                      disabled={!manualModelId.trim() || addingManual}
                      className="inline-flex items-center gap-1 rounded-md bg-solid-neutral px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-solid-neutral-strong disabled:opacity-40"
                    >
                      <Plus className="h-3 w-3" />
                      Add
                    </button>
                  </form>
                </div>
              </div>
            )}
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  )
}
