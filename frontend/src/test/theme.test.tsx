import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { readFileSync } from 'node:fs'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import {
  DEFAULT_THEME,
  THEME_IDS,
  THEME_STORAGE_KEY,
  THEMES,
  normalizeThemeId,
  readStoredTheme,
} from '../theme/theme'
import { installRuntimeMockFetch } from './mockRuntimeApi'

const themesCss = readFileSync('src/theme/themes.css', 'utf8')

function themeTokenBlock(themeId: string): string {
  const marker = `[data-theme='${themeId}'] {`
  const start = themesCss.indexOf(marker)
  expect(start).toBeGreaterThanOrEqual(0)
  const end = themesCss.indexOf('\n}', start)
  expect(end).toBeGreaterThan(start)
  return themesCss.slice(start, end)
}

describe('Workbench theme system', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    window.localStorage.clear()
    delete document.documentElement.dataset.theme
    window.location.hash = '#/'
  })

  it('defines four distinct themes and complete semantic token coverage', () => {
    expect(THEMES.map((theme) => theme.id)).toEqual([...THEME_IDS])
    expect(THEME_IDS).toEqual(['default', 'dark', 'forest', 'amethyst'])
    expect(THEMES.map((theme) => theme.name)).toEqual([
      'Default',
      'Dark',
      'Forest',
      'Amethyst',
    ])
    expect(DEFAULT_THEME).toBe('default')
    expect(new Set(THEMES.map((theme) => theme.name)).size).toBe(THEMES.length)

    const requiredTokens = [
      '--wb-canvas',
      '--wb-surface',
      '--wb-surface-elevated',
      '--wb-surface-subtle',
      '--wb-surface-muted',
      '--wb-surface-strong',
      '--wb-ink',
      '--wb-ink-soft',
      '--wb-ink-muted',
      '--wb-ink-subtle',
      '--wb-border',
      '--wb-border-strong',
      '--wb-overlay',
      '--wb-focus',
      '--wb-primary',
      '--wb-primary-solid',
      '--wb-primary-soft',
      '--wb-primary-line',
      '--wb-primary-line-subtle',
      '--wb-secondary',
      '--wb-secondary-soft',
      '--wb-success',
      '--wb-success-soft',
      '--wb-success-line',
      '--wb-warning',
      '--wb-warning-soft',
      '--wb-warning-line',
      '--wb-danger',
      '--wb-danger-soft',
      '--wb-danger-line',
      '--wb-info',
      '--wb-info-soft',
      '--wb-info-line',
      '--wb-selection-bg',
      '--wb-scrollbar-thumb',
    ]

    for (const theme of THEMES) {
      const block = themeTokenBlock(theme.id)
      for (const token of requiredTokens) {
        expect(block, `${theme.id} should define ${token}`).toContain(`${token}:`)
      }
    }
    // Default keeps the incumbent palette values.
    const defaultBlock = themeTokenBlock('default')
    expect(defaultBlock).toContain('--wb-canvas: #f8fafc;')
    expect(defaultBlock).toContain('--wb-surface: #ffffff;')
    expect(defaultBlock).toContain('--wb-ink: #0f172a;')
    expect(defaultBlock).toContain('--wb-primary-solid: #4f46e5;')
    // Dark uses a genuine dark surface rather than an inverted filter.
    const darkBlock = themeTokenBlock('dark')
    expect(darkBlock).toContain('color-scheme: dark;')
    expect(darkBlock).toContain('--wb-canvas: #0b1120;')
    expect(darkBlock).toContain('--wb-surface: #111827;')
  })

  it('defaults to the incumbent palette and falls back for invalid stored values', () => {
    window.localStorage.clear()
    expect(readStoredTheme()).toBe('default')
    expect(normalizeThemeId('not-a-theme')).toBe('default')
    window.localStorage.setItem(THEME_STORAGE_KEY, 'sepia')
    expect(readStoredTheme()).toBe('default')
  })

  it('applies and persists a picked theme from Settings and restores it on reload', async () => {
    const server = installRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/'

    const first = render(<App />)
    await screen.findByText('Algorithms Lab')
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe('default'))

    await user.click(screen.getByRole('button', { name: 'Settings' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('tab', { name: /appearance/i }))

    const radios = within(dialog).getAllByRole('radio')
    expect(radios).toHaveLength(4)
    const defaultRadio = within(dialog).getByRole('radio', { name: /^Default\b/i })
    const darkRadio = within(dialog).getByRole('radio', { name: /^Dark\b/i })
    const forestRadio = within(dialog).getByRole('radio', { name: /^Forest\b/i })
    const amethystRadio = within(dialog).getByRole('radio', { name: /^Amethyst\b/i })
    expect(defaultRadio).toBeChecked()
    expect(darkRadio).not.toBeChecked()
    expect(forestRadio).not.toBeChecked()
    expect(amethystRadio).not.toBeChecked()

    // Each option carries its own scoped preview palette.
    expect(
      darkRadio.closest('label')?.querySelector('[data-theme="dark"]'),
    ).toBeInTheDocument()
    expect(
      amethystRadio.closest('label')?.querySelector('[data-theme="amethyst"]'),
    ).toBeInTheDocument()

    await user.click(darkRadio)
    expect(darkRadio).toBeChecked()
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark')

    await user.click(forestRadio)
    expect(forestRadio).toBeChecked()
    expect(document.documentElement.dataset.theme).toBe('forest')
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe('forest')

    await user.click(screen.getByRole('button', { name: 'Done' }))
    first.unmount()

    // Reload with the persisted palette preselected.
    render(<App />)
    await screen.findByText('Algorithms Lab')
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe('forest'))
    await user.click(screen.getByRole('button', { name: 'Settings' }))
    const secondDialog = await screen.findByRole('dialog')
    await user.click(within(secondDialog).getByRole('tab', { name: /appearance/i }))
    expect(
      within(secondDialog).getByRole('radio', { name: /^Forest\b/i }),
    ).toBeChecked()
  })

  it('applies a stored theme at startup without a flash path', () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, 'amethyst')
    window.location.hash = '#/'
    render(<App />)
    expect(document.documentElement.dataset.theme).toBe('amethyst')
  })
})
