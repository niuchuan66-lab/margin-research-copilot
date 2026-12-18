import { onBeforeUnmount } from 'vue'

export interface ReadingPosition {
  page: number
  id: string
  fraction: number
  combined?: boolean
  source: 'pdf' | 'text' | 'navigation'
}

export interface Span {
  id: string
  page: number
  top: number
  height: number
  left?: number
  width?: number
  from?: number
  to?: number
  combined?: boolean
}

export const guide = 0.34

// Shift the reading line towards the edges so the final paragraph is reachable.
export function readingLine(el: HTMLElement) {
  const range = el.scrollHeight - el.clientHeight
  return range <= 0 ? 0 : el.scrollTop * el.scrollHeight / range
}

export function targetScroll(el: HTMLElement, y: number, navigation: boolean) {
  if (navigation) return y - guide * el.clientHeight
  return y * (1 - el.clientHeight / Math.max(1, el.scrollHeight))
}

export function containsFraction(span: Pick<Span, 'from' | 'to'>, value: number) {
  return value >= (span.from ?? 0) && (span.to === undefined || span.to === 1 || value < span.to)
}

export function localFraction(span: Pick<Span, 'from' | 'to'>, value: number) {
  const from = span.from ?? 0
  return Math.min(1, Math.max(0, (value - from) / ((span.to ?? 1) - from)))
}

export function positionAt(
  spans: Span[], y: number, source: ReadingPosition['source'], x?: number, hitOnly = false,
) {
  let best: ReadingPosition | undefined
  let distance = Infinity
  for (const { top, height, id, page, left, width, combined, from = 0, to = 1 } of spans) {
    if (height <= 0 || to <= from) continue
    const dy = Math.max(top - y, y - top - height, 0)
    const dx = x == null || left == null || width == null
      ? 0 : Math.max(left - x, x - left - width, 0)
    if (hitOnly && (dy > 3 || dx > 3)) continue
    // Within the same row, favor the column under the pointer.
    const delta = dy + Math.min(dx, 80)
    if (delta < distance) {
      distance = delta
      const ratio = Math.min(1, Math.max(0, (y - top) / height))
      const fraction = Math.min(to < 1 ? to - Number.EPSILON : 1, from + ratio * (to - from))
      best = { id, page, source, fraction }
      if (combined) best.combined = true
    }
  }
  return best
}

// Ignore only our own scroll event, never a user's next wheel/drag within a timer.
export function useScrollLink(onMove: () => void) {
  let expected: number | undefined
  let frame = 0
  function move(el: HTMLElement, top: number) {
    cancelAnimationFrame(frame)
    el.scrollTop = top
    expected = el.scrollTop
  }
  function scroll(event: Event) {
    const el = event.currentTarget as HTMLElement
    if (expected !== undefined && Math.abs(el.scrollTop - expected) < 1) {
      expected = undefined
      return
    }
    expected = undefined
    cancelAnimationFrame(frame)
    frame = requestAnimationFrame(onMove)
  }
  onBeforeUnmount(() => cancelAnimationFrame(frame))
  function cancel() {
    cancelAnimationFrame(frame)
    expected = undefined
  }
  return { move, scroll, cancel }
}
