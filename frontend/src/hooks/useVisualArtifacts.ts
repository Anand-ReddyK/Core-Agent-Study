import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import type { VisualArtifactResponse } from '../api/types'

export function useVisualArtifacts(
  subjectId: string,
  enabled: boolean,
  query = '',
  onError?: (err: unknown) => void,
) {
  const [artifacts, setArtifacts] = useState<VisualArtifactResponse[]>([])
  const onErrorRef = useRef(onError)
  onErrorRef.current = onError

  useEffect(() => {
    if (!enabled) {
      setArtifacts([])
      return
    }
    const controller = new AbortController()
    const trimmedQuery = query.trim()
    api.visualArtifacts
      .list(subjectId, trimmedQuery ? { q: trimmedQuery } : {}, controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) setArtifacts(items)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setArtifacts([])
        onErrorRef.current?.(err)
      })
    return () => controller.abort()
  }, [enabled, subjectId, query])

  return { artifacts, setArtifacts }
}
