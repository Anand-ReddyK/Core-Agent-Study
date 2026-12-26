import type { VerificationItem, VerificationStatus } from '../api/runtimeTypes'
import { neutralizeSourceMaterialWording } from '../lib/sourceMaterialWording'

const VERIFICATION_STYLES: Record<
  VerificationStatus,
  { label: string; tone: string; badgeTone: string; role: 'alert' | 'status' }
> = {
  running: {
    label: 'Verifying',
    tone: 'border-info-line bg-info-soft/70 text-info-text-deep',
    badgeTone: 'bg-info-soft-hover text-info-text-deep ring-info-line',
    role: 'status',
  },
  unavailable: {
    label: 'Unavailable',
    tone: 'border-warning-line bg-warning-soft/80 text-warning-text-darker',
    badgeTone: 'bg-warning-soft-hover text-warning-text-deep ring-warning-line',
    role: 'status',
  },
  correction_needed: {
    label: 'Correction needed',
    tone: 'border-danger-line bg-danger-soft/80 text-danger-text-darkest',
    badgeTone: 'bg-danger-soft-hover text-danger-text-deep ring-danger-line',
    role: 'alert',
  },
  caution: {
    label: 'Caution',
    tone: 'border-warning-line bg-warning-soft/80 text-warning-text-darker',
    badgeTone: 'bg-warning-soft-hover text-warning-text-deep ring-warning-line',
    role: 'status',
  },
  verified: {
    label: 'Verified',
    tone: 'border-success-line bg-success-soft/70 text-success-text-deep',
    badgeTone: 'bg-success-soft-hover text-success-text-deep ring-success-line',
    role: 'status',
  },
}

export function VerificationNotice({ verification }: { verification: VerificationItem }) {
  const styles = VERIFICATION_STYLES[verification.status]
  const detail = neutralizeSourceMaterialWording(verification.note || verification.pointer || '')
  return (
    <div
      data-testid="verification-note"
      data-verification-status={verification.status}
      role={styles.role}
      className={`flex items-start gap-2 rounded-lg border px-2.5 py-1.5 text-[11px] ${styles.tone}`}
    >
      <span
        data-testid="verification-badge"
        className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold ring-1 ring-inset ${styles.badgeTone}`}
      >
        {styles.label}
      </span>
      {detail && <p className="min-w-0 flex-1 leading-snug">{detail}</p>}
    </div>
  )
}
