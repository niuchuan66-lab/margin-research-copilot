import { onBeforeUnmount } from 'vue'

export interface ReadingPosition {
  page: number
  id: string
  fraction: number
  source: 'pdf' | 'text' | 'navigation'
}

export interface Span {
  id: string
  page: number
  top: number
  height: number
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

export function positionAt(spans: Span[], y: number, source: ReadingPosition['source']) {
  let best: ReadingPosition | undefined
  let distance = Infinity
  for (const { top, height, id, page } of spans) {
    if (height <= 0) continue
    const delta = Math.max(top - y, y - top - height, 0)
    if (delta < distance) {
      distance = delta
      best = { id, page, source, fraction: Math.min(1, Math.max(0, (y - top) / height)) }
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
