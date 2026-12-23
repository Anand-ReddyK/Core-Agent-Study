import type { VerificationItem, VerificationStatus } from '../api/runtimeTypes'

const VERIFICATION_STYLES: Record<
  VerificationStatus,
  { label: string; tone: string; badgeTone: string; role: 'alert' | 'status' }
> = {
  correction_needed: {
    label: 'Correction needed',
    tone: 'border-rose-200 bg-rose-50/80 text-rose-900',
    badgeTone: 'bg-rose-100 text-rose-800 ring-rose-200',
    role: 'alert',
  },
  caution: {
    label: 'Caution',
    tone: 'border-amber-200 bg-amber-50/80 text-amber-900',
    badgeTone: 'bg-amber-100 text-amber-800 ring-amber-200',
    role: 'status',
  },
  verified: {
    label: 'Verified',
    tone: 'border-emerald-200 bg-emerald-50/70 text-emerald-800',
    badgeTone: 'bg-emerald-100 text-emerald-800 ring-emerald-200',
    role: 'status',
  },
}

export function VerificationNotice({ verification }: { verification: VerificationItem }) {
  const styles = VERIFICATION_STYLES[verification.status]
  const detail = verification.note || verification.pointer || ''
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
