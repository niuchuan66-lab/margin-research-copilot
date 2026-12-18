import type { Block } from '@/types'

interface TextRun {
  str: string
  width: number
  height: number
  transform: number[]
}

export interface Passage {
  text: string
  bbox: number[]
  from: number
  to: number
}
export type PageLayout = Map<string, Passage[]>

interface Line {
  start: number
  left: number
  right: number
  bottom: number
  top: number
  baseline: number
  height: number
}

// Keep offsets into the original text. PDFium and PDF.js disagree about
// spaces, discretionary hyphens and ligatures such as "ﬁ".
function normalize(text: string, offsets?: number[]) {
  let value = ''
  let offset = 0
  for (const char of text) {
    const token = char.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
    value += token
    if (offsets) for (let i = 0; i < token.length; i++) offsets.push(offset)
    offset += char.length
  }
  return value
}

// Allow a few missing symbols between PDF engines only if independent
// text anchors are unique, dense, in order and have consistent spacing.
function locate(page: string, key: string) {
  if (key.length < 5) return
  const exact = page.indexOf(key)
  if (exact >= 0) {
    if (page.indexOf(key, exact + 1) !== -1) return
    return { start: exact, end: exact + key.length, offset: (p: number) => p - exact }
  }
  const size = 18
  if (key.length < 4 * size) return
  const anchors: { at: number; index: number }[] = []
  for (let index = 0; index <= key.length - size; index += size) {
    const token = key.slice(index, index + size)
    const at = page.indexOf(token)
    if (at < 0 || page.indexOf(token, at + 1) !== -1) continue
    const prev = anchors.at(-1)
    if (prev && Math.abs((at - prev.at) - (index - prev.index)) > 8) return
    anchors.push({ at, index })
  }
  const first = anchors[0]
  const last = anchors.at(-1)
  if (!last || anchors.length * size < 0.72 * key.length || first.index > size ||
      last.index + 3 * size < key.length) return
  let start = first.at
  let end = last.at + size
  while (start > 0 && first.index + start > first.at &&
         page[start - 1] === key[first.index + start - first.at - 1]) start--
  while (end < page.length && page[end] === key[last.index + end - last.at]) end++
  return { start, end, offset(p: number) {
    let anchor = first
    for (const next of anchors) {
      if (next.at > p) break
      anchor = next
    }
    return Math.max(0, Math.min(key.length, anchor.index + p - anchor.at))
  } }
}

function linesFor(runs: (TextRun & { start: number; end: number })[], start: number, end: number) {
  const lines: Line[] = []
  for (const run of runs) {
    if (run.start >= end) break
    if (run.end <= start) continue
    const { width, height, transform: [a, b, , , x, y] } = run
    // Rotated marginal text is not a line of the horizontal body.
    if (width <= 0 || height <= 0 || Math.abs(b) > Math.abs(a)) continue
    const left = x + width * Math.max(0, start - run.start) / (run.end - run.start)
    const right = x + width * Math.min(1, (end - run.start) / (run.end - run.start))
    const top = y + height * 0.82
    const bottom = y - height * 0.23
    const line = lines.at(-1)
    if (line && Math.abs(y - line.baseline) < Math.max(height, line.height) * 0.5 &&
      left >= line.left - height && left - line.right < height * 2.8) {
      line.left = Math.min(line.left, left)
      line.right = Math.max(line.right, right)
      line.top = Math.max(line.top, top)
      line.bottom = Math.min(line.bottom, bottom)
      if (height > line.height) {
        line.height = height
        line.baseline = y
      }
    } else {
      lines.push({ start: Math.max(start, run.start), left, right, top, bottom, baseline: y, height })
    }
  }
  return lines
}

function paragraphs(lines: Line[]) {
  const parts: Line[] = []
  let prev: Line | undefined
  for (const line of lines) {
    const group = parts.at(-1)
    const gap = prev ? prev.baseline - line.baseline : 0
    if (!group || !prev || gap < 0.35 * line.height || gap > 1.54 * Math.max(line.height, prev.height)
      || line.left > group.right + 3 * line.height) {
      parts.push({ ...line })
    } else {
      group.left = Math.min(group.left, line.left)
      group.right = Math.max(group.right, line.right)
      group.top = Math.max(group.top, line.top)
      group.bottom = Math.min(group.bottom, line.bottom)
    }
    prev = line
  }
  return parts
}

export function alignPage(blocks: Block[], items: TextRun[]): PageLayout {
  const layout: PageLayout = new Map()
  let page = ''
  const runs = []
  for (const item of items) {
    const start = page.length
    page += normalize(item.str)
    if (page.length > start) runs.push({ ...item, start, end: page.length })
  }
  if (!page) return layout
  let previousEnd = 0
  for (const block of blocks) {
    if (block.kind !== 'paragraph') {
      previousEnd = 0
      continue
    }
    const text = block.text.replace(/\n\s*arXiv:\d{4}\.\d{4,5}v?\d*\s+\[[^\]]+\][^\n]*$/i, '')
    const offsets: number[] = []
    const key = normalize(text, offsets)
    const match = locate(page, key)
    if (!match) {
      previousEnd = 0
      continue
    }
    const { start, end, offset } = match
    const overlap = previousEnd - start
    previousEnd = 0
    const begin = overlap >= 24 && start + overlap < end ? start + overlap : start
    const groups = paragraphs(linesFor(runs, begin, end))
    if (!groups.length) continue
    previousEnd = end
    function splitAt(at: number) {
      const n = offset(at)
      const index = offsets[n] ?? text.length
      const newline = text.lastIndexOf('\n', index)
      return newline >= (offsets[n - 1] ?? 0) ? newline + 1 : index
    }
    const parts = groups.map((g, i) => {
      const next = groups[i + 1]?.start ?? end
      const firstChar = g.start > start ? splitAt(g.start) : 0
      const lastChar = next < end ? splitAt(next) : text.length
      return {
        text: text.slice(firstChar, lastChar).replaceAll('\ufffe', '').trim(),
        bbox: [g.left, g.bottom, g.right, g.top],
        from: i ? (g.start - begin) / (end - begin) : 0,
        to: (next - begin) / (end - begin),
      }
    })
    layout.set(block.id, parts)
  }
  return layout
}
