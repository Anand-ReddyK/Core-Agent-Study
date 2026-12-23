import { useLayoutEffect, useRef, type TextareaHTMLAttributes } from 'react'

export const COMPOSER_MAX_HEIGHT_PX = 180

interface GrowingTextareaProps
  extends Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, 'value'> {
  value: string
  maxHeightPx?: number
}

export function GrowingTextarea({
  value,
  maxHeightPx = COMPOSER_MAX_HEIGHT_PX,
  style,
  ...props
}: GrowingTextareaProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)

  useLayoutEffect(() => {
    const element = textareaRef.current
    if (!element) return
    element.style.height = 'auto'
    const contentHeight = element.scrollHeight
    if (contentHeight <= 0) {
      element.style.height = ''
      element.style.overflowY = ''
      return
    }
    const boundedHeight = Math.min(contentHeight, maxHeightPx)
    element.style.height = `${boundedHeight}px`
    element.style.overflowY = contentHeight > maxHeightPx ? 'auto' : 'hidden'
  }, [value, maxHeightPx])

  return (
    <textarea
      {...props}
      ref={textareaRef}
      rows={props.rows ?? 2}
      value={value}
      style={{ ...style, maxHeight: `${maxHeightPx}px` }}
    />
  )
}
