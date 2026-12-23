import type { VisualArtifactResponse } from '../api/types'

export function VisualArtifactSelect({
  artifacts,
  artifactId,
  onChange,
  ariaLabel,
  id,
  className = '',
}: {
  artifacts: VisualArtifactResponse[]
  artifactId: string
  onChange: (artifactId: string) => void
  ariaLabel: string
  id?: string
  className?: string
}) {
  return (
    <select
      id={id}
      aria-label={ariaLabel}
      value={artifactId}
      onChange={(e) => onChange(e.target.value)}
      className={className}
    >
      <option value="">New Visual Artifact</option>
      {artifacts.map((artifact) => (
        <option key={artifact.artifact_id} value={artifact.artifact_id}>
          {artifact.title} ({artifact.artifact_id})
        </option>
      ))}
    </select>
  )
}
