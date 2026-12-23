import { useCallback, useLayoutEffect, useState } from 'react'
import {
  applyTheme,
  normalizeThemeId,
  persistTheme,
  readStoredTheme,
  type ThemeId,
} from './theme'

export function useThemePreference(): [ThemeId, (theme: ThemeId) => void] {
  const [theme, setThemeState] = useState<ThemeId>(() => readStoredTheme())

  useLayoutEffect(() => {
    applyTheme(theme)
  }, [theme])

  const setTheme = useCallback((next: ThemeId) => {
    const normalized = normalizeThemeId(next)
    applyTheme(normalized)
    persistTheme(normalized)
    setThemeState(normalized)
  }, [])

  return [theme, setTheme]
}
