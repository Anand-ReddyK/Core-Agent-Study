import { useEffect, useMemo, useRef, useState } from 'react'

export interface VisualArtifactRenderable {
  artifact_id?: string
  title?: string | null
  description?: string
  html_content: string
  css_content?: string
  js_content?: string
  shared_css_tokens_enabled?: boolean
}

export const WORKBENCH_SHARED_CSS_TOKENS = `:root {
  --wb-bg: #f8fafc;
  --wb-surface: #ffffff;
  --wb-text: #0f172a;
  --wb-muted: #475569;
  --wb-border: #e2e8f0;
  --wb-accent: #4f46e5;
  --wb-accent-soft: #eef2ff;
  --wb-success: #059669;
  --wb-warning: #d97706;
  --wb-danger: #e11d48;
  --wb-radius: 8px;
  --wb-font-sans: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  --wb-font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
body {
  margin: 0;
  font-family: var(--wb-font-sans);
  background: var(--wb-bg);
  color: var(--wb-text);
}
* { box-sizing: border-box; }
`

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
  return `(function () {
  var artifactId = ${idLiteral};
  var lastHeight = 0;
  function measureHeight() {
    var body = document.body;
    var root = document.documentElement;
    return Math.max(
      body ? body.scrollHeight : 0,
      body ? body.offsetHeight : 0,
      root ? root.scrollHeight : 0,
      root ? root.offsetHeight : 0
    );
  }
  function notifyParent(force) {
    var height = Math.ceil(measureHeight());
    if (height <= 0) return;
    if (!force && height === lastHeight) return;
    lastHeight = height;
    window.parent.postMessage(
      { type: 'visual-artifact-resize', artifact_id: artifactId, height: height },
      '*'
    );
  }
  window.addEventListener('load', function () { notifyParent(true); });
  document.addEventListener('DOMContentLoaded', function () { notifyParent(true); });
  if (typeof ResizeObserver !== 'undefined') {
    var observer = new ResizeObserver(function () { notifyParent(false); });
    if (document.body) observer.observe(document.body);
    if (document.documentElement) observer.observe(document.documentElement);
  }
  setTimeout(function () { notifyParent(true); }, 0);
})();`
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
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<style>
${tokens}${css}
</style>
</head>
<body>
${artifact.html_content}
<script>
${resizeBridge}
</script>
<script>
${js}
</script>
</body>
</html>`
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
