export const THEME_IDS = ['default', 'dark', 'forest', 'amethyst'] as const

export type ThemeId = (typeof THEME_IDS)[number]

export interface ThemeOption {
  id: ThemeId
  name: string
  description: string
}

export const DEFAULT_THEME: ThemeId = 'default'

export const THEME_STORAGE_KEY = 'core-study-theme'

export const THEMES: readonly ThemeOption[] = [
  {
    id: 'default',
    name: 'Default',
    description: 'The original light slate and indigo workbench palette.',
  },
  {
    id: 'dark',
    name: 'Dark',
    description: 'A true dark workspace with lifted surfaces and crisp light ink.',
  },
  {
    id: 'forest',
    name: 'Forest',
    description: 'Deep pine green with sage paper surfaces and a lake-blue accent.',
  },
  {
    id: 'amethyst',
    name: 'Amethyst',
    description: 'Violet accents over soft lavender surfaces with a berry highlight.',
  },
]

const VALID_THEME_IDS = new Set<string>(THEME_IDS)

export function normalizeThemeId(value: string | null | undefined): ThemeId {
  if (value && VALID_THEME_IDS.has(value)) {
    return value as ThemeId
  }
  return DEFAULT_THEME
}

function browserStorage(): Storage | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null
    return window.localStorage
  } catch {
    return null
  }
}

export function readStoredTheme(storage: Storage | null = browserStorage()): ThemeId {
  if (!storage) return DEFAULT_THEME
  try {
    return normalizeThemeId(storage.getItem(THEME_STORAGE_KEY))
  } catch {
    return DEFAULT_THEME
  }
}

export function persistTheme(
  theme: ThemeId,
  storage: Storage | null = browserStorage(),
): void {
  if (!storage) return
  try {
    storage.setItem(THEME_STORAGE_KEY, normalizeThemeId(theme))
  } catch {
    // Storage can be unavailable in private or restricted browser contexts.
  }
}

export function applyTheme(
  theme: ThemeId,
  root: HTMLElement | null = typeof document !== 'undefined'
    ? document.documentElement
    : null,
): void {
  if (!root) return
  root.dataset.theme = normalizeThemeId(theme)
}
