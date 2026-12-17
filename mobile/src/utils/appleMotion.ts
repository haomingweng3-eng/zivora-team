import { useRef, useState } from 'react'

/**
 * Subtle tactile haptic for Android Chrome (Emil §13: causal & utility-driven).
 */
export function triggerHaptic(durationMs = 8) {
  if (typeof navigator !== 'undefined' && 'vibrate' in navigator) {
    try {
      navigator.vibrate(durationMs)
    } catch {
      // ignore unsupported environments
    }
  }
}

/**
 * Apple rubber-banding formula (WWDC Designing Fluid Interfaces).
 */
export function rubberband(overshoot: number, dimension = 320, constant = 0.55) {
  return (
    (overshoot * dimension * constant) /
    (dimension + constant * Math.abs(overshoot))
  )
}

/**
 * Apple momentum projection formula (decelerationRate ≈ 0.992 for snappy sheets).
 */
export function projectVelocity(velocityPxPerSec: number, decel = 0.992) {
  return ((velocityPxPerSec / 1000) * decel) / (1 - decel)
}

/**
 * 1:1 Pointer-tracked swipe-to-dismiss hook for Apple bottom sheets.
 */
export function useSheetDrag(onDismiss: () => void) {
  const [dragY, setDragY] = useState(0)
  const [isDragging, setIsDragging] = useState(false)
  const startYRef = useRef(0)
  const lastYRef = useRef(0)
  const lastTimeRef = useRef(0)
  const velocityRef = useRef(0)

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.target instanceof Element && e.target.closest('button, input, a, [role="button"]')) return
    e.currentTarget.setPointerCapture(e.pointerId)
    startYRef.current = e.clientY
    lastYRef.current = e.clientY
    lastTimeRef.current = performance.now()
    velocityRef.current = 0
    setIsDragging(true)
  }

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDragging) return
    const now = performance.now()
    const dt = Math.max(1, now - lastTimeRef.current)
    const dyFromLast = e.clientY - lastYRef.current
    velocityRef.current = (dyFromLast / dt) * 1000
    lastYRef.current = e.clientY
    lastTimeRef.current = now

    const rawDelta = e.clientY - startYRef.current
    if (rawDelta < 0) {
      // Soft rubber-band resistance when pulling upward past top
      setDragY(-rubberband(Math.abs(rawDelta), 180, 0.35))
    } else {
      setDragY(rawDelta)
    }
  }

  const onPointerUp = () => {
    if (!isDragging) return
    setIsDragging(false)
    const projected = dragY + projectVelocity(velocityRef.current)
    if (dragY > 110 || projected > 220) {
      triggerHaptic(10)
      onDismiss()
    } else {
      setDragY(0)
    }
  }

  return {
    dragY,
    isDragging,
    handleProps: {
      onPointerDown,
      onPointerMove,
      onPointerUp,
      onPointerCancel: onPointerUp,
    },
  }
}

/**
 * Refined Apple ceramic-gloss surface for prominent bot-colored pills & bubbles:
 * crisp top specular hairline + deep tonal depth + soft colored ambient elevation.
 */
export function luminousTintStyle(hex: string): React.CSSProperties {
  const isObsidian = /^#(0|1|2)[0-9a-f]{5}$/i.test(hex.trim())
  return {
    background: isObsidian
      ? `linear-gradient(180deg, #2C2C30 0%, ${hex} 52%, #0F0F12 100%)`
      : `linear-gradient(180deg, color-mix(in srgb, ${hex} 90%, white) 0%, ${hex} 58%, color-mix(in srgb, ${hex} 90%, black) 100%)`,
    boxShadow: isObsidian
      ? 'inset 0 1px 0.5px rgba(255, 255, 255, 0.22), inset 0 -1px 1px rgba(0, 0, 0, 0.35), 0 4px 12px rgba(0, 0, 0, 0.18), 0 1px 2px rgba(0, 0, 0, 0.12)'
      : `inset 0 1px 0.5px rgba(255, 255, 255, 0.32), inset 0 -1px 1px rgba(0, 0, 0, 0.14), 0 4px 14px -2px color-mix(in srgb, ${hex} 34%, transparent), 0 1px 2px rgba(0, 0, 0, 0.08)`,
  }
}
