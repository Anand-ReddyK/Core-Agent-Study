import { useEffect, useMemo, useRef, useState } from 'react'
import sandboxAsset from '../../shared/artifact_sandbox.json'

export interface VisualArtifactRenderable {
  artifact_id?: string
  title?: string | null
  description?: string
  html_content: string
  css_content?: string
  js_content?: string
  shared_css_tokens_enabled?: boolean
}

export const WORKBENCH_SHARED_CSS_TOKENS = sandboxAsset.shared_css_tokens

const DEFAULT_HEIGHT = 180
const MIN_HEIGHT = 80
const MAX_HEIGHT = 4000

function escapeStyleContent(css: string): string {
  return css.replace(/<\/style/gi, '<\\/style')
}

function escapeScriptContent(js: string): string {
  return js.replace(/<\/script/gi, '<\\/script')
}

function buildResizeBridgeScript(artifactId: string): string {
  const idLiteral = JSON.stringify(artifactId).replace(/</g, '\\u003c')
  return sandboxAsset.resize_bridge_template.split('__ARTIFACT_ID__').join(idLiteral)
}

function replaceTokens(template: string, replacements: Record<string, string>): string {
  let result = template
  for (const [token, value] of Object.entries(replacements)) {
    result = result.split(token).join(value)
  }
  return result
}

export function buildVisualArtifactSrcDoc(
  artifact: VisualArtifactRenderable,
): string {
  const tokens =
    artifact.shared_css_tokens_enabled === false
      ? ''
      : WORKBENCH_SHARED_CSS_TOKENS
  const css = escapeStyleContent(artifact.css_content ?? '')
  const js = escapeScriptContent(artifact.js_content ?? '')
  const resizeBridge = buildResizeBridgeScript(artifact.artifact_id ?? '')
  return replaceTokens(sandboxAsset.srcdoc_template, {
    __TOKENS__: tokens,
    __CSS__: css,
    __HTML__: artifact.html_content,
    __BRIDGE__: resizeBridge,
    __JS__: js,
  })
}

export function VisualArtifactFrame({
  artifact,
  className = '',
  initialHeight = DEFAULT_HEIGHT,
}: {
  artifact: VisualArtifactRenderable
  className?: string
  initialHeight?: number
}) {
  const iframeRef = useRef<HTMLIFrameElement | null>(null)
  const [height, setHeight] = useState(initialHeight)
  const srcDoc = useMemo(() => buildVisualArtifactSrcDoc(artifact), [artifact])

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.source !== iframeRef.current?.contentWindow) return
      const data = event.data as
        | { type?: unknown; artifact_id?: unknown; height?: unknown }
        | null
        | undefined
      if (!data || typeof data !== 'object') return
      if (data.type !== 'visual-artifact-resize') return
      if (
        artifact.artifact_id &&
        data.artifact_id !== artifact.artifact_id
      ) {
        return
      }
      const nextHeight = typeof data.height === 'number' ? data.height : Number.NaN
      if (!Number.isFinite(nextHeight) || nextHeight <= 0) return
      setHeight(
        Math.min(MAX_HEIGHT, Math.max(MIN_HEIGHT, Math.ceil(nextHeight))),
      )
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [artifact.artifact_id])

  const title = `Visual artifact: ${artifact.title || artifact.artifact_id || 'untitled'}`

  return (
    <iframe
      ref={iframeRef}
      data-testid="visual-artifact-frame"
      title={title}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      scrolling="no"
      srcDoc={srcDoc}
      className={`block w-full rounded-lg border border-slate-200 bg-white ${className}`.trim()}
      style={{ height: `${height}px` }}
    />
  )
}
