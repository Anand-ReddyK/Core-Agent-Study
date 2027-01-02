import { FeedbackBanner } from '../../components/ui/FeedbackBanner'

interface ContinuationBannerProps {
  visible: boolean
  busy?: boolean
  onResume: () => void | Promise<void>
}

export function ContinuationBanner({
  visible,
  busy = false,
  onResume,
}: ContinuationBannerProps) {
  if (!visible || busy) return null
  return (
    <FeedbackBanner
      tone="info"
      message="Your decision is saved."
      action={
        <button
          type="button"
          className="p2-btn p2-btn-outline p2-btn-xs"
          onClick={() => void onResume()}
        >
          Resume Builder
        </button>
      }
    />
  )
}
